import pytest

from repopilot.models import HarnessConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from tests._support import ScriptedLLM, requires_docker
from tests.integration.test_end_to_end import FIX, ISSUE, ORIGINAL, REPRO_SCRIPT, edit

pytestmark = [pytest.mark.integration, requires_docker]


async def test_preflight(sample_repo):
    model = ScriptedLLM([])
    loop = AgentLoop(HarnessConfig(harness_revision="v2"), sample_repo, "divide", llm=model)
    try:
        await loop._run_init_stage()
        assert loop.plan.python.startswith("/")
        assert loop.baseline.failing
        assert loop.plan.python in loop._build_system_prompt()
        code, _, _ = await loop.sandbox.exec_as_agent(loop.container_id, "touch newfile")
        assert code != 0
        assert "run_command" not in {t.name for t in loop.available_tools()}
    finally:
        await loop._cleanup()


async def test_reviewed_moves(sample_repo):
    from repopilot.models import AgentState, ToolCall
    from repopilot.telemetry.storage import digest
    from repopilot.verification.common.candidates import freeze

    loop = AgentLoop(HarnessConfig(harness_revision="v2"), sample_repo, ISSUE, llm=ScriptedLLM([]))
    try:
        await loop._run_init_stage()

        async def execute(name, **args):
            return await loop.router.execute(ToolCall(tool_name=name, arguments=args))

        path = "src/calculator/old.py"
        dest = "src/calculator/new.py"
        content = "value=3\n"
        assert not (await execute("move_source", path=path, sha256="bad")).success
        loop.router.update_state(AgentState.PATCH)
        assert (await execute("create_file", path=path, content=content)).success
        result = await execute("read_file_lines", path=path)
        assert digest(content) in result.output
        assert not (await execute("move_source", path=path, sha256="bad")).success
        for target in ("tests/bad.py", "../bad.py", ".git/bad", "src/calculator/math_ops.py"):
            assert not (
                await execute("move_source", path=path, sha256=digest(content), destination=target)
            ).success
        assert (
            await execute("move_source", path=path, sha256=digest(content), destination=dest)
        ).success
        candidate = await freeze(loop, [path, dest], loop.preexisting)
        assert candidate.paths == (dest,)
        assert (await execute("move_source", path=dest, sha256=digest(content))).success
        assert await freeze(loop, [path, dest], loop.preexisting) is None
    finally:
        await loop._cleanup()


async def test_invalid_runner(sample_repo):
    model = ScriptedLLM([])
    loop = AgentLoop(
        HarnessConfig(harness_revision="v2", test_command="missing_launcher"),
        sample_repo,
        "divide",
        llm=model,
    )
    trace = await loop.run()
    assert not model.requests and not trace.resolved
    assert any("setup_blocked" in str(e.data) for e in trace.events)


EXAMPLE = (
    "run_example",
    {
        "script": REPRO_SCRIPT
        + "else:\n    raise AssertionError('no exception')\nassert divide(4,2)==2\n",
        "expected_error": "ZeroDivisionError: division by zero",
    },
)


async def test_gpt_response(sample_repo):
    """Replay the response to the synthetic Codex CLI prompt without live inference."""
    script = """import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))

from calculator.math_ops import DivisionByZeroError, divide


def run_example():
    assert divide(7, 2) == 3.5
    try:
        divide(1, 0)
    except DivisionByZeroError:
        pass
    else:
        raise AssertionError('Expected DivisionByZeroError')


if __name__ == '__main__':
    run_example()
"""
    model = ScriptedLLM(
        [
            [
                (
                    "run_example",
                    {"script": script, "expected_error": "ZeroDivisionError: division by zero"},
                )
            ],
            [("investigate", {"question": "Where is divide implemented?"})],
            [("read_file_lines", {"path": "src/calculator/math_ops.py"})],
            [("resume", {})],
            edit(
                "    return a / b",
                "    if b == 0:\n        raise DivisionByZeroError('division by zero')\n"
                "    return a / b",
            ),
            [("signal_patch_complete", {})],
        ]
    )
    loop = AgentLoop(HarnessConfig(harness_revision="v2"), sample_repo, ISSUE, llm=model)
    trace = await loop.run()
    assert trace.resolved, (trace.stop_reason, loop.feedback)
    assert len(model.requests) == 6
    assert "run_example" not in model.requests[2][1]
    assert "edit_file" not in model.requests[2][1]
    assert "edit_file" in model.requests[4][1]
    assert all(script not in m.content for m in model.requests[4][0])


