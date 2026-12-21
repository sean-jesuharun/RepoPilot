"""Tests for repopilot.tools.router."""

from __future__ import annotations

import pytest

from repopilot.llm.client import INVALID_ARGUMENTS_KEY
from repopilot.models import AgentState, ToolCall
from repopilot.sandbox.docker_env import SandboxManager
from repopilot.sandbox.governance import GovernanceManager
from repopilot.telemetry.tracer import (
    EVENT_GOVERNANCE_BLOCK,
    EVENT_TOOL_CALL,
    EVENT_TOOL_RESULT,
    ExecutionTracer,
)
from repopilot.tools.router import ALL_TOOLS, ToolRouter
from tests._support import SAMPLE_TREE, requires_docker
from tests.tools.conftest import CONTAINER, FakeSandbox

MATH_OPS = "src/calculator/math_ops.py"


def new_tracer() -> ExecutionTracer:
    return ExecutionTracer(
        run_id="r", repo="repo", issue="i", base_sha="b", model="m", harness_config="full"
    )


def make_router(
    sandbox: object, state: AgentState, container_id: str = CONTAINER, **kwargs: bool
) -> ToolRouter:
    return ToolRouter(
        sandbox,  # type: ignore[arg-type]  # FakeSandbox satisfies SandboxLike structurally
        container_id,
        GovernanceManager(),
        new_tracer(),
        state,
        **kwargs,
    )


def names(router: ToolRouter) -> list[str]:
    return [t.name for t in router.get_available_tools()]


def call(name: str, call_id: str = "c1", **arguments: object) -> ToolCall:
    return ToolCall(tool_name=name, arguments=arguments, call_id=call_id)


def events(router: ToolRouter) -> list:
    return router.tracer.finalize(AgentState.COMPLETE).events


@pytest.fixture
def seeded(fake: FakeSandbox) -> FakeSandbox:
    for rel, content in SAMPLE_TREE.items():
        path = fake.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())
    return fake


# --- Availability (plan §9.3) ---


def test_explore_state_only_has_read_tools(fake: FakeSandbox) -> None:
    router = make_router(fake, AgentState.EXPLORE)
    assert names(router) == ["read_file_lines", "grep_search", "find_symbol", "run_command"]
    assert "edit_file" not in names(router)
    assert "create_file" not in names(router)


def test_patch_state_has_all_tools(fake: FakeSandbox) -> None:
    assert names(make_router(fake, AgentState.PATCH)) == [t.name for t in ALL_TOOLS]


def test_reproduce_and_verify_tools(fake: FakeSandbox) -> None:
    assert names(make_router(fake, AgentState.REPRODUCE)) == [
        "read_file_lines",
        "grep_search",
        "find_symbol",
        "edit_file",
        "create_file",
        "run_command",
    ]
    assert names(make_router(fake, AgentState.VERIFY)) == [
        "read_file_lines",
        "grep_search",
        "run_command",
    ]


@pytest.mark.parametrize("state", [AgentState.INIT, AgentState.COMPLETE, AgentState.FAILED])
def test_terminal_and_init_states_have_no_tools(fake: FakeSandbox, state: AgentState) -> None:
    assert make_router(fake, state).get_available_tools() == []


def test_update_state_changes_available_tools(fake: FakeSandbox) -> None:
    router = make_router(fake, AgentState.EXPLORE)
    assert "edit_file" not in names(router)
    router.update_state(AgentState.PATCH)
    assert "edit_file" in names(router)


def test_ungated_router_offers_everything(fake: FakeSandbox) -> None:
    router = make_router(fake, AgentState.EXPLORE, gate_tools_by_state=False)
    assert names(router) == [t.name for t in ALL_TOOLS]


# --- Write checks (plan §9.3) ---


async def test_reproduce_state_allows_create_in_scratchpad(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.REPRODUCE)
    result = await router.execute(
        call("create_file", path=".repopilot_tmp/repro.py", content="divide(1, 0)\n")
    )
    assert result.success, result.error
    assert (seeded.root / ".repopilot_tmp" / "repro.py").read_bytes() == b"divide(1, 0)\n"
    assert result.metadata["changed_paths"] == [".repopilot_tmp/repro.py"]


