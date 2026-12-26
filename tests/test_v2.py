from pathlib import Path

import pytest

from repopilot.models import AgentState, HarnessConfig
from repopilot.telemetry.storage import manifest, safe
from repopilot.telemetry.tracer import ExecutionTracer


def test_cli_literal_pytest_ids():
    from repopilot.cli import _console, _key_value_table

    console = _console()
    table = _key_value_table()
    node = "tests/test.py::test_route[/--/]"
    table.add_row("Baseline tests", node)
    with console.capture() as capture:
        console.print(table)
    assert node in capture.get()


def test_revision(tmp_path):
    cfg = HarnessConfig(harness_revision="v2")
    with pytest.raises(ValueError):
        cfg.validate_revision("baseline")
    tr = ExecutionTracer("run", ".", "password=foo", "sha", "mock", "full")
    d = tmp_path / "run"
    tr.configure_v2(manifest(cfg, "full"), d)
    tr.record_event("probe", data={"command": "Bearer abc", "password": "foo"})
    trace = tr.finalize(AgentState.FAILED)
    assert trace.schema_version == 2 and trace.manifest["source"]
    for secret in ("foo", "abc"):
        assert secret not in (d / "partial.jsonl").read_text()
    assert "foo" not in trace.issue
    with pytest.raises(FileExistsError):
        tr.configure_v2({}, d)
    assert safe("https://user:pass@example.org") == "https://example.org"


def test_artifact_integrity(tmp_path):
    from repopilot.telemetry.reporter import ReportGenerator
    from repopilot.telemetry.storage import digest

    tr = ExecutionTracer("id", ".", "issue", "base", "mock", "full")
    folder = tmp_path / "run"
    tr.configure_v2({}, folder)
    tr.record_initial_llm_request(
        "https://example.org/path",
        {"messages": [{"content": "Authorization: Basic abcdef"}], "tools": []},
    )
    tr.checkpoint("patch")
    tr.verdict("budget_exhausted", "passed", digest("patch"))
    trace = tr.finalize(AgentState.FAILED, "patch")
    assert trace.manifest["redacted"]
    assert "abcdef" not in trace.model_dump_json()
    assert safe(("a", "b")) == ("a", "b")
    assert (folder / "checkpoint.diff").read_bytes() == b"patch"
    with pytest.raises(ValueError):
        ReportGenerator().save_artifacts(folder, "changed", "", trace)
    ReportGenerator().save_artifacts(folder, "patch", "", trace)
    assert not (folder / "checkpoint.diff").exists()
    assert (folder / "patch.diff").read_bytes() == b"patch"


def test_metrics_and_scores(tmp_path):
    import json

    from repopilot.benchmark import AblationRunner, TaskResult, apply_harness_report, phase_metrics

    tr = ExecutionTracer("id", ".", "issue", "base", "mock", "full")
    tr.record_llm_call(20, 30, 40, AgentState.PATCH)
    tr.record_event("checkpoint", data={"hash": "patch"})
    tr.record_event("example", data={"confirmed": True})
    tr.record_event("governance_block", data={"tool_name": "run_command"})
    m = phase_metrics(tr.finalize(AgentState.FAILED))
    assert m["first_edit_step"] == m["first_symptom_step"] == 1
    assert m["blocked_shell"] == 1 and m["phase_usage"]["PATCH"]["tokens"] == 50
    tasks = tmp_path / "tasks.jsonl"
    tasks.write_text(
        json.dumps(dict(instance_id="a", base_commit="base", repo="a/b", problem_statement="issue"))
    )
    cfg = HarnessConfig(harness_revision="v2")
    runner = AblationRunner(tasks, "full", "test", tmp_path, base_config=cfg)
    second = AblationRunner(tasks, "full", "test", tmp_path, base_config=cfg)
    assert runner.output_dir != second.output_dir
    from repopilot.telemetry.storage import digest

    patch = "line1\nline2\n"
    folder = runner.output_dir / "a"
    folder.mkdir(parents=True)
    (folder / "patch.diff").write_bytes(patch.encode())
    with pytest.raises(ValueError):
        runner.write_predictions({"a": patch}, authorized={"a": "wrong"})
    path = runner.write_predictions({"a": patch}, authorized={"a": digest(patch)})
    assert json.loads(path.read_text())["model_patch"] == "line1\nline2\n"
    path.write_text(json.dumps(dict(instance_id="a", model_patch="tampered")))
    with pytest.raises(ValueError):
        runner.verify_predictions({"a": patch}, {"a": digest(patch)})
    results = runner.aggregate_results(
        [
            TaskResult(task_id="a"),
            TaskResult(task_id="b"),
            TaskResult(task_id="c", agent_verified=True),
        ]
    )
    graded = apply_harness_report(
        results, dict(resolved_ids=[], error_ids=["a"], empty_patch_ids=["b"])
    )
    assert [r.scoring_status for r in graded.results] == [
        "evaluator_error",
        "skipped_empty",
        "missing_result",
    ]
    assert not graded.evaluated and graded.results[2].resolved is None
    assert "full (v2)" in runner.save_report(graded)["summary"].read_text()


