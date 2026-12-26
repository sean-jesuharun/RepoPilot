"""Structured JSON execution trace logger (Module 1).

Every other module records into an :class:`ExecutionTracer`, so a run is never "dark":
state transitions, LLM calls (tokens and latency), tool calls and their results,
governance blocks, and post-edit hook results all end up in one ``trace.json``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from repopilot.models import AgentState, ExecutionTrace, TraceEvent
from repopilot.telemetry.storage import check_patch, journal, safe

logger = logging.getLogger(__name__)

# Event type names, shared with the reporter and inspect-trace (Modules 12 and 13).
EVENT_STATE_TRANSITION = "state_transition"
EVENT_TOOL_CALL = "tool_call"
EVENT_TOOL_RESULT = "tool_result"
EVENT_LLM_CALL = "llm_call"
EVENT_GOVERNANCE_BLOCK = "governance_block"
EVENT_HOOK_RESULT = "hook_result"


class ExecutionTracer:
    """Thread-safe structured event logger for a single RepoPilot run."""

    def __init__(
        self,
        run_id: str,
        repo: str,
        issue: str,
        base_sha: str,
        model: str,
        harness_config: str,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        """Initialize a new tracer for a run.

        Args:
            run_id: Unique identifier of this run.
            repo: Repository path or name being worked on.
            issue: The issue text being resolved.
            base_sha: Commit the run starts from.
            model: Model identifier used for the run.
            harness_config: Ablation profile name ("baseline", "governance", "full").
            clock: Monotonic clock in seconds, used for the run's wall-clock duration.
                Injectable for deterministic tests.
        """
        self._lock = threading.Lock()
        self._clock = clock
        self._start = clock()
        self._events: list[TraceEvent] = []
        # correlation_id -> state the tool call was made in, so results inherit it.
        self._call_states: dict[str, AgentState] = {}
        self._trace = ExecutionTrace(
            run_id=run_id,
            repo=repo,
            issue=issue,
            base_sha=base_sha,
            model=model,
            harness_config=harness_config,
        )
        self.secrets = ()
        self._finalized = False
        self._listeners: list[Callable[[TraceEvent], None]] = []

    def redact(self, value):
        return safe(value, secrets=self.secrets)

    def configure_v2(self, metadata: dict[str, Any], directory: Path | None = None) -> None:
        self.directory = directory
        self._trace.schema_version = 2
        self._trace.manifest = self.redact(metadata)
        self._trace.repo = safe(self._trace.repo)
        self._trace.issue = self.redact(self._trace.issue)
        if directory:
            directory.mkdir(parents=True, exist_ok=False)
            self._journal = directory / "partial.jsonl"
            self.record_event(
                "attempt_started", data={"run_id": self._trace.run_id, "status": "incomplete"}
            )

    def checkpoint(self, patch: str) -> None:
        from repopilot.telemetry.storage import atomic

        check_patch(patch)
        if self.redact(patch) != patch:
            raise ValueError("Sensitive checkpoint")
        if self.directory:
            atomic(self.directory / "checkpoint.diff", patch)

    @property
    def has_initial_llm_request(self) -> bool:
        """Whether the first effective model request has been captured."""
        with self._lock:
            return self._trace.initial_llm_request is not None

    def record_initial_llm_request(self, endpoint: str, payload: dict[str, Any]) -> None:
        """Save the first effective request body and a stable comparison hash.

        The endpoint and JSON payload are recorded; authorization headers are not.
        """
        with self._lock:
            if self._trace.initial_llm_request is not None:
                return
            if self._trace.schema_version == 2:
                from urllib.parse import urlsplit

                parts = urlsplit(endpoint)
                endpoint = parts._replace(
                    netloc=parts.netloc.rsplit("@", 1)[-1], query="", fragment=""
                ).geturl()
            request = {"endpoint": endpoint, "payload": json.loads(json.dumps(payload))}
            canonical = json.dumps(
                request, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
            messages_canonical = json.dumps(
                request["payload"].get("messages", []),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
            self._trace.initial_llm_request = (
                self.redact(request) if self._trace.schema_version == 2 else request
            )
            if self._trace.schema_version == 2:
                url = urlsplit(endpoint)
                self._trace.manifest.update(
                    endpoint=safe(f"{url.scheme}://{url.hostname}{url.path}"),
                    redacted=request != self._trace.initial_llm_request,
                    tool_schema_hash=hashlib.sha256(
                        json.dumps(payload.get("tools", []), sort_keys=True).encode()
                    ).hexdigest(),
                )
            self._trace.initial_llm_request_sha256 = hashlib.sha256(canonical).hexdigest()
            self._trace.initial_messages_sha256 = hashlib.sha256(messages_canonical).hexdigest()

    def add_listener(self, listener: Callable[[TraceEvent], None]) -> None:
        """Call ``listener(event)`` after every recorded event (e.g. live CLI output).

        A listener that raises is removed and the error is logged; it never breaks the run.
        """
        self._listeners.append(listener)

    # --- Generic ---

    def record_event(
        self,
        event_type: str,
        state: AgentState | None = None,
        data: dict[str, Any] | None = None,
        tokens_prompt: int = 0,
        tokens_completion: int = 0,
        duration_ms: float = 0.0,
    ) -> None:
        """Append a TraceEvent to the execution trace.

        Args:
            event_type: Kind of event (see the ``EVENT_*`` constants).
            state: FSM state the event happened in, if known.
            data: Event-specific payload. Copied, so later caller changes don't leak in.
            tokens_prompt: Prompt tokens consumed by this event.
            tokens_completion: Completion tokens consumed by this event.
            duration_ms: How long the event took, in milliseconds.
        """
        if self._trace.schema_version == 2:
            sanitized = self.redact(data or {})
            if sanitized != (data or {}):
                sanitized["redacted"] = True
            if event_type == "execution_plan":
                self._trace.manifest.update(
                    plan_id=sanitized.get("fingerprint"), image_id=sanitized.get("image_id")
                )
            data = sanitized
        event = TraceEvent(
            event_type=event_type,
            state=state,
            data=dict(data or {}),
            tokens_prompt=tokens_prompt,
            tokens_completion=tokens_completion,
            duration_ms=duration_ms,
        )
        with self._lock:
            if getattr(self, "_journal", None):
                journal(self._journal, event)
            self._events.append(event)
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:  # A display problem must never stop the agent.
                logger.exception("Trace listener failed; removing it")
                self._listeners.remove(listener)

    # --- Typed helpers ---

    def record_state_transition(
        self, from_state: AgentState, to_state: AgentState, reason: str = ""
    ) -> None:
        """Record a state machine transition. The event's state is the new state."""
        self.record_event(
            EVENT_STATE_TRANSITION,
            state=to_state,
            data={"from_state": from_state.value, "to_state": to_state.value, "reason": reason},
        )

    def record_tool_call(
        self, tool_name: str, arguments: dict[str, Any], state: AgentState, *, provider_id: str = ""
    ) -> str:
        """Record a tool invocation.

        Returns:
            A new UUID4 correlation ID to pass to :meth:`record_tool_result`.
        """
        correlation_id = str(uuid.uuid4())
        with self._lock:
            self._call_states[correlation_id] = state
        self.record_event(
            EVENT_TOOL_CALL,
            state=state,
            data={
                "correlation_id": correlation_id,
                "tool_name": tool_name,
                "arguments": dict(arguments),
                **({"provider_id": provider_id} if provider_id else {}),
            },
        )
        return correlation_id

    def record_tool_result(
        self,
        correlation_id: str,
        tool_name: str,
        success: bool,
        output: str,
        error: str = "",
        governance_blocked: bool = False,
    ) -> None:
        """Record a tool's result, linked to its call by correlation ID.

        The event takes the state of the matching call. An unknown correlation ID is
        still recorded (with no state) and flagged with ``unmatched_call: True``.
        """
        with self._lock:
            state = self._call_states.get(correlation_id)
        data: dict[str, Any] = {
            "correlation_id": correlation_id,
            "tool_name": tool_name,
            "success": success,
            "output": output,
            "error": error,
            "governance_blocked": governance_blocked,
        }
        if state is None:
            data["unmatched_call"] = True
        self.record_event(EVENT_TOOL_RESULT, state=state, data=data)

    def record_llm_call(
        self, tokens_prompt: int, tokens_completion: int, duration_ms: float, state: AgentState
    ) -> None:
        """Record an LLM API call with its token counts and latency."""
        self.record_event(
            EVENT_LLM_CALL,
            state=state,
            data={"role": "solver"}
            if self._trace.manifest.get("policy_revision") in ("v2.3", "v2.4")
            else None,
            tokens_prompt=tokens_prompt,
            tokens_completion=tokens_completion,
            duration_ms=duration_ms,
        )

    def record_governance_block(
        self, tool_name: str, target_path: str, reason: str, state: AgentState
    ) -> None:
        """Record a governance violation block."""
        self.record_event(
            EVENT_GOVERNANCE_BLOCK,
            state=state,
            data={"tool_name": tool_name, "target_path": target_path, "reason": reason},
        )

    def record_hook_result(
        self,
        hook_name: str,
        passed: bool,
        output: str,
        state: AgentState,
        file_path: str = "",
    ) -> None:
        """Record a post-edit hook execution result (``file_path``: the file checked)."""
        data: dict[str, Any] = {"hook_name": hook_name, "passed": passed, "output": output}
        if file_path:
            data["file_path"] = file_path
        self.record_event(EVENT_HOOK_RESULT, state=state, data=data)

    def verdict(self, reason: str, check: str, candidate: str) -> None:
        self._trace.manifest["base"] = self._trace.base_sha
        self._trace.stop_reason = safe(reason)
        self._trace.check_verdict = check
        self._trace.candidate_hash = candidate

    def set_base_sha(self, base_sha: str) -> None:
        """Record the resolved base commit (known only once the sandbox is up)."""
        with self._lock:
            self._trace.base_sha = base_sha

    # --- Totals & output ---

    def get_total_tokens(self) -> int:
        """Return cumulative tokens (prompt + completion) consumed so far."""
        with self._lock:
            return sum(e.tokens_prompt + e.tokens_completion for e in self._events)

    def finalize(
        self, final_state: AgentState, patch_diff: str = "", resolved: bool = False
    ) -> ExecutionTrace:
        """Mark the trace complete, compute totals, and return the ExecutionTrace.

        ``total_tokens`` is the sum of all events' prompt and completion tokens.
        ``total_duration_ms`` is the run's wall-clock time from tracer creation to this
        call (summing event durations would only cover LLM latency). Calling this again
        recomputes the totals with the new arguments.
        """
        with self._lock:
            if self._trace.schema_version == 2:
                check_patch(patch_diff)
                if patch_diff != self.redact(patch_diff):
                    raise ValueError("Sensitive patch")
            self._trace.final_state = final_state
            self._trace.patch_diff = patch_diff
            self._trace.resolved = resolved
            self._trace.total_duration_ms = (self._clock() - self._start) * 1000.0
            self._finalized = True
        return self._snapshot()

    @property
    def is_finalized(self) -> bool:
        """Whether :meth:`finalize` has been called."""
        return self._finalized

    def save_to_file(self, path: Path) -> None:
        """Write the trace as JSON to a file, creating parent folders if needed.

        Before :meth:`finalize`, this writes a snapshot of the trace so far
        (``final_state`` is still INIT and ``total_duration_ms`` is 0).
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self._snapshot().model_dump_json(indent=2), encoding="utf-8")

    def _snapshot(self) -> ExecutionTrace:
        """Return an independent copy of the trace with current events and token total."""
        with self._lock:
            trace = self._trace.model_copy(deep=True)
            trace.events = [e.model_copy(deep=True) for e in self._events]
        trace.total_tokens = sum(e.tokens_prompt + e.tokens_completion for e in trace.events)
        if trace.schema_version == 2:
            return ExecutionTrace.model_validate(self.redact(trace.model_dump()))
        return trace