async def test_clean_solve(sample_repo):
    from repopilot.telemetry.storage import digest

    model = ScriptedLLM(
        [
            [EXAMPLE],
            [("create_file", {"path": "src/calculator/helpers.py", "content": "ANSWER = 42\n"})],
            edit(ORIGINAL, FIX),
            [("signal_patch_complete", {})],
        ]
    )
    loop = AgentLoop(HarnessConfig(harness_revision="v2"), sample_repo, ISSUE, llm=model)
    trace = await loop.run()
    assert trace.resolved, (loop.outcome.failure_reason, loop.feedback)
    assert trace.candidate_hash == digest(trace.patch_diff)
    assert "helpers.py" in trace.patch_diff and ".repopilot" not in trace.patch_diff
    assert trace.check_verdict == "passed"


@pytest.mark.parametrize("fix,verdict", [(FIX, "passed"), ("    return a * b\n", "regression")])
async def test_post_stop(sample_repo, fix, verdict):
    model = ScriptedLLM([[EXAMPLE], edit(ORIGINAL, fix)])
    loop = AgentLoop(
        HarnessConfig(harness_revision="v2", budget={"max_steps": 2}), sample_repo, ISSUE, llm=model
    )
    trace = await loop.run()
    assert not trace.resolved and trace.stop_reason.startswith("budget_exhausted"), (
        trace.stop_reason
    )
    assert trace.check_verdict == verdict and trace.patch_diff
    assert len(model.requests) == 2
    assert not loop.sandbox._containers


async def test_isolated_concurrent_attempts(sample_repo, tmp_path):
    import asyncio

    from repopilot.telemetry.reporter import ReportGenerator
    from repopilot.telemetry.storage import manifest

    config = HarnessConfig(harness_revision="v2", budget={"max_steps": 1})

    async def attempt(n):
        model = ScriptedLLM([[("run_command", {"command": "touch unexpected"})]])
        loop = AgentLoop(config, sample_repo, ISSUE + str(n), llm=model)
        path = tmp_path / loop.run_id
        loop.tracer.configure_v2(manifest(config, "full"), path)
        trace = await loop.run()
        assert not trace.resolved and not trace.patch_diff
        assert len([e for e in trace.events if e.event_type == "governance_block"]) == 1
        assert not loop.sandbox._containers
        ReportGenerator().save_artifacts(path, "", "", trace)
        assert not (path / "partial.jsonl").exists()
        return path, trace.issue

    first, second = await asyncio.gather(attempt(0), attempt(1))
    assert first[0] != second[0] and first[1] != second[1]


async def test_gate(sample_repo):
    model = ScriptedLLM(
        [
            [("run_command", {"command": "touch x"})],
            [("run_example", {**EXAMPLE[1], "expected_error": "AssertionError: wrong failure"})],
            [EXAMPLE, *edit(ORIGINAL, FIX)],
            edit(ORIGINAL, FIX),
        ]
    )
    loop = AgentLoop(HarnessConfig(harness_revision="v2"), sample_repo, ISSUE, llm=model)
    try:
        await loop._run_init_stage()
        for expected in ("EXPLORE", "REPRODUCE", "PATCH", "PATCH"):
            await loop._run_agent_step()
            assert loop.fsm.current_state.name == expected
        assert loop.example and loop.fsm.reproduction_confirmed
        assert (await loop.example.run(loop, base=False))[0], loop.history[-1]
    finally:
        await loop._cleanup()


