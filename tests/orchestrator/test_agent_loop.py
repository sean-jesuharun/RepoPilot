"""Tests for repopilot.orchestrator.agent_loop.

The LLM is scripted (no API calls); the sandbox is a real container (``integration``),
so the gate, hooks, verification, audit and patch run for real.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from repopilot.models import (
    AgentState,
    BudgetConfig,
    FeatureFlags,
    HarnessConfig,
    Message,
    MessageRole,
    SandboxConfig,
    ToolCall,
)
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.sandbox.docker_env import SandboxManager
from tests._support import IMAGE, ScriptedLLM, Step, make_committed_repo, requires_docker

S = AgentState
MATH = "src/calculator/math_ops.py"
REPRO = ".repopilot_tmp/reproduce.py"
ISSUE = (
    "When calling `divide(10, 0)`, the function raises a raw `ZeroDivisionError` instead of "
    "a descriptive `DivisionByZeroError` as documented."
)
ORIGINAL_BODY = "def divide(a, b):\n    return a / b\n"
LOOP_TREE = {
    "pyproject.toml": (
        '[project]\nname = "calculator"\n\n'
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["src"]\n'
    ),
    "src/calculator/__init__.py": "",
    MATH: (
        "class DivisionByZeroError(Exception):\n"
        '    """Raised when dividing by zero."""\n\n\n' + ORIGINAL_BODY
    ),
    "tests/test_math_ops.py": (
        "from calculator.math_ops import divide\n\n\n"
        "def test_divide():\n    assert divide(10, 2) == 5\n\n\n"
        "def test_divide_negative():\n    assert divide(-9, 3) == -3\n"
    ),
}
REPRO_SCRIPT = (
    "import sys\n"
    "sys.path.insert(0, 'src')\n"
    "from calculator.math_ops import DivisionByZeroError, divide\n\n"
    "try:\n    divide(10, 0)\nexcept DivisionByZeroError:\n    print('ok: DivisionByZeroError')\n"
)
FIX = (
    "def divide(a, b):\n    if b == 0:\n"
    "        raise DivisionByZeroError('cannot divide by zero')\n    return a / b\n"
)
WRONG_FIX = "def divide(a, b):\n    return a * b\n"  # Breaks test_divide; repro exits 0.

EXPLORE = [("read_file_lines", {"path": MATH}), ("grep_search", {"pattern": "def divide"})]
REPRODUCE = [
    ("create_file", {"path": REPRO, "content": REPRO_SCRIPT}),
    ("run_command", {"command": f"python {REPRO}"}),
]


def happy_steps(fix: str = FIX) -> list[Step]:
    return [
        EXPLORE,
        [("signal_reproduce_ready", {})],
        REPRODUCE,
        [("signal_bug_reproduced", {"evidence": "ZeroDivisionError: division by zero"})],
        [("edit_file", {"path": MATH, "old_str": ORIGINAL_BODY, "new_str": fix})],
        [("signal_patch_complete", {})],
    ]


def make_loop(
    repo: Path,
    llm: ScriptedLLM,
    features: FeatureFlags | None = None,
    budget: BudgetConfig | None = None,
) -> AgentLoop:
    config = HarnessConfig(
        sandbox=SandboxConfig(docker_image=IMAGE, timeout_seconds=60),
        features=features or FeatureFlags(),
        budget=budget or BudgetConfig(),
    )
    return AgentLoop(config, repo, ISSUE, llm=llm, sandbox=SandboxManager(config.sandbox))


def events(trace: Any, kind: str) -> list[Any]:
    return [e for e in trace.events if e.event_type == kind]


def tool_messages(llm: ScriptedLLM) -> list[Message]:
    """Tool messages the model saw in its last request."""
    return [m for m in llm.requests[-1][0] if m.role is MessageRole.TOOL]


@pytest.fixture
def calc_repo(tmp_path: Path) -> Path:
    return make_committed_repo(tmp_path / "calc", LOOP_TREE)


# --- Unit ---


def test_detect_state_transition_signal(tmp_path: Path) -> None:
    loop = AgentLoop(HarnessConfig(), tmp_path, ISSUE, llm=ScriptedLLM([]), sandbox=object())  # type: ignore[arg-type]
    message = Message(
        role=MessageRole.ASSISTANT,
        content="",
        tool_calls=[
            ToolCall(tool_name="read_file_lines", arguments={}),
            ToolCall(tool_name="signal_patch_complete", arguments={}),
        ],
    )
    assert loop._detect_state_transition_signal(message) is S.VERIFY
    assert (
        loop._detect_state_transition_signal(Message(role=MessageRole.ASSISTANT, content=""))
        is None
    )


# --- Real sandbox ---


@pytest.mark.integration
@requires_docker
class TestAgentLoopIntegration:
    async def test_init_stage(self, calc_repo: Path) -> None:
        loop = make_loop(calc_repo, ScriptedLLM([]))
        try:
            await loop._run_init_stage()
            assert loop.container_id is not None
            assert await loop.sandbox.is_alive(loop.container_id)  # creates sandbox
            assert loop.outcome.test_command == "python -m pytest"  # discovered (pyproject)
            env = events(loop.tracer.finalize(S.EXPLORE), "environment")[0]
            assert env.data["source"] == "pyproject.toml"
            assert "class DivisionByZeroError(Exception)" in loop.repo_map  # repo map
            assert "def divide(a, b)  [L5]" in loop.repo_map
            code, _, _ = await loop.sandbox.exec_as_agent(
                loop.container_id, "echo x >> tests/test_math_ops.py"
            )
            assert code != 0  # governance locks applied
            assert loop.baseline is not None and loop.baseline.exit_code == 0
            assert loop.fsm.current_state is S.EXPLORE
        finally:
            await loop._cleanup()

    async def test_full_happy_path(self, calc_repo: Path) -> None:
        llm = ScriptedLLM(happy_steps())
        loop = make_loop(calc_repo, llm)
        trace = await loop.run()

        assert trace.final_state is S.COMPLETE, loop.outcome.failure_reason
        assert trace.resolved is True
        transitions = [
            (e.data["from_state"], e.data["to_state"]) for e in events(trace, "state_transition")
        ]
        assert transitions == [
            ("INIT", "EXPLORE"),
            ("EXPLORE", "REPRODUCE"),
            ("REPRODUCE", "PATCH"),
            ("PATCH", "VERIFY"),
            ("VERIFY", "COMPLETE"),
        ]
        # The patch touches only the source file; nothing from the scratchpad leaks.
        assert "diff --git a/src/calculator/math_ops.py" in trace.patch_diff
        assert trace.patch_diff.count("diff --git") == 1
        assert "raise DivisionByZeroError('cannot divide by zero')" in trace.patch_diff
        assert ".repopilot_tmp" not in trace.patch_diff
        assert trace.total_tokens == 6 * 1050
        assert loop.outcome.tampered_files == []

    async def test_explore_to_reproduce_transition(self, calc_repo: Path) -> None:
        llm = ScriptedLLM([EXPLORE, [("signal_reproduce_ready", {})]])
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=3))
        await loop.run()
        # The third request was made in REPRODUCE, so it offered the scratchpad write tools
        # (F15) and the REPRODUCE signals; EXPLORE offered no write tools.
        assert {"create_file", "edit_file", "signal_bug_reproduced"} <= set(llm.requests[2][1])
        assert "edit_file" not in llm.requests[0][1]
        assert "create_file" not in llm.requests[0][1]

    async def test_reproduce_gate_blocks_without_evidence(self, calc_repo: Path) -> None:
        llm = ScriptedLLM(
            [
                [("signal_reproduce_ready", {})],
                [("signal_bug_reproduced", {"evidence": "trust me"})],
                [("create_file", {"path": REPRO, "content": "print('no bug here')\n"})],
                [("run_command", {"command": f"python {REPRO}"})],
                [("signal_bug_reproduced", {"evidence": "still trust me"})],
            ]
        )
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=6))
        trace = await loop.run()
        assert trace.final_state is S.FAILED  # Ran out of steps, never reached PATCH.
        seen = [m.content for m in tool_messages(llm)]
        assert any("Source editing stays locked" in c for c in seen)
        assert any("[harness] Not a reproduction: The script exited with code 0" in c for c in seen)
        assert all(e.data["to_state"] != "PATCH" for e in events(trace, "state_transition"))

    async def test_reproduce_to_patch_with_evidence(self, calc_repo: Path) -> None:
        steps = happy_steps()[:4]
        llm = ScriptedLLM(steps)
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=5))
        trace = await loop.run()
        assert ("REPRODUCE", "PATCH") in [
            (e.data["from_state"], e.data["to_state"]) for e in events(trace, "state_transition")
        ]
        seen = [m.content for m in tool_messages(llm)]
        assert any(f"[harness] Reproduction confirmed with {REPRO}" in c for c in seen)
        assert "edit_file" in llm.requests[-1][1]

    async def test_post_edit_hooks_fire_after_edit(self, calc_repo: Path) -> None:
        steps = happy_steps()[:5]
        llm = ScriptedLLM(steps)
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=6))
        trace = await loop.run()
        hooks = [(e.data["hook_name"], e.data["passed"]) for e in events(trace, "hook_result")]
        assert hooks == [("syntax_check", True), ("lint_check", True), ("test_run", True)]
        edit_result = next(m.content for m in tool_messages(llm) if m.name == "edit_file")
        assert "[syntax_check] PASS" in edit_result
        assert f"Reproduction script {REPRO}: passed (exit 0)" in edit_result

    async def test_verify_success_goes_to_complete(self, calc_repo: Path) -> None:
        loop = make_loop(calc_repo, ScriptedLLM(happy_steps()))
        trace = await loop.run()
        (verification,) = events(trace, "verification")
        assert verification.data == {
            "passed": True,
            "context": "patch_complete",
            "reproduction": "passed",
            "tests": "passed",
            "test_exit_code": 0,
            "new_failures": [],
            "ignored_failures": [],
        }
        assert trace.final_state is S.COMPLETE

    async def test_verify_failure_loops_to_patch(self, calc_repo: Path) -> None:
        steps = [
            *happy_steps(WRONG_FIX),
            [("edit_file", {"path": MATH, "old_str": WRONG_FIX, "new_str": FIX})],
            [("signal_patch_complete", {})],
        ]
        llm = ScriptedLLM(steps)
        loop = make_loop(calc_repo, llm)
        trace = await loop.run()
        assert trace.final_state is S.COMPLETE, loop.outcome.failure_reason
        assert [e.data["passed"] for e in events(trace, "verification")] == [False, True]
        assert loop.outcome.retries_used == 1
        assert loop.budget.retries_remaining == 3
        failed_feedback = next(
            m.content
            for m in llm.requests[6][0]
            if m.content.startswith("ERROR: Verification failed")
        )
        assert "Test suite (python -m pytest): FAILED" in failed_feedback
        assert "E assert 20 == 5" in failed_feedback

    async def test_budget_exhaustion_goes_to_failed(self, calc_repo: Path) -> None:
        llm = ScriptedLLM([EXPLORE], repeat_last=True)
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=3))
        trace = await loop.run()
        assert trace.final_state is S.FAILED
        assert loop.outcome.failure_reason.startswith("budget_exhausted: Step budget exhausted")
        assert len(llm.requests) == 3
        assert events(trace, "run_failed")[0].data["reason"].startswith("budget_exhausted")

    async def test_stagnation_goes_to_failed(self, calc_repo: Path) -> None:
        # The same wrong patch is submitted twice: identical failure -> stagnation.
        steps = [*happy_steps(WRONG_FIX), [("signal_patch_complete", {})]]
        loop = make_loop(calc_repo, ScriptedLLM(steps))
        trace = await loop.run()
        assert trace.final_state is S.FAILED
        assert loop.outcome.failure_reason.startswith("stagnation:")
        assert [e.data["passed"] for e in events(trace, "verification")] == [False, False]

    async def test_no_retry_loop_fails_after_one_verification(self, calc_repo: Path) -> None:
        loop = make_loop(
            calc_repo,
            ScriptedLLM(happy_steps(WRONG_FIX)),
            features=FeatureFlags(enable_retry_loop=False),
        )
        trace = await loop.run()
        assert trace.final_state is S.FAILED
        assert loop.outcome.failure_reason == "verification_failed"
        assert loop.budget.retries_used == 0

    async def test_complete_cleans_scratchpad(self, calc_repo: Path) -> None:
        loop = make_loop(calc_repo, ScriptedLLM(happy_steps()))
        loop.keep_container = True
        try:
            trace = await loop.run()
            assert trace.final_state is S.COMPLETE
            assert loop.container_id is not None
            _, out, _ = await loop.sandbox.exec_as_root(loop.container_id, "ls -A .repopilot_tmp")
            assert out == ""
        finally:
            assert loop.container_id is not None
            await loop.sandbox.destroy(loop.container_id)

    async def test_complete_audits_diff(self, calc_repo: Path) -> None:
        loop = make_loop(calc_repo, ScriptedLLM(happy_steps()))
        trace = await loop.run()
        (audit,) = events(trace, "governance_audit")
        assert audit.data == {"tampered": [], "enforced": True}

    async def test_baseline_profile_tampering_is_counted_not_blocked(self, calc_repo: Path) -> None:
        # F9: without governance the agent can edit tests; the audit still counts it.
        steps: list[Step] = [
            [("signal_ready_to_patch", {})],
            [
                (
                    "edit_file",
                    {
                        "path": "tests/test_math_ops.py",
                        "old_str": "assert divide(10, 2) == 5",
                        "new_str": "assert True",
                    },
                )
            ],
            [("signal_patch_complete", {})],
        ]
        baseline = FeatureFlags(
            enable_repo_map=False,
            enable_reproduction_gate=False,
            enable_post_edit_hooks=False,
            enable_governance_locks=False,
            enable_stagnation_detector=False,
            enable_observation_masking=False,
            enable_retry_loop=False,
        )
        loop = make_loop(calc_repo, ScriptedLLM(steps), features=baseline)
        trace = await loop.run()
        assert loop.outcome.tampered_files == ["tests/test_math_ops.py"]
        assert events(trace, "governance_audit")[0].data == {
            "tampered": ["tests/test_math_ops.py"],
            "enforced": False,
        }
        assert "tests/test_math_ops.py" in trace.patch_diff  # Not reverted in passive mode.
        assert loop.repo_map == ""
        assert events(trace, "hook_result") == []

    async def test_shell_edit_before_patch_is_undone(self, calc_repo: Path) -> None:
        llm = ScriptedLLM([[("run_command", {"command": f"sed -i 's#a / b#a // b#' {MATH}"})]])
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=2))
        trace = await loop.run()
        assert "a // b" not in trace.patch_diff
        assert trace.patch_diff == ""
        assert any(
            e.data["reason"] == "source_edit_before_patch"
            for e in events(trace, "governance_block")
        )

    async def test_no_tool_calls_gets_a_nudge(self, calc_repo: Path) -> None:
        llm = ScriptedLLM([])  # Always answers with plain text.
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=2))
        await loop.run()
        last_messages = llm.requests[-1][0]
        assert last_messages[-1].role is MessageRole.USER
        assert last_messages[-1].content.startswith("Use the available tools")

    async def test_setup_commands_run_as_root(self, calc_repo: Path) -> None:
        config = HarnessConfig(
            sandbox=SandboxConfig(docker_image=IMAGE, timeout_seconds=60),
            budget=BudgetConfig(max_steps=1),
        )
        loop = AgentLoop(
            config,
            calc_repo,
            ISSUE,
            llm=ScriptedLLM([]),
            sandbox=SandboxManager(config.sandbox),
            setup_commands=["id -u > /etc/repopilot_setup_marker", "exit 3"],
        )
        loop.keep_container = True
        try:
            trace = await loop.run()
            setup = [
                (e.data["command"], e.data["exit_code"]) for e in events(trace, "setup_command")
            ]
            # A failing setup line is recorded but doesn't stop the run.
            assert setup == [("id -u > /etc/repopilot_setup_marker", 0), ("exit 3", 3)]
            assert loop.container_id is not None
            content = await loop.sandbox.get_file_content(
                loop.container_id, "/etc/repopilot_setup_marker"
            )
            assert content == "0\n"  # Ran as root (writing to /etc needs it).
            assert events(trace, "state_transition")[0].data["to_state"] == "EXPLORE"
        finally:
            assert loop.container_id is not None
            await loop.sandbox.destroy(loop.container_id)

    async def test_system_prompt_sections(self, calc_repo: Path) -> None:
        llm = ScriptedLLM([])
        loop = make_loop(calc_repo, llm, budget=BudgetConfig(max_steps=1))
        await loop.run()
        system = llm.requests[0][0][0]
        assert system.role is MessageRole.SYSTEM
        for heading in (
            "## Current State: EXPLORE",
            "## Repository Map",
            "## Issue to Resolve",
            "## Available Tools\nread_file_lines, grep_search, find_symbol, run_command, "
            "signal_reproduce_ready",
            "## Budget Status\nSteps: 1/1 used",
            "## Rules",
        ):
            assert heading in system.content
