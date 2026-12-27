from repopilot.benchmark import phase_metrics
from repopilot.models import AgentState
from repopilot.telemetry.tracer import ExecutionTracer
from repopilot.verification.contextual.packet import build, serialize
from repopilot.verification.contextual.replay import record, replay, report
from tests.llm.test_review import response, setup
from tests.orchestrator.test_contextual_review import snapshot


def test_replay():
    loop, _ = setup()
    snap = snapshot(loop, ["parse(0)"])
    raw = record(snap, None, (), None, True, ())
    assert replay(raw).action == "original"
    assert (
        replay(raw, shadow_response=serialize(response(build(snap)))).action == "strengthen_example"
    )
    other = snapshot(loop, ["parse(0)"])
    assert replay(raw, shadow_response=serialize(response(build(other)))) is None
    assert replay(record(snap, None, ("f0",), None, False, ())) is None
    assert replay(record(snap, None, (), None, True, ("parse",))) is None
    raw["data"]["proven"] = ["f0"]
    assert replay(raw) is None


def test_trace(tmp_path):
    loop, _ = setup()
    snap = snapshot(loop, ["parse(0)"])
    raw = record(snap, None, (), None, False, ())
    tracer = ExecutionTracer("r", "repo", "issue", "sha", "model", "full")
    tracer.configure_v2({"policy_revision": "v2.3"}, tmp_path / "run")
    tracer.record_llm_call(4, 3, 5, AgentState.PATCH)
    tracer.record_event(
        "llm_call", AgentState.VERIFY, {"role": "reviewer", "usage_known": True}, 2, 1, 12
    )
    tracer.record_event("checkpoint", data={"hash": "patch"})
    tracer.record_event("review_evidence", data=dict(record=raw, execution=snap.execution))
    tracer.record_event(
        "verification_decision",
        data=dict(
            decision=replay(raw).model_dump(mode="json"),
            candidate="patch",
            execution=snap.execution,
        ),
    )
    trace = tracer.finalize(AgentState.FAILED)
    assert trace.total_tokens == 10
    assert trace.review_usage["solver_calls"] == trace.review_usage["calls"] == 1
    metrics = phase_metrics(trace)
    assert metrics["phase_usage"]["REVIEW"]["tokens"] == 3
    assert metrics["first_edit_step"] == 1
    assert report(trace)[0]["action"] == "original"
    trace.events[-2].data = {"truncated": True}
    assert report(trace) == ["replay_incomplete"]
    trace.manifest.clear()
    assert trace.review_usage is None
