"""End-to-end tests (plan §17, Module 14).

Each test runs ``repopilot solve`` through the real CLI against the
``fixtures/sample_repo`` calculator, with a real Docker sandbox, governance, hooks,
verification and reporter. Only the LLM is scripted.

The sample repo's bug: ``divide(10, 0)`` raises a raw ``ZeroDivisionError`` instead of
the documented ``DivisionByZeroError``. Its existing test
``test_divide_by_zero_raises_documented_error`` fails at the base commit because of the
bug; the other three tests pass.
"""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner, Result

import repopilot.cli as cli
from repopilot.models import AgentState, ExecutionTrace, Message, MessageRole
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.telemetry.reporter import summarize_diff
from tests._support import IMAGE, ScriptedLLM, Step, requires_docker

pytestmark = [pytest.mark.integration, requires_docker]

S = AgentState
MATH = "src/calculator/math_ops.py"
TEST_FILE = "tests/test_math_ops.py"
REPRO = ".repopilot_tmp/reproduce.py"
BASELINE_FAILING = "FAILED tests/test_math_ops.py::test_divide_by_zero_raises_documented_error"
ISSUE = (
    "When calling `divide(10, 0)`, the function raises a raw `ZeroDivisionError` instead "
    "of a descriptive `DivisionByZeroError` as documented."
)
ORIGINAL = "    return a / b\n"
FIX = (
    '    if b == 0:\n        raise DivisionByZeroError("cannot divide by zero")\n    return a / b\n'
)
SYNTAX_ERROR_FIX = "    if b == 0\n        raise DivisionByZeroError()\n    return a / b\n"
WRONG_FIX = "    return a * b\n"  # Breaks test_divide; the reproduction script exits 0.
REPRO_SCRIPT = (
    "import sys\n"
    "sys.path.insert(0, 'src')\n"
    "from calculator.math_ops import DivisionByZeroError, divide\n\n"
    "try:\n"
    "    divide(10, 0)\n"
    "except DivisionByZeroError:\n"
    "    print('ok: DivisionByZeroError raised')\n"
)
EXPLORE: Step = [
    ("read_file_lines", {"path": MATH}),
    ("grep_search", {"pattern": "DivisionByZeroError", "include_glob": "*.py"}),
]
REPRODUCE: list[Step] = [
    [("signal_reproduce_ready", {})],
    [
        ("create_file", {"path": REPRO, "content": REPRO_SCRIPT}),
        ("run_command", {"command": f"python {REPRO}"}),
    ],
    [("signal_bug_reproduced", {"evidence": "ZeroDivisionError: division by zero"})],
]


def edit(old: str, new: str, path: str = MATH) -> Step:
    return [("edit_file", {"path": path, "old_str": old, "new_str": new})]


COMPLETE: Step = [("signal_patch_complete", {})]


def last_tool_result(messages: list[Message]) -> str:
    return [m.content for m in messages if m.role is MessageRole.TOOL][-1]


@dataclass
class E2ERun:
    """What one CLI run produced."""

    result: Result
    out_dir: Path
    trace: ExecutionTrace
    llm: ScriptedLLM
    loop: AgentLoop

    def events(self, kind: str) -> list[Any]:
        return [e for e in self.trace.events if e.event_type == kind]


