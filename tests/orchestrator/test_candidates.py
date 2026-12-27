from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from repopilot.exceptions import SandboxError
from repopilot.verification.common.candidates import Candidate, apply, freeze
from repopilot.verification.engine import verify_clean


@pytest.fixture
def task():
    return SimpleNamespace(
        sandbox=AsyncMock(),
        container_id="1",
        tracer=Mock(),
        outcome=SimpleNamespace(base_sha="base"),
        governance=SimpleNamespace(
            list_changed_files=AsyncMock(return_value=["src.py", "original"]),
            is_path_protected=lambda p: p == "tests.py",
        ),
        plan=SimpleNamespace(fingerprint="plan"),
    )


async def test_provenance(task):
    with pytest.raises(SandboxError):
        await freeze(task, ["src.py"], set())
    assert not await freeze(task, [], {"src.py", "original"})
    task.sandbox.exec_as_agent.return_value = (0, "diff --git a/src.py b/src.py\n", "")
    c = await freeze(task, ["src.py"], {"original"})
    assert c.paths == ("src.py",)
    task.sandbox.get_file_bytes.return_value = b"corrupt"
    with pytest.raises(SandboxError, match="transfer"):
        await apply(task, c)
    task.sandbox.get_file_bytes.return_value = c.patch.encode()
    task.sandbox.exec_as_agent.return_value = (1, "", "bad")
    with pytest.raises(SandboxError, match="Clean apply"):
        await apply(task, c)
    with pytest.raises(SandboxError, match="drift"):
        await apply(task, Candidate("x", (), "unknown"))


async def test_empty(task):
    task.candidate = None
    assert not (await verify_clean(task, "test"))[0]


@pytest.mark.parametrize("corrupt", [False, True])
async def test_replica_fault_preserves_safe_only(corrupt):
    from repopilot.models import HarnessConfig
    from repopilot.orchestrator.agent_loop import AgentLoop
    from repopilot.verification.common.candidates import IntegrityError
    from tests._support import ScriptedLLM

    loop = AgentLoop(HarnessConfig(harness_revision="v2"), None, "issue", llm=ScriptedLLM([]))
    loop.container_id = "working"
    loop.candidate = Candidate("patch", ("x",), "base")
    loop.example = Mock()
    error = IntegrityError("corrupt") if corrupt else SandboxError("sandbox unavailable")
    fresh = SimpleNamespace(_run_init_stage=AsyncMock(side_effect=error), _cleanup=AsyncMock())
    loop._replica = lambda: fresh
    with pytest.raises(SandboxError):
        await loop.verify()
    assert (loop.candidate is None) == corrupt
    assert loop.check_status == ("integrity_failure" if corrupt else "infrastructure_failure")
    fresh._cleanup.assert_awaited_once()


@pytest.mark.parametrize(
    "reason,base_exit,expected",
    [
        ("setup", 0, "regression"),
        ("setup", 127, "setup"),
        ("timeout", 0, "passed"),
        ("runtime_drift", 0, "passed"),
    ],
)
async def test_bounded_recovery(reason, base_exit, expected, monkeypatch):
    from repopilot.verification import engine
    from repopilot.verification.common.checks import classify
    from repopilot.verification.common.examples import Example

    loop = Mock(recoveries=0, runtime_replaced=False)
    from repopilot.verification.contextual.assessment import compare

    loop.verifier.compare = compare
    loop.outcome.base_sha = "sha"
    loop.plan.fingerprint = "old"
    loop.candidate = Candidate("patch", ("x",), "old")
    loop.example = Example("import demo\ndemo.fail()", "ValueError: bad", "old")
    loop.base_check = classify(0, "1 passed in 1s", scope="pytest", plan="old")
    fresh = loop._replica.return_value
    fresh._cleanup = AsyncMock()
    fresh._run_init_stage = AsyncMock()
    fresh._run_suite = AsyncMock(
        return_value=SimpleNamespace(exit_code=base_exit, output="1 passed in 1s", duration_ms=10)
    )
    fresh.outcome.base_sha = "sha"
    fresh.plan.fingerprint = "new" if reason == "runtime_drift" else "old"
    fresh.plan.command = "pytest"
    monkeypatch.setattr(Example, "run", AsyncMock(return_value=(True, 1, "bad")))

    async def retry(agent, context):
        agent.check_status = "passed"
        return True, "passed", ""

    monkeypatch.setattr(engine, "verify_clean", retry)
    await engine.recover_verification(loop, reason)
    assert loop.check_status == expected and loop.candidate.patch == "patch"
    if reason == "runtime_drift":
        assert loop.candidate.plan == loop.example.plan == loop.base_check.plan == "new"
    assert not (await engine.recover_verification(loop, reason))[0]
    assert loop.recoveries == 1
    fresh._cleanup.assert_awaited_once()


async def test_dirty_content_change(task):
    task.preexisting_hashes = {"original": "old"}
    task.sandbox.exec_as_agent.return_value = (0, '{"original":"new"}', "")
    with pytest.raises(SandboxError, match="Preexisting file changed"):
        await freeze(task, ["src.py"], {"original"})