@pytest.mark.parametrize("partial,reverse", [(True, False), (False, False), (True, True)])
async def test_visible_requirements(sample_repo, partial, reverse):
    issue = (
        "divide must raise DivisionByZeroError for every zero denominator including "
        "divide(0,0) and divide(10,0). Keep nonzero denominators working."
    )
    case = {**EXAMPLE[1], "script": EXAMPLE[1]["script"].replace("divide(10, 0)", "divide(0, 0)")}
    fix = FIX.replace("if b == 0", "if a == 0 and b == 0") if partial else FIX
    if reverse:
        case = EXAMPLE[1]
        fix = FIX.replace("if b == 0", "if a == 10 and b == 0")
    model = ScriptedLLM(
        [[("run_example", case)], edit(ORIGINAL, fix), [("signal_patch_complete", {})]]
    )
    loop = AgentLoop(
        HarnessConfig(
            harness_revision="v2", verification={"mode": "contextual"}, budget={"max_steps": 3}
        ),
        sample_repo,
        issue,
        llm=model,
    )
    trace = await loop.run()
    assert trace.resolved is not partial
    assert trace.check_verdict == ("inconclusive" if partial else "passed")
    assert trace.patch_diff and not loop.sandbox._containers
    assert any(e.event_type == "acceptance" for e in trace.events)
    evidence = next(e.data for e in trace.events if e.event_type == "case_evidence")
    if reverse:
        assert evidence["missing"] == ["divide(0, 0)"]
    if not partial:
        assert not evidence["missing"]
        assert evidence["covered"]["divide(10, 0)"].endswith("raises_documented_error")


async def test_simple_known_failure(sample_repo):
    from repopilot.telemetry.reporter import ReportGenerator
    from tests._support import git

    (sample_repo / "tests/test_calendar.py").write_text(
        "def test_calendar():\n    raise ValueError('calendar')\n"
    )
    git(sample_repo, "add", "tests/test_calendar.py")
    git(sample_repo, "commit", "-qm", "unrelated failure")
    model = ScriptedLLM([[EXAMPLE], edit(ORIGINAL, FIX), [("signal_patch_complete", {})]])
    issue = ISSUE + "\nExample transcript: test_missing.py::test_example FAILED"
    loop = AgentLoop(HarnessConfig(harness_revision="v2"), sample_repo, issue, llm=model)
    trace = await loop.run()
    assert trace.resolved and trace.check_verdict == "known", loop.feedback
    assert len(model.requests) == 3 and not loop.sandbox._containers
    assert not any(e.event_type.startswith(("case_evidence", "review_")) for e in trace.events)
    report = ReportGenerator().generate_pr_description(trace, issue, trace.patch_diff)
    assert "Warning" in report and "tests/test_calendar.py::test_calendar" in report


async def test_reviewed_unrelated_failure(sample_repo):
    from tests._support import git

    (sample_repo / "tests/test_calendar.py").write_text(
        "def test_calendar():\n    raise ValueError('calendar')\n"
    )
    git(sample_repo, "add", "tests/test_calendar.py")
    git(sample_repo, "commit", "-qm", "unrelated baseline failure")
    config = HarnessConfig(
        harness_revision="v2",
        unrelated_failures={
            "tests/test_calendar.py::test_calendar": dict(
                base=git(sample_repo, "rev-parse", "HEAD"),
                signature="FAILED ValueError: calendar",
                justification="Unrelated calendar defect confirmed independently",
            )
        },
        verification={"mode": "contextual"},
    )
    model = ScriptedLLM([[EXAMPLE], edit(ORIGINAL, FIX), [("signal_patch_complete", {})]])
    loop = AgentLoop(config, sample_repo, ISSUE, llm=model)
    trace = await loop.run()
    assert trace.resolved and trace.check_verdict == "known", loop.feedback


async def test_replacement_provenance(sample_repo):
    revised = {
        **EXAMPLE[1],
        "script": EXAMPLE[1]["script"].replace("divide(10, 0)", "divide(6, 0)"),
    }
    model = ScriptedLLM(
        [
            [EXAMPLE],
            edit(ORIGINAL, FIX),
            [("replace_example", revised)],
            [("check_example", {})],
            [("signal_patch_complete", {})],
        ]
    )
    loop = AgentLoop(
        HarnessConfig(harness_revision="v2", budget={"max_steps": 5}), sample_repo, ISSUE, llm=model
    )
    trace = await loop.run()
    assert trace.resolved
    events = {e.data["kind"]: e.data for e in trace.events if e.event_type == "evidence"}
    assert events["replace_example"]["revision"] == trace.base_sha
    assert events["check_example"]["revision"] == trace.candidate_hash
    assert events["replace_example"]["case"] == events["check_example"]["case"]
    assert "historical replace_example" in model.requests[3][0][0].content
    origin = next(e.data["origins"] for e in trace.events if e.event_type == "checkpoint")
    calls = {e.data["correlation_id"]: e.data for e in trace.events if e.event_type == "tool_call"}
    assert calls[origin["src/calculator/math_ops.py"]]["provider_id"] == "call_2_0"