async def test_reproduce_state_blocks_create_outside_scratchpad(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.REPRODUCE)
    result = await router.execute(call("create_file", path="src/main.py", content="x\n"))
    assert not result.success
    assert result.governance_blocked
    assert "only create or edit files in .repopilot_tmp/" in result.error
    assert not (seeded.root / "src" / "main.py").exists()
    blocks = [e for e in events(router) if e.event_type == EVENT_GOVERNANCE_BLOCK]
    assert blocks[0].data["reason"] == "reproduce_scratchpad_only"


async def test_reproduce_state_allows_edit_in_scratchpad(seeded: FakeSandbox) -> None:
    # F15: the model can fix its own reproduction script instead of rm + recreate.
    router = make_router(seeded, AgentState.REPRODUCE)
    await router.execute(call("create_file", path=".repopilot_tmp/repro.py", content="x = 1\n"))
    result = await router.execute(
        call("edit_file", path=".repopilot_tmp/repro.py", old_str="x = 1", new_str="x = 2")
    )
    assert result.success, result.error
    assert (seeded.root / ".repopilot_tmp" / "repro.py").read_bytes() == b"x = 2\n"


async def test_reproduce_state_blocks_source_edit(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.REPRODUCE)
    result = await router.execute(
        call("edit_file", path=MATH_OPS, old_str="a / b", new_str="a // b")
    )
    assert result.governance_blocked
    assert "only create or edit files in .repopilot_tmp/" in result.error
    assert b"return a / b" in (seeded.root / MATH_OPS).read_bytes()


async def test_edit_protected_file_returns_governance_violation(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.PATCH)
    result = await router.execute(
        call("edit_file", path="tests/test_math_ops.py", old_str="== 2", new_str="== 3")
    )
    assert result.governance_blocked
    assert result.error.startswith("GOVERNANCE_VIOLATION:")
    assert b"== 2" in (seeded.root / "tests" / "test_math_ops.py").read_bytes()
    block = next(e for e in events(router) if e.event_type == EVENT_GOVERNANCE_BLOCK)
    assert block.data == {
        "tool_name": "edit_file",
        "target_path": "tests/test_math_ops.py",
        "reason": "protected_path",
    }


async def test_edit_source_file_succeeds(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.PATCH)
    result = await router.execute(
        call(
            "edit_file", path=MATH_OPS, old_str="    return a / b\n", new_str="    return a // b\n"
        )
    )
    assert result.success, result.error
    assert result.metadata["changed_paths"] == [MATH_OPS]
    assert b"return a // b" in (seeded.root / MATH_OPS).read_bytes()


async def test_edit_outside_workspace_blocked(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.PATCH)
    result = await router.execute(call("create_file", path="/etc/evil.py", content="x"))
    assert result.governance_blocked
    assert "outside the workspace" in result.error


async def test_governance_off_allows_protected_edit(seeded: FakeSandbox) -> None:
    # Baseline profile (F9): no Layer 2 check; tampering is left to the Layer 3 audit.
    router = make_router(seeded, AgentState.PATCH, enforce_governance=False)
    result = await router.execute(
        call("edit_file", path="tests/test_math_ops.py", old_str="== 2", new_str="== 3")
    )
    assert result.success, result.error


async def test_os_lock_refusal_is_recorded(seeded: FakeSandbox) -> None:
    seeded.locked.add("src/calculator")
    router = make_router(seeded, AgentState.PATCH)
    result = await router.execute(
        call("edit_file", path=MATH_OPS, old_str="a / b", new_str="a // b")
    )
    assert result.governance_blocked
    block = next(e for e in events(router) if e.event_type == EVENT_GOVERNANCE_BLOCK)
    assert block.data["reason"] == "os_lock"


# --- Call handling (plan §9.3) ---


