import pytest

from repopilot.models import HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from tests._support import ScriptedLLM, requires_docker
from tests.integration.test_end_to_end import COMPLETE, FIX, ISSUE, ORIGINAL, REPRO_SCRIPT, edit

pytestmark = [pytest.mark.integration, requires_docker]


async def test_guided_recovery(sample_repo):
    script = (
        REPRO_SCRIPT + "except ZeroDivisionError:\n    correct = False\n"
        "else:\n    correct = False\n"
        "assert 'correct' not in globals(), 'expected custom exception'"
    )
    invalid = {"script": script + " + str(1)"}
    model = ScriptedLLM(
        [
            [("run_example", invalid)],
            [("run_example", {"script": script})],
            [("replace_example", invalid)],
            edit(ORIGINAL, FIX),
            [("check_example", {})],
            COMPLETE,
        ]
    )
    loop = AgentLoop(
        HarnessConfig(harness_revision="v2", investigation_mode="guided"),
        sample_repo,
        ISSUE,
        llm=model,
    )
    trace = await loop.run()
    assert trace.resolved, trace.stop_reason
    assert loop.replacements == 0
    prompts = [messages[0].content for messages, _ in model.requests]
    assert len(prompts) == 6
    assert "reversible source edit" in prompts[2]
    assert "reversible source edit" not in prompts[3]
    assert "Try check_example" in prompts[4]
    assert "passed the example" in prompts[5]
    assert loop.example.expected_error == "AssertionError: expected custom exception"
    assert len([e for e in trace.events if e.event_type == "example" and e.data["confirmed"]]) == 1

    assert "omit expected_error" in model.requests[1][0][-1].content
    feedback = [e for e in trace.events if e.event_type == "guidance_feedback"]
    assert [e.data["reason"] for e in feedback] == ["invalid_example", "invalid_example"]
    assert all(
        "RepoPilot suggestion" not in str(e.data)
        for e in trace.events
        if e.event_type in {"evidence", "tool_result"}
    )


async def test_guided_distinguishes_live_failures(sample_repo):
    prefix = "import sys\nsys.path.insert(0,'src')\nfrom calculator.math_ops import divide\n"
    model = ScriptedLLM(
        [
            [("run_example", {"script": prefix + "assert divide(4,2)==2, 'expected two'"})],
            [("run_example", {"script": prefix + "assert divide(4,0)==2, 'expected two'"})],
            [("retrieve_evidence", {"id": "missing"})],
            [("edit_file", {"path": "tests/test.py"})],
        ]
    )
    loop = AgentLoop(
        HarnessConfig(harness_revision="v2", investigation_mode="guided", budget={"max_steps": 4}),
        sample_repo,
        ISSUE,
        llm=model,
    )
    trace = await loop.run()
    codes = [e.data["reason"] for e in trace.events if e.event_type == "guidance_feedback"]
    assert codes == ["base_clean_exit", "base_mismatch", "unavailable", "denied"]
    assert not trace.resolved and not loop.example


async def test_refined_batch_and_history_cut(sample_repo):
    from tests.integration.test_v2 import EXAMPLE

    path = "src/calculator/math_ops.py"
    model = ScriptedLLM(
        [
            [
                (
                    "read_file_lines",
                    {"path": path, "issue_hypothesis": "divisor zero needs a custom exception"},
                ),
                (
                    "read_file_lines",
                    {"path": path, "hypothesis": "local finding", "next_action": "STALE"},
                ),
            ],
            [EXAMPLE],
            edit(ORIGINAL, FIX),
            [("check_example", {})],
            COMPLETE,
        ]
    )
    cfg = HarnessConfig(harness_revision="v2", investigation_mode="guided", guidance_version=2)
    loop = AgentLoop(cfg, sample_repo, ISSUE, llm=model)
    trace = await loop.run()
    assert trace.resolved, trace.stop_reason
    summaries = [messages[1].content for messages, _ in model.requests]
    assert "local finding" in summaries[1] and "STALE" not in summaries[1]
    assert "divisor zero" in summaries[2] and "confirmed" in summaries[2]
    assert "Try check_example" in summaries[3]
    assert "signal_patch_complete" in summaries[4]
    assert not any(e.event_type == "guidance_unavailable" for e in trace.events)
