import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from repopilot.orchestrator.candidates import IntegrityError
from repopilot.orchestrator.review import packet, proofs, reviewer
from repopilot.orchestrator.review.controller import Controller
from repopilot.orchestrator.review.policy import decide
from tests.llm.test_review import response, setup
from tests.orchestrator.test_contextual_review import NAME, red, snapshot


@pytest.mark.parametrize(
    "reason",
    [
        "scope",
        "execution",
        "reproduction",
        "syntax",
        "lint",
        "required",
        "changed_failure",
        "circular",
        "unclassified",
    ],
)
def test_hard_block(reason):
    loop, _ = setup()
    snap = snapshot(loop, ["parse(0)"])
    raw = packet.build(snap)
    hostile = packet.parse(packet.serialize(response(raw)), raw)
    finding = snap.findings[0].model_copy(update=dict(severity="block", reason=reason))
    blocked = snap.model_copy(update={"findings": (finding,)})
    assert packet.build(blocked) is None
    assert decide(blocked, ("f0",), hostile.assessments, repair=True).action == "original"


def test_conflict():
    loop, _ = setup()
    loop.last_check = red()
    loop.candidate.patch = "@@ def parse(n):\n+return 1"
    for call in ("other", "parse"):
        snap = snapshot(
            loop,
            snippets={NAME: f"tests/test_core.py:4\ndef test_example():\n    assert {call}(0)==0"},
        )
        data = packet.build(snap)
        raw = response(data)
        raw["assessments"][0].update(
            interpretation="possible_contract_conflict",
            suggestion="request_review",
            support=["e0", "e1", "e2", "e3", "e5"],
            counterevidence=["e4"],
        )
        if call == "other":
            with pytest.raises(ValueError):
                packet.parse(packet.serialize(raw), data)
        else:
            a = packet.parse(packet.serialize(raw), data)
            assert decide(snap, (), a.assessments).action == "review_required"
            assert decide(snap, ("f0",)).action == "original"
            assert decide(snapshot(loop, ["parse(2)"]), (), a.assessments).action == "original"


def test_unchanged_failures():
    loop, _ = setup()
    loop.base_check = loop.last_check = red()
    snap = snapshot(loop)
    data = packet.build(snap)
    raw = response(data)
    raw["assessments"][0].update(
        interpretation="possibly_unrelated",
        suggestion="request_review",
        support=["e0", "e2", "e4", "e5"],
    )
    a = packet.parse(packet.serialize(raw), data)
    assert decide(snap, ("f0",), a.assessments).verdict == "inconclusive"
    loop.last_check = red().model_copy(update={"frame_functions": ("other",)})
    assert not packet.build(snapshot(loop))


def test_limit():
    loop, _ = setup()
    snap = snapshot(loop, ["parse(0)"] * 5)
    assert decide(snap).reason == "finding_limit"
    assert not packet.build(snap)


async def test_stale_and_concurrent(monkeypatch):
    calls = []

    async def ask(loop, body, emit):
        calls.append(body["packet_id"])
        await asyncio.sleep(0)
        if loop.run_id == "late":
            loop.candidate.key = "stale"
        return reviewer.Result("valid", packet.parse(packet.serialize(response(body)), body), True)

    monkeypatch.setattr(reviewer, "ask", ask)

    async def run(tag):
        loop, _ = setup()
        loop.replacements = 0
        loop.run_id = tag
        c = Controller("assist")
        decision = await c.resolve(loop, snapshot(loop, ["parse(0)"]), "patch_complete")
        assert decision.action == "strengthen_example"
        loop.candidate.key = "b"
        assert not c.duplicate(loop)
        assert (
            await c.resolve(loop, snapshot(loop, ["parse(0)"]), "patch_complete")
        ).action == "original"
        loop.candidate.key = "patch"
        assert c.duplicate(loop)
        loop.example.key = "replaced"
        assert not c.duplicate(loop)

    await asyncio.gather(run("1"), run("11"))
    assert len(set(calls)) == len(calls) == 2
    with pytest.raises(IntegrityError):
        await run("late")


@pytest.mark.parametrize(
    "mode,context",
    [
        ("assist", "post_stop"),
        ("assist", "retry_clean"),
        ("shadow", "patch_complete"),
        ("proof", "patch_complete"),
    ],
)
async def test_no_dispatch(monkeypatch, mode, context):
    loop, _ = setup(mode=mode)
    ask = AsyncMock()
    monkeypatch.setattr(reviewer, "ask", ask)
    c = Controller(mode)
    assert (await c.resolve(loop, snapshot(loop, ["parse(0)"]), context)).action == "original"
    ask.assert_not_called()


async def test_confirm_failure(monkeypatch):
    loop, _ = setup()
    c = Controller("assist")
    monkeypatch.setattr(proofs, "links", lambda *_: ("f0",))
    confirm = AsyncMock(return_value=False)
    monkeypatch.setattr(proofs, "confirm", confirm)
    for key in ("a", "b"):
        loop.candidate.key = key
        assert (
            await c.resolve(loop, snapshot(loop, ["parse(0)"]), "patch_complete")
        ).action == "original"
    confirm.assert_awaited_once()


async def test_sensitive_proof(monkeypatch):
    loop, _ = setup()
    loop.issue_text += " [redacted]"
    c = Controller("assist")
    calls = Mock()
    monkeypatch.setattr(proofs, "links", calls)
    assert (
        await c.resolve(loop, snapshot(loop, ["parse(0)"]), "patch_complete")
    ).action == "original"
    calls.assert_not_called()


async def test_export():
    loop, _ = setup()
    loop.check_status = "passed"
    loop.candidate.plan = loop.example.plan = "p"
    loop.outcome.verified = True
    loop._fail = Mock()
    loop.fsm = Mock()
    c = Controller("assist")
    assert (
        await c.resolve(loop, snapshot(loop, passed=True), "patch_complete")
    ).action == "complete"
    c.export(loop)
    assert loop.outcome.verified
    loop.example.key = "changed"
    c.export(loop)
    assert not loop.outcome.verified and loop.candidate is None


@pytest.mark.parametrize(
    "addition",
    [
        "assert parse(0)",
        "assert parse(1)==0",
        "pass",
        "assert parse(0)==parse(0)",
        "assert True",
        "if False: assert parse(0)==1",
    ],
)
def test_cannot_weaken(addition):
    loop, _ = setup()
    old = loop.example
    args = dict(expected_error=old.expected_error, script=old.script + "\n" + addition)
    assert not proofs.strengthened(old, args, ["parse(0)"])
