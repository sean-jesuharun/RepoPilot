import ast
import json
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest

from repopilot.orchestrator.review import packet, proofs, replay, reviewer, roundtrip
from repopilot.orchestrator.review.controller import Controller
from tests.llm.test_review import response, setup
from tests.orchestrator.test_contextual_review import NAME, red, snapshot

CHAIN = """obj = Data(4)
encoded = obj.encode()
restored = encoded.decode('p')"""
ISSUE = "Expect a round trip\n```python\n" + CHAIN + "\n# ValueError: broken\n```"
SCRIPT = "from project import Data\n" + CHAIN + "\nassert obj == restored"
CASES = ("Data(4)", "encoded.decode('p')")


def example(script=SCRIPT, issue=ISSUE):
    loop, _ = setup()
    loop.replacements = 0
    loop.issue_text = issue
    loop.example.script = script
    return loop, snapshot(loop, CASES)


def reply(monkeypatch, change=None):
    async def mock(loop, body, emit):
        data = response(body, "validate_link")
        if change:
            change(data["assessments"][0])
        return reviewer.Result("valid", packet.parse(json.dumps(data), body), True)

    monkeypatch.setattr(reviewer, "ask", mock)


@pytest.mark.parametrize(
    "script",
    [
        SCRIPT.replace("Data(4)", "Data(5)"),
        SCRIPT.replace("obj == restored", "restored == restored"),
        SCRIPT.replace("assert obj == restored", "assert restored"),
        SCRIPT.replace("assert obj == restored", "if False: assert obj == restored"),
        SCRIPT.replace("obj.encode()", "obj.other()"),
        SCRIPT.replace("encoded.decode", "unrelated.decode"),
        SCRIPT.replace("assert obj", "restored = obj\nassert obj"),
        SCRIPT.replace(
            "restored = encoded.decode('p')",
            "try:\n    restored = encoded.decode('p')\nexcept: pass",
        ),
        SCRIPT.replace("assert obj", "def compare(): pass\nassert obj"),
        SCRIPT.replace("obj.encode()", "obj.encode(1)"),
        SCRIPT.replace("from project import Data", "Data = lambda x: False"),
    ],
)
def test_no_weak_proof(script):
    assert roundtrip.match(example(script)[1]) is None


def test_local_names_do_not_define_the_contract():
    renamed = SCRIPT.replace("restored", "result").replace("encoded", "temp").replace("obj", "ref")
    assert roundtrip.match(example(renamed)[1]).restored == "result"
    assert not roundtrip.match(example(renamed, ISSUE + "\nData(4) must raise KeyError.")[1])
    assert not roundtrip.match(example(renamed, ISSUE.replace("a round trip", "no round trip"))[1])


@pytest.mark.parametrize("confirmed", [False, True])
async def test_validator(monkeypatch, confirmed):
    loop, snap = example()
    reply(monkeypatch)
    mock = AsyncMock(return_value=confirmed)
    monkeypatch.setattr(proofs, "confirm", mock)
    c = Controller("assist")
    d = await c.resolve(loop, snap, "patch_complete")
    assert (d.action == "complete") == confirmed
    assert len(d.proven) == (2 if confirmed else 0)
    assert c.extra and c.attempted
    evidence = next(
        call.kwargs["data"]["record"]
        for call in loop.tracer.record_event.call_args_list
        if call.args[0] == "review_evidence"
    )
    assert replay.replay(evidence) == d
    await c.resolve(loop, snap, "patch_complete")
    mock.assert_awaited_once()
    if confirmed:
        evidence["data"]["validation"]["binding"] = "unrelated"
        evidence["digest"] = packet.fingerprint(evidence["data"])
        assert replay.replay(evidence) is None


