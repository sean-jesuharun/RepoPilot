import json

import pytest

from repopilot.context.notes import Notebook
from repopilot.orchestrator.progress import Progress


@pytest.mark.parametrize(
    "pattern",
    [
        "2026-12-21 10:10:0{} error",
        "[2026-12-21T10:10:02.00{}Z] assertion failed",
        "INFO 2026-12-21T10:10:0{}+05:30 repeated",
        "10:10:0{},123 ERROR unchanged",
        "same message\n2026-12-21 10:10:0{} failure",
        '{{"timestamp":"2026-12-21T10:10:0{}Z","message":"unchanged"}}',
        '{{"metadata":{{"timestamp":170000000{}}},"actual":3}}',
        "failure after {}s",
    ],
)
def test_timestamp_stall(pattern):
    n = Notebook()
    p = Progress("example")
    observed = [
        p.observe([n.add("PATCH", "check_example", "rev", {}, pattern.format(i))]) for i in range(8)
    ]
    assert observed == ["continue"] * 3 + ["checkpoint"] * 3 + ["stop"] * 2
    assert [e.body for e in n.entries] == [pattern.format(i) for i in range(8)]


@pytest.mark.parametrize(
    "pattern",
    [
        "assert actual == '2026-12-21 10:10:0{}'",
        "expected 10s but got {}s",
        "actual=0x12{}",
        "actual time={}",
        "2026-12-21T10:10:01Z expected 4 got {}",
        '{{"message":"wrong","actual":{{"timestamp":"2026-12-21T10:10:0{}Z"}}}}',
        '{{"timestamp":{},"value":1}}',
    ],
)
def test_actual_changes(pattern):
    p = Progress("example")
    n = Notebook()
    for i in range(8):
        assert (
            p.observe([n.add("PATCH", "check_example", "rev", {}, pattern.format(i))]) == "continue"
        )


def test_structured_log_with_changed_assertion():
    p = Progress("example")
    n = Notebook()
    for i in range(8):
        s = json.dumps(dict(timestamp=1700000000 + i, level="error", actual=i // 4))
        assert p.observe([n.add("PATCH", "check_example", "rev", {}, s)]) == (
            "checkpoint" if i % 4 == 3 else "continue"
        )
