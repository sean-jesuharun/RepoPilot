"""Tests for repopilot.benchmark (Module 15).

``fixtures/swebench_lite_sample.jsonl`` holds three real SWE-bench Lite rows (django,
sympy, requests) trimmed to the fields RepoPilot uses. The agent loop and the
SWE-bench harness are replaced with fakes here; nothing is pulled or run in Docker.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import repopilot.cli as cli
from repopilot.benchmark import (
    AblationRunner,
    BenchmarkResults,
    TaskResult,
    apply_harness_report,
    load_tasks,
    parse_eval_script,
    render_comparison,
    task_config,
)
from repopilot.models import AgentState, ExecutionTrace, HarnessConfig, TraceEvent
from repopilot.profiles import BUILTIN_PROFILES
from tests._support import close_stale_event_loop

SAMPLE = Path(__file__).parent / "fixtures" / "swebench_lite_sample.jsonl"
IDS = ["django__django-10914", "sympy__sympy-11400", "psf__requests-1963"]
ACTIVATE = "source /opt/miniconda3/bin/activate\nconda activate testbed"


@pytest.fixture(autouse=True)
def _close_stale_event_loop() -> None:
    close_stale_event_loop()


# --- Plan §18.2 ---


def test_ablation_runner_loads_tasks(tmp_path: Path) -> None:
    runner = AblationRunner(SAMPLE, "full", "qwen/qwen3-coder", tmp_path)
    assert [t.instance_id for t in runner.tasks] == IDS
    django = runner.tasks[0]
    assert django.repo == "django/django"
    assert django.base_commit == "e7fd69d051eaa67cb17f172a39b57253e9cb831a"
    assert django.image_name == "swebench/sweb.eval.x86_64.django_1776_django-10914:latest"
    assert django.FAIL_TO_PASS == [
        "test_override_file_upload_permissions (test_utils.tests.OverrideSettingsTests)"
    ]


def test_ablation_runner_applies_profile() -> None:
    task = load_tasks(SAMPLE)[0]
    baseline = task_config(HarnessConfig(), task, "baseline", None)
    full = task_config(HarnessConfig(), task, "full", None)
    assert baseline.features == BUILTIN_PROFILES["baseline"].to_feature_flags()
    assert not any(baseline.features.model_dump().values())
    assert all(full.features.model_dump().values())


def test_aggregate_results_computes_rates(tmp_path: Path) -> None:
    runner = AblationRunner(SAMPLE, "full", "m", tmp_path)
    results = [
        TaskResult(
            task_id=f"t{i}",
            resolved=i < 2,
            agent_verified=i < 3,
            total_tokens=1000 * i,
            total_steps=10,
            duration_seconds=20.0,
            error=err,
            patch_empty=i == 4,
            governance_violations=1 if i == 0 else 0,
            governance_blocks=2,
        )
        for i, err in enumerate(["", "", "stagnation: x", "budget_exhausted: y", ""])
    ]
    agg = runner.aggregate_results(results)
    assert (agg.total_tasks, agg.resolved, agg.resolve_rate) == (5, 2, 0.4)
    assert (agg.agent_verified, agg.agent_verified_rate) == (3, 0.6)
    assert agg.evaluated is True
    assert (agg.avg_tokens, agg.avg_steps, agg.avg_duration) == (2000.0, 10.0, 20.0)
    assert (agg.governance_violations, agg.governance_blocks) == (1, 10)
    assert (agg.stagnation_count, agg.budget_exhaustion_count, agg.empty_patch_count) == (1, 1, 1)


def test_save_report_creates_file(tmp_path: Path) -> None:
    runner = AblationRunner(SAMPLE, "governance", "m", tmp_path)
    agg = runner.aggregate_results([TaskResult(task_id="t", agent_verified=True)])
    paths = runner.save_report(agg)
    assert paths["results"] == tmp_path / "governance" / "results.json"
    assert BenchmarkResults.model_validate_json(paths["results"].read_text()) == agg
    summary = paths["summary"].read_text(encoding="utf-8")
    assert "| governance | 1 | not evaluated | 1 (100%) |" in summary


# --- Task loading ---


def test_load_tasks_formats_and_filters(tmp_path: Path) -> None:
    rows = [json.loads(line) for line in SAMPLE.read_text(encoding="utf-8").splitlines()]
    (tmp_path / "array.json").write_text(json.dumps(rows))
    (tmp_path / "hf.json").write_text(json.dumps({"rows": [{"row_idx": 0, "row": rows[1]}]}))
    assert [t.instance_id for t in load_tasks(tmp_path / "array.json")] == IDS
    assert [t.instance_id for t in load_tasks(tmp_path / "hf.json")] == [IDS[1]]
    with pytest.raises(ValueError, match="Duplicate task ID"):
        load_tasks(tmp_path)  # array.json + hf.json overlap
    assert [t.instance_id for t in load_tasks(SAMPLE, instance_ids=[IDS[2], IDS[0]])] == [
        IDS[0],
        IDS[2],
    ]
    assert len(load_tasks(SAMPLE, limit=2)) == 2
    with pytest.raises(ValueError, match=r"Instances not found.*nope__nope-1"):
        load_tasks(SAMPLE, instance_ids=["nope__nope-1"])
    (tmp_path / "bad.jsonl").write_text("{not json\n")
    with pytest.raises(ValueError, match="Cannot read tasks"):
        load_tasks(tmp_path / "bad.jsonl")


def test_image_name_derived_when_missing() -> None:
    task = load_tasks(SAMPLE)[2].model_copy(update={"image": None})
    assert task.image_name == "swebench/sweb.eval.x86_64.psf_1776_requests-1963:latest"


# --- eval_script parsing (real rows) ---


def test_parse_eval_script_django() -> None:
    spec = parse_eval_script(load_tasks(SAMPLE)[0].eval_script)
    assert spec.test_command == (
        "./tests/runtests.py --verbosity 2 --settings=test_sqlite --parallel 1 test_utils.tests"
    )
    assert spec.shell_init == (
        f"{ACTIVATE}\nexport LANG=en_US.UTF-8\nexport LANGUAGE=en_US:en\nexport LC_ALL=en_US.UTF-8"
    )
    assert spec.root_setup == ["sed -i '/en_US.UTF-8/s/^# //g' /etc/locale.gen && locale-gen"]


def test_parse_eval_script_sympy_and_requests() -> None:
    sympy, requests = load_tasks(SAMPLE)[1:]
    spec = parse_eval_script(sympy.eval_script)
    assert spec.test_command == (
        "PYTHONWARNINGS='ignore::UserWarning,ignore::SyntaxWarning' bin/test -C --verbose "
        "sympy/printing/tests/test_ccode.py"
    )
    assert spec.shell_init == ACTIVATE
    assert spec.root_setup == []
    assert parse_eval_script(requests.eval_script).test_command == "pytest -rA test_requests.py"


def test_parse_eval_script_never_leaks_the_hidden_tests() -> None:
    for task in load_tasks(SAMPLE):
        spec = parse_eval_script(task.eval_script)
        joined = "\n".join([spec.test_command or "", spec.shell_init, *spec.root_setup])
        assert "git apply" not in joined
        assert "EOF_" not in joined
        assert "diff --git" not in joined


def test_parse_eval_script_missing() -> None:
    assert parse_eval_script(None).test_command is None


def test_task_config() -> None:
    task = load_tasks(SAMPLE)[1]
    base = HarnessConfig()
    config = task_config(base, task, "full", "deepseek/deepseek-v4.1-flash")
    assert config.sandbox.docker_image == "swebench/sweb.eval.x86_64.sympy_1776_sympy-11400:latest"
    assert config.sandbox.workspace_dir == "/testbed"
    assert config.sandbox.shell_init == ACTIVATE
    assert config.test_command.endswith("bin/test -C --verbose sympy/printing/tests/test_ccode.py")
    assert config.model.model_name == "deepseek/deepseek-v4.1-flash"
    assert config.budget == base.budget


# --- Running with a fake agent loop ---


class FakeLoop:
    """Records how it was built; returns a canned trace per instance."""

    calls: list[dict[str, Any]] = []  # noqa: RUF012 - shared test log

    def __init__(
        self, config: HarnessConfig, repo: Path | None, issue: str, base_sha: str, **kwargs: Any
    ) -> None:
        self.args = {"config": config, "repo": repo, "issue": issue, "base_sha": base_sha, **kwargs}
        FakeLoop.calls.append(self.args)
        self.outcome = type("O", (), {"failure_reason": ""})()

    async def run(self) -> ExecutionTrace:
        sympy = "sympy" in self.args["config"].sandbox.docker_image
        if "requests" in self.args["config"].sandbox.docker_image:
            raise RuntimeError("image pull failed")
        events = [
            TraceEvent(event_type="llm_call", tokens_prompt=900, tokens_completion=100),
            TraceEvent(event_type="governance_audit", data={"tampered": [], "enforced": True}),
        ]
        if sympy:
            self.outcome.failure_reason = "stagnation: same error twice"
        return ExecutionTrace(
            run_id="r",
            repo="",
            issue=self.args["issue"],
            base_sha=self.args["base_sha"],
            model="m",
            harness_config=self.args["profile_name"],
            events=events,
            final_state=AgentState.FAILED if sympy else AgentState.COMPLETE,
            resolved=not sympy,
            total_tokens=1000,
            total_duration_ms=12_000,
            patch_diff="" if sympy else "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n",
        )


@pytest.fixture
def fake_runner(tmp_path: Path) -> AblationRunner:
    FakeLoop.calls = []
    return AblationRunner(
        SAMPLE, "full", "qwen/qwen3-coder", tmp_path, loop_factory=FakeLoop, max_workers=2
    )


async def test_run_all_writes_predictions_and_artifacts(fake_runner: AblationRunner) -> None:
    results = await fake_runner.run_all()
    out = fake_runner.output_dir
    lines = [json.loads(line) for line in (out / "predictions.jsonl").read_text().splitlines()]
    assert [p["instance_id"] for p in lines] == IDS
    assert {p["model_name_or_path"] for p in lines} == {"repopilot-full__qwen/qwen3-coder"}
    assert lines[0]["model_patch"].startswith("diff --git")
    assert lines[1]["model_patch"] == "" and lines[2]["model_patch"] == ""
    for name in ("patch.diff", "pr_description.md", "trace.json"):
        assert (out / IDS[0] / name).is_file()
    assert not (out / IDS[2]).exists()  # The failed task produced no artifacts.

    by_id = {r.task_id: r for r in results.results}
    assert by_id[IDS[0]].agent_verified is True and by_id[IDS[0]].resolved is None
    assert by_id[IDS[0]].total_steps == 1 and by_id[IDS[0]].duration_seconds == 12.0
    assert by_id[IDS[1]].error.startswith("stagnation")
    assert by_id[IDS[2]].error == "RuntimeError: image pull failed"
    assert by_id[IDS[2]].final_state is AgentState.FAILED
    assert (results.evaluated, results.stagnation_count, results.empty_patch_count) == (False, 1, 2)


async def test_run_single_passes_task_settings(fake_runner: AblationRunner) -> None:
    await fake_runner.run_single(fake_runner.tasks[0])
    (call,) = FakeLoop.calls
    assert call["repo"] is None  # The repo is already in the image at /testbed.
    assert call["base_sha"] == "e7fd69d051eaa67cb17f172a39b57253e9cb831a"
    assert call["profile_name"] == "full"
    assert call["setup_commands"] == [
        "sed -i '/en_US.UTF-8/s/^# //g' /etc/locale.gen && locale-gen"
    ]
    assert call["issue"].startswith(load_tasks(SAMPLE)[0].problem_statement[:40])


# --- Official evaluation ---


def test_evaluation_command_docker_and_local(fake_runner: AblationRunner) -> None:
    docker = fake_runner.evaluation_command("run1")
    assert docker[:3] == ["docker", "run", "--rm"]
    assert "/var/run/docker.sock:/var/run/docker.sock" in docker
    assert f"{fake_runner.output_dir.resolve()}:/work" in docker
    image = docker.index("repopilot-swebench-scorer:5.0.2")
    assert docker[image + 1 : image + 4] == ["python", "-m", "swebench.harness.run_evaluation"]
    assert docker[docker.index("--predictions_path") + 1] == "/work/predictions.jsonl"
    assert docker[docker.index("--dataset_name") + 1] == "SWE-bench/SWE-bench_Lite"
    assert docker[docker.index("--run_id") + 1] == "run1"
    assert docker[docker.index("--max_workers") + 1] == "2"
    assert docker[-3:] == IDS
    local = fake_runner.evaluation_command("run1", scorer="local")
    assert local[1:3] == ["-m", "swebench.harness.run_evaluation"]
    assert local[local.index("--predictions_path") + 1].endswith("predictions.jsonl")


class FakeDocker:
    """Plays the harness and the docker CLI; records every command."""

    def __init__(self, report_layout: str | None = "5.0.2", exit_code: int = 0) -> None:
        self.layout = report_layout
        self.exit_code = exit_code
        self.commands: list[list[str]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(cmd)
        if cmd[:2] == ["docker", "ps"]:
            return subprocess.CompletedProcess(cmd, 0, "leftover123\n", "")
        if cmd[:2] == ["docker", "rm"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        run_id = cmd[cmd.index("--run_id") + 1]
        report = {"resolved_ids": [IDS[0]], "empty_patch_ids": [IDS[1], IDS[2]]}
        cwd = Path(kwargs["cwd"])
        if self.layout == "5.0.2":  # Seen when running swebench 5.0.2.
            (cwd / f"repopilot-full__qwen__qwen3-coder.{run_id}.json").write_text(
                json.dumps(report)
            )
        elif self.layout == "main":  # The GitHub source's layout.
            path = cwd / "logs" / "evaluation" / run_id / "results.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(report))
        return subprocess.CompletedProcess(cmd, self.exit_code, "harness output", "")


@pytest.mark.parametrize("layout", ["5.0.2", "main"])
async def test_evaluate_reads_harness_report(fake_runner: AblationRunner, layout: str) -> None:
    results = await fake_runner.run_all()
    docker = FakeDocker(layout)
    scored = fake_runner.evaluate(results, "run1", runner=docker)
    assert scored.evaluated is True
    assert (scored.resolved, scored.resolve_rate) == (1, round(1 / 3, 4))
    assert [r.resolved for r in scored.results] == [True, False, False]
    assert "harness output" in (fake_runner.output_dir / "evaluation.log").read_text()
    # The container the harness leaves behind for this run is removed.
    assert ["docker", "ps", "-aq", "--filter", "name=sweb.eval.*.run1$"] in docker.commands
    assert docker.commands[-1] == ["docker", "rm", "-f", "leftover123"]


async def test_evaluate_failure_is_reported(fake_runner: AblationRunner) -> None:
    results = await fake_runner.run_all()
    docker = FakeDocker(report_layout=None, exit_code=1)
    with pytest.raises(RuntimeError, match=r"SWE-bench evaluation failed \(exit 1\)"):
        fake_runner.evaluate(results, "run2", runner=docker)
    assert "harness output" in (fake_runner.output_dir / "evaluation.log").read_text()
    assert docker.commands[-1][:3] == ["docker", "rm", "-f"]  # Cleanup still ran.


def test_apply_harness_report_and_comparison() -> None:
    base = BenchmarkResults(
        profile="baseline",
        model="m",
        total_tasks=2,
        evaluated=False,
        resolved=0,
        resolve_rate=0.0,
        agent_verified=1,
        agent_verified_rate=0.5,
        avg_tokens=1500,
        avg_steps=12,
        avg_duration=30,
        governance_violations=1,
        governance_blocks=0,
        stagnation_count=0,
        budget_exhaustion_count=1,
        empty_patch_count=0,
        results=[TaskResult(task_id="a"), TaskResult(task_id="b")],
    )
    scored = apply_harness_report(base, {"resolved_ids": ["b"]})
    assert [r.resolved for r in scored.results] == [False, True]
    table = render_comparison([base, scored.model_copy(update={"profile": "full"})])
    assert (
        "| baseline | 2 | not evaluated | 1 (50%) | 1 | 0 | 0 | 1 | 0 | 1,500 | 12.0 | 30.0 |"
        in table
    )
    assert "| full | 2 | 1 (50%) |" in table


# --- CLI ---


def test_cli_benchmark_runs_profile(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("REPOPILOT_API_KEY", "sk-test-not-real")
    FakeLoop.calls = []
    original = cli.AblationRunner
    monkeypatch.setattr(
        cli, "AblationRunner", lambda *a, **kw: original(*a, **kw, loop_factory=FakeLoop)
    )
    result = CliRunner().invoke(
        cli.main,
        [
            "benchmark",
            "--tasks",
            str(SAMPLE),
            "--profile",
            "baseline",
            "--instance-ids",
            IDS[0],
            "--output-dir",
            str(tmp_path),
        ],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    assert "Running 1 task(s) with profile 'baseline'" in result.output
    assert "| baseline | 1 | not evaluated |" in result.output
    assert "rerun with --evaluate" in result.output
    assert (tmp_path / "baseline" / "results.json").is_file()
    assert FakeLoop.calls[0]["config"].features == BUILTIN_PROFILES["baseline"].to_feature_flags()


def test_cli_benchmark_unknown_instance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("REPOPILOT_API_KEY", "sk-test-not-real")
    result = CliRunner().invoke(
        cli.main,
        [
            "benchmark",
            "--tasks",
            str(SAMPLE),
            "--profile",
            "full",
            "--instance-ids",
            "x__y-1",
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 1
    assert "Instances not found" in result.output


def test_compare_script(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "run_ablation", Path(__file__).parents[1] / "benchmarks" / "run_ablation.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    runner = AblationRunner(SAMPLE, "full", "m", tmp_path)
    paths = runner.save_report(runner.aggregate_results([TaskResult(task_id="t")]))
    assert "| full | 1 | not evaluated |" in module.compare([str(paths["results"])])
