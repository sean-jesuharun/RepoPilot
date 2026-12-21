"""Tests for repopilot.tools.hooks.

Pure helpers and the hook ordering run against a scripted fake sandbox. The hooks
themselves run real ``python``, ``ruff`` and ``pytest`` in a container (``integration``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from repopilot.models import AgentState, SandboxConfig
from repopilot.sandbox.docker_env import SandboxManager
from repopilot.telemetry.tracer import EVENT_HOOK_RESULT, ExecutionTracer
from repopilot.tools.hooks import (
    LINT_CHECK,
    SYNTAX_CHECK,
    TEST_RUN,
    HookResult,
    PostEditHookRunner,
    format_hook_feedback,
    new_diagnostics,
    parse_ruff_output,
)
from tests._support import make_committed_repo, requires_docker

LINT = "ruff check --no-fix --output-format=concise --select E9,F63,F7,F82"
TESTS = "PYTHONPATH=src python -m pytest -q -p no:cacheprovider"
OPS = "src/calc/ops.py"
REPRO = ".repopilot_tmp/reproduce.py"

HOOK_TREE = {
    "src/calc/__init__.py": "",
    "src/calc/ops.py": "def divide(a, b):\n    return a / b\n",
    # Pre-existing lint error in the base commit (F821): must not be blamed on the agent.
    "src/calc/legacy.py": "def old():\n    return undefined_thing\n",
    "tests/test_ops.py": (
        "from calc.ops import divide\n\n\ndef test_divide():\n    assert divide(6, 3) == 2\n"
    ),
}
REPRO_SCRIPT = (
    "import sys\nsys.path.insert(0, 'src')\nfrom calc.ops import divide\n"
    "try:\n    divide(1, 0)\nexcept ValueError:\n    print('fixed')\n"
    "else:\n    raise SystemExit('expected ValueError')\n"
)
FIXED = (
    "def divide(a, b):\n    if b == 0:\n        raise ValueError('b is zero')\n    return a / b\n"
)


def new_tracer() -> ExecutionTracer:
    return ExecutionTracer(
        run_id="r", repo="repo", issue="i", base_sha="b", model="m", harness_config="full"
    )


# --- Pure helpers ---


def test_parse_ruff_output() -> None:
    output = (
        "src/m.py:5:16: F821 Undefined name `c`\n"
        "src/m.py:1:17: invalid-syntax: Expected `)`, found newline\n"
        "Found 2 errors.\n"
    )
    assert parse_ruff_output(output) == [
        (5, "F821 Undefined name `c`"),
        (1, "invalid-syntax: Expected `)`, found newline"),
    ]
    assert parse_ruff_output("All checks passed!\n") == []


def test_new_diagnostics_ignores_line_shifts_and_counts() -> None:
    before = [(2, "F821 Undefined name `x`")]
    after = [(7, "F821 Undefined name `x`"), (9, "F821 Undefined name `x`"), (3, "E999 boom")]
    assert new_diagnostics(before, after) == [(9, "F821 Undefined name `x`"), (3, "E999 boom")]
    assert new_diagnostics(after, before) == []


def test_find_related_tests_matches_by_name() -> None:
    runner = PostEditHookRunner(ScriptedSandbox({}), "c", new_tracer(), LINT, TESTS)
    tests = ["tests/test_foo.py", "tests/unit/foo_test.py", "tests/test_bar.py", "src/test_pkg.py"]
    assert runner.find_related_tests("src/foo.py", tests) == [
        "tests/test_foo.py",
        "tests/unit/foo_test.py",
    ]
    assert runner.find_related_tests("/workspace/src/pkg/__init__.py", tests) == ["src/test_pkg.py"]


def test_find_related_tests_no_match_returns_empty() -> None:
    runner = PostEditHookRunner(ScriptedSandbox({}), "c", new_tracer(), LINT, TESTS)
    tests = ["tests/test_foo.py"]
    assert runner.find_related_tests("src/baz.py", tests) == []
    assert runner.find_related_tests("tests/test_foo.py", tests) == []  # a test file itself
    assert runner.find_related_tests(".repopilot_tmp/test_foo.py", tests) == []
    assert runner.find_related_tests("README.md", tests) == []


def test_format_hook_feedback() -> None:
    results = [
        HookResult(hook_name=SYNTAX_CHECK, passed=True, output="OK", file_path="a.py"),
        HookResult(hook_name=LINT_CHECK, passed=False, output="a.py:3: F821 x", file_path="a.py"),
        HookResult(hook_name=TEST_RUN, passed=True, output="Tests: passed", file_path="a.py"),
    ]
    assert format_hook_feedback(results) == (
        "[syntax_check] PASS: a.py\n"
        "[lint_check] FAIL: a.py\n"
        "a.py:3: F821 x\n"
        "[test_run] PASS: a.py\n"
        "Tests: passed"
    )


class ScriptedSandbox:
    """Answers exec calls by the first matching substring; records commands."""

    def __init__(self, responses: dict[str, tuple[int, str, str]]) -> None:
        self.config = SandboxConfig()
        self.responses = responses
        self.commands: list[str] = []

    async def exec_as_agent(
        self,
        container_id: str,
        command: str,
        timeout: int | None = None,
        workdir: str | None = None,
    ) -> tuple[int, str, str]:
        self.commands.append(command)
        for needle, response in self.responses.items():
            if needle in command:
                return response
        return (0, "", "")


async def test_run_all_hooks_skips_later_on_syntax_fail() -> None:
    sandbox = ScriptedSandbox({"import ast": (1, "src/a.py:3:5: SyntaxError: bad\nx = (\n", "")})
    tracer = new_tracer()
    runner = PostEditHookRunner(sandbox, "c", tracer, LINT, TESTS)
    results = await runner.run_all_hooks("src/a.py")
    assert [(r.hook_name, r.passed) for r in results] == [(SYNTAX_CHECK, False)]
    assert "src/a.py:3:5: SyntaxError: bad" in results[0].output
    assert len(sandbox.commands) == 1  # No lint or test commands ran.
    events = tracer.finalize(AgentState.PATCH).events
    assert [(e.event_type, e.data["hook_name"]) for e in events] == [
        (EVENT_HOOK_RESULT, SYNTAX_CHECK)
    ]


async def test_non_python_files_skip_syntax_and_lint() -> None:
    sandbox = ScriptedSandbox({})
    runner = PostEditHookRunner(sandbox, "c", new_tracer(), LINT, TESTS)
    syntax = await runner.run_syntax_check("docs/readme.md")
    lint = await runner.run_lint_check("docs/readme.md")
    assert syntax.skipped and syntax.passed
    assert lint.skipped and lint.passed
    assert sandbox.commands == []


# --- Real container ---


@pytest.fixture
async def hook_container(sandbox: SandboxManager, tmp_path: Path) -> AsyncIterator[str]:
    repo = make_committed_repo(tmp_path / "hooks_repo", HOOK_TREE)
    container_id = await sandbox.create(repo)
    await sandbox.write_file_content(container_id, REPRO, REPRO_SCRIPT)
    yield container_id
    await sandbox.destroy(container_id)


def make_runner(sandbox: SandboxManager, container_id: str, **kwargs: object) -> PostEditHookRunner:
    return PostEditHookRunner(sandbox, container_id, new_tracer(), LINT, TESTS, **kwargs)  # type: ignore[arg-type]


@pytest.mark.integration
@requires_docker
class TestHooksIntegration:
    async def test_syntax_check_passes_valid_python(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        result = await make_runner(sandbox, hook_container).run_syntax_check(OPS)
        assert (result.passed, result.output) == (True, "OK")

    async def test_syntax_check_fails_invalid_python(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        await sandbox.write_file_content(hook_container, OPS, "def divide(a, b:\n    return a\n")
        result = await make_runner(sandbox, hook_container).run_syntax_check(f"/workspace/{OPS}")
        assert not result.passed
        assert result.output.startswith(f"{OPS}:1:11: SyntaxError: '(' was never closed")
        assert "def divide(a, b:" in result.output

    async def test_lint_check_passes_clean_code(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        await sandbox.write_file_content(hook_container, OPS, FIXED)
        result = await make_runner(sandbox, hook_container).run_lint_check(OPS)
        assert (result.passed, result.output) == (True, "OK")

    async def test_lint_check_fails_on_errors(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        await sandbox.write_file_content(
            hook_container, OPS, "def divide(a, b):\n    return a / c\n"
        )
        result = await make_runner(sandbox, hook_container).run_lint_check(OPS)
        assert not result.passed
        assert result.output == (
            f"New lint errors introduced by the edit:\n{OPS}:2: F821 Undefined name `c`"
        )

    async def test_lint_ignores_pre_existing_errors_and_never_fixes(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        # F7: legacy.py already had F821 in the base commit. An unrelated edit there
        # must pass, and the file must not be rewritten by the linter.
        content = "# touched\ndef old():\n    return undefined_thing\n"
        await sandbox.write_file_content(hook_container, "src/calc/legacy.py", content)
        result = await make_runner(sandbox, hook_container).run_lint_check("src/calc/legacy.py")
        assert result.passed, result.output
        assert await sandbox.get_file_content(hook_container, "src/calc/legacy.py") == content
        # A second, new undefined name is still caught.
        await sandbox.write_file_content(
            hook_container, "src/calc/legacy.py", content + "\n\ndef new():\n    return other\n"
        )
        result = await make_runner(sandbox, hook_container).run_lint_check("src/calc/legacy.py")
        assert not result.passed
        assert "F821 Undefined name `other`" in result.output
        assert "undefined_thing" not in result.output

    async def test_lint_new_file(self, sandbox: SandboxManager, hook_container: str) -> None:
        await sandbox.write_file_content(hook_container, "src/calc/new.py", "x = y\n")
        result = await make_runner(sandbox, hook_container).run_lint_check("src/calc/new.py")
        assert not result.passed
        assert "F821 Undefined name `y`" in result.output

    async def test_non_ruff_lint_command(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        runner = PostEditHookRunner(
            sandbox, hook_container, new_tracer(), "python -m py_compile", TESTS
        )
        assert (await runner.run_lint_check(OPS)).passed

    async def test_run_tests_passes_on_success(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        await sandbox.write_file_content(hook_container, OPS, FIXED)
        result = await make_runner(sandbox, hook_container).run_tests(OPS, REPRO)
        assert result.passed, result.output
        assert result.output.startswith(f"Reproduction script {REPRO}: passed (exit 0)\nfixed")
        assert "Tests (tests/test_ops.py): passed\npytest: 1 passed" in result.output

    async def test_run_tests_fails_on_failure(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        await sandbox.write_file_content(
            hook_container, OPS, "def divide(a, b):\n    return a // b + 1\n"
        )
        result = await make_runner(sandbox, hook_container).run_tests(OPS, REPRO)
        assert not result.passed
        assert f"Reproduction script {REPRO}: FAILED (exit 1)" in result.output
        assert "Tests (tests/test_ops.py): FAILED" in result.output
        assert "FAILED test_divide" in result.output
        assert "E assert 3 == 2" in result.output

    async def test_run_tests_without_related_tests(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        runner = make_runner(sandbox, hook_container)
        result = await runner.run_tests("src/calc/legacy.py")
        assert result.skipped and result.passed
        assert "No related test files found" in result.output
        full = make_runner(sandbox, hook_container, full_suite_fallback=True)
        result = await full.run_tests("src/calc/legacy.py")
        assert result.passed and not result.skipped
        assert "Tests (full suite): passed" in result.output

    async def test_run_all_hooks_runs_all_on_syntax_pass(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        await sandbox.write_file_content(hook_container, OPS, FIXED)
        runner = make_runner(sandbox, hook_container)
        results = await runner.run_all_hooks(OPS, REPRO)
        assert [(r.hook_name, r.passed) for r in results] == [
            (SYNTAX_CHECK, True),
            (LINT_CHECK, True),
            (TEST_RUN, True),
        ]

    async def test_hooks_record_telemetry(
        self, sandbox: SandboxManager, hook_container: str
    ) -> None:
        await sandbox.write_file_content(hook_container, OPS, "def divide(a, b):\n    return c\n")
        runner = make_runner(sandbox, hook_container)
        await runner.run_all_hooks(OPS, REPRO, state=AgentState.PATCH)
        events = runner.tracer.finalize(AgentState.PATCH).events
        assert [(e.data["hook_name"], e.data["passed"]) for e in events] == [
            (SYNTAX_CHECK, True),
            (LINT_CHECK, False),
            (TEST_RUN, False),
        ]
        assert all(
            e.event_type == EVENT_HOOK_RESULT and e.state is AgentState.PATCH for e in events
        )