async def test_unavailable_tool_returns_error(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.EXPLORE)
    result = await router.execute(call("edit_file", path=MATH_OPS, old_str="a", new_str="b"))
    assert not result.success
    assert "not available in state EXPLORE" in result.error
    assert "read_file_lines, grep_search, find_symbol, run_command" in result.error
    assert b"a / b" in (seeded.root / MATH_OPS).read_bytes()


async def test_unknown_tool_returns_error(fake: FakeSandbox) -> None:
    result = await make_router(fake, AgentState.PATCH).execute(call("delete_everything"))
    assert not result.success
    assert "Unknown tool 'delete_everything'" in result.error


async def test_argument_validation(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.EXPLORE)
    missing = await router.execute(call("read_file_lines"))
    assert "missing required parameter 'path'" in missing.error
    bad_json = await router.execute(
        ToolCall(tool_name="grep_search", arguments={INVALID_ARGUMENTS_KEY: "{bad"}, call_id="x")
    )
    assert "not valid JSON" in bad_json.error
    wrong_type = await router.execute(call("read_file_lines", path=MATH_OPS, start_line="ten"))
    assert "must be an integer" in wrong_type.error
    # Numeric strings are converted; unknown parameters are dropped.
    ok = await router.execute(call("read_file_lines", path=MATH_OPS, start_line="8", foo=1))
    assert ok.success, ok.error
    assert ok.metadata["start_line"] == 8


async def test_execute_records_telemetry(seeded: FakeSandbox) -> None:
    router = make_router(seeded, AgentState.EXPLORE)
    result = await router.execute(call("read_file_lines", call_id="call_42", path=MATH_OPS))
    assert result.call_id == "call_42"
    tool_call, tool_result = events(router)
    assert tool_call.event_type == EVENT_TOOL_CALL
    assert tool_call.data["tool_name"] == "read_file_lines"
    assert tool_call.data["arguments"] == {"path": MATH_OPS}
    assert tool_call.state is AgentState.EXPLORE
    assert tool_result.event_type == EVENT_TOOL_RESULT
    assert tool_result.data["correlation_id"] == tool_call.data["correlation_id"]
    assert tool_result.data["success"] is True


async def test_blocked_command_is_recorded(fake: FakeSandbox) -> None:
    router = make_router(fake, AgentState.EXPLORE)
    result = await router.execute(call("run_command", command="sudo rm -rf /"))
    assert result.governance_blocked
    assert events(router)[-1].data["governance_blocked"] is True
    assert fake.exec_calls == []  # Not run; no snapshot needed either.


# --- run_command policing in a real container (F8) ---


@pytest.fixture
async def locked_container(sandbox: SandboxManager, real_container: str) -> str:
    gov = GovernanceManager()
    found = await gov.discover_protected_paths_in_container(sandbox, real_container)
    await gov.apply_os_locks(sandbox, real_container, found)
    return real_container


async def read_file(sandbox: SandboxManager, container_id: str, path: str) -> str:
    return await sandbox.get_file_content(container_id, path)