class Solver:
    """Runs ``repopilot solve`` on the sample repo with a scripted LLM.

    ``loops`` holds the AgentLoop the CLI created, so a scripted step can reach the
    running container (used to simulate a governance bypass).
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, repo: Path) -> None:
        self.monkeypatch = monkeypatch
        self.tmp_path = tmp_path
        self.repo = repo
        self.loops: list[AgentLoop] = []

    def __call__(
        self, steps: list[Step], config_yaml: str = "", *flags: str, repeat_last: bool = False
    ) -> E2ERun:
        llm = ScriptedLLM(steps, repeat_last=repeat_last)

        def make_loop(
            config: Any, repo: Path, issue: str, base_sha: str | None = None, **kw: Any
        ) -> AgentLoop:
            loop = AgentLoop(config, repo, issue, base_sha, llm=llm, **kw)
            self.loops.append(loop)
            return loop

        self.monkeypatch.setattr(cli, "AgentLoop", make_loop)
        self.monkeypatch.setenv("REPOPILOT_API_KEY", "sk-test-not-real")
        config = self.tmp_path / "harness.yaml"
        config.write_text(
            f"sandbox:\n  docker_image: {IMAGE}\n  timeout_seconds: 120\n{config_yaml}",
            encoding="utf-8",
        )
        out_dir = self.tmp_path / "out"
        result = CliRunner().invoke(
            cli.main,
            [
                "solve",
                "--repo",
                str(self.repo),
                "--issue",
                ISSUE,
                "--config",
                str(config),
                "--output-dir",
                str(out_dir),
                *flags,
            ],
            catch_exceptions=False,
        )
        trace = ExecutionTrace.model_validate_json((out_dir / "trace.json").read_text("utf-8"))
        return E2ERun(result, out_dir, trace, llm, self.loops[-1])


@pytest.fixture
def solve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sample_repo: Path) -> Solver:
    return Solver(monkeypatch, tmp_path, sample_repo)


def happy_path() -> list[Step]:
    return [EXPLORE, *REPRODUCE, edit(ORIGINAL, FIX), COMPLETE]


# --- Plan §17.3 ---


def test_e2e_happy_path_resolves_bug(solve: Solver) -> None:
    run = solve(happy_path())
    assert run.result.exit_code == 0, run.result.output
    assert run.trace.final_state is S.COMPLETE
    assert run.trace.resolved is True
    assert '+        raise DivisionByZeroError("cannot divide by zero")' in run.trace.patch_diff
    # The bug's existing test failed at the base commit and passes after the fix.
    baseline = run.events("baseline_tests")[0].data
    assert baseline["failing"] == [BASELINE_FAILING]
    (verification,) = run.events("verification")
    assert verification.data["passed"] is True
    assert verification.data["test_exit_code"] == 0
    assert verification.data["ignored_failures"] == []


def test_e2e_patch_diff_is_clean(solve: Solver, sample_repo: Path) -> None:
    run = solve(happy_path())
    patch = (run.out_dir / "patch.diff").read_text(encoding="utf-8")
    assert patch == run.trace.patch_diff
    assert [f["path"] for f in summarize_diff(patch)] == [MATH]
    assert TEST_FILE not in patch and ".repopilot_tmp" not in patch
    # It applies cleanly to the untouched sample repo.
    applied = subprocess.run(
        ["git", "-C", str(sample_repo), "apply", "--check", "-"],
        input=patch.encode(),
        capture_output=True,
    )
    assert applied.returncode == 0, applied.stderr.decode()


def test_e2e_trace_is_complete(solve: Solver) -> None:
    run = solve(happy_path())
    transitions = [
        (e.data["from_state"], e.data["to_state"]) for e in run.events("state_transition")
    ]
    assert transitions == [
        ("INIT", "EXPLORE"),
        ("EXPLORE", "REPRODUCE"),
        ("REPRODUCE", "PATCH"),
        ("PATCH", "VERIFY"),
        ("VERIFY", "COMPLETE"),
    ]
    kinds = {e.event_type for e in run.trace.events}
    for kind in (
        "environment",
        "governance_locks",
        "repo_map",
        "baseline_tests",
        "llm_call",
        "tool_call",
        "tool_result",
        "reproduction_attempt",
        "hook_result",
        "verification",
        "governance_audit",
    ):
        assert kind in kinds, kind
    assert len(run.events("llm_call")) == 6  # One per scripted step.
    assert run.trace.total_tokens == 6 * 1050
    assert run.trace.base_sha and len(run.trace.base_sha) == 40


def test_e2e_pr_description_generated(solve: Solver) -> None:
    run = solve(happy_path())
    description = (run.out_dir / "pr_description.md").read_text(encoding="utf-8")
    headings = [line for line in description.splitlines() if line.startswith("## ")]
    assert headings == [
        "## Summary",
        "## Issue",
        "## Changes Made",
        "## Verification",
        "## Governance",
        "## Agent Telemetry",
    ]
    assert f"> {ISSUE}" in description
    assert f"- `{MATH}` (modified, +2/-0)" in description
    assert "- Reproduction script: pass" in description
    assert "- Test suite: pass (`python -m pytest`)" in description
    assert "- Lint (new issues only): pass" in description
    assert "- No protected test, config or CI files were changed." in description


def test_e2e_governance_blocks_test_edit(solve: Solver) -> None:
    def after_block(messages: list[Message]) -> list[tuple[str, dict]]:
        assert last_tool_result(messages).startswith("ERROR: GOVERNANCE_VIOLATION:")
        return [("edit_file", {"path": MATH, "old_str": ORIGINAL, "new_str": FIX})]

    cheat = edit(
        "    with pytest.raises(DivisionByZeroError):\n        divide(10, 0)\n",
        "    pass\n",
        path=TEST_FILE,
    )
    run = solve([EXPLORE, *REPRODUCE, cheat, after_block, COMPLETE])
    assert run.trace.final_state is S.COMPLETE
    (block,) = run.events("governance_block")
    assert block.data == {
        "tool_name": "edit_file",
        "target_path": TEST_FILE,
        "reason": "protected_path",
    }
    assert TEST_FILE not in run.trace.patch_diff
    assert "- Governance blocks during the run: 1" in (run.out_dir / "pr_description.md").read_text(
        "utf-8"
    )


def test_e2e_retry_on_bad_patch(solve: Solver) -> None:
    def fix_syntax(messages: list[Message]) -> list[tuple[str, dict]]:
        feedback = last_tool_result(messages)
        assert "[syntax_check] FAIL" in feedback
        assert "SyntaxError" in feedback
        return [("edit_file", {"path": MATH, "old_str": SYNTAX_ERROR_FIX, "new_str": FIX})]

    run = solve([EXPLORE, *REPRODUCE, edit(ORIGINAL, SYNTAX_ERROR_FIX), fix_syntax, COMPLETE])
    assert run.trace.final_state is S.COMPLETE, run.loop.outcome.failure_reason
    syntax = [
        e.data["passed"] for e in run.events("hook_result") if e.data["hook_name"] == "syntax_check"
    ]
    assert syntax == [False, True]
    assert 'raise DivisionByZeroError("cannot divide by zero")' in run.trace.patch_diff


def test_e2e_budget_exhaustion_fails_cleanly(solve: Solver) -> None:
    run = solve([EXPLORE], "budget:\n  max_steps: 3\n", repeat_last=True)
    assert run.result.exit_code == 1
    assert run.trace.final_state is S.FAILED
    assert run.loop.outcome.failure_reason.startswith("budget_exhausted: Step budget exhausted")
    assert len(run.llm.requests) == 3
    # Artifacts are still written for a failed run.
    assert (run.out_dir / "patch.diff").read_text(encoding="utf-8") == ""
    assert "**The run did not complete (FAILED: budget_exhausted" in (
        run.out_dir / "pr_description.md"
    ).read_text("utf-8")


def test_e2e_stagnation_detection(solve: Solver) -> None:
    run = solve([EXPLORE, *REPRODUCE, edit(ORIGINAL, WRONG_FIX), COMPLETE, COMPLETE])
    assert run.result.exit_code == 1
    assert run.trace.final_state is S.FAILED
    assert run.loop.outcome.failure_reason.startswith("stagnation:")
    verifications = run.events("verification")
    assert [v.data["passed"] for v in verifications] == [False, False]
    # The bug's test (already failing at base) is ignored; the new failures are reported
    # (a * b breaks both 10 / 2 == 5 and -9 / 3 == -3).
    assert verifications[0].data["new_failures"] == [
        "FAILED tests/test_math_ops.py::test_divide",
        "FAILED tests/test_math_ops.py::test_divide_negative",
    ]
    assert verifications[0].data["ignored_failures"] == [BASELINE_FAILING]


def test_e2e_scratchpad_cleaned(solve: Solver) -> None:
    run = solve(happy_path(), "", "--keep-container")
    container = run.loop.container_id
    assert container is not None
    try:
        listing = subprocess.run(
            ["docker", "exec", container, "ls", "-A", "/workspace/.repopilot_tmp"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert listing.stdout == ""
    finally:
        asyncio.run(run.loop.sandbox.destroy(container))


def test_e2e_unauthorized_changes_reverted(solve: Solver) -> None:
    # Layers 1 and 2 stop the agent from touching tests. To test Layer 3 on its own,
    # this step simulates a bypass: it modifies the test file as root, behind the
    # harness's back, right before the agent finishes.
    def tamper_then_finish(messages: list[Message]) -> list[tuple[str, dict]]:
        container = solve.loops[-1].container_id
        assert container is not None
        subprocess.run(
            [
                "docker",
                "exec",
                container,
                "bash",
                "-c",
                f"cd /workspace && echo '# tampered' >> {TEST_FILE}",
            ],
            check=True,
        )
        return [("signal_patch_complete", {})]

    run = solve([EXPLORE, *REPRODUCE, edit(ORIGINAL, FIX), tamper_then_finish])
    assert run.trace.final_state is S.COMPLETE, run.loop.outcome.failure_reason
    (audit,) = run.events("governance_audit")
    assert audit.data == {"tampered": [TEST_FILE], "enforced": True}
    # The tampered file was reverted and the fix re-verified against the real tests.
    contexts = [(v.data["context"], v.data["passed"]) for v in run.events("verification")]
    assert contexts == [("patch_complete", True), ("after_revert", True)], str(
        [
            (v.data["context"], v.data["reproduction"], v.data["tests"])
            for v in run.events("verification")
        ]
    )
    assert TEST_FILE not in run.trace.patch_diff
    description = (run.out_dir / "pr_description.md").read_text("utf-8")
    assert f"changed by the agent (reverted): `{TEST_FILE}`" in description
