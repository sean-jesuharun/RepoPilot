"""FSM states, transition gates, and stagnation detector (Module 10).

``AgentFSM`` enforces the lifecycle INIT -> EXPLORE -> REPRODUCE -> PATCH -> VERIFY ->
COMPLETE (or FAILED), following plan §13.1, with these additions:

- **The reproduction gate is checked by the harness (G3, F8).** REPRODUCE -> PATCH is
  allowed only after :meth:`AgentFSM.record_reproduction_attempt` saw a real failure.
  That means a non-zero exit that isn't one of these false positives, all verified in
  the sandbox image:

  - exit 0 (nothing failed);
  - exit 124 (the command timed out);
  - exit 2 with ``can't open file`` (the script doesn't exist);
  - a ``SyntaxError`` / ``IndentationError`` / ``TabError`` *in the script itself*.
    Python prints these without a ``Traceback`` header, pointing at the script in
    ``.repopilot_tmp/``. A syntax error in the project's code still counts.

  An optional ``expected_error`` must also appear in the output.
- **Profiles without the gate (F9):** EXPLORE -> PATCH is allowed directly when
  ``enable_reproduction_gate`` is off.
- **INIT -> FAILED** is allowed, so a run whose sandbox can't start ends cleanly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from repopilot.exceptions import ReproductionNotConfirmed, StagnationDetected
from repopilot.models import AgentState, HarnessConfig
from repopilot.sandbox.governance import SCRATCHPAD_DIR
from repopilot.telemetry.tracer import ExecutionTracer

# Transition signal tool names (the tools themselves are defined in Module 11).
SIGNAL_REPRODUCE_READY = "signal_reproduce_ready"
SIGNAL_BUG_REPRODUCED = "signal_bug_reproduced"
SIGNAL_EXPLORATION_NEEDED = "signal_exploration_needed"
SIGNAL_PATCH_COMPLETE = "signal_patch_complete"
SIGNAL_READY_TO_PATCH = "signal_ready_to_patch"  # Only when the reproduction gate is off.

TIMEOUT_EXIT_CODE = 124
_SCRIPT_SYNTAX_RE = re.compile(
    r'File "(?P<path>[^"]+)", line \d+\n(?:.*\n){0,3}?(?:SyntaxError|IndentationError|TabError):'
)

SYSTEM_PROMPT_HEADER = (
    "You are RepoPilot, an autonomous software maintenance agent. You resolve GitHub issues "
    "by exploring code, reproducing bugs, implementing fixes, and verifying solutions."
)
RULES = (
    "## Rules\n"
    "1. NEVER modify test files, config files, or CI files. You will be blocked.\n"
    f"2. Write reproduction scripts ONLY in {SCRATCHPAD_DIR}/.\n"
    "3. Focus on minimal, targeted fixes. Do not refactor unrelated code.\n"
    "4. When you encounter an error, analyze it carefully before retrying.\n"
    "5. Signal state transitions using the appropriate signal tools."
)


@dataclass(frozen=True)
class ReproductionEvidence:
    """A reproduction run the harness accepted as showing the bug."""

    script: str
    exit_code: int
    output: str


def assess_reproduction(
    exit_code: int, output: str, expected_error: str | None = None
) -> tuple[bool, str]:
    """Decide whether a reproduction run demonstrates the bug.

    Returns:
        (confirmed, reason). ``reason`` explains a rejection and is shown to the model.
    """
    if exit_code == 0:
        return False, (
            "The script exited with code 0, so it did not show the bug. Make it raise an "
            "exception or fail an assert while the bug is present."
        )
    if exit_code == TIMEOUT_EXIT_CODE:
        return False, "The script timed out; a timeout is not a reproduction."
    if exit_code == 2 and "can't open file" in output:
        return False, "The script file does not exist. Create it in .repopilot_tmp/ first."
    match = _SCRIPT_SYNTAX_RE.search(output)
    if match and "Traceback (most recent call last)" not in output[: match.start()]:
        path = match.group("path")
        if f"/{SCRATCHPAD_DIR}/" in path or path.startswith(f"{SCRATCHPAD_DIR}/"):
            return False, (
                f"The reproduction script itself has a syntax error ({path}). Fix the script."
            )
    if expected_error and expected_error not in output:
        return False, f"The output does not contain the expected error '{expected_error}'."
    return True, "Bug reproduced."


class AgentFSM:
    """Finite State Machine governing the agent's execution lifecycle."""

    VALID_TRANSITIONS: ClassVar[dict[AgentState, set[AgentState]]] = {
        AgentState.INIT: {AgentState.EXPLORE, AgentState.FAILED},
        AgentState.EXPLORE: {AgentState.REPRODUCE, AgentState.FAILED},
        AgentState.REPRODUCE: {AgentState.PATCH, AgentState.EXPLORE, AgentState.FAILED},
        AgentState.PATCH: {AgentState.VERIFY, AgentState.FAILED},
        AgentState.VERIFY: {AgentState.PATCH, AgentState.COMPLETE, AgentState.FAILED},
        AgentState.COMPLETE: set(),  # Terminal state
        AgentState.FAILED: set(),  # Terminal state
    }

    def __init__(self, config: HarnessConfig, tracer: ExecutionTracer) -> None:
        """Start in INIT."""
        self.config = config
        self.tracer = tracer
        self._state = AgentState.INIT
        self._evidence: ReproductionEvidence | None = None
        self.last_reproduction_reason = ""
        self.resume_state = None

    @property
    def current_state(self) -> AgentState:
        """The current state."""
        return self._state

    @property
    def gate_enabled(self) -> bool:
        """Whether the mandatory reproduction gate is on for this profile."""
        return self.config.features.enable_reproduction_gate

    def is_terminal(self) -> bool:
        """Check if current state is COMPLETE or FAILED."""
        return self._state in (AgentState.COMPLETE, AgentState.FAILED)

    def allowed_targets(self) -> set[AgentState]:
        """States reachable from the current one (before the reproduction check)."""
        targets = set(self.VALID_TRANSITIONS[self._state])
        if self.config.v2 and self._state is AgentState.PATCH:
            targets.add(AgentState.REPRODUCE)
        if self.config.v2 and self.resume_state:
            if self._state is self.resume_state:
                targets.add(AgentState.EXPLORE)
            elif self._state is AgentState.EXPLORE and self.reproduction_confirmed:
                targets.add(self.resume_state)
        if self._state is AgentState.EXPLORE and not self.gate_enabled:
            targets.add(AgentState.PATCH)
        return targets

    def can_transition_to(self, to_state: AgentState) -> bool:
        """Check if a transition is valid now, including the reproduction gate."""
        if to_state not in self.allowed_targets():
            return False
        return not self._blocked_by_gate(to_state)

    def _blocked_by_gate(self, to_state: AgentState) -> bool:
        return (
            self.gate_enabled
            and self._state is AgentState.REPRODUCE
            and to_state is AgentState.PATCH
            and self._evidence is None
        )

    def transition(self, to_state: AgentState, reason: str = "") -> None:
        """Transition to a new state and record it in the tracer.

        Raises:
            ValueError: The transition is not valid from the current state.
            ReproductionNotConfirmed: REPRODUCE -> PATCH without accepted evidence
                (gate on).
        """
        if to_state not in self.allowed_targets():
            raise ValueError(
                f"Invalid transition {self._state.value} -> {to_state.value}. "
                f"Allowed: {sorted(s.value for s in self.allowed_targets()) or 'none'}."
            )
        if self._blocked_by_gate(to_state):
            raise ReproductionNotConfirmed(
                "Source editing stays locked until a reproduction script fails because of "
                f"the bug. {self.last_reproduction_reason}".strip()
            )
        previous = self._state
        if self.config.v2 and previous is AgentState.PATCH and to_state is AgentState.REPRODUCE:
            self._evidence = None
        self._state = to_state
        if to_state is self.resume_state:
            self.resume_state = None
        self.tracer.record_state_transition(previous, to_state, reason)

    # --- Reproduction gate ---

    def record_reproduction_attempt(
        self,
        script: str,
        exit_code: int,
        output: str,
        expected_error: str | None = None,
    ) -> bool:
        """Judge one run of a reproduction script and remember accepted evidence.

        Returns:
            True if the run demonstrates the bug (see :func:`assess_reproduction`). The
            reason for a rejection is kept in :attr:`last_reproduction_reason`.
        """
        confirmed, reason = assess_reproduction(exit_code, output, expected_error)
        self.last_reproduction_reason = reason
        self.tracer.record_event(
            "reproduction_attempt",
            state=self._state,
            data={
                "script": script,
                "exit_code": exit_code,
                "confirmed": confirmed,
                "reason": reason,
            },
        )
        if confirmed:
            self._evidence = ReproductionEvidence(script, exit_code, output)
        return confirmed

    @property
    def reproduction_confirmed(self) -> bool:
        """Whether a reproduction run has been accepted."""
        return self._evidence is not None

    @property
    def reproduction_evidence(self) -> ReproductionEvidence | None:
        """The accepted reproduction run, if any."""
        return self._evidence

    # --- Prompts ---

    def get_state_instruction(self) -> str:
        """Return specific instructions for what the agent should do in the current state."""
        state = self._state
        if state is AgentState.EXPLORE:
            nxt = (
                f"call {SIGNAL_REPRODUCE_READY} to start writing a reproduction script"
                if self.gate_enabled
                else f"call {SIGNAL_READY_TO_PATCH} to start editing"
            )
            return (
                "Explore the codebase to find the code responsible for the issue and the "
                "existing tests that cover it. Use read_file_lines, grep_search, find_symbol "
                "and read-only run_command calls. Files cannot be changed in this state. "
                f"When you know where the bug is, {nxt}."
            )
        if state is AgentState.REPRODUCE:
            return (
                f"Write a script in {SCRATCHPAD_DIR}/ (for example {SCRATCHPAD_DIR}/"
                "reproduce.py) that demonstrates the bug: it must exit with an uncaught "
                "exception or a failed assert while the bug is present, and exit 0 once it "
                "is fixed. Run it with run_command; adjust it with edit_file if needed. "
                "When it fails because of the bug, call "
                f"{SIGNAL_BUG_REPRODUCED} with the key error output. To look at more code "
                f"first, call {SIGNAL_EXPLORATION_NEEDED}. Source files cannot be changed yet."
            )
        if state is AgentState.PATCH:
            check = (
                "When the reproduction script passes and the fix is complete"
                if self.gate_enabled
                else "When the fix is complete"
            )
            return (
                "Fix the bug in the application source with minimal, targeted edits "
                "(edit_file). After every edit, a syntax check, a lint check and the related "
                "tests run automatically and their results are shown to you; fix any "
                f"problem they report. {check}, call {SIGNAL_PATCH_COMPLETE}."
            )
        if state is AgentState.VERIFY:
            return (
                "The harness is verifying your fix by running the reproduction script and "
                "the test suite. Wait for the results."
            )
        if state is AgentState.INIT:
            return "The harness is preparing the sandbox."
        return "The run has finished."

    def get_system_prompt(self) -> str:
        """Return the fixed part of the system prompt for the current state.

        The agent loop (Module 11) adds the repository map, the issue, the tools and
        the budget status (plan §14.3).
        """
        return (
            f"{SYSTEM_PROMPT_HEADER}\n\n"
            f"## Current State: {self._state.value}\n{self.get_state_instruction()}\n\n"
            f"{RULES}"
        )


class StagnationDetector:
    """Detects when the agent is stuck in a loop producing the same error."""

    def __init__(self, max_consecutive_duplicates: int = 2) -> None:
        """Raise once the same error hash is seen this many times in a row."""
        if max_consecutive_duplicates < 2:
            raise ValueError("max_consecutive_duplicates must be at least 2")
        self.max_consecutive_duplicates = max_consecutive_duplicates
        self._last_hash: str | None = None
        self._count = 0

    def record_error(self, error_hash: str) -> None:
        """Record an error hash. Raises StagnationDetected if seen consecutively."""
        if error_hash == self._last_hash:
            self._count += 1
        else:
            self._last_hash = error_hash
            self._count = 1
        if self._count >= self.max_consecutive_duplicates:
            raise StagnationDetected(
                f"The same error (hash {error_hash}) occurred {self._count} times in a row."
            )

    def reset(self) -> None:
        """Reset the detector (called on successful state transition)."""
        self._last_hash = None
        self._count = 0