@pytest.mark.parametrize(
    "change,ok",
    [
        ("return Data(self.value)", True),
        ("return Data(9)", False),
        ("raise ValueError('broken')", False),
        ("return self", False),
        ("self.source.value = 3; return Data(4)", False),
    ],
)
def test_value_observer(tmp_path, change, ok):
    # Only this fixed synthetic module is run locally. No external script or issue.
    (tmp_path / "project.py").write_text(
        """class Data:
    def __init__(self, value): self.value=value
    def to_dict(self): return dict(value=self.value)
    def __eq__(self, other): return True
    def encode(self): return Wire(self)
class Wire:
    def __init__(self, obj): self.source=obj; self.value=obj.value
    def decode(self, tag): """
        + change
    )
    chain = roundtrip.match(example()[1])
    for edited in ([], ["project.py"]):
        fields = dict(vars(chain), base=False, expected=chain.error, edits=edited)
        prefix = "\n".join(f"{k}={v!r}" for k, v in fields.items())
        process = subprocess.run(
            [sys.executable, "-B", "-c", prefix + "\n" + roundtrip._OBSERVER],
            cwd=tmp_path,
            capture_output=True,
            timeout=10,
        )
        assert (process.returncode == 0) == (ok and not edited)


async def test_repeated_reference(monkeypatch):
    key = "test_sample.py::test_item"
    loop, _ = setup()
    loop.replacements = 0
    loop.issue_text = (
        "```\n=== test session starts ===\n"
        + key
        + " FAILED [100%]\nFAILED "
        + key
        + " - message\n```"
    )
    assert proofs.session_reference(loop.issue_text, key)
    assert not proofs.transcript(loop.issue_text, key)
    loop.outcome.base_sha = "1" * 40
    loop.container_id = "box"
    loop.sandbox = AsyncMock()
    loop.sandbox.exec_as_agent.return_value = (0, "conftest.py\0END", "")
    files = await proofs.inventory(loop, [key], separate_collection=True)
    assert files[key] == "file_absent_collection_unknown"
    snap = snapshot(loop, inventory=files)
    reply(monkeypatch, lambda a: a.update(interpretation="example_reference"))
    d = await Controller("assist").resolve(loop, snap, "patch_complete")
    assert d.reason == "test_identity_unconfirmed" and d.action == "review_required"


async def test_diagnostic_for_review(monkeypatch):
    loop, _ = setup()
    loop.replacements = 0
    loop.issue_text = "Use load(mode='b')\nTypeError: example open('in', 'rb')"
    loop.example.script = "obj.load(mode='b')"
    loop.candidate.patch = "+ mode: str"
    reply(monkeypatch, lambda a: a.update(interpretation="diagnostic_literal"))
    d = await Controller("assist").resolve(
        loop, snapshot(loop, ["open('in', 'rb')"]), "patch_complete"
    )
    assert d.reason == "interface_review_required" and d.action == "review_required"
    detail = next(
        call.kwargs["data"]
        for call in loop.tracer.record_event.call_args_list
        if call.args[0] == "review_validation"
    )
    assert detail["validation"]["keywords_in_example_and_edit"] == ["load(mode=...)"]


def test_frames_and_gating():
    path = "tests/test_core.py"
    node = ast.parse("def test_example():\n    assert 0\n    assert 1").body[0]
    assert "line 2" in proofs.failure_site(
        f'  File "/root/{path}", line 2, in test_example', path, node
    )
    assert not proofs.failure_site(f"{path}:3:\n{path}:2:", path, node)
    assert not proofs.failure_site("other.py:3:", path, node)
    loop, _ = setup()
    loop.last_check = red("ValueError: invalid")
    loop.candidate.patch = "+raise ValueError('invalid')"
    detail = {NAME: "tests/test_core.py:3\ndef test_example():\n    assert parse(0)"}
    assert not packet.build(snapshot(loop, snippets=detail))
    loop.issue_text = "Raise an exception in parse"
    assert packet.build(snapshot(loop, snippets=detail))


def test_rejection_does_not_include_untrusted_key():
    _, body = setup()
    data = response(body)
    data["assessments"][0]["untrusted_body"] = 123
    with pytest.raises(packet.Rejection) as caught:
        packet.parse(json.dumps(data), body)
    assert caught.value.details == dict(code="schema", field="assessments.0.unknown")
