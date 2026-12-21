"""Main agent loop wiring all modules together (Module 11).

``AgentLoop.run()`` drives one issue through the FSM:

- **INIT:** start the sandbox (repo copied in, F5); discover the test and lint
  commands; apply the OS locks; build the repo map; run the test suite once to record
  failures that already exist at the base commit.
- **EXPLORE / REPRODUCE / PATCH:** each step sends the conversation to the LLM and
  executes its tool calls through the router. Signal tools move the FSM.

  - In REPRODUCE, every ``python .repopilot_tmp/<script>.py`` run is judged by the
    harness (the reproduction gate, F8). ``signal_bug_reproduced`` only works after an
    accepted run.
  - In PATCH, every changed Python file (``edit_file``, ``create_file`` or a shell
    edit) triggers the post-edit hooks, whose results are appended to the tool result.

- **VERIFY:** run by the harness after ``signal_patch_complete``: the reproduction
  script must exit 0, and the test suite may not have failures beyond the baseline. On
  failure the compacted output goes back to PATCH, consuming a retry and feeding the
  stagnation detector. Profiles without the retry loop end as FAILED instead.
- **COMPLETE / FAILED:** remove the scratchpad, audit protected files (Layer 3: revert
  and re-verify when governance is on, count only when it's off, F9), build the patch
  with new files included (F6), finalize the trace and destroy the container.

Context: tool results older than the most recent N are collapsed (masking). When a
prompt goes over ``max_step_tokens``, N is halved for the following steps, down to 2.
"""

from __future__ import annotations

import contextlib
import re
import shlex
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from repopilot.context.compaction import OutputCompactor, format_tool_message
from repopilot.context.repo_map import RepoMapper, load_python_sources
from repopilot.exceptions import (
    BudgetExhausted,
    ModelError,
    RepoPilotError,
    ReproductionNotConfirmed,
    SandboxError,
    StagnationDetected,
)
from repopilot.llm.client import LLMClient
from repopilot.models import (
    AgentState,
    ExecutionTrace,
    HarnessConfig,
    Message,
    MessageRole,
    ToolCall,
    ToolDefinition,
    ToolParameter,
    ToolResult,
)
from repopilot.orchestrator.budget import BudgetManager
from repopilot.orchestrator.environment import DISCOVERY_FILES, discover_commands
from repopilot.orchestrator.state_machine import (
    SIGNAL_BUG_REPRODUCED,
    SIGNAL_EXPLORATION_NEEDED,
    SIGNAL_PATCH_COMPLETE,
    SIGNAL_READY_TO_PATCH,
    SIGNAL_REPRODUCE_READY,
    AgentFSM,
    StagnationDetector,
)
from repopilot.sandbox.docker_env import SandboxManager
from repopilot.sandbox.governance import SCRATCHPAD_DIR, GovernanceManager
from repopilot.telemetry.reporter import ReportGenerator
from repopilot.telemetry.tracer import ExecutionTracer
from repopilot.tools.hooks import PostEditHookRunner, format_hook_feedback
from repopilot.tools.router import ToolRouter

S = AgentState
DEFAULT_KEEP_TOOL_RESULTS = 10
MIN_KEEP_TOOL_RESULTS = 2
TIMEOUT_EXIT_CODE = 124
PYTEST_NO_TESTS_EXIT = 5
_REPRO_RUN_RE = re.compile(rf"python[\d.]*\s+(?:-\S+\s+)*({re.escape(SCRATCHPAD_DIR)}/\S+\.py)")

