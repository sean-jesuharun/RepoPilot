"""Tool dispatcher with state-dependent availability and guardrails (Module 6).

Every tool call from the LLM goes through :meth:`ToolRouter.execute`:

1. The call is recorded in the tracer.
2. The tool must exist and be available in the current FSM state. Together with the
   scratchpad-only rule, this is how the reproduction gate works: source files can't
   be written until PATCH.
3. Arguments are checked against the schema. Required parameters must be present, and
   integer parameters sent as numeric strings are converted.
4. Writes go through the Layer 2 path check (protected files) and, in REPRODUCE, the
   scratchpad-only rule.
5. ``run_command`` is wrapped by a before/after workspace snapshot (F8):

   - In EXPLORE, REPRODUCE and VERIFY no source change is allowed. Any file the command
     changed outside ``.repopilot_tmp/`` is restored to its state before the command,
     and the call is reported as a governance block.
   - In PATCH, source changes are allowed and listed in ``metadata["changed_paths"]`` so
     the post-edit hooks (Module 9) run for shell edits too. Changes to protected files
     are restored and blocked (this closes the root-level gap from Module 4 at runtime).

6. The result is recorded in the tracer and returned.

Profiles (F9): ``gate_tools_by_state=False`` offers every tool in every active state, and
``enforce_governance=False`` turns off the Layer 2 path checks and the protected-file
restore. The baseline profile uses both, so tampering stays measurable by the Layer 3
audit.
"""

from __future__ import annotations

from typing import Any

from repopilot.exceptions import GovernanceViolation, SandboxError
from repopilot.llm.client import INVALID_ARGUMENTS_KEY
from repopilot.models import AgentState, ToolCall, ToolDefinition, ToolParameter, ToolResult
from repopilot.sandbox.governance import SCRATCHPAD_DIR, GovernanceManager
from repopilot.telemetry.tracer import ExecutionTracer
from repopilot.tools.filesystem import (
    CREATE_FILE,
    EDIT_FILE,
    FIND_SYMBOL,
    GREP_SEARCH,
    READ_FILE_LINES,
    FilesystemTools,
    SandboxLike,
)
from repopilot.tools.shell import RUN_COMMAND, ShellTool, WorkspaceChangeDetector, check_command

ALL_TOOLS: list[ToolDefinition] = [
    READ_FILE_LINES,
    GREP_SEARCH,
    FIND_SYMBOL,
    EDIT_FILE,
    CREATE_FILE,
    RUN_COMMAND,
]
MOVE = ToolDefinition(
    name="move_source",
    description="Move a file, or omit destination to delete it. Requires a read_file_lines hash.",
    parameters=[
        ToolParameter(name="path", type="string", description="Existing source file"),
        ToolParameter(name="sha256", type="string", description="Digest from read_file_lines"),
        ToolParameter(
            name="destination",
            type="string",
            description="New path in existing directory, omit to delete",
            required=False,
        ),
    ],
)
_BY_NAME = {t.name: t for t in [*ALL_TOOLS, MOVE]}
WRITE_TOOLS = frozenset({EDIT_FILE.name, CREATE_FILE.name, MOVE.name})

# Plan §9.1, plus edit_file in REPRODUCE (scratchpad only, VERIFICATION_FINDINGS F15): in a
# live run the model wanted to fix its reproduction script and had to rm + recreate it.
STATE_TOOLS: dict[AgentState, tuple[str, ...]] = {
    AgentState.EXPLORE: ("read_file_lines", "grep_search", "find_symbol", "run_command"),
    AgentState.REPRODUCE: (
        "read_file_lines",
        "grep_search",
        "find_symbol",
        "edit_file",
        "create_file",
        "run_command",
    ),
    AgentState.PATCH: tuple(t.name for t in ALL_TOOLS),
    AgentState.VERIFY: ("read_file_lines", "grep_search", "run_command"),
}
ACTIVE_STATES = frozenset(STATE_TOOLS)
# States where run_command may change source files.
_SOURCE_EDIT_STATES = frozenset({AgentState.PATCH})


