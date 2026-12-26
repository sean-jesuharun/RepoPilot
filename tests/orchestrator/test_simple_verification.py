"""v2.5 decisions depend on runner facts and explicit operator configuration only."""

from unittest.mock import AsyncMock, Mock

import pytest

from repopilot.exceptions import SandboxError
from repopilot.models import HarnessConfig
from repopilot.orchestrator import candidates
from repopilot.orchestrator.agent_loop import AgentLoop
from repopilot.orchestrator.verification import classify, compare, simple_acceptance
from repopilot.telemetry.storage import manifest
from repopilot.tools.hooks import PostEditHookRunner
from tests._support import ScriptedLLM

A = "tests/test_api.py::test_a"
B = "tests/test_api.py::test_b"


def suite(failure=None, reason="AssertionError: old", frame="parse"):
    rows = [f"{name} {'FAILED' if name == failure else 'PASSED'}" for name in (A, B)]
    if failure:
        rows += [
            f"src/app.py:5: in {frame}",
            f"FAILED {failure} - {reason}",
            "1 failed, 1 passed in 1s",
        ]
    else:
        rows += ["2 passed in 1s"]
    return classify(int(bool(failure)), "\n".join(rows), scope="pytest", plan="plan")


def decide(base, current, **kw):
    return simple_acceptance(base, current, HarnessConfig(harness_revision="v2", **kw))


def test_policy_selection():
    simple = HarnessConfig(harness_revision="v2")
    assert simple.simple_verification
    assert manifest(simple, "full")["policy_revision"] == "v2.5"
    assert not HarnessConfig().simple_verification
    strict = HarnessConfig(harness_revision="v2", verification_policy="strict")
    assert not strict.simple_verification
    assert manifest(strict, "full")["policy_revision"] == "v2.2"
    for mode in ("assist", "proof", "shadow"):
        cfg = HarnessConfig(harness_revision="v2", review={"mode": mode})
        assert not cfg.simple_verification
        cfg.verification_policy = "simple"
        with pytest.raises(ValueError, match="review off"):
            cfg.validate_revision("full")
    with pytest.raises(ValueError, match="requires v2"):
        HarnessConfig(verification_policy="simple").validate_revision("full")


def test_equal_counts_and_changed_reasons():
    base = suite(A)
    assert decide(base, suite())[0] == "passed"
    assert decide(suite(), suite(A))[0] == "regression"
    for current, name in [(suite(B), B), (suite(A, "TypeError: changed"), A)]:
        verdict, facts = decide(base, current)
        assert verdict == "regression"
        assert facts["new_failures"] == [name] and not facts["existing_failures"]
    changed_frame = suite(A, frame="other")
    assert compare(base, changed_frame) == "regression"
    verdict, facts = decide(base, changed_frame)
    assert verdict == "known" and facts["existing_failures"] == [A]


def test_operator_requirements():
    assert decide(suite(A), suite(A), required_tests=[B])[0] == "known"
    assert decide(suite(A), suite(A), case_tests={"case": A})[0] == "regression"
    verdict, details = decide(suite(), suite(), required_tests=["missing"])
    assert verdict == "inconclusive" and details["missing"] == ["missing"]


@pytest.mark.parametrize(
    "changes",
    [
        dict(executed_ids=(A, "replacement")),
        dict(executed_ids=()),
        dict(executed_ids=(A,), executed=1, skipped=1, skipped_ids=(B,)),
        dict(executed_ids=(A, A)),
        dict(executed=0),
        dict(errors=1),
        dict(deselected=1),
        dict(scope="other"),
        dict(plan="new"),
        dict(runner="other"),
        dict(xpassed_ids=(B,)),
        dict(stages=(suite(),)),
        dict(status="inconclusive"),
    ],
)
def test_inadequate_comparison(changes):
    assert decide(suite(), suite().model_copy(update=changes))[0] == "inconclusive"


def test_compound_stage():
    before = suite().model_copy(update=dict(stages=(suite(),)))
    after = suite().model_copy(update=dict(stages=(suite(A),)))
    assert decide(before, after)[0] == "regression"


@pytest.mark.parametrize(
    "exit_code,syntax,cleanup,expected",
    [
        (0, True, True, "passed"),
        (0, False, True, "regression"),
        (1, True, True, "symptom_failed"),
        (124, True, True, "timeout"),
        (127, True, True, "inconclusive"),
        (0, True, False, "blocked"),
    ],
)
async def test_replica(monkeypatch, exit_code, syntax, cleanup, expected):
    loop = AgentLoop(HarnessConfig(harness_revision="v2"), None, "issue", llm=ScriptedLLM([]))
    loop.candidate = candidates.Candidate("patch", ("a.py",), "p")
    loop.example = Mock(key="e", run=AsyncMock(return_value=(exit_code == 0, exit_code, "")))
    fresh = Mock(
        _run_init_stage=AsyncMock(),
        _cleanup=AsyncMock(return_value=cleanup),
        _run_suite=AsyncMock(return_value=Mock(output="ok", exit_code=0)),
    )
    fresh.sandbox.path_exists = AsyncMock(return_value=True)
    fresh.sandbox.config.workspace_dir = "/workspace"
    loop._replica = lambda: fresh
    loop._suite_ok = lambda run: (True, set())
    loop.last_check = suite()
    loop.check_status = "passed"
    audit = AsyncMock(return_value=loop.candidate)
    monkeypatch.setattr(candidates, "freeze", audit)
    monkeypatch.setattr(
        PostEditHookRunner,
        "run_syntax_check",
        AsyncMock(return_value=Mock(passed=syntax, output="error")),
    )
    if cleanup:
        result = await candidates.verify_clean(loop, "patch_complete")
        assert result[0] == (expected == "passed")
        assert loop.check_status == expected
    else:
        with pytest.raises(SandboxError):
            await candidates.verify_clean(loop, "patch_complete")
    assert audit.await_count == 2
    fresh._cleanup.assert_awaited_once()
