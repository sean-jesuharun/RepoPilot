"""Deterministic post-edit syntax, lint, and test hooks (Module 9).

After every source edit, without the LLM asking, the harness runs:

1. **Syntax check:** ``ast.parse`` with the repository's own Python inside the
   container. On failure the result names the file, line, column and message, and the
   lint and test hooks are skipped.
2. **Lint check (F7):** ruff with an explicit rule selection, never ``--fix`` (which
   rewrote unrelated code). The edited file is linted *and* its base-commit version is
   linted (via ``git show HEAD:path``). Only diagnostics that are new compared to the
   base fail the hook, so pre-existing problems in the repo are not blamed on the
   agent. ``--isolated`` keeps a repo's own ruff config from changing the rules.
3. **Tests:** the reproduction script (expected to exit 0 once fixed) plus test files
   related to the edited module (``test_foo.py`` / ``foo_test.py`` for ``foo.py``).
   Output is compacted with :class:`OutputCompactor`.

Verified in the sandbox image: ruff 0.17.6 prints ``path:line:col: CODE message``
(syntax errors as ``invalid-syntax: …``) and exits 1 when it finds anything; a CLI
``--select`` overrides a repo config selecting ``ALL``; ``git show HEAD:<new file>``
exits 128; pytest exits 5 when it collects no tests.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from collections import Counter

from pydantic import BaseModel

from repopilot.context.compaction import OutputCompactor
from repopilot.models import AgentState
from repopilot.sandbox.governance import SCRATCHPAD_DIR, normalize_workspace_path
from repopilot.telemetry.tracer import ExecutionTracer
from repopilot.tools.filesystem import SandboxLike

SYNTAX_CHECK = "syntax_check"
LINT_CHECK = "lint_check"
TEST_RUN = "test_run"
PYTEST_NO_TESTS_EXIT = 5
TIMEOUT_EXIT_CODE = 124

_RUFF_LINE_RE = re.compile(r"^(?P<path>.+?):(?P<line>\d+):(?P<col>\d+): (?P<rest>.+)$")
_TEST_FILE_RE = re.compile(r"(?:^|/)(?:test_[^/]*|[^/]*_test)\.py$")

# Runs inside the container with the repo's Python (works on Python 3.6+).
_SYNTAX_SNIPPET = (
    "import ast, sys\n"
    "p = sys.argv[1]\n"
    "try:\n"
    "    ast.parse(open(p, 'rb').read(), p)\n"
    "except SyntaxError as e:\n"
    "    print('%s:%s:%s: SyntaxError: %s' % (p, e.lineno, e.offset, e.msg))\n"
    "    print((e.text or '').rstrip())\n"
    "    sys.exit(1)\n"
)


class HookResult(BaseModel):
    """The outcome of one post-edit hook."""

    hook_name: str  # "syntax_check", "lint_check", "test_run"
    passed: bool
    output: str  # Compacted output
    file_path: str
    skipped: bool = False


def parse_ruff_output(output: str) -> list[tuple[int, str]]:
    """Parse ``ruff --output-format=concise`` lines into (line, "CODE message") pairs."""
    diagnostics = []
    for raw in output.splitlines():
        match = _RUFF_LINE_RE.match(raw.strip())
        if match:
            diagnostics.append((int(match.group("line")), match.group("rest").strip()))
    return diagnostics


def new_diagnostics(
    before: list[tuple[int, str]], after: list[tuple[int, str]]
) -> list[tuple[int, str]]:
    """Diagnostics in ``after`` that ``before`` didn't have.

    Compared by "CODE message" with counts, ignoring line numbers (an edit shifts lines).
    If the base had one F821 for ``x`` and the edit has two, one of them is new.
    """
    remaining = Counter(message for _, message in before)
    fresh = []
    for line, message in after:
        if remaining[message] > 0:
            remaining[message] -= 1
        else:
            fresh.append((line, message))
    return fresh


class PostEditHookRunner:
    """Runs deterministic checks after every file edit."""

    def __init__(
        self,
        sandbox: SandboxLike,
        container_id: str,
        tracer: ExecutionTracer,
        lint_command: str,
        test_command: str,
        *,
        compactor: OutputCompactor | None = None,
        full_suite_fallback: bool = False,
    ) -> None:
        """Create a hook runner for one container.

        Args:
            sandbox: Where the checks run (as agent_user).
            container_id: The run's container.
            tracer: Receives one ``hook_result`` event per hook.
            lint_command: e.g. ``ruff check --no-fix --output-format=concise --select …``.
                ruff commands get the before/after comparison; any other command is run
                as ``<command> <path>`` and judged by its exit code.
            test_command: e.g. ``python -m pytest``. Related test files are appended as
                arguments.
            compactor: Shortens test output (default: a new OutputCompactor).
            full_suite_fallback: Run the whole suite when no related test file exists.
                Off by default, because a full suite after every edit can take hours on
                large repos. The final check in VERIFY runs it instead.
        """
        self.sandbox = sandbox
        self.container_id = container_id
        self.tracer = tracer
        self.lint_command = lint_command
        self.test_command = test_command
        self.compactor = compactor or OutputCompactor(roots=[sandbox.config.workspace_dir])
        self.scoped = False
        self.simple_verification = False
        self.base_check = None
        self.full_suite_fallback = full_suite_fallback
        self._test_files: list[str] | None = None

    def _rel(self, path: str) -> str:
        rel = normalize_workspace_path(path, self.sandbox.config.workspace_dir)
        return rel if rel not in (None, ".") else path

    # --- Syntax ---

    async def run_syntax_check(self, edited_file_path: str) -> HookResult:
        """Parse the file with ``ast`` inside the container.

        Non-Python files are skipped (passed). On failure the output reads
        ``path:line:col: SyntaxError: message`` plus the offending line.
        """
        path = self._rel(edited_file_path)
        if not path.endswith(".py"):
            return HookResult(
                hook_name=SYNTAX_CHECK,
                passed=True,
                output="skipped: not a Python file",
                file_path=path,
                skipped=True,
            )
        code, out, err = await self.sandbox.exec_as_agent(
            self.container_id, f"python -c {shlex.quote(_SYNTAX_SNIPPET)} {shlex.quote(path)}"
        )
        if code == 0:
            return HookResult(hook_name=SYNTAX_CHECK, passed=True, output="OK", file_path=path)
        detail = out.strip() or err.strip() or f"exit code {code}"
        return HookResult(
            hook_name=SYNTAX_CHECK,
            passed=False,
            output=f"{detail}\nFix the syntax error (or revert the edit) before continuing.",
            file_path=path,
        )

    # --- Lint ---

    def _is_ruff(self) -> bool:
        return shlex.split(self.lint_command)[:1] == ["ruff"]

    async def run_lint_check(self, edited_file_path: str) -> HookResult:
        """Lint the file and fail only on diagnostics the edit introduced (F7).

        With a ruff ``lint_command``: lint the base-commit version (``git show
        HEAD:path``; empty for a new file) and the current file through stdin, and
        report only new diagnostics. Never fixes anything. Skipped when the file isn't
        Python or ruff isn't installed in the container.
        """
        path = self._rel(edited_file_path)
        if not path.endswith(".py"):
            return HookResult(
                hook_name=LINT_CHECK,
                passed=True,
                output="skipped: not a Python file",
                file_path=path,
                skipped=True,
            )
        if not self._is_ruff():
            code, out, err = await self.sandbox.exec_as_agent(
                self.container_id, f"{self.lint_command} {shlex.quote(path)}"
            )
            output = self.compactor.compact_command_output((out + err).strip() or "OK", 2000)
            return HookResult(hook_name=LINT_CHECK, passed=code == 0, output=output, file_path=path)

        code, _, _ = await self.sandbox.exec_as_agent(self.container_id, "command -v ruff")
        if code != 0:
            return HookResult(
                hook_name=LINT_CHECK,
                passed=True,
                output="skipped: ruff is not installed",
                file_path=path,
                skipped=True,
            )
        q = shlex.quote(path)
        lint = f"{self.lint_command} --isolated --stdin-filename {q} -"
        _, before_out, _ = await self.sandbox.exec_as_agent(
            self.container_id, f"git show HEAD:{q} 2>/dev/null | {lint}"
        )
        code, after_out, after_err = await self.sandbox.exec_as_agent(
            self.container_id, f"{lint} < {q}"
        )
        if code not in (0, 1):  # 2 = ruff itself failed (bad options, crash).
            return HookResult(
                hook_name=LINT_CHECK,
                passed=True,
                output=f"skipped: lint command failed (exit {code}): {after_err.strip()[:300]}",
                file_path=path,
                skipped=True,
            )
        fresh = new_diagnostics(parse_ruff_output(before_out), parse_ruff_output(after_out))
        if not fresh:
            return HookResult(hook_name=LINT_CHECK, passed=True, output="OK", file_path=path)
        lines = [f"{path}:{line}: {message}" for line, message in fresh[:20]]
        if len(fresh) > 20:
            lines.append(f"... and {len(fresh) - 20} more")
        return HookResult(
            hook_name=LINT_CHECK,
            passed=False,
            output="New lint errors introduced by the edit:\n" + "\n".join(lines),
            file_path=path,
        )

    # --- Tests ---

    async def list_test_files(self) -> list[str]:
        """All git-tracked test files (``test_*.py``, ``*_test.py``), cached per runner."""
        if self._test_files is None:
            _, out, _ = await self.sandbox.exec_as_agent(
                self.container_id, "git ls-files -z -- '*.py'"
            )
            self._test_files = sorted(p for p in out.split("\0") if _TEST_FILE_RE.search(p))
        return self._test_files

    def find_related_tests(self, edited_file_path: str, all_test_files: list[str]) -> list[str]:
        """Heuristically find test files related to the edited source file.

        For ``src/module/foo.py`` this matches ``test_foo.py`` and ``foo_test.py`` in any
        folder. A package's ``__init__.py`` uses the package name. Editing a test file or
        a scratchpad file matches nothing.

        Returns:
            Matching paths in ``all_test_files`` order; empty if none (the caller decides
            whether to run the full suite).
        """
        path = self._rel(edited_file_path)
        if not path.endswith(".py") or path.startswith(SCRATCHPAD_DIR + "/"):
            return []
        if _TEST_FILE_RE.search(path):
            return []
        name = posixpath.basename(path)[:-3]
        if name == "__init__":
            name = posixpath.basename(posixpath.dirname(path))
        if not name:
            return []
        wanted = {f"test_{name}.py", f"{name}_test.py"}
        return [t for t in all_test_files if posixpath.basename(t) in wanted]

    async def run_tests(
        self, edited_file_path: str, reproduction_script: str | None = None
    ) -> HookResult:
        """Run the reproduction script, then the related test files.

        Passes when the script exits 0 and the related tests pass. "No tests collected"
        (pytest exit 5) counts as a pass. With no related tests and no
        ``full_suite_fallback``, only the script runs.
        """
        path = self._rel(edited_file_path)
        parts: list[str] = []
        passed = True
        ran_anything = False

        if reproduction_script:
            ran_anything = True
            script = self._rel(reproduction_script)
            code, out, err = await self.sandbox.exec_as_agent(
                self.container_id, f"python {shlex.quote(script)}"
            )
            ok = code == 0
            passed &= ok
            verdict = "passed (exit 0)" if ok else f"FAILED (exit {code})"
            body = self.compactor.compact((out + ("\n" if out and err else "") + err).strip(), 1500)
            parts.append(f"Reproduction script {script}: {verdict}" + (f"\n{body}" if body else ""))

        related = self.find_related_tests(path, await self.list_test_files())
        if related or self.full_suite_fallback or self.scoped:
            ran_anything = True
            targets = " ".join(shlex.quote(t) for t in related)
            command = f"{self.test_command} {targets}".strip()
            if self.scoped:
                from repopilot.orchestrator.runners import targeted
                from repopilot.orchestrator.stages import execute_checks

                command = targeted(self.test_command, related)
                code, out, stages = await execute_checks(self.sandbox, self.container_id, command)
                err = ""
            else:
                code, out, err = await self.sandbox.exec_as_agent(self.container_id, command)
            ok = code in (0, PYTEST_NO_TESTS_EXIT)
            if self.scoped:
                from repopilot.orchestrator.verification import classify, compare

                current = classify(
                    code,
                    out,
                    stages=stages,
                    scope=command,
                    plan=self.base_check.plan if self.base_check else "",
                )
                status = (
                    compare(self.base_check, current, simple=self.simple_verification)
                    if command == self.test_command and self.base_check
                    else "comparison_unavailable"
                )
                ok = status in ("passed", "known") or (
                    status == "comparison_unavailable" and current.status == "passed"
                )
                parts.append(f"Check {command}: {current.status}, {status}")
            passed &= ok
            scope = ", ".join(related) if related else "full suite"
            verdict = "passed" if ok else ("TIMED OUT" if code == TIMEOUT_EXIT_CODE else "FAILED")
            summary = self.compactor.compact((out + "\n" + err).strip(), 2500)
            parts.append(f"Tests ({scope}): {verdict}\n{summary}")
        else:
            parts.append("No related test files found; the full suite runs during VERIFY.")

        if not ran_anything:
            return HookResult(
                hook_name=TEST_RUN,
                passed=True,
                output="\n".join(parts),
                file_path=path,
                skipped=True,
            )
        return HookResult(
            hook_name=TEST_RUN, passed=passed, output="\n\n".join(parts), file_path=path
        )

    # --- All hooks ---

    async def run_all_hooks(
        self,
        edited_file_path: str,
        reproduction_script: str | None = None,
        state: AgentState = AgentState.PATCH,
    ) -> list[HookResult]:
        """Run syntax, then lint, then tests, recording each in the tracer.

        If the syntax check fails, lint and tests are skipped (the file is broken).
        """
        results = [await self.run_syntax_check(edited_file_path)]
        if results[0].passed:
            results.append(await self.run_lint_check(edited_file_path))
            results.append(await self.run_tests(edited_file_path, reproduction_script))
        for result in results:
            if result.skipped and self.scoped:
                self.tracer.record_event(
                    "hook_skipped",
                    state=state,
                    data={"name": result.hook_name, "reason": result.output},
                )
                continue
            self.tracer.record_hook_result(
                result.hook_name, result.passed, result.output, state, file_path=result.file_path
            )
        return results


def format_hook_feedback(results: list[HookResult]) -> str:
    """Render hook results as the message the LLM sees after an edit."""
    lines = []
    for result in results:
        status = "skipped" if result.skipped else ("PASS" if result.passed else "FAIL")
        lines.append(f"[{result.hook_name}] {status}: {result.file_path}")
        if not result.passed or result.hook_name == TEST_RUN:
            lines.append(result.output)
    return "\n".join(lines)
