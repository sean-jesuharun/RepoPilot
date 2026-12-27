import json
from unittest.mock import Mock

from repopilot.models import AgentState
from repopilot.telemetry.storage import digest, manifest
from repopilot.telemetry.tracer import ExecutionTracer
from repopilot.verification.contextual.controller import Controller
from tests.llm.test_review import response, setup
from tests.orchestrator.test_contextual_review import snapshot


async def sealed():
    loop, _ = setup()
    loop.llm = None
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
    c = Controller()
    assert (await c.resolve(loop, snap, "patch_complete")).action == "original"
    c.export(loop)
    tracer.verdict("verification_inconclusive", "inconclusive", loop.candidate.key)
    return tracer.finalize(AgentState.FAILED, loop.candidate.patch), loop.config


def test_historical_shadow_records_are_read_only():
    from repopilot.verification.contextual.packet import build, serialize
    from repopilot.verification.contextual.replay import record, replay

    loop, _ = setup()
    snap = snapshot(loop, ["parse(0)"])
    raw = record(snap, None, (), None, True, (), shadow=True)
    original = json.dumps(raw)
    assert replay(raw).action == "original"
    assert (
        replay(raw, shadow_response=serialize(response(build(snap)))).action == "strengthen_example"
    )
    assert json.dumps(raw) == original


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