@pytest.mark.parametrize(
    "value",
    [
        "DATABASE_URL=postgresql://demo:CANARY@example.invalid/demo",
        "redis%3A%2F%2Fuser%3ACANARY%40example.invalid",
        "MY_PASSWORD='CANARY contains spaces'",
        "Authorization: Basic CANARY",
        "foo\nCookie: sid=CANARY",
        "-----BEGIN PRIVATE KEY-----\nCANARY\n-----END PRIVATE KEY-----",
    ],
)
def test_secret_boundaries(tmp_path, value):
    from repopilot.models import Message
    from repopilot.orchestrator.agent_loop import AgentLoop
    from repopilot.telemetry.reporter import ReportGenerator
    from tests._support import ScriptedLLM

    loop = AgentLoop(HarnessConfig(harness_revision="v2"), None, value, llm=ScriptedLLM([]))
    loop.available_tools = lambda: []
    loop.history = [Message(role="tool", content=value)]
    assert "CANARY" not in str(loop.build_messages())
    d = tmp_path / "run"
    t = loop.tracer
    t.configure_v2({"nested": {"WORKER_TOKEN": "CANARY"}}, d)
    t.record_event("probe", data={"output": value})
    assert "CANARY" not in (d / "partial.jsonl").read_text()
    with pytest.raises(ValueError):
        t.checkpoint(value)
    trace = t.finalize(AgentState.FAILED)
    assert trace.events[-1].data["redacted"]
    ReportGenerator().save_artifacts(d, "", value, trace)
    for p in d.iterdir():
        assert "CANARY" not in p.read_text()


def test_hidden_evaluator_material_excluded():
    from repopilot.benchmark import parse_eval_script

    script = "export LANG=C\ngit apply - <<'EOF'\n+export TOP=HIDDEN_CANARY\nEOF\n"
    assert "HIDDEN_CANARY" not in str(parse_eval_script(script))


def test_checkpoint_report():
    from repopilot.telemetry.reporter import run_facts

    tr = ExecutionTracer("id", ".", "issue", "base", "m", "full")
    tr.configure_v2({})
    tr.record_event(
        "verification", data={"candidate": "A", "verdict": "symptom_failed", "lint": {"a": True}}
    )
    tr.record_event(
        "verification", data={"candidate": "B", "verdict": "regression", "lint": {"b": False}}
    )
    tr.record_event("checkpoint_selected", data={"hash": "A"})
    tr.verdict("budget_exhausted", "symptom_failed", "A")
    facts = run_facts(tr.finalize(AgentState.FAILED))
    assert facts["verification"]["candidate"] == "A" and facts["lint"]


def test_duplicate_tasks(tmp_path):
    import json

    from repopilot.benchmark import load_tasks

    tasks = tmp_path / "tasks.jsonl"
    tasks.write_text(
        (
            json.dumps(dict(instance_id="a", base_commit="b", repo="a/b", problem_statement="p"))
            + "\n"
        )
        * 2
    )
    with pytest.raises(ValueError, match="Duplicate"):
        load_tasks(tasks)


def test_partial_and_conflicting_scores(tmp_path):
    from repopilot.benchmark import (
        AblationRunner,
        TaskResult,
        apply_harness_report,
        paired_outcomes,
    )

    runner = AblationRunner(
        Path("benchmarks/tasks/flask_4045.jsonl"),
        "full",
        "m",
        tmp_path,
        base_config=HarnessConfig(harness_revision="v2"),
    )
    results = runner.aggregate_results(
        [TaskResult(task_id=i, agent_verified=True) for i in "abcde"]
        + [TaskResult(task_id="f", launched=False)]
    )
    report = dict(
        resolved_ids=["a", "b"],
        unresolved_ids=["b", "c"],
        infra_failure_ids=["d"],
        details={"c": {"resolved": True, "tests_status": {"failed": ["test"]}}},
    )
    scored = apply_harness_report(results, report)
    assert [r.scoring_status for r in scored.results] == [
        "graded_pass",
        "contradictory",
        "graded_failure",
        "infrastructure_failure",
        "missing_result",
        "not_launched",
    ]
    assert scored.graded_count == 2 and scored.resolve_rate == 0.5 and not scored.evaluated
    assert scored.results[2].disagreement and scored.results[2].scorer_evidence["detail_conflict"]
    pairs = paired_outcomes(scored, scored)
    assert pairs["both"] == pairs["neither"] == 1 and pairs["excluded"] == list("bdef")


