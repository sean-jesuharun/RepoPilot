import pytest

from repopilot.models import HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.orchestrator.review import facts, proofs
from tests._support import ScriptedLLM, make_committed_repo, requires_docker
from tests.integration.test_end_to_end import edit
from tests.orchestrator.test_review_proofs import ISSUE, SCRIPT

pytestmark = [pytest.mark.integration, requires_docker]


@pytest.mark.parametrize("mode", ["off", "shadow", "proof", "assist"])
async def test_matched_example(tmp_path, mode):
    from repopilot.orchestrator.review.replay import report

    # Compare with the original v2.2 control even after the v2.5 default change.
    loop = solver(tmp_path, mode, policy="strict" if mode == "off" else None)
    trace = await loop.run()
    assert trace.resolved == (mode == "assist"), (
        trace.stop_reason,
        loop.feedback,
        [
            e.data
            for e in trace.events
            if e.event_type in ("verification_findings", "review_admission")
        ],
    )
    assert len(loop.llm.requests) == 3
    assert trace.patch_diff and not loop.sandbox._containers
    assert not any(e.event_type == "review_request" for e in trace.events)
    if mode != "off":
        assert report(trace)[0] != "replay_incomplete", trace.events[-4:]
        assert trace.review_usage["calls"] == 0
    else:
        assert trace.review_usage is None


async def test_simple_example(tmp_path):
    loop = solver(tmp_path, "off")
    trace = await loop.run()
    assert trace.manifest["policy_revision"] == "v2.5"
    assert trace.resolved and trace.check_verdict == "passed"
    assert len(loop.llm.requests) == 3 and not loop.sandbox._containers
    assert not any(e.event_type.startswith(("case_evidence", "review_")) for e in trace.events)


def solver(tmp_path, mode="assist", issue=ISSUE, steps=40, policy=None):
    repo = make_committed_repo(
        tmp_path / "parse",
        {
            "project.py": "def parse(n):\n    return n\n",
            "tests/test_project.py": (
                "from project import parse\n\ndef test_normal():\n    assert parse(2) == 2\n"
            ),
        },
    )
    llm = ScriptedLLM(
        [
            [("run_example", {"script": SCRIPT, "expected_error": "AssertionError: wrong"})],
            edit("    return n\n", "    return n or 1\n", "project.py"),
            [("signal_patch_complete", {})],
        ]
    )
    return AgentLoop(
        HarnessConfig(
            harness_revision="v2",
            review={"mode": mode},
            budget={"max_steps": steps},
            verification_policy=policy,
        ),
        repo,
        issue,
        llm=llm,
    )


async def test_confirmation(tmp_path):
    loop = solver(tmp_path)
    try:
        await loop._run_init_stage()
        for _ in range(2):
            await loop._run_agent_step()
        assert loop.candidate and loop.example, loop.history[-1]
        from types import SimpleNamespace

        snap = SimpleNamespace(identity=facts.identity(loop))
        assert await proofs.confirm(loop, snap)
        assert await proofs.inventory(loop, ["test_sample.py::test_parse"]) == {
            "test_sample.py::test_parse": "absent"
        }
    finally:
        await loop._cleanup()


async def test_proof_only(tmp_path):
    from repopilot.telemetry.reporter import run_facts

    loop = solver(tmp_path, "proof", "Expected behavior\nassert parse(0) == 1")
    trace = await loop.run()
    assert trace.resolved and trace.review_usage["calls"] == 0
    assert run_facts(trace)["retries"] == 0
    assert any(
        e.event_type == "verification_decision" and e.data["decision"]["reason"] == "confirmed_link"
        for e in trace.events
    )


async def test_duplicate_regression(tmp_path):
    loop = solver(tmp_path)
    loop.llm.steps[1] = edit("    return n\n", "    return 1\n", "project.py")
    loop.llm.steps.append([("signal_patch_complete", {})])
    trace = await loop.run()
    assert trace.stop_reason.startswith("verification_duplicate"), trace.stop_reason
    assert len([e for e in trace.events if e.event_type == "verification"]) == 1
    assert not trace.resolved and trace.patch_diff


async def test_post_stop(tmp_path):
    loop = solver(tmp_path, steps=2)
    trace = await loop.run()
    assert not trace.resolved and trace.patch_diff
    assert trace.review_usage["calls"] == 0
    assert any(
        e.event_type == "verification_decision" and e.data["decision"]["reason"] == "diagnostic"
        for e in trace.events
    )


@pytest.mark.parametrize("kind", ["repair", "weaken", "conflict"])
async def test_assist(tmp_path, kind):
    import json

    import httpx

    from repopilot.llm.client import LLMClient
    from repopilot.orchestrator.review.replay import report
    from tests.llm.test_review import response

    script = SCRIPT.replace("result = parse(0)\nassert result", "assert parse(0)")
    old = "    return n\n"
    fix = "    return n or 1\n"
    test = "assert parse(0) == 0" if kind == "conflict" else "assert parse(2) == 2"
    repo = make_committed_repo(
        tmp_path / "sample",
        {
            "project.py": "def parse(n):\n" + old,
            "tests/test_project.py": "from project import parse\n\ndef test_previous():\n    "
            + test
            + "\n",
        },
    )
    issue = "Change the zero default. Expect parse(0) to return 1."
    if kind != "conflict":
        issue += " Preserve parse(3) as 3."
    example = {"script": script, "expected_error": "AssertionError: wrong"}
    replacement = script + ("\nassert parse(3) == 3" if kind == "repair" else "\nassert True")
    model = ScriptedLLM(
        [
            [("run_example", example)],
            edit(old, fix, "project.py"),
            [("signal_patch_complete", {})],
            [("replace_example", dict(example, script=replacement))],
            [("signal_patch_complete", {})],
        ]
    )

    async def answer(request):
        data = json.loads(request.content)
        packet = json.loads(data["messages"][1]["content"])
        reply = response(packet)
        if kind == "conflict":
            assert any(f["kind"] == "test" for f in packet["facts"].values())
            reply["assessments"][0].update(
                interpretation="possible_contract_conflict",
                support=["e0", "e1", "e2", "e3", "e5"],
                counterevidence=["e4"],
                suggestion="request_review",
            )
        msg = dict(content=json.dumps(reply))
        return httpx.Response(
            200,
            json={
                "choices": [dict(message=msg)],
                "usage": {"prompt_tokens": 40, "completion_tokens": 30},
            },
        )

    cfg = HarnessConfig(harness_revision="v2", review={"mode": "assist"}, budget={"max_steps": 7})
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        client = LLMClient(cfg.model, http_client=http)

        async def solve(messages, tools, **kw):
            return await model.chat(messages, tools)

        client.chat = solve
        loop = AgentLoop(cfg, repo, issue, llm=client)
        trace = await loop.run()
    debug = (
        trace.stop_reason,
        [
            (e.event_type, e.data)
            for e in trace.events
            if e.event_type
            in (
                "review_admission",
                "review_assessment",
                "verification_findings",
                "review_resolution",
            )
        ],
    )
    assert trace.review_usage["calls"] == 1, debug
    assert trace.total_tokens == 1050 * len(model.requests) + 70
    assert trace.resolved == (kind == "repair"), debug
    assert trace.patch_diff and not loop.sandbox._containers
    if kind == "conflict":
        assert report(trace)[0]["action"] == "review_required", debug
        assert len(model.requests) == 3
    else:
        assert model.requests[3][1] == ["replace_example"]
        assert "Need proof." not in repr(model.requests[3][0])
        assert report(trace)[0]["action"] == "strengthen_example", debug
        assert len(model.requests) == (5 if kind == "repair" else 4)
