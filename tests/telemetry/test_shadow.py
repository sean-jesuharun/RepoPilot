import json
from unittest.mock import Mock

import httpx
import pytest

from repopilot.llm.client import LLMClient
from repopilot.models import AgentState
from repopilot.orchestrator.review.controller import Controller
from repopilot.orchestrator.review.shadow import eligible, evaluate
from repopilot.telemetry.storage import digest, manifest
from repopilot.telemetry.tracer import ExecutionTracer
from tests.llm.test_review import response, setup
from tests.orchestrator.test_contextual_review import snapshot


async def sealed():
    loop, _ = setup(mode="shadow")
    loop.outcome.verified = False
    loop.fsm = Mock(current_state=AgentState.FAILED)
    loop.candidate.key = digest(loop.candidate.patch)
    tracer = loop.tracer = ExecutionTracer(
        loop.run_id, "repo", loop.issue_text, "sha", loop.config.model.model_name, "full"
    )
    tracer.secrets = ()
    tracer.configure_v2(manifest(loop.config, "full"))
    tracer.record_event("execution_plan", data={"fingerprint": "p", "image_id": "image"})
    tracer.record_llm_call(100, 20, 100, AgentState.PATCH)
    snap = snapshot(loop, ["parse(0)"])
    c = Controller("shadow")
    assert (await c.resolve(loop, snap, "patch_complete")).action == "original"
    c.export(loop)
    tracer.verdict("verification_inconclusive", "inconclusive", loop.candidate.key)
    return tracer.finalize(AgentState.FAILED, loop.candidate.patch), loop.config


async def test_detached(tmp_path):
    trace, cfg = await sealed()
    old = trace.model_dump_json()
    seen = []

    async def send(req):
        body = json.loads(req.content)
        packet = json.loads(body["messages"][-1]["content"])
        seen.append(packet["packet_id"])
        return httpx.Response(
            200,
            json={
                "choices": [dict(message=dict(content=json.dumps(response(packet))))],
                "usage": dict(prompt_tokens=200, completion_tokens=25),
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
        client = LLMClient(cfg.model, http_client=http)

        async def run():
            return await evaluate(trace, cfg, client=client, allowance=5000, directory=tmp_path)

        report = json.loads((await run()).read_bytes())
        assert report["combined_tokens"] == 345 and report["status"] == "valid"
        assert old == trace.model_dump_json()
        with pytest.raises(FileExistsError):
            await run()
        assert len(seen) == 1


async def test_report_selected_execution():
    from repopilot.telemetry.reporter import ReportGenerator

    trace, _ = await sealed()
    text = ReportGenerator().generate_pr_description(trace, trace.issue, trace.patch_diff)
    assert "Original local verdict inconclusive" in text
    assert "missing case, open" in text
    assert "reviewer calls 0" in text
    export = next(e for e in trace.events if e.event_type == "review_export")
    export.data["execution"] = "other"
    text = ReportGenerator().generate_pr_description(trace, trace.issue, trace.patch_diff)
    assert "missing case, open" not in text


@pytest.mark.parametrize(
    "stop", ["provider_interrupted", "budget_exhausted", "cancelled", "deadline_exhausted"]
)
async def test_refuse_unavailable(stop):
    trace, cfg = await sealed()
    with pytest.raises(ValueError):
        eligible(trace, cfg, 22000)
    with pytest.raises(ValueError):
        eligible(trace.model_copy(update={"stop_reason": stop}), cfg, 5000)
    with pytest.raises(ValueError):
        eligible(trace.model_copy(update={"total_tokens": 0}), cfg, 5000)
    with pytest.raises(ValueError):
        eligible(trace.model_copy(update={"run_id": "stale"}), cfg, 5000)