async def test_provider_pause(tmp_path):
    import json

    from repopilot.benchmark import AblationRunner, TaskResult, apply_harness_report

    path = tmp_path / "t.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(dict(instance_id=i, repo="a/b", base_commit="x", problem_statement="p"))
            for i in "ab"
        )
    )
    runner = AblationRunner(
        path, "full", "m", tmp_path, base_config=HarnessConfig(harness_revision="v2")
    )

    async def interrupted(task):
        return TaskResult(task_id=task.instance_id, error="provider_interrupted: HTTP 402"), ""

    runner._run_task = interrupted
    results = apply_harness_report(await runner.run_all(), {})
    assert not runner.predictions_path.read_bytes()
    assert (
        results.launched_count == results.interrupted_count == 1 and results.empty_patch_count == 0
    )
    assert [r.scoring_status for r in results.results] == ["provider_interrupted", "not_launched"]
    assert not results.evaluated and all(r.resolved is None for r in results.results)


def test_partial_and_journal_cap(tmp_path, monkeypatch):
    from repopilot.cli import load_trace
    from repopilot.telemetry import storage

    monkeypatch.setattr(storage, "JOURNAL_LIMIT", 1200)
    t = ExecutionTracer("id", ".", "issue", "base", "mock", "full")
    folder = tmp_path / "attempt"
    t.configure_v2({}, folder)
    t.checkpoint("safe")
    for i in range(12):
        t.record_event("probe", data={"index": i, "output": "x" * 90})
    path = folder / "partial.jsonl"
    assert path.stat().st_size <= 1200 and path.read_text().count("journal_full") == 1
    with path.open("ab") as fh:
        fh.write(b'{"event_type":')
    trace = load_trace(path)
    assert trace.manifest["truncated"] and trace.manifest["checkpoint_sha256"] == storage.digest(
        "safe"
    )
    assert not trace.resolved and trace.stop_reason == "incomplete_attempt"


def test_contradictory_inputs(tmp_path):
    import click

    from repopilot.cli import build_config

    cfg = tmp_path / "bad.yaml"
    cfg.write_text("harness_revision: v2\nfeatures:\n  enable_reproduction_gate: false\n")
    for choice in (None, "full"):
        with pytest.raises(click.ClickException):
            build_config(cfg, profile=choice)


def test_literal_credentials(tmp_path):
    from repopilot.orchestrator.agent_loop import AgentLoop
    from tests._support import ScriptedLLM

    cfg = HarnessConfig(
        harness_revision="v2",
        model={"api_key": "DUMMY_TEST_CREDENTIAL"},
        sandbox={"shell_init": "export WORKER_TOKEN='DUMMY_SECRET_456'"},
    )
    loop = AgentLoop(cfg, None, "DUMMY_TEST_CREDENTIAL", llm=ScriptedLLM([]))
    tracer = loop.tracer
    tracer.configure_v2({}, tmp_path / "test")
    tracer.record_event("probe", data={"output": "Echo DUMMY_SECRET_456"})
    assert "DUMMY" not in tracer.finalize(AgentState.FAILED).model_dump_json()
    with pytest.raises(ValueError):
        tracer.checkpoint("DUMMY_SECRET_456")


def test_no_phantom_launched_costs(tmp_path):
    from repopilot.benchmark import AblationRunner, TaskResult

    runner = AblationRunner(
        Path("benchmarks/tasks/flask_4045.jsonl"),
        "full",
        "m",
        tmp_path,
        base_config=HarnessConfig(harness_revision="v2"),
    )
    group = runner.aggregate_results(
        [
            TaskResult(task_id="a", total_tokens=50, agent_verified=True),
            TaskResult(task_id="b", launched=False),
        ]
    )
    assert group.avg_tokens == 50 and group.agent_verified_rate == 1.0
    assert "b" not in runner.evaluation_command("run", submitted_ids=["a"])