TRANSITION_TOOLS: dict[str, ToolDefinition] = {
    SIGNAL_REPRODUCE_READY: ToolDefinition(
        name=SIGNAL_REPRODUCE_READY,
        description=(
            "Signal that you have finished exploring and are ready to write a reproduction script."
        ),
        parameters=[],
    ),
    SIGNAL_BUG_REPRODUCED: ToolDefinition(
        name=SIGNAL_BUG_REPRODUCED,
        description=(
            "Signal that the reproduction script has confirmed the bug. Include the evidence."
        ),
        parameters=[
            ToolParameter(
                name="evidence",
                type="string",
                description="The key error output proving the bug is reproduced.",
            )
        ],
    ),
    SIGNAL_EXPLORATION_NEEDED: ToolDefinition(
        name=SIGNAL_EXPLORATION_NEEDED,
        description="Go back to exploring the codebase before reproducing the bug.",
        parameters=[],
    ),
    SIGNAL_PATCH_COMPLETE: ToolDefinition(
        name=SIGNAL_PATCH_COMPLETE,
        description="Signal that you have finished editing and want to verify the fix.",
        parameters=[],
    ),
    SIGNAL_READY_TO_PATCH: ToolDefinition(
        name=SIGNAL_READY_TO_PATCH,
        description="Signal that you have finished exploring and are ready to edit the code.",
        parameters=[],
    ),
}
_SIGNAL_TARGETS = {
    SIGNAL_REPRODUCE_READY: S.REPRODUCE,
    SIGNAL_BUG_REPRODUCED: S.PATCH,
    SIGNAL_EXPLORATION_NEEDED: S.EXPLORE,
    SIGNAL_PATCH_COMPLETE: S.VERIFY,
    SIGNAL_READY_TO_PATCH: S.PATCH,
}


class ChatModel(Protocol):
    """What the loop needs from an LLM client (``LLMClient`` satisfies it)."""

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        tool_choice: str = "auto",
    ) -> tuple[Message, int, int, float]: ...


@dataclass
class SuiteRun:
    """One run of the test suite."""

    exit_code: int
    output: str
    failing: set[str]
    timed_out: bool


@dataclass
class RunOutcome:
    """Everything a run produced, besides the trace."""

    final_state: AgentState = S.INIT
    failure_reason: str = ""
    patch_diff: str = ""
    verified: bool = False
    base_sha: str = ""
    test_command: str = ""
    lint_command: str = ""
    tampered_files: list[str] = field(default_factory=list)
    retries_used: int = 0
    steps_used: int = 0


class _RunStopped(Exception):
    """Internal: the run ends now with FAILED (reason in args[0])."""


