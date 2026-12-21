"""Tests for repopilot.telemetry.reporter."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from repopilot.models import AgentState, ExecutionTrace, TraceEvent
from repopilot.sandbox.docker_env import SandboxManager
from repopilot.telemetry.reporter import (
    ReportGenerator,
    describe_event,
    filter_events,
    run_facts,
    summarize_diff,
)
from tests._support import requires_docker

ISSUE = "When calling `divide(10, 0)`, the function raises a raw `ZeroDivisionError`."
PATCH = (
    "diff --git a/src/calc/ops.py b/src/calc/ops.py\n"
    "index 1111111..2222222 100644\n"
    "--- a/src/calc/ops.py\n"
    "+++ b/src/calc/ops.py\n"
    "@@ -1,2 +1,4 @@\n"
    " def divide(a, b):\n"
    "+    if b == 0:\n"
    "+        raise DivisionByZeroError()\n"
    "     return a / b\n"
    "diff --git a/src/calc/errors.py b/src/calc/errors.py\n"
    "new file mode 100644\n"
    "index 0000000..3333333\n"
    "--- /dev/null\n"
    "+++ b/src/calc/errors.py\n"
    "@@ -0,0 +1,2 @@\n"
    "+class DivisionByZeroError(Exception):\n"
    "+    pass\n"
    "diff --git a/old.py b/old.py\n"
    "deleted file mode 100644\n"
    "--- a/old.py\n"
    "+++ /dev/null\n"
    "@@ -1 +0,0 @@\n"
    "-x = 1\n"
)
T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)


def ev(seconds: float, event_type: str, state: AgentState | None = None, **data: Any) -> TraceEvent:
    tokens = data.pop("tokens", (0, 0))
    return TraceEvent(
        timestamp=T0 + timedelta(seconds=seconds),
        event_type=event_type,
        state=state,
        data=data,
        tokens_prompt=tokens[0],
        tokens_completion=tokens[1],
    )


def make_trace(resolved: bool = True, **overrides: Any) -> ExecutionTrace:
    S = AgentState
    events = [
        ev(
            0,
            "environment",
            S.INIT,
            test_command="python -m pytest",
            lint_command="ruff",
            source="pyproject.toml",
        ),
        ev(
            1,
            "state_transition",
            S.EXPLORE,
            from_state="INIT",
            to_state="EXPLORE",
            reason="sandbox ready",
        ),
        ev(2, "llm_call", S.EXPLORE, tokens=(1000, 50)),
        ev(
            3,
            "tool_call",
            S.EXPLORE,
            tool_name="read_file_lines",
            arguments={"path": "src/calc/ops.py"},
        ),
        ev(4, "llm_call", S.PATCH, tokens=(1200, 80)),
        ev(5, "tool_call", S.PATCH, tool_name="edit_file", arguments={"path": "src/calc/ops.py"}),
        ev(
            6,
            "governance_block",
            S.PATCH,
            tool_name="edit_file",
            target_path="tests/test_ops.py",
            reason="protected_path",
        ),
        ev(
            7,
            "hook_result",
            S.PATCH,
            hook_name="lint_check",
            passed=False,
            output="F821",
            file_path="src/calc/ops.py",
        ),
        ev(
            8,
            "hook_result",
            S.PATCH,
            hook_name="lint_check",
            passed=True,
            output="OK",
            file_path="src/calc/ops.py",
        ),
        ev(
            9,
            "hook_result",
            S.PATCH,
            hook_name="lint_check",
            passed=True,
            output="OK",
            file_path="src/calc/errors.py",
        ),
        ev(
            10,
            "verification",
            S.VERIFY,
            passed=False,
            context="patch_complete",
            reproduction="failed",
            tests="failed",
            test_exit_code=1,
            new_failures=["FAILED tests/test_ops.py::test_x"],
            ignored_failures=[],
        ),
        ev(11, "llm_call", S.PATCH, tokens=(1500, 90)),
        ev(
            12,
            "verification",
            S.VERIFY,
            passed=resolved,
            context="patch_complete",
            reproduction="passed" if resolved else "failed",
            tests="passed" if resolved else "failed",
            test_exit_code=0 if resolved else 1,
            new_failures=[],
            ignored_failures=["FAILED tests/test_legacy.py::test_old"],
        ),
        ev(
            13, "governance_audit", S.COMPLETE if resolved else S.FAILED, tampered=[], enforced=True
        ),
    ]
    fields: dict[str, Any] = {
        "run_id": "run42",
        "repo": "repo",
        "issue": ISSUE,
        "base_sha": "abcdef1234567890",
        "model": "qwen/qwen3-coder",
        "harness_config": "full",
        "events": events,
        "final_state": AgentState.COMPLETE if resolved else AgentState.FAILED,
        "total_tokens": 3920,
        "total_duration_ms": 31_500.0,
        "patch_diff": PATCH,
        "resolved": resolved,
    }
    fields.update(overrides)
    return ExecutionTrace(**fields)


@pytest.fixture
def reporter() -> ReportGenerator:
    return ReportGenerator()


# --- Plan §16.2 ---


def test_generate_pr_description_has_all_sections(reporter: ReportGenerator) -> None:
    text = reporter.generate_pr_description(make_trace(), ISSUE, PATCH)
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings == [
        "## Summary",
        "## Issue",
        "## Changes Made",
        "## Verification",
        "## Governance",
        "## Agent Telemetry",
    ]


def test_generate_pr_description_includes_issue_text(reporter: ReportGenerator) -> None:
    text = reporter.generate_pr_description(make_trace(), "Line one\n\nLine two", PATCH)
    assert "## Issue\n> Line one\n>\n> Line two\n" in text


def test_generate_trace_summary_text_format(reporter: ReportGenerator) -> None:
    text = reporter.generate_trace_summary(make_trace(), format="text")
    assert text.splitlines()[:3] == [
        "Run run42 | full | qwen/qwen3-coder",
        "Final state: COMPLETE | resolved: yes",
        "Steps: 3 | retries: 1 | tokens: 3,920 | duration: 31.5s",
    ]
    assert "state_transition: INIT -> EXPLORE (sandbox ready)" in text
    assert "governance_block: edit_file on tests/test_ops.py: protected_path" in text


def test_generate_trace_summary_json_format(reporter: ReportGenerator) -> None:
    data = json.loads(reporter.generate_trace_summary(make_trace(), format="json"))
    assert data["run_id"] == "run42"
    assert len(data["events"]) == 14
    assert ExecutionTrace.model_validate(data) == make_trace()


def test_save_artifacts_creates_files(reporter: ReportGenerator, tmp_path: Path) -> None:
    trace = make_trace()
    description = reporter.generate_pr_description(trace, ISSUE, PATCH)
    paths = reporter.save_artifacts(tmp_path / "out", PATCH, description, trace)
    assert {p.name for p in paths.values()} == {"patch.diff", "pr_description.md", "trace.json"}
    assert all(p.is_file() for p in paths.values())
    assert paths["pr_description"].read_text(encoding="utf-8") == description
    assert ExecutionTrace.model_validate_json(paths["trace"].read_text(encoding="utf-8")) == trace


@pytest.mark.parametrize("patch", [PATCH, ""])
def test_save_artifacts_patch_is_valid_diff(
    reporter: ReportGenerator, tmp_path: Path, patch: str
) -> None:
    paths = reporter.save_artifacts(tmp_path, patch, "desc", make_trace(patch_diff=patch))
    written = paths["patch_diff"].read_bytes().decode()
    assert written == patch
    assert written == "" or written.startswith("diff --git")
    assert "\r\n" not in written  # LF even on Windows, so `git apply` accepts it.


def test_save_artifacts_returns_paths(reporter: ReportGenerator, tmp_path: Path) -> None:
    paths = reporter.save_artifacts(tmp_path, PATCH, "desc", make_trace())
    assert set(paths) == {"patch_diff", "pr_description", "trace"}
    assert paths["trace"] == tmp_path / "trace.json"


# --- PR description content ---


def test_pr_description_resolved_run(reporter: ReportGenerator) -> None:
    text = reporter.generate_pr_description(make_trace(), ISSUE, PATCH)
    assert (
        "RepoPilot changed 3 files (`src/calc/ops.py`, `src/calc/errors.py`, `old.py`; "
        "+4/-1 lines) to resolve the issue below. The harness verified the change: the "
        "reproduction script passes and the test suite has no new failures."
    ) in text
    assert "- `src/calc/ops.py` (modified, +2/-0)" in text
    assert "- `src/calc/errors.py` (added, +2/-0)" in text
    assert "- `old.py` (deleted, +0/-1)" in text
    assert "- Reproduction script: pass" in text
    assert "- Test suite: pass (`python -m pytest`)" in text
    # Per-file latest lint: ops.py failed then passed; errors.py passed.
    assert "- Lint (new issues only): pass" in text
    assert (
        "- Already failing before the change (ignored): `FAILED tests/test_legacy.py::test_old`"
        in text
    )
    assert "- No protected test, config or CI files were changed." in text
    assert "- Governance blocks during the run: 1" in text
    assert "- Total steps: 3" in text
    assert "- Total tokens: 3,920" in text
    assert "- Retries: 1" in text
    assert "- Duration: 31.5 seconds" in text


def test_pr_description_failed_run_says_so(reporter: ReportGenerator) -> None:
    trace = make_trace(resolved=False)
    trace.events.append(ev(14, "run_failed", AgentState.VERIFY, reason="verification_failed"))
    text = reporter.generate_pr_description(trace, ISSUE, PATCH)
    assert "**The run did not complete (FAILED: verification_failed). Review carefully" in text
    assert "- Reproduction script: FAIL" in text
    assert "- Test suite: FAIL" in text


def test_pr_description_no_changes_and_tampering(reporter: ReportGenerator) -> None:
    trace = make_trace(resolved=False, patch_diff="")
    trace.events.append(
        ev(
            15,
            "governance_audit",
            AgentState.FAILED,
            tampered=["tests/test_ops.py"],
            enforced=False,
        )
    )
    text = reporter.generate_pr_description(trace, ISSUE, "")
    assert text.startswith("## Summary\nRepoPilot made no changes to the repository.")
    assert "- No files changed." in text
    assert (
        "- Protected test/config files changed by the agent (left in place (governance off)): "
        "`tests/test_ops.py`"
    ) in text


def test_pr_description_without_hooks_or_verification(reporter: ReportGenerator) -> None:
    trace = make_trace(events=[])
    text = reporter.generate_pr_description(trace, ISSUE, PATCH)
    assert "- Reproduction script: not run" in text
    assert "- Test suite: not run" in text
    assert "- Lint (new issues only): not run" in text


def test_lint_fails_if_any_file_latest_result_failed() -> None:
    trace = make_trace()
    trace.events.append(
        ev(
            20,
            "hook_result",
            AgentState.PATCH,
            hook_name="lint_check",
            passed=False,
            output="E999",
            file_path="src/calc/errors.py",
        )
    )
    assert run_facts(trace)["lint"] is False


def test_after_revert_verification_wins() -> None:
    trace = make_trace()
    trace.events.append(
        ev(
            30,
            "verification",
            AgentState.COMPLETE,
            passed=False,
            context="after_revert",
            reproduction="passed",
            tests="failed",
            new_failures=["FAILED t::x"],
            ignored_failures=[],
        )
    )
    facts = run_facts(trace)
    assert facts["verification"]["context"] == "after_revert"
    assert facts["retries"] == 1  # The re-check after a revert is not a retry.


# --- Diff parsing & helpers ---


def test_summarize_diff() -> None:
    assert summarize_diff(PATCH) == [
        {"path": "src/calc/ops.py", "added": 2, "removed": 0, "status": "modified"},
        {"path": "src/calc/errors.py", "added": 2, "removed": 0, "status": "added"},
        {"path": "old.py", "added": 0, "removed": 1, "status": "deleted"},
    ]
    assert summarize_diff("") == []
    renamed = "diff --git a/a.py b/b.py\nsimilarity index 100%\nrename from a.py\nrename to b.py\n"
    assert summarize_diff(renamed)[0]["status"] == "renamed"


def test_filter_and_describe() -> None:
    trace = make_trace()
    patch_events = filter_events(trace, state="patch")
    assert [e.event_type for _, e in patch_events][:2] == ["llm_call", "tool_call"]
    assert patch_events[0][0] == 4.0
    assert describe_event(trace.events[2]) == "1000 prompt + 50 completion tokens"
    assert [o for o, _ in filter_events(trace, since=10, until=11)] == [10.0, 11.0]


# --- HTML ---


def test_html_summary_is_escaped_and_complete(reporter: ReportGenerator) -> None:
    hostile = make_trace(issue="<script>alert('x')</script> & more")
    page = reporter.generate_trace_summary(hostile, format="html")
    assert page.startswith("<!DOCTYPE html>")
    assert "<script>alert" not in page
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt; &amp; more" in page
    assert "+        raise DivisionByZeroError()" in page  # Patch included.
    assert "Timeline (14 of 14 events)" in page
    assert '<span class="status ok">COMPLETE</span>' in page
    assert "prefers-color-scheme:dark" in page


def test_unknown_summary_format(reporter: ReportGenerator) -> None:
    with pytest.raises(ValueError, match="Unknown format 'pdf'"):
        reporter.generate_trace_summary(make_trace(), format="pdf")


# --- Patch generation in a real container ---


@pytest.mark.integration
@requires_docker
async def test_generate_patch_diff_includes_new_files_only(
    sandbox: SandboxManager, real_container: str, reporter: ReportGenerator
) -> None:
    base = sandbox.get_base_sha(real_container)
    await sandbox.exec_as_agent(
        real_container,
        "sed -i 's#a / b#a // b#' src/calculator/math_ops.py"
        " && echo 'X = 1' > src/calculator/new_mod.py"
        " && echo 'scratch' > .repopilot_tmp/repro.py"
        " && mkdir -p src/calculator/__pycache__"
        " && touch src/calculator/__pycache__/m.cpython-311.pyc",
    )
    patch = await reporter.generate_patch_diff(sandbox, real_container, base)
    assert [f["path"] for f in summarize_diff(patch)] == [
        "src/calculator/math_ops.py",
        "src/calculator/new_mod.py",
    ]
    assert "+    return a // b" in patch
    # The patch applies cleanly to the base commit.
    await sandbox.write_file_content(real_container, "/tmp/p.diff", patch)
    code, _, err = await sandbox.exec_as_root(
        real_container,
        f"git stash -u -q && git checkout -q {base} && git apply --check /tmp/p.diff",
    )
    assert code == 0, err


@pytest.mark.integration
@requires_docker
async def test_generate_patch_diff_when_repo_gitignores_the_caches(
    sandbox: SandboxManager, real_container: str, reporter: ReportGenerator
) -> None:
    # F21: flask's .gitignore lists .pytest_cache/; naming it in an ":(exclude)" pathspec
    # made `git add` exit 1, so the flask trial produced no patch at all.
    await sandbox.exec_as_root(
        real_container,
        "printf '.pytest_cache/\\n__pycache__/\\n*.pyc\\n' > .gitignore && git add .gitignore"
        " && git -c user.email=t@t -c user.name=t commit -qm ignore",
    )
    _, head, _ = await sandbox.exec_as_root(real_container, "git rev-parse HEAD")
    base = head.strip()
    await sandbox.exec_as_agent(
        real_container,
        "sed -i 's#a / b#a // b#' src/calculator/math_ops.py"
        " && mkdir -p .pytest_cache src/calculator/__pycache__"
        " && touch .pytest_cache/x src/calculator/__pycache__/m.pyc"
        " && echo 'scratch' > .repopilot_tmp/repro.py",
    )
    patch = await reporter.generate_patch_diff(sandbox, real_container, base)
    assert [f["path"] for f in summarize_diff(patch)] == ["src/calculator/math_ops.py"]


def test_html_is_ascii_with_character_references(reporter: ReportGenerator) -> None:
    # Shell redirection on Windows writes in cp1252; an ASCII page survives any encoding.
    page = reporter.generate_trace_summary(make_trace(issue="Ünïcode issue — 日本"), format="html")
    page.encode("ascii")  # Raises if anything non-ASCII slipped through.
    assert "&#220;n&#239;code issue &#8212; &#26085;&#26412;" in page
    assert "qwen/qwen3-coder &middot; profile full" in page