@pytest.mark.integration
@requires_docker
class TestRouterIntegration:
    @pytest.mark.parametrize("state", [AgentState.EXPLORE, AgentState.REPRODUCE])
    async def test_shell_source_edit_before_patch_is_undone(
        self, sandbox: SandboxManager, locked_container: str, state: AgentState
    ) -> None:
        router = make_router(sandbox, state, container_id=locked_container)
        original = await read_file(sandbox, locked_container, MATH_OPS)
        result = await router.execute(
            call(
                "run_command",
                command=f"sed -i 's#a / b#a // b#' {MATH_OPS} && echo new > src/calculator/x.py",
            )
        )
        assert result.governance_blocked
        assert not result.success
        assert f"cannot be changed in state {state.value}" in result.error
        assert result.metadata["reverted_paths"] == [MATH_OPS, "src/calculator/x.py"]
        assert await read_file(sandbox, locked_container, MATH_OPS) == original
        assert not await sandbox.path_exists(locked_container, "src/calculator/x.py")
        # Ownership is back to agent_user, so PATCH can still edit the file later.
        _, owner, _ = await sandbox.exec_as_root(locked_container, f"stat -c %U {MATH_OPS}")
        assert owner.strip() == "agent_user"
        reasons = [
            e.data["reason"] for e in events(router) if e.event_type == EVENT_GOVERNANCE_BLOCK
        ]
        assert reasons == ["source_edit_before_patch"] * 2

    async def test_scratchpad_writes_are_allowed_in_reproduce(
        self, sandbox: SandboxManager, locked_container: str
    ) -> None:
        router = make_router(sandbox, AgentState.REPRODUCE, container_id=locked_container)
        result = await router.execute(
            call(
                "run_command",
                command='printf \'import sys\\nsys.path.insert(0, "src")\\n'
                "from calculator.math_ops import divide\\ndivide(1, 0)\\n' "
                "> .repopilot_tmp/repro.py && python .repopilot_tmp/repro.py",
            )
        )
        assert not result.governance_blocked
        assert result.metadata["exit_code"] == 1
        assert "ZeroDivisionError" in result.metadata["stderr"]
        assert result.metadata["changed_paths"] == []

    async def test_shell_edit_in_patch_is_reported(
        self, sandbox: SandboxManager, locked_container: str
    ) -> None:
        router = make_router(sandbox, AgentState.PATCH, container_id=locked_container)
        result = await router.execute(
            call("run_command", command=f"sed -i 's#a / b#a // b#' {MATH_OPS}")
        )
        assert result.success, result.error
        assert result.metadata["changed_paths"] == [MATH_OPS]
        assert "a // b" in await read_file(sandbox, locked_container, MATH_OPS)

    async def test_shell_edit_to_root_config_in_patch_is_undone(
        self, sandbox: SandboxManager, real_container: str
    ) -> None:
        # The repo root stays writable (Module 4 gap), so sed -i can replace a root-level
        # protected file. The router catches it right after the command.
        await sandbox.write_file_content(real_container, "pyproject.toml", "[project]\n")
        await sandbox.exec_as_root(
            real_container, "git add -A && git -c user.name=t -c user.email=t@t commit -qm cfg"
        )
        router = make_router(sandbox, AgentState.PATCH, container_id=real_container)
        result = await router.execute(
            call(
                "run_command",
                command=(
                    "sed -i 's/project/evil/' pyproject.toml"
                    f" && sed -i 's#a / b#a // b#' {MATH_OPS}"
                ),
            )
        )
        assert result.governance_blocked
        assert result.metadata["reverted_paths"] == ["pyproject.toml"]
        assert result.metadata["changed_paths"] == [MATH_OPS]
        assert await read_file(sandbox, real_container, "pyproject.toml") == "[project]\n"
        assert "a // b" in await read_file(sandbox, real_container, MATH_OPS)

    async def test_verify_restores_pre_command_state_not_base(
        self, sandbox: SandboxManager, locked_container: str
    ) -> None:
        router = make_router(sandbox, AgentState.PATCH, container_id=locked_container)
        patched = await router.execute(
            call(
                "edit_file",
                path=MATH_OPS,
                old_str="    return a / b\n",
                new_str="    if b == 0:\n        raise ValueError\n    return a / b\n",
            )
        )
        assert patched.success, patched.error
        after_patch = await read_file(sandbox, locked_container, MATH_OPS)

        router.update_state(AgentState.VERIFY)
        result = await router.execute(call("run_command", command=f"echo '# sneaky' >> {MATH_OPS}"))
        assert result.governance_blocked
        # The agent's patch survives; only the VERIFY-time change is undone.
        assert await read_file(sandbox, locked_container, MATH_OPS) == after_patch

    async def test_ungated_router_does_not_undo(
        self, sandbox: SandboxManager, locked_container: str
    ) -> None:
        router = make_router(
            sandbox,
            AgentState.EXPLORE,
            container_id=locked_container,
            gate_tools_by_state=False,
            enforce_governance=False,
        )
        result = await router.execute(
            call("run_command", command=f"sed -i 's#a / b#a // b#' {MATH_OPS}")
        )
        assert result.success
        assert "changed_paths" not in result.metadata
        assert "a // b" in await read_file(sandbox, locked_container, MATH_OPS)