def _in_scratchpad(rel_path: str) -> bool:
    return rel_path == SCRATCHPAD_DIR or rel_path.startswith(SCRATCHPAD_DIR + "/")


class ToolRouter:
    """Central tool dispatcher with governance guardrails."""

    def __init__(
        self,
        sandbox: SandboxLike,
        container_id: str,
        governance: GovernanceManager,
        tracer: ExecutionTracer,
        current_state: AgentState,
        *,
        gate_tools_by_state: bool = True,
        enforce_governance: bool = True,
    ) -> None:
        """Create a router.

        Args:
            sandbox: Sandbox the tools run in.
            container_id: The run's container.
            governance: Layer 2 path checker.
            tracer: Receives a tool_call and tool_result event per call, plus
                governance_block events.
            current_state: Initial FSM state.
            gate_tools_by_state: Offer tools per state (plan §9.1). When False, every
                tool is offered in every active state and shell edits are never undone.
            enforce_governance: Apply Layer 2 checks and restore shell changes to
                protected files. When False, only the OS locks (if applied) still apply.
        """
        self.sandbox = sandbox
        self.container_id = container_id
        self.governance = governance
        self.tracer = tracer
        self.current_state = current_state
        self.gate_tools_by_state = gate_tools_by_state
        self.enforce_governance = enforce_governance
        self.fs = FilesystemTools(sandbox, container_id)
        self.shell = ShellTool(sandbox, container_id)
        self.detector = WorkspaceChangeDetector(sandbox, container_id)
        self.strict = False

    # --- Availability ---

    def get_available_tools(self) -> list[ToolDefinition]:
        """Return the tools available in the current FSM state.

        - EXPLORE: read_file_lines, grep_search, find_symbol, run_command
        - REPRODUCE: EXPLORE tools + edit_file and create_file (only in .repopilot_tmp/)
        - PATCH: all tools
        - VERIFY: read_file_lines, grep_search, run_command
        - INIT / COMPLETE / FAILED: none
        """
        if self.current_state not in ACTIVE_STATES:
            return []
        if self.strict:
            return [
                t
                for t in [*ALL_TOOLS, MOVE]
                if t.name != "run_command"
                and (t.name not in WRITE_TOOLS or self.current_state is AgentState.PATCH)
            ]
        if not self.gate_tools_by_state:
            return list(ALL_TOOLS)
        return [_BY_NAME[name] for name in STATE_TOOLS[self.current_state]]

    def update_state(self, new_state: AgentState) -> None:
        """Update the current FSM state, which controls tool availability."""
        self.current_state = new_state

    # --- Execution ---

    async def execute(self, tool_call: ToolCall) -> ToolResult:
        """Execute one tool call with all checks, recording it in the tracer."""
        state = self.current_state
        correlation_id = self.tracer.record_tool_call(
            tool_call.tool_name,
            tool_call.arguments,
            state,
            **({"provider_id": tool_call.call_id} if self.strict else {}),
        )
        result = await self._execute(tool_call, state)
        if self.strict and tool_call.tool_name == READ_FILE_LINES.name and result.success:
            from repopilot.telemetry.storage import digest

            if path := result.metadata.get("path"):
                content = await self.sandbox.get_file_content(self.container_id, path)
                result.output += f"\nsha256={digest(content)}"
        if self.strict and result.governance_blocked:
            self.tracer.record_event(
                "governance_block",
                state=state,
                data={
                    "correlation_id": correlation_id,
                    "tool_name": tool_call.tool_name,
                    "reason": result.error,
                    "target_path": tool_call.arguments.get("path", ""),
                },
            )
        result = result.model_copy(update={"call_id": tool_call.call_id})
        self.tracer.record_tool_result(
            correlation_id,
            result.tool_name,
            result.success,
            result.output,
            error=result.error,
            governance_blocked=result.governance_blocked,
        )
        if self.strict:
            result.metadata["correlation_id"] = correlation_id
        return result

    async def _execute(self, call: ToolCall, state: AgentState) -> ToolResult:
        name = call.tool_name
        if name not in _BY_NAME:
            return self._error(call, f"Unknown tool '{name}'. Available: {self._names()}.")
        if name not in {t.name for t in self.get_available_tools()}:
            return self._error(
                call,
                f"Tool '{name}' is not available in state {state.value}. "
                f"Available: {self._names()}.",
            )
        args, problem = self._prepare_arguments(_BY_NAME[name], call.arguments)
        if problem:
            return self._error(call, problem)

        if self.strict and "path" in args:
            rel = self.governance.normalize_path(args["path"])
            if not rel or "\x00" in rel or ".git" in rel.split("/") or _in_scratchpad(rel):
                return self._error(call, "Restricted path.", governance_blocked=True)
            import shlex

            path = shlex.quote(
                self.sandbox.config.workspace_dir.rstrip("/") + ("/" + rel if rel != "." else "")
            )
            code, _, _ = await self.sandbox.exec_as_root(
                self.container_id, f'test "$(realpath -m -- {path})" = {path}'
            )
            if code:
                return self._error(call, "Symlinks are not supported.", governance_blocked=True)
        if name in WRITE_TOOLS:
            blocked = self._check_write(call, args["path"], state)
            if blocked is not None:
                return blocked
            if self.strict and name == MOVE.name:
                dest = args.get("destination")
                if dest is not None:
                    blocked = self._check_write(call, dest, state)
                    if blocked is not None:
                        return blocked
                try:
                    changed = await self.sandbox.move_source(self.container_id, **args)
                except SandboxError as exc:
                    return self._error(call, str(exc), governance_blocked=True)
                return ToolResult(
                    tool_name=name,
                    call_id=call.call_id,
                    success=True,
                    output=f"Updated {changed}",
                    metadata={"changed_paths": changed},
                )
            result = await self._dispatch(name, args, call.call_id)
            if result.governance_blocked and not self.strict:
                self.tracer.record_governance_block(name, args["path"], "os_lock", state)
            if result.success and "path" in result.metadata:
                result.metadata["changed_paths"] = [result.metadata["path"]]
            return result

        if name == RUN_COMMAND.name:
            return await self._run_command_guarded(call, args, state)
        return await self._dispatch(name, args, call.call_id)

    def _names(self) -> str:
        return ", ".join(t.name for t in self.get_available_tools()) or "none"

    @staticmethod
    def _error(call: ToolCall, message: str, **kwargs: Any) -> ToolResult:
        return ToolResult(
            call_id=call.call_id,
            tool_name=call.tool_name,
            success=False,
            output="",
            error=message,
            **kwargs,
        )

    @staticmethod
    def _prepare_arguments(
        tool: ToolDefinition, raw: dict[str, Any]
    ) -> tuple[dict[str, Any], str | None]:
        """Validate arguments against the schema; convert numeric strings for integers.

        Unknown parameters are dropped. Returns (arguments, error message or None).
        """
        if INVALID_ARGUMENTS_KEY in raw:
            return {}, (
                f"The arguments for {tool.name} were not valid JSON. "
                "Send a JSON object with the tool's parameters."
            )
        args: dict[str, Any] = {}
        for param in tool.parameters:
            if param.name not in raw or raw[param.name] is None:
                if param.required:
                    return {}, f"{tool.name}: missing required parameter '{param.name}'."
                continue
            value = raw[param.name]
            if param.type == "integer":
                if isinstance(value, str) and value.strip().lstrip("-").isdigit():
                    value = int(value)
                if isinstance(value, bool) or not isinstance(value, int):
                    return {}, f"{tool.name}: parameter '{param.name}' must be an integer."
            elif param.type == "string" and not isinstance(value, str):
                return {}, f"{tool.name}: parameter '{param.name}' must be a string."
            args[param.name] = value
        return args, None

    def _check_write(self, call: ToolCall, path: str, state: AgentState) -> ToolResult | None:
        """Scratchpad-only rule in REPRODUCE, then Layer 2. Returns a block result or None."""
        rel = self.governance.normalize_path(path)
        if (
            self.gate_tools_by_state
            and state is AgentState.REPRODUCE
            and (rel is None or not _in_scratchpad(rel))
        ):
            reason = (
                f"In {state.value} you may only create or edit files in {SCRATCHPAD_DIR}/ "
                "(e.g. a reproduction script). Source files can be changed in PATCH."
            )
            self.tracer.record_governance_block(
                call.tool_name, path, "reproduce_scratchpad_only", state
            )
            return self._error(call, f"GOVERNANCE_VIOLATION: {reason}", governance_blocked=True)
        if self.enforce_governance:
            try:
                self.governance.check_write_allowed(path)
            except GovernanceViolation as violation:
                if not self.strict:
                    self.tracer.record_governance_block(
                        call.tool_name, path, "protected_path", state
                    )
                return self._error(call, str(violation), governance_blocked=True)
        return None

    async def _dispatch(self, name: str, args: dict[str, Any], call_id: str) -> ToolResult:
        """Call the tool implementation."""
        if name == READ_FILE_LINES.name:
            return await self.fs.read_file_lines(call_id=call_id, **args)
        if name == GREP_SEARCH.name:
            return await self.fs.grep_search(call_id=call_id, **args)
        if name == FIND_SYMBOL.name:
            return await self.fs.find_symbol(call_id=call_id, **args)
        if name == EDIT_FILE.name:
            return await self.fs.edit_file(call_id=call_id, **args)
        if name == CREATE_FILE.name:
            return await self.fs.create_file(call_id=call_id, **args)
        return await self.shell.run_command(call_id=call_id, **args)

    async def _run_command_guarded(
        self, call: ToolCall, args: dict[str, Any], state: AgentState
    ) -> ToolResult:
        """Run a command and police the files it changed (F8)."""
        # Blocked commands never run, so there is nothing to snapshot.
        watch = (self.gate_tools_by_state or self.enforce_governance) and (
            check_command(args["command"]) is None
        )
        before = await self.detector.snapshot() if watch else {}
        result = await self.shell.run_command(call_id=call.call_id, **args)
        if not watch or result.governance_blocked:
            return result

        after = await self.detector.snapshot()
        changed = [p for p in WorkspaceChangeDetector.diff(before, after) if not _in_scratchpad(p)]
        if not changed:
            result.metadata["changed_paths"] = []
            return result

        source_edit_allowed = state in _SOURCE_EDIT_STATES or not self.gate_tools_by_state
        if source_edit_allowed:
            forbidden = (
                [p for p in changed if self.governance.is_path_protected(p)]
                if self.enforce_governance
                else []
            )
            reason = "protected_path_via_shell"
            message = (
                "GOVERNANCE_VIOLATION: the command changed protected test/config files, "
                "which were restored: {paths}. Fix the application source instead."
            )
        else:
            forbidden = changed
            reason = "source_edit_before_patch"
            message = (
                f"GOVERNANCE_VIOLATION: files cannot be changed in state {state.value}. "
                "These changes were undone: {paths}. "
                f"Only {SCRATCHPAD_DIR}/ is writable now."
            )

        allowed = [p for p in changed if p not in forbidden]
        result.metadata["changed_paths"] = allowed
        if not forbidden:
            return result

        agent_owned = {p for p in forbidden if not self.governance.is_path_protected(p)}
        await self.detector.restore(forbidden, before, agent_owned=agent_owned)
        for path in forbidden:
            self.tracer.record_governance_block(call.tool_name, path, reason, state)
        result.metadata["reverted_paths"] = forbidden
        return result.model_copy(
            update={
                "success": False,
                "governance_blocked": True,
                "error": message.format(paths=", ".join(forbidden)),
            }
        )
