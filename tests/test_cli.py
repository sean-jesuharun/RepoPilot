"""Tests for repopilot.cli."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from click.testing import CliRunner

import repopilot.cli as cli
from repopilot.models import (
    AgentState,
    ExecutionTrace,
    FeatureFlags,
    HarnessConfig,
    TraceEvent,
    load_ablation_profiles,
)
from repopilot.orchestrator.agent_loop import AgentLoop, RunOutcome
from repopilot.profiles import BUILTIN_PROFILES, get_profile
from repopilot.telemetry.tracer import ExecutionTracer
from tests._support import IMAGE, close_stale_event_loop, make_committed_repo, requires_docker

PATCH = "diff --git a/src/m.py b/src/m.py\n--- a/src/m.py\n+++ b/src/m.py\n@@ -1 +1 @@\n-x\n+y\n"


@pytest.fixture(autouse=True)
def _close_stale_event_loop() -> None:
    """The CLI calls asyncio.run(); see close_stale_event_loop for why this is needed."""
    close_stale_event_loop()


class FakeLoop:
    """Stands in for AgentLoop: records how it was built, returns a canned trace."""

    instances: ClassVar[list[FakeLoop]] = []
    final_state = AgentState.COMPLETE

    def __init__(
        self,
        config: HarnessConfig,
        repo: Path,
        issue: str,
        base_sha: str | None = None,
        **kwargs: Any,
    ) -> None:
        self.config, self.repo, self.issue, self.base_sha, self.kwargs = (
            config,
            repo,
            issue,
            base_sha,
            kwargs,
        )
        self.tracer = ExecutionTracer(
            "run42",
            str(repo),
            issue,
            "base",
            config.model.model_name,
            kwargs.get("profile_name", ""),
        )
        self.outcome = RunOutcome(steps_used=7, retries_used=1)
        FakeLoop.instances.append(self)

    async def run(self) -> ExecutionTrace:
        self.tracer.record_state_transition(AgentState.INIT, AgentState.EXPLORE, "ready")
        resolved = FakeLoop.final_state is AgentState.COMPLETE
        return self.tracer.finalize(FakeLoop.final_state, patch_diff=PATCH, resolved=resolved)


@pytest.fixture
def fake_loop(monkeypatch: pytest.MonkeyPatch) -> type[FakeLoop]:
    FakeLoop.instances = []
    FakeLoop.final_state = AgentState.COMPLETE
    monkeypatch.setattr(cli, "AgentLoop", FakeLoop)
    monkeypatch.setenv("REPOPILOT_API_KEY", "sk-test-not-real")
    return FakeLoop


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    return repo


def invoke(*args: str, **kwargs: Any) -> Any:
    return CliRunner().invoke(cli.main, list(args), catch_exceptions=False, **kwargs)


# --- Plan §15.3 ---


def test_solve_requires_repo_flag() -> None:
    result = invoke("solve", "--issue", "x")
    assert result.exit_code == 2
    assert "Missing option '--repo'" in result.output


def test_solve_requires_issue_flag(repo_dir: Path) -> None:
    result = invoke("solve", "--repo", str(repo_dir))
    assert result.exit_code == 2
    assert "Missing option '--issue'" in result.output


def test_solve_loads_config_file(fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path) -> None:
    config = tmp_path / "custom.yaml"
    config.write_text(
        "budget:\n  max_steps: 7\nmodel:\n  model_name: deepseek/deepseek-v4.1-flash\n"
    )
    out = tmp_path / "out"
    result = invoke(
        "solve",
        "--repo",
        str(repo_dir),
        "--issue",
        "bug",
        "--config",
        str(config),
        "--output-dir",
        str(out),
    )
    assert result.exit_code == 0, result.output
    loop = fake_loop.instances[0]
    assert loop.config.budget.max_steps == 7
    assert loop.config.model.model_name == "deepseek/deepseek-v4.1-flash"
    assert loop.kwargs["profile_name"] == "custom"


def test_solve_cli_model_overrides_config(
    fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    config = tmp_path / "custom.yaml"
    config.write_text("model:\n  model_name: deepseek/deepseek-v4.1-flash\n")
    result = invoke(
        "solve",
        "--repo",
        str(repo_dir),
        "--issue",
        "bug",
        "--config",
        str(config),
        "--model",
        "qwen3",
        "--output-dir",
        str(tmp_path / "out"),
    )
    assert result.exit_code == 0, result.output
    assert fake_loop.instances[0].config.model.model_name == "qwen3"


def test_inspect_trace_renders_text(trace_file: Path) -> None:
    result = invoke("inspect-trace", str(trace_file))
    assert result.exit_code == 0, result.output
    assert "Run run42 | full | qwen/qwen3-coder | final: COMPLETE | resolved: yes" in result.output
    assert "INIT -> EXPLORE (sandbox ready)" in result.output
    assert "edit_file(src/m.py)" in result.output
    assert "syntax_check: pass" in result.output
    assert "6 of 6 events shown" in result.output


def test_inspect_trace_filters_by_state(trace_file: Path) -> None:
    result = invoke("inspect-trace", str(trace_file), "--filter-state", "PATCH")
    assert result.exit_code == 0, result.output
    assert "edit_file(src/m.py)" in result.output
    assert "read_file_lines" not in result.output
    assert "INIT -> EXPLORE" not in result.output
    assert "3 of 6 events shown" in result.output


def test_inspect_trace_invalid_file(tmp_path: Path) -> None:
    missing = invoke("inspect-trace", str(tmp_path / "nope.json"))
    assert missing.exit_code == 1
    assert "Error: Trace file not found:" in missing.output
    bad = tmp_path / "bad.json"
    bad.write_text('{"hello": 1}')
    invalid = invoke("inspect-trace", str(bad))
    assert invalid.exit_code == 1
    assert "Error: Not a valid RepoPilot trace:" in invalid.output
    assert "Traceback" not in invalid.output


def test_help_shows_all_commands() -> None:
    result = invoke("--help")
    assert result.exit_code == 0
    for command in ("solve", "benchmark", "inspect-trace"):
        assert command in result.output
    solve_help = invoke("solve", "--help").output
    for option in (
        "--repo",
        "--issue",
        "--base-sha",
        "--model",
        "--config",
        "--output-dir",
        "--dry-run",
        "--verbose",
        "--profile",
        "--provider",
    ):
        assert option in solve_help


# --- solve details ---


def test_solve_writes_artifacts_and_summary(
    fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    result = invoke("solve", "--repo", str(repo_dir), "--issue", "bug", "--output-dir", str(out))
    assert result.exit_code == 0, result.output
    assert (out / "patch.diff").read_text() == PATCH
    trace = ExecutionTrace.model_validate_json((out / "trace.json").read_text())
    assert trace.run_id == "run42"
    description = (out / "pr_description.md").read_text()
    assert description.startswith("## Summary\nRepoPilot changed 1 file (`src/m.py`")
    assert "## Issue\n> bug\n" in description
    assert "pr_description.md" in result.output
    assert "Final state" in result.output and "COMPLETE" in result.output
    assert "src/m.py" in result.output  # files changed
    assert "Steps / retries" in result.output and "7 / 1" in result.output
    assert "sk-test-not-real" not in result.output
    assert "sk-test-not-real" not in (out / "trace.json").read_text()


def test_solve_failed_run_exits_1(
    fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    fake_loop.final_state = AgentState.FAILED
    result = invoke(
        "solve", "--repo", str(repo_dir), "--issue", "bug", "--output-dir", str(tmp_path / "out")
    )
    assert result.exit_code == 1
    assert (tmp_path / "out" / "trace.json").exists()  # Artifacts are still saved.


def test_solve_profile_and_provider(
    fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    result = invoke(
        "solve",
        "--repo",
        str(repo_dir),
        "--issue",
        "bug",
        "--profile",
        "baseline",
        "--provider",
        "ollama",
        "--model",
        "qwen3-coder:30b",
        "--output-dir",
        str(tmp_path / "o"),
    )
    assert result.exit_code == 0, result.output
    loop = fake_loop.instances[0]
    assert loop.config.features == BUILTIN_PROFILES["baseline"].to_feature_flags()
    assert loop.config.model.provider == "ollama"
    assert loop.config.model.base_url == "http://localhost:11434/v1"
    assert loop.kwargs["profile_name"] == "baseline"


def test_solve_reads_issue_from_file_and_stdin(
    fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    issue_file = tmp_path / "issue.md"
    issue_file.write_text("divide by zero crashes")
    invoke(
        "solve",
        "--repo",
        str(repo_dir),
        "--issue",
        str(issue_file),
        "--output-dir",
        str(tmp_path / "a"),
    )
    invoke(
        "solve",
        "--repo",
        str(repo_dir),
        "--issue",
        "-",
        "--output-dir",
        str(tmp_path / "b"),
        input="from stdin\n",
    )
    assert [loop.issue for loop in fake_loop.instances] == [
        "divide by zero crashes",
        "from stdin\n",
    ]


def test_solve_empty_issue_is_rejected(fake_loop: type[FakeLoop], repo_dir: Path) -> None:
    result = invoke("solve", "--repo", str(repo_dir), "--issue", "   ")
    assert result.exit_code == 2
    assert "the issue text is empty" in result.output


def test_solve_without_api_key_fails_early(
    monkeypatch: pytest.MonkeyPatch, fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    monkeypatch.delenv("REPOPILOT_API_KEY")
    monkeypatch.chdir(tmp_path)  # No .env here.
    result = invoke("solve", "--repo", str(repo_dir), "--issue", "bug")
    assert result.exit_code == 1
    assert "No API key for provider 'openrouter'" in result.output
    assert fake_loop.instances == []


def test_vercel_needs_its_own_key(
    monkeypatch: pytest.MonkeyPatch, fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    # REPOPILOT_API_KEY (the OpenRouter key) is set by the fixture but must not count.
    monkeypatch.delenv("AI_GATEWAY_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    result = invoke("solve", "--repo", str(repo_dir), "--issue", "bug", "--provider", "vercel")
    assert result.exit_code == 1
    assert "No API key for provider 'vercel'. Set AI_GATEWAY_API_KEY" in result.output
    (tmp_path / ".env").write_text("AI_GATEWAY_API_KEY=vck-file\n")
    result = invoke("solve", "--repo", str(repo_dir), "--issue", "bug", "--provider", "vercel")
    assert "No API key" not in result.output
    assert fake_loop.instances[-1].config.model.base_url == "https://ai-gateway.vercel.sh/v1"
    cli.os.environ.pop("AI_GATEWAY_API_KEY")  # load_dotenv_key set it directly.


def test_vercel_trial_config(configs_dir: Path) -> None:
    config = HarnessConfig.from_yaml(configs_dir / "legacy/vercel-qwen.yaml")
    assert config.budget.max_steps == 80
    assert config.budget.max_total_tokens == 1_000_000
    assert config.model.provider == "vercel"
    assert config.model.model_name == "alibaba/qwen3-coder-next"


def test_solve_verbose_prints_events(
    fake_loop: type[FakeLoop], repo_dir: Path, tmp_path: Path
) -> None:
    result = invoke(
        "solve",
        "--repo",
        str(repo_dir),
        "--issue",
        "bug",
        "-v",
        "--output-dir",
        str(tmp_path / "o"),
    )
    assert "state_transition: INIT -> EXPLORE (ready)" in result.output


def test_benchmark_requires_existing_tasks_file() -> None:
    # The benchmark itself is tested in tests/test_benchmark.py.
    result = invoke("benchmark", "--tasks", "no_such_tasks.json", "--profile", "full")
    assert result.exit_code == 2
    assert "does not exist" in result.output


def test_inspect_trace_html(trace_file: Path) -> None:
    result = invoke("inspect-trace", str(trace_file), "--format", "html", "--filter-state", "PATCH")
    assert result.exit_code == 0, result.output
    assert result.output.startswith("<!DOCTYPE html>")
    assert "Timeline (3 of 6 events)" in result.output
    assert "edit_file(src/m.py)" in result.output


# --- inspect-trace details ---


@pytest.fixture
def trace_file(tmp_path: Path) -> Path:
    t0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)

    def at(seconds: float, **kwargs: Any) -> TraceEvent:
        return TraceEvent(timestamp=t0 + timedelta(seconds=seconds), **kwargs)

    trace = ExecutionTrace(
        run_id="run42",
        repo="repo",
        issue="bug",
        base_sha="abc",
        model="qwen/qwen3-coder",
        harness_config="full",
        final_state=AgentState.COMPLETE,
        resolved=True,
        total_tokens=1234,
        events=[
            at(
                0,
                event_type="state_transition",
                state=AgentState.EXPLORE,
                data={"from_state": "INIT", "to_state": "EXPLORE", "reason": "sandbox ready"},
            ),
            at(
                1.5,
                event_type="tool_call",
                state=AgentState.EXPLORE,
                data={"tool_name": "read_file_lines", "arguments": {"path": "src/m.py"}},
            ),
            at(
                2,
                event_type="llm_call",
                state=AgentState.EXPLORE,
                tokens_prompt=1000,
                tokens_completion=50,
            ),
            at(
                10,
                event_type="tool_call",
                state=AgentState.PATCH,
                data={"tool_name": "edit_file", "arguments": {"path": "src/m.py"}},
            ),
            at(
                11,
                event_type="tool_result",
                state=AgentState.PATCH,
                data={
                    "tool_name": "edit_file",
                    "success": True,
                    "output": "Edited src/m.py",
                    "error": "",
                    "governance_blocked": False,
                },
            ),
            at(
                12,
                event_type="hook_result",
                state=AgentState.PATCH,
                data={"hook_name": "syntax_check", "passed": True, "output": "OK"},
            ),
        ],
    )
    path = tmp_path / "trace.json"
    path.write_text(trace.model_dump_json(indent=2))
    return path


def test_inspect_trace_filters_by_tool_and_time(trace_file: Path) -> None:
    by_tool = invoke("inspect-trace", str(trace_file), "--filter-tool", "edit_file").output
    assert "2 of 6 events shown" in by_tool
    by_time = invoke("inspect-trace", str(trace_file), "--since", "1", "--until", "10").output
    assert "3 of 6 events shown" in by_time
    assert "+1.50s" in by_time


def test_inspect_trace_json_format(trace_file: Path) -> None:
    result = invoke(
        "inspect-trace", str(trace_file), "--format", "json", "--filter-state", "explore"
    )
    data = json.loads(result.output)
    assert data["run_id"] == "run42"
    assert [e["event_type"] for e in data["events"]] == [
        "state_transition",
        "tool_call",
        "llm_call",
    ]


# --- Helpers ---


def test_build_config_defaults_and_unknown_profile_file(tmp_path: Path) -> None:
    config, name = cli.build_config()
    assert (config, name) == (HarnessConfig(), "full")
    profiles = tmp_path / "p.yaml"
    profiles.write_text("profiles:\n  only:\n    description: x\n")
    assert get_profile("only", profiles).to_feature_flags() == FeatureFlags()
    with pytest.raises(KeyError, match="Known profiles: only"):
        get_profile("full", profiles)


def test_builtin_profiles_match_yaml(configs_dir: Path) -> None:
    assert load_ablation_profiles(configs_dir / "legacy/ablation-profiles.yaml") == BUILTIN_PROFILES


def test_load_dotenv_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REPOPILOT_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("OTHER=1\nREPOPILOT_API_KEY='sk-from-file'\n")
    assert cli.load_dotenv_key(env) is True
    assert cli.os.environ["REPOPILOT_API_KEY"] == "sk-from-file"
    monkeypatch.setenv("REPOPILOT_API_KEY", "sk-from-env")
    assert cli.load_dotenv_key(env) is True
    assert cli.os.environ["REPOPILOT_API_KEY"] == "sk-from-env"  # Environment wins.
    monkeypatch.delenv("REPOPILOT_API_KEY")
    assert cli.load_dotenv_key(tmp_path / "missing.env") is False


def test_explicit_config_detection(tmp_path: Path, configs_dir: Path) -> None:
    # The shipped legacy/defaults.yaml spells out the default test command; that must
    # not count as an explicit choice that switches off discovery.
    shipped = HarnessConfig.from_yaml(configs_dir / "legacy/defaults.yaml")
    loop = AgentLoop(shipped, tmp_path, "i", llm=object(), sandbox=object())  # type: ignore[arg-type]
    assert "test_command" in shipped.model_fields_set
    assert loop._is_explicit("test_command") is False
    custom = HarnessConfig(test_command="./tests/runtests.py")
    loop = AgentLoop(custom, tmp_path, "i", llm=object(), sandbox=object())  # type: ignore[arg-type]
    assert loop._is_explicit("test_command") is True


# --- Real sandbox dry run ---


@pytest.mark.integration
@requires_docker
def test_solve_dry_run_real_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_committed_repo(
        tmp_path / "calc",
        {
            "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src"]\n',
            "src/calc/__init__.py": "",
            "src/calc/ops.py": "def divide(a, b):\n    return a / b\n",
            "tests/test_ops.py": (
                "from calc.ops import divide\n\n\ndef test_d():\n    assert divide(4, 2) == 2\n"
            ),
        },
    )
    config = tmp_path / "c.yaml"
    config.write_text(f"sandbox:\n  docker_image: {IMAGE}\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("REPOPILOT_API_KEY", raising=False)
    result = invoke(
        "solve", "--repo", str(repo), "--issue", "bug", "--config", str(config), "--dry-run"
    )
    assert result.exit_code == 0, result.output
    assert "Dry run: setup only" in result.output
    assert "python -m pytest" in result.output
    # Border characters depend on the console (| or │), so match around them.
    assert re.search(r"Protected paths\s+\S\s+3\s", result.output)  # tests/, test_ops, pyproject
    assert re.search(r"Repo map\s+\S\s+3 files,", result.output)
    assert "exit 0, already failing: none" in result.output
    assert "MISSING" in result.output  # No key needed for a dry run, but it's reported.
    assert not (tmp_path / "repopilot_runs").exists()  # Nothing written.


def test_inspect_trace_writes_output_file(trace_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "report" / "trace.html"
    result = invoke("inspect-trace", str(trace_file), "--format", "html", "-o", str(out))
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"Wrote {out}"
    assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
