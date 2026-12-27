"""Failure-path controls for the opt-in v2 policy. No provider credentials required."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from repopilot.benchmark import AblationRunner, apply_harness_report
from repopilot.models import AgentState, HarnessConfig, SandboxConfig
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.sandbox.docker_env import SandboxManager
from repopilot.telemetry.storage import digest
from repopilot.tools.hooks import PostEditHookRunner
from repopilot.verification import engine
from repopilot.verification.common import candidates
from tests._support import ScriptedLLM


async def test_cancel_during_creation(monkeypatch):
    started = asyncio.Event()
    finish = asyncio.Event()
    container = Mock(id="starting")
    box = SandboxManager(SandboxConfig())

    async def run(func, *args, **kwargs):
        if func == box._start_container:
            started.set()
            await finish.wait()
            return container
        return func(*args, **kwargs)

    monkeypatch.setattr(box, "_run", run)
    task = asyncio.create_task(box._create_with_archive(None, True, None))
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    container.remove.assert_called_once_with(force=True)
    assert not box._containers


@pytest.mark.parametrize("required,expected", [(True, False), (False, True)])
async def test_required_lint_unavailable(monkeypatch, required, expected):
    cfg = HarnessConfig(harness_revision="v2", require_lint=required)
    agent = AgentLoop(cfg, None, "issue", llm=ScriptedLLM([]))
    agent.example = Mock(key="case", run=AsyncMock(return_value=(True, 0, "")))
    agent.candidate = candidates.Candidate("patch", ("src/a.py",), "plan")
    clone = Mock(
        _run_init_stage=AsyncMock(),
        _cleanup=AsyncMock(),
        _run_suite=AsyncMock(return_value=SimpleNamespace(exit_code=0, output="1 passed in 1s")),
    )
    clone.sandbox.path_exists = AsyncMock(return_value=True)
    clone.sandbox.config.workspace_dir = "/workspace"
    monkeypatch.setattr(agent, "_replica", lambda: clone)
    monkeypatch.setattr(candidates, "freeze", AsyncMock(return_value=agent.candidate))
    monkeypatch.setattr(
        PostEditHookRunner, "run_syntax_check", AsyncMock(return_value=Mock(passed=True))
    )
    missing = AsyncMock(
        return_value=SimpleNamespace(passed=True, skipped=True, output="not installed")
    )
    monkeypatch.setattr(PostEditHookRunner, "run_lint_check", missing)
    agent.last_check = SimpleNamespace(executed=1)
    agent.check_status = "passed"
    monkeypatch.setattr(agent.verifier, "suite", lambda loop, run: (True, {}))
    assert (await engine.verify_clean(agent, "audit"))[0] == expected
    assert agent.check_status == ("passed" if expected else "inconclusive")
    assert missing.await_count == int(required)
    clone._cleanup.assert_awaited_once()


async def test_submission_round_trip(tmp_path):
    """Exercise real export, result aggregation and grading with an offline trace."""
    task = tmp_path / "tasks.jsonl"
    task.write_text(
        json.dumps(
            dict(
                instance_id="a",
                repo="a/b",
                base_commit="b",
                problem_statement="fix",
                FAIL_TO_PASS=["HIDDEN_EVALUATOR_CANARY"],
            )
        )
    )
    patch = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"

    def factory(cfg, repo, issue, base, **kwargs):
        agent = AgentLoop(cfg, repo, issue, base, llm=ScriptedLLM([]), **kwargs)

        async def run():
            t = agent.tracer
            t.record_event("checkpoint", data={"hash": digest(patch)})
            t.record_event("verification", data={"passed": True, "candidate": digest(patch)})
            t.verdict("COMPLETE", "passed", digest(patch))
            return t.finalize(AgentState.COMPLETE, patch, True)

        agent.run = run
        return agent

    runner = AblationRunner(
        task,
        "full",
        "test",
        tmp_path,
        base_config=HarnessConfig(harness_revision="v2"),
        loop_factory=factory,
    )
    results = await runner.run_all()
    record = json.loads(runner.predictions_path.read_bytes())
    assert record["model_patch"] == patch
    assert results.results[0].candidate_hash == digest(patch)
    assert results.results[0].agent_verified and results.results[0].submitted
    assert (runner.output_dir / "a" / "patch.diff").read_bytes() == patch.encode()
    assert "HIDDEN_EVALUATOR_CANARY" not in (runner.output_dir / "a" / "trace.json").read_text()
    scored = apply_harness_report(results, {"unresolved_ids": ["a"]})
    assert scored.results[0].disagreement
    # Corrupt both redundant copies. The authorized hash remains authoritative.
    record["model_patch"] = ""
    runner.predictions_path.write_text(json.dumps(record))
    (runner.output_dir / "a" / "patch.diff").write_bytes(b"")
    with pytest.raises(ValueError, match="digest"):
        runner.evaluate(scored, "offline", runner=Mock())
    runner.predictions_path.write_bytes(b"")
    with pytest.raises(ValueError, match="membership"):
        runner.evaluate(scored, "offline", runner=Mock())


async def test_probe_drift(monkeypatch):
    from repopilot.orchestrator.agent_loop import _RunStopped

    loop = AgentLoop(HarnessConfig(harness_revision="v2"), None, "issue", llm=ScriptedLLM([]))
    loop.container_id = "test"
    loop.preexisting_hashes = {"present": "before"}
    monkeypatch.setattr(loop.governance, "list_changed_files", AsyncMock(return_value=["present"]))
    monkeypatch.setattr(candidates, "contents", AsyncMock(return_value={"present": "after"}))
    with pytest.raises(_RunStopped, match="untracked content drift"):
        await loop._snapshot("after_probes")


def test_replacement_limit():
    loop = AgentLoop(HarnessConfig(harness_revision="v2"), None, "issue", llm=ScriptedLLM([]))
    loop.router = Mock()
    loop.router.get_available_tools.return_value = []
    loop.fsm.transition(AgentState.EXPLORE)
    loop.fsm.transition(AgentState.REPRODUCE)
    assert loop.fsm.record_reproduction_attempt("id", 1, "specific failure")
    loop.fsm.transition(AgentState.PATCH)
    assert "replace_example" in {t.name for t in loop.available_tools()}
    loop.replacements = 2
    assert "replace_example" not in {t.name for t in loop.available_tools()}
