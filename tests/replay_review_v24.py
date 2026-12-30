"""Local regression records only. Never send archived evidence to a provider."""

import json
from pathlib import Path

import pytest

from repopilot.benchmark import load_tasks, parse_eval_script, task_config
from repopilot.models import ExecutionTrace, HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.verification.contextual import packet, replay, reviewer, roundtrip
from repopilot.verification.contextual.contracts import Snapshot
from tests._support import ScriptedLLM

ROOT = Path("benchmarks/results/v2.3/contextual-nine-issues")


def archived(suffix):
    return ExecutionTrace.model_validate_json(
        next(ROOT.glob(f"v2/*/full/*{suffix}/trace.json")).read_bytes()
    )


def test_historical():
    files = list(ROOT.glob("v2/*/full/*/trace.json"))
    assert len(files) == 9
    for path in files:
        trace = ExecutionTrace.model_validate_json(path.read_bytes())
        assert replay.report(trace)[0]["verdict"] == trace.check_verdict
    issue = archived(9359).issue
    assert packet.session_reference(issue, "test_statement.py::test_right_statement")
    assert not packet.session_reference(
        issue + "\nRun test_statement.py::test_right_statement",
        "test_statement.py::test_right_statement",
    )


@pytest.mark.integration
async def test_confirm_public_roundtrip(monkeypatch):
    trace = archived(4094)
    task = next(t for t in load_tasks(ROOT / "matched.jsonl") if t.instance_id.endswith("4094"))
    import yaml

    archived_config = yaml.safe_load((ROOT / "assist.yaml").read_bytes())
    assert archived_config.pop("review") == {"mode": "assist"}
    cfg = task_config(
        HarnessConfig(**archived_config, verification={"mode": "contextual"}), task, "full", None
    )

    def event(name):
        return next(e.data for e in trace.events if e.event_type == name)

    old = Snapshot.model_validate_json(
        json.dumps(event("review_evidence")["record"]["data"]["snapshot"])
    )
    assert roundtrip.match(old)

    def action(name):
        return (
            name,
            next(
                e.data["arguments"]
                for e in trace.events
                if e.event_type == "tool_call" and e.data["tool_name"] == name
            ),
        )

    model = ScriptedLLM(
        [[action("run_example")], [action("edit_file")], [("signal_patch_complete", {})]]
    )

    async def assess(loop, body, emit):
        saved = event("review_assessment")["answer"]
        answer = packet.parse(packet.serialize(dict(saved, packet_id=body["packet_id"])), body)
        return reviewer.Result("valid", answer, True)

    monkeypatch.setattr(reviewer, "ask", assess)
    loop = AgentLoop(
        cfg,
        None,
        task.problem_statement,
        task.base_commit,
        llm=model,
        setup_commands=parse_eval_script(task.eval_script).root_setup,
    )
    observed = await loop.run()
    assert observed.resolved, (
        observed.stop_reason,
        loop.feedback[-400:],
        [e.data for e in observed.events if e.event_type == "review_validation"],
    )
    assert observed.candidate_hash == trace.candidate_hash
    assert replay.report(observed)[0]["reason"] == "confirmed_link"
    assert not loop.sandbox._containers
