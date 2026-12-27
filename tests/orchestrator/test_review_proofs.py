from unittest.mock import AsyncMock

import pytest

from repopilot.verification.contextual.policy import decide
from repopilot.verification.contextual.proofs import (
    assertions,
    diagnostic,
    inventory,
    links,
    transcript,
    witness,
)
from tests.orchestrator.test_contextual_review import NAME, make_loop, snapshot

NODE = "test_sample.py::test_parse"
ISSUE = f"""Example
```python
def test_parse():
    assert parse(0) == 1
```
```
=== test session starts ===
FAILED {NODE}
```"""
SCRIPT = 'from project import parse\nresult = parse(0)\nassert result == 1, "wrong"'


@pytest.mark.parametrize(
    "edit", ["result", "parse(0)==parse(0)", "result==result", "1", "dummy(result)", "result!=1"]
)
def test_reject_weak(edit):
    assert not witness(SCRIPT.replace("result == 1", edit), "AssertionError: wrong")


@pytest.mark.parametrize(
    "edit", ["if False:\n    ", "result=1\n", "try:\n    ", "def f():\n    ", "parse=other\n"]
)
def test_control_flow(edit):
    script = SCRIPT.replace("assert ", edit + "assert ")
    if "try" in edit:
        script += "\nexcept: pass"
    assert not witness(script, "AssertionError: wrong")


def test_transcript():
    assert transcript(ISSUE, NODE)
    assert diagnostic("ValueError: try parse(2)", "parse(2)")
    assert not diagnostic("ValueError: try parse(2)\nUse parse(2)", "parse(2)")
    for extra in ["\nRun this test", f"\n{NODE}", "\ntest_sample.py", "\ntest_parse", "```"]:
        assert not transcript(ISSUE + extra, NODE)
    assert not transcript(ISSUE, NODE + "[0]")
    loop = make_loop(ISSUE)
    loop.example.script = SCRIPT
    snap = snapshot(loop, ["parse(0)"], inventory={NODE: "absent"})
    assert links(loop, snap) == ("f0", "f1")
    assert decide(snap).action == "original"
    assert decide(snap, ("f0",)).action == "original"
    assert decide(snap, links(loop, snap)).action == "complete"
    assert not links(loop, snapshot(loop, inventory={NODE: "present"}))
    assert not links(loop, snapshot(loop, inventory={NODE: "absent"}, lint={"x": False}))
    loop.issue_text += "\nassert parse(0) == 2"
    assert not links(loop, snap)
    for kw in (dict(mode="simple"), dict(required_tests=(NODE,))):
        loop = make_loop(ISSUE, **kw)
        loop.example.script = SCRIPT
        assert not links(loop, snapshot(loop, inventory={NODE: "absent"}))


@pytest.mark.asyncio
async def test_inventory():
    loop = make_loop()
    loop.outcome.base_sha = "a" * 40
    loop.container_id = "c"
    loop.sandbox = AsyncMock()
    run = loop.sandbox.exec_as_agent
    for raw, result in [
        ("path/test_sample.py\0END", {NODE: "present"}),
        ("a.py\0END", {NODE: "absent"}),
        ("incomplete", {}),
        ("conftest.py\0END", {}),
    ]:
        run.return_value = (0, raw, "")
        assert await inventory(loop, [NODE]) == result
    run.return_value = (0, "def test_example():\n    assert old()\n", "")
    found = await assertions(
        loop, [(NAME, ""), ("../../outside.py::test_example", ""), ("x.py::test_example", "")]
    )
    assert list(found) == [NAME]