class AgentLoop:
    """Main agent loop that drives the LLM through the FSM."""

    def __init__(
        self,
        config: HarnessConfig,
        repo_path: Path | None,
        issue_text: str,
        base_sha: str | None = None,
        *,
        llm: ChatModel | None = None,
        sandbox: SandboxManager | None = None,
        run_id: str | None = None,
        profile_name: str = "full",
        keep_container: bool = False,
        setup_commands: list[str] | None = None,
    ) -> None:
        """Set up a run.

        Args:
            config: Harness settings, including the profile's feature flags.
            repo_path: Repository on the host, or None when the image already holds it
                (SWE-bench, F10).
            issue_text: The issue to resolve.
            base_sha: Commit to start from (default: the repo's HEAD).
            llm: Chat model (default: an ``LLMClient`` for ``config.model``).
            sandbox: Sandbox manager (default: one for ``config.sandbox``).
            run_id: Trace ID (default: random).
            profile_name: Recorded in the trace as ``harness_config``.
            keep_container: Leave the container running afterwards, for debugging.
            setup_commands: Shell lines run once as root right after the sandbox starts,
                e.g. SWE-bench's ``locale-gen`` for Django. A failure is recorded in the
                trace but doesn't stop the run.
        """
        self.config = config
        self.features = config.features
        self.repo_path = repo_path
        self.issue_text = issue_text
        self.requested_base_sha = base_sha
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.keep_container = keep_container
        self.setup_commands = list(setup_commands or [])
        self._owns_llm = llm is None
        if llm is None:
            llm = LLMClient(config.model)
        self.llm: ChatModel = llm
        self.sandbox = sandbox or SandboxManager(config.sandbox)
        self.tracer = ExecutionTracer(
            run_id=self.run_id,
            repo=str(repo_path) if repo_path else config.sandbox.workspace_dir,
            issue=issue_text,
            base_sha=base_sha or "",
            model=config.model.model_name,
            harness_config=profile_name,
        )
        self.fsm = AgentFSM(config, self.tracer)
        self.budget = BudgetManager(config.budget)
        self.stagnation = StagnationDetector()
        self.compactor = OutputCompactor(roots=[config.sandbox.workspace_dir])
        self.governance = GovernanceManager(config.sandbox.workspace_dir)
        self.outcome = RunOutcome(
            test_command=config.test_command, lint_command=config.lint_command
        )
        self.container_id: str | None = None
        self.router: ToolRouter | None = None
        self.hooks: PostEditHookRunner | None = None
        self.repo_map = ""
        self.baseline: SuiteRun | None = None
        self.history: list[Message] = []
        self.repro_script: str | None = None
        self._keep_results = DEFAULT_KEEP_TOOL_RESULTS
        self._idle_steps = 0

    # --- Public entry point ---

    async def run(self) -> ExecutionTrace:
        """Execute the full agent lifecycle and return the finalized trace."""
        try:
            try:
                await self._run_init_stage()
                while not self.fsm.is_terminal():
                    await self._run_agent_step()
            except _RunStopped as stop:
                self._fail(str(stop))
            except BudgetExhausted as err:
                self._fail(f"budget_exhausted: {err}")
            except StagnationDetected as err:
                self._fail(f"stagnation: {err}")
            except (ModelError, SandboxError) as err:
                self._fail(f"{type(err).__name__}: {err}")
            if self.container_id is not None:
                await self._finish()
        finally:
            await self._cleanup()
        self.outcome.final_state = self.fsm.current_state
        self.outcome.steps_used = self.budget.steps_used
        self.outcome.retries_used = self.budget.retries_used
        return self.tracer.finalize(
            self.fsm.current_state,
            patch_diff=self.outcome.patch_diff,
            resolved=self.outcome.verified and self.fsm.current_state is S.COMPLETE,
        )

    def _fail(self, reason: str) -> None:
        """Move to FAILED (if not terminal yet) and record why."""
        self.outcome.failure_reason = reason
        self.tracer.record_event(
            "run_failed", state=self.fsm.current_state, data={"reason": reason}
        )
        if not self.fsm.is_terminal():
            self.fsm.transition(S.FAILED, reason=reason)

    async def _cleanup(self) -> None:
        if self.container_id is not None and not self.keep_container:
            with contextlib.suppress(SandboxError):
                await self.sandbox.destroy(self.container_id)
        if self._owns_llm:
            close = getattr(self.llm, "aclose", None)
            if close is not None:
                await close()

    # --- INIT ---

    async def _run_init_stage(self) -> None:
        """Sandbox, environment, locks, repo map, baseline tests; then EXPLORE."""
        try:
            self.container_id = await self.sandbox.create(self.repo_path, self.requested_base_sha)
        except SandboxError as err:
            raise _RunStopped(f"sandbox: {err}") from err
        cid = self.container_id
        self.outcome.base_sha = self.sandbox.get_base_sha(cid)
        self.tracer.set_base_sha(self.outcome.base_sha)

        for command in self.setup_commands:
            code, _, err = await self.sandbox.exec_as_root(cid, command)
            self.tracer.record_event(
                "setup_command",
                state=S.INIT,
                data={"command": command, "exit_code": code, "stderr": err.strip()[-500:]},
            )

        await self._discover_environment()

        if self.features.enable_governance_locks:
            found = await self.governance.discover_protected_paths_in_container(self.sandbox, cid)
            await self.governance.apply_os_locks(self.sandbox, cid, found)
            self.tracer.record_event(
                "governance_locks", state=S.INIT, data={"protected_paths": len(found)}
            )

        if self.features.enable_repo_map:
            sources = await load_python_sources(self.sandbox, cid)
            self.repo_map = RepoMapper().generate_map(self.config.sandbox.workspace_dir, sources)
            self.tracer.record_event(
                "repo_map", state=S.INIT, data={"files": len(sources), "chars": len(self.repo_map)}
            )

        self.router = ToolRouter(
            self.sandbox,
            cid,
            self.governance,
            self.tracer,
            S.INIT,
            gate_tools_by_state=self.features.enable_reproduction_gate,
            enforce_governance=self.features.enable_governance_locks,
        )
        self.hooks = PostEditHookRunner(
            self.sandbox,
            cid,
            self.tracer,
            self.outcome.lint_command,
            self.outcome.test_command,
            compactor=self.compactor,
        )
        self.baseline = await self._run_suite()
        self.tracer.record_event(
            "baseline_tests",
            state=S.INIT,
            data={
                "exit_code": self.baseline.exit_code,
                "failing": sorted(self.baseline.failing),
                "timed_out": self.baseline.timed_out,
            },
        )
        self._transition(S.EXPLORE, "sandbox ready")

    async def _discover_environment(self) -> None:
        """Pick test/lint commands: explicit config > repopilot.yaml > ... > default."""
        assert self.container_id is not None
        files: dict[str, str | None] = {}
        for name in DISCOVERY_FILES:
            if await self.sandbox.path_exists(self.container_id, name):
                try:
                    files[name] = await self.sandbox.get_file_content(self.container_id, name)
                except SandboxError:
                    files[name] = None
        found = discover_commands(files)
        test_explicit = self._is_explicit("test_command")
        if not test_explicit:
            self.outcome.test_command = found.test_command
        if not self._is_explicit("lint_command") and found.lint_command:
            self.outcome.lint_command = found.lint_command
        self.tracer.record_event(
            "environment",
            state=S.INIT,
            data={
                "test_command": self.outcome.test_command,
                "lint_command": self.outcome.lint_command,
                "source": "config" if test_explicit else found.source,
                "notes": found.notes,
            },
        )

    def _is_explicit(self, field_name: str) -> bool:
        """Whether a config field was set to something other than its built-in default.

        The shipped default_harness.yaml spells out the defaults; loading it must not
        switch off discovery.
        """
        default = HarnessConfig.model_fields[field_name].default
        return (
            field_name in self.config.model_fields_set
            and getattr(self.config, field_name) != default
        )

    # --- Agent steps ---

    def _transition(self, to_state: AgentState, reason: str) -> None:
        self.fsm.transition(to_state, reason)
        if self.router is not None:
            self.router.update_state(to_state)

    def _available_signals(self) -> list[ToolDefinition]:
        state = self.fsm.current_state
        names: list[str] = []
        if state is S.EXPLORE:
            names = [SIGNAL_REPRODUCE_READY if self.fsm.gate_enabled else SIGNAL_READY_TO_PATCH]
        elif state is S.REPRODUCE:
            names = [SIGNAL_BUG_REPRODUCED, SIGNAL_EXPLORATION_NEEDED]
        elif state is S.PATCH:
            names = [SIGNAL_PATCH_COMPLETE]
        return [TRANSITION_TOOLS[n] for n in names]

    def available_tools(self) -> list[ToolDefinition]:
        """Router tools plus the signal tools for the current state."""
        assert self.router is not None
        return self.router.get_available_tools() + self._available_signals()

    def _build_system_prompt(self) -> str:
        """Construct the system prompt (plan §14.3) for the current state."""
        tools = ", ".join(t.name for t in self.available_tools()) or "none"
        sections = [self.fsm.get_system_prompt()]
        if self.repo_map:
            sections.append(f"## Repository Map\n{self.repo_map}")
        sections.append(f"## Issue to Resolve\n{self.issue_text.strip()}")
        sections.append(f"## Available Tools\n{tools}")
        sections.append(f"## Budget Status\n{self.budget.get_budget_summary()}")
        return "\n\n".join(sections)

    def build_messages(self) -> list[Message]:
        """System prompt, opening user message, and the (masked) history."""
        history = self.history
        if self.features.enable_observation_masking:
            history = self.compactor.mask_stale_observations(history, self._keep_results)
        opening = Message(
            role=MessageRole.USER,
            content="Resolve the issue described in the system prompt. Start now.",
        )
        return [
            Message(role=MessageRole.SYSTEM, content=self._build_system_prompt()),
            opening,
            *history,
        ]

    def _detect_state_transition_signal(self, assistant_message: Message) -> AgentState | None:
        """The target state of the first signal tool call in a message, if any."""
        for call in assistant_message.tool_calls or []:
            if call.tool_name in _SIGNAL_TARGETS:
                return _SIGNAL_TARGETS[call.tool_name]
        return None

    async def _run_agent_step(self) -> None:
        """One iteration: build messages, call the LLM, run its tool calls."""
        self.budget.consume_step()
        state = self.fsm.current_state
        messages = self.build_messages()
        tools = self.available_tools()
        build_payload = getattr(self.llm, "build_payload", None)
        endpoint = getattr(self.llm, "endpoint", None)
        if (
            not self.tracer.has_initial_llm_request
            and callable(build_payload)
            and isinstance(endpoint, str)
        ):
            self.tracer.record_initial_llm_request(endpoint, build_payload(messages, tools))
        message, prompt_tokens, completion_tokens, duration_ms = await self.llm.chat(
            messages, tools
        )
        self.tracer.record_llm_call(prompt_tokens, completion_tokens, duration_ms, state)
        if (
            self.features.enable_observation_masking
            and self.budget.exceeds_step_limit(prompt_tokens)
            and self._keep_results > MIN_KEEP_TOOL_RESULTS
        ):
            self._keep_results = max(MIN_KEEP_TOOL_RESULTS, self._keep_results // 2)
            self.tracer.record_event(
                "context_trimmed", state=state, data={"keep_tool_results": self._keep_results}
            )
        self.budget.consume_tokens(prompt_tokens, completion_tokens)

        calls = message.tool_calls or []
        self.history.append(message.model_copy(update={"role": MessageRole.ASSISTANT}))
        if not calls:
            self._idle_steps += 1
            self.history.append(
                Message(
                    role=MessageRole.USER,
                    content=(
                        "Use the available tools to make progress. "
                        f"Available tools: {', '.join(t.name for t in self.available_tools())}."
                    ),
                )
            )
            return
        self._idle_steps = 0

        state_changed = False
        for call in calls:
            if state_changed or self.fsm.is_terminal():
                self.history.append(
                    self._tool_message(
                        call, False, "", "Skipped: the state changed earlier in this step."
                    )
                )
                continue
            if call.tool_name in _SIGNAL_TARGETS:
                before = self.fsm.current_state
                await self._handle_signal(call)
                state_changed = self.fsm.current_state is not before
            else:
                await self._handle_tool_call(call)

    def _tool_message(self, call: ToolCall, success: bool, output: str, error: str = "") -> Message:
        return format_tool_message(
            ToolResult(
                call_id=call.call_id,
                tool_name=call.tool_name,
                success=success,
                output=output,
                error=error,
            )
        )

    async def _handle_tool_call(self, call: ToolCall) -> None:
        """Run a regular tool through the router, then the gate check or hooks."""
        assert self.router is not None
        state = self.fsm.current_state
        result = await self.router.execute(call)
        notes: list[str] = []

        if (
            call.tool_name == "run_command"
            and state is S.REPRODUCE
            and not result.governance_blocked
        ):
            match = _REPRO_RUN_RE.search(str(call.arguments.get("command", "")))
            if match and "exit_code" in result.metadata:
                script = match.group(1)
                output = f"{result.metadata.get('stdout', '')}\n{result.metadata.get('stderr', '')}"
                if self.fsm.record_reproduction_attempt(
                    script, int(result.metadata["exit_code"]), output
                ):
                    self.repro_script = script
                    notes.append(
                        f"[harness] Reproduction confirmed with {script}. Call "
                        f"{SIGNAL_BUG_REPRODUCED} to start editing."
                    )
                else:
                    notes.append(
                        f"[harness] Not a reproduction: {self.fsm.last_reproduction_reason}"
                    )

        if state is S.PATCH and self.features.enable_post_edit_hooks and self.hooks is not None:
            changed = [
                p
                for p in result.metadata.get("changed_paths", [])
                if p.endswith(".py") and not p.startswith(SCRATCHPAD_DIR + "/")
            ]
            for path in changed:
                hook_results = await self.hooks.run_all_hooks(path, self.repro_script, state)
                notes.append(format_hook_feedback(hook_results))

        message = format_tool_message(result)
        if notes:
            message = message.model_copy(
                update={"content": message.content + "\n\n" + "\n\n".join(notes)}
            )
        self.history.append(message)

    async def _handle_signal(self, call: ToolCall) -> None:
        target = _SIGNAL_TARGETS[call.tool_name]
        if call.tool_name not in {t.name for t in self._available_signals()}:
            self.history.append(
                self._tool_message(
                    call,
                    False,
                    "",
                    f"{call.tool_name} is not available in state {self.fsm.current_state.value}.",
                )
            )
            return
        try:
            self._transition(target, reason=call.tool_name)
        except ReproductionNotConfirmed as err:
            self.history.append(self._tool_message(call, False, "", str(err)))
            return
        if target is S.VERIFY:
            await self._run_verification(call)
            return
        self.history.append(
            self._tool_message(
                call, True, f"Now in state {target.value}. {self.fsm.get_state_instruction()}"
            )
        )

    # --- VERIFY ---

    async def _run_suite(self) -> SuiteRun:
        assert self.container_id is not None
        code, out, err = await self.sandbox.exec_as_agent(
            self.container_id, self.outcome.test_command
        )
        output = f"{out}\n{err}".strip()
        return SuiteRun(
            exit_code=code,
            output=output,
            failing=self.compactor.failing_test_ids(output),
            timed_out=code == TIMEOUT_EXIT_CODE and "timed out after" in err,
        )

    def _suite_ok(self, run: SuiteRun) -> tuple[bool, set[str]]:
        """Whether a suite run passes compared with the baseline; also its new failures."""
        baseline = self.baseline.failing if self.baseline else set()
        new = run.failing - baseline
        if run.timed_out:
            return False, new
        if run.exit_code in (0, PYTEST_NO_TESTS_EXIT):
            return True, new
        # Non-zero exit: fine only if every failure already failed at the base commit.
        return bool(run.failing) and not new, new

    async def verify(self, context: str = "patch_complete") -> tuple[bool, str, str]:
        """Run the reproduction script (gate on) and the suite; record a verification event.

        The event carries ``passed``, ``context``, ``reproduction`` and ``tests``
        ("passed" / "failed" / "timed_out" / "not_run"), ``test_exit_code``,
        ``new_failures`` and ``ignored_failures`` (already failing at the base commit).

        Returns:
            (passed, feedback for the model, raw failure output for the error hash).
        """
        assert self.container_id is not None
        parts: list[str] = []
        raw_failures: list[str] = []
        passed = True
        reproduction = "not_run"
        if self.fsm.gate_enabled and self.repro_script:
            code, out, err = await self.sandbox.exec_as_agent(
                self.container_id, f"python {shlex.quote(self.repro_script)}"
            )
            ok = code == 0
            passed &= ok
            reproduction = "passed" if ok else "failed"
            body = self.compactor.compact(f"{out}\n{err}".strip(), 1500)
            parts.append(
                f"Reproduction script {self.repro_script}: "
                + ("passed (exit 0)" if ok else f"FAILED (exit {code})\n{body}")
            )
            if not ok:
                raw_failures.append(f"{out}\n{err}")
        run = await self._run_suite()
        ok, new = self._suite_ok(run)
        passed &= ok
        verdict = "passed" if ok else ("TIMED OUT" if run.timed_out else "FAILED")
        detail = self.compactor.compact(run.output, 2500)
        known = sorted((self.baseline.failing if self.baseline else set()) & run.failing)
        note = (
            f"\n(Already failing before your change, ignored: {', '.join(known)})" if known else ""
        )
        parts.append(f"Test suite ({self.outcome.test_command}): {verdict}\n{detail}{note}")
        if not ok:
            raw_failures.append(run.output)
        self.tracer.record_event(
            "verification",
            state=self.fsm.current_state,
            data={
                "passed": passed,
                "context": context,
                "reproduction": reproduction,
                "tests": "passed" if ok else ("timed_out" if run.timed_out else "failed"),
                "test_exit_code": run.exit_code,
                "new_failures": sorted(new),
                "ignored_failures": known,
            },
        )
        return passed, "\n\n".join(parts), "\n".join(raw_failures)

    async def _run_verification(self, call: ToolCall) -> None:
        """VERIFY: pass -> COMPLETE; fail -> PATCH (retry) or FAILED."""
        passed, feedback, raw = await self.verify()
        if passed:
            self.outcome.verified = True
            self.history.append(self._tool_message(call, True, f"Verification passed.\n{feedback}"))
            self._transition(S.COMPLETE, "verification passed")
            return
        self.history.append(self._tool_message(call, False, feedback, "Verification failed."))
        if not self.features.enable_retry_loop:
            raise _RunStopped("verification_failed")
        if self.features.enable_stagnation_detector:
            self.stagnation.record_error(self.compactor.compute_error_hash(raw))
        self.budget.consume_retry()
        self._transition(S.PATCH, "verification failed")
        self.history.append(
            Message(
                role=MessageRole.USER,
                content=(
                    "Verification failed (see the result above). Fix the problem, then call "
                    f"{SIGNAL_PATCH_COMPLETE} again. {self.budget.get_budget_summary()}"
                ),
            )
        )

    # --- COMPLETE / FAILED ---

    async def _cleanup_scratchpad(self) -> None:
        """Remove all files in .repopilot_tmp/."""
        assert self.container_id is not None
        await self.sandbox.exec_as_root(
            self.container_id, f"rm -rf {SCRATCHPAD_DIR} && mkdir -p {SCRATCHPAD_DIR}"
        )

    async def _finish(self) -> None:
        """Layer 3 audit (and re-verify), scratchpad cleanup, patch; for COMPLETE and FAILED.

        The scratchpad is removed only after the audit: re-verifying after a revert
        runs the reproduction script, which lives there. (Found by the Module 14 E2E
        test: with cleanup first, the re-check failed with the script missing.)
        """
        assert self.container_id is not None
        cid = self.container_id
        base = self.outcome.base_sha
        try:
            tampered = await self.governance.audit_diff(self.sandbox, cid, base)
            self.outcome.tampered_files = tampered
            self.tracer.record_event(
                "governance_audit",
                state=self.fsm.current_state,
                data={"tampered": tampered, "enforced": self.features.enable_governance_locks},
            )
            if tampered and self.features.enable_governance_locks:
                await self.governance.revert_unauthorized_changes(self.sandbox, cid, base, tampered)
                if self.fsm.current_state is S.COMPLETE:
                    passed, _, _ = await self.verify(context="after_revert")
                    if not passed:
                        self.outcome.verified = False
                        self.outcome.failure_reason = (
                            "verification failed after reverting tampering"
                        )
            await self._cleanup_scratchpad()
            self.outcome.patch_diff = await self.generate_patch()
        except RepoPilotError as err:
            self.tracer.record_event(
                "finish_error", state=self.fsm.current_state, data={"error": str(err)}
            )

    async def generate_patch(self) -> str:
        """Diff of the workspace against the base commit, new files included (F6)."""
        assert self.container_id is not None
        return await ReportGenerator().generate_patch_diff(
            self.sandbox, self.container_id, self.outcome.base_sha
        )
