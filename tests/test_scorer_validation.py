from pathlib import Path

import pytest

from repopilot.benchmark import AblationRunner, TaskResult, apply_harness_report
from repopilot.models import HarnessConfig


@pytest.fixture
def results(tmp_path):
    runner = AblationRunner(
        Path("benchmarks/tasks/flask_4045.jsonl"),
        "full",
        "m",
        tmp_path,
        base_config=HarnessConfig(harness_revision="v2"),
    )
    return runner.aggregate_results(
        [
            TaskResult(task_id="a", submitted=True),
            TaskResult(task_id="b", launched=False),
            TaskResult(task_id="c", interrupted=True),
        ]
    )


@pytest.mark.parametrize(
    "report",
    [
        None,
        [],
        {"resolved_ids": "a different id"},
        {"resolved_ids": {"a": True}},
        {"resolved_ids": ["a", "a"]},
        {"resolved_ids": ["a", None]},
        {"resolved_ids": ["a", " "]},
        {"resolved_ids": ["a", "b "]},
        {"resolved_ids": ["a", ["b"]]},
        {"resolved_ids": ["a", "A"]},
        {"resolved_ids": ["a"], "details": []},
        {"resolved_ids": ["a"], "details": {"a": None}},
        {"resolved_ids": ["a"], "details": {"a": {"resolved": "yes"}}},
        {"resolved_ids": ["a"], "details": {"a": {"tests_status": "no"}}},
        {"resolved_ids": ["a"], "unresolved_ids": None},
        {"resolved_ids": ["a"], "submitted_ids": "a"},
        {"resolved_ids": ["a"], "resolved_instances": 2},
        {"resolved_ids": ["a"], "failure_reasons": []},
    ],
)
def test_invalid_report_never_grades(results, report):
    scored = apply_harness_report(results, report)
    assert not scored.evaluated and scored.graded_count == scored.resolved == 0
    assert [r.scoring_status for r in scored.results] == [
        "evaluator_error",
        "not_launched",
        "provider_interrupted",
    ]
    assert all(r.resolved is None for r in scored.results)


def test_no_substring_or_reuse(results):
    good = apply_harness_report(results, {"resolved_ids": ["a"]})
    assert good.results[0].resolved
    assert apply_harness_report(good, {"resolved_ids": ["another"]}).results[0].resolved is None
    assert apply_harness_report(good, {"resolved_ids": "a"}).results[0].resolved is None
    assert good.results[0].resolved


def test_duplicate_json_keys(tmp_path):
    from repopilot.benchmark import _read_score_object

    p = tmp_path / "report.json"
    p.write_text('{"resolved_ids":[], "resolved_ids":["a"]}')
    with pytest.raises(ValueError):
        _read_score_object(p)
