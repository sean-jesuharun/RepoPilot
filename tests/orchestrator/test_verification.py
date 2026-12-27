import pytest

from repopilot.verification.common.checks import classify
from repopilot.verification.contextual.assessment import compare


@pytest.mark.parametrize(
    ("code", "output", "status"),
    [
        (5, "", "inconclusive"),
        (0, "0 passed in 1s", "inconclusive"),
        (1, "No module named pytest", "setup"),
        (124, "", "timeout"),
        (0, "Ran 2 tests in 1s\nOK", "passed"),
        (0, "2 passed in 0.2s", "passed"),
        (1, "1 failed in 0.2s", "inconclusive"),
        (1, "FAILED x - truncated...\n1 failed in 1s", "inconclusive"),
    ],
)
def test_status(code, output, status):
    assert classify(code, output).status == status


def test_changed_cause():
    def check(reason):
        return classify(1, f"FAILED a.py::x - {reason}\n1 failed, 2 passed in 0.1s")

    base = check("ValueError: 1")
    assert compare(base, base) == "known"
    assert compare(base, check("ValueError: 2")) == "regression"
    assert compare(base, classify(0, "2 passed in 1s")) == "inconclusive"
    assert compare(base, classify(0, "3 passed in 1s")) == "passed"


def test_identity_and_phase():
    base = classify(0, "a.py::test_a PASSED\n1 passed in 1s")
    assert compare(base, classify(0, "a.py::test_b PASSED\n1 passed in 1s")) == "inconclusive"
    assert classify(0, "Ran 2 tests in 1s\nOK (skipped=2)").status == "inconclusive"
    failed = classify(1, "FAILED t - ValueError: x\n1 failed in 1s")
    error = classify(1, "ERROR t - ValueError: x\n1 error in 1s")
    assert compare(failed, error) == "regression"


def test_waiver_requires_review_and_exact_provenance():
    from repopilot.models import HarnessConfig
    from repopilot.verification.contextual.assessment import acceptance

    name = "a.py::test_other"
    red = classify(1, f"{name} FAILED\nFAILED {name} - ValueError: old\n1 failed in 1s")
    cfg = HarnessConfig(
        unrelated_failures={
            name: dict(
                base="base",
                signature="FAILED ValueError: old",
                justification="Independent calendar defect",
            )
        }
    )
    assert acceptance(red, red, cfg, "base", "divide")[0] == "known"
    assert acceptance(red, red, cfg, "other", "divide")[0] == "inconclusive"
    assert acceptance(red, red, cfg, "base", name)[0] == "regression"
    cfg.required_tests = ("b.py::test_missing",)
    assert acceptance(red, red, cfg, "base", "divide")[0] == "inconclusive"


def test_accounting():
    assert classify(0, "collected 7 items\n1 passed in 0.4s").status == "inconclusive"
    assert classify(0, "collected 7 items\n1 passed, 6 deselected in 0.4s").status == "passed"
    error = classify(1, "ERROR t.py::test_a - RuntimeError: bad setup\n1 error in 0.20s")
    assert error.errors == 1 and not error.executed
    assert compare(error, error) == "inconclusive"
    assert classify(0, "Ran 2 tests in 1.0s\nOK (skipped=1)").skipped == 1
    assert classify(0, "1 failed in 1s\n1 passed in 2s").status == "inconclusive"


def test_scope_frame_and_skip_identity():
    fail = ": ValueError\nFAILED t.py::test_a - ValueError: v\n1 failed in 1s"
    assert compare(classify(1, "a.py:12" + fail), classify(1, "b.py:14" + fail)) == "regression"
    assert (
        compare(classify(0, "1 passed in 1s", scope="a"), classify(0, "1 passed in 1s", scope="b"))
        == "inconclusive"
    )

    def suite(name):
        return classify(0, f"a.py::test_a PASSED\na.py::{name} SKIPPED\n1 passed, 1 skipped in 1s")

    assert compare(suite("a"), suite("b")) == "inconclusive"


async def test_unmatched_subset():
    from unittest.mock import AsyncMock, Mock

    from repopilot.tools.hooks import PostEditHookRunner

    sandbox = Mock()
    sandbox.exec_as_agent = AsyncMock(return_value=(0, "1 passed in 1s", ""))
    sandbox.config.workspace_dir = "/workspace"
    hooks = PostEditHookRunner(sandbox, "id", Mock(), "ruff", "pytest")
    hooks.scoped = True
    hooks.base_check = classify(0, "3 passed in 1s", scope="pytest")
    hooks.list_test_files = AsyncMock(return_value=["tests/test_a.py"])
    result = await hooks.run_tests("a.py")
    assert "comparison_unavailable" in result.output and result.passed


def test_frame_function_and_named_obligation():
    from repopilot.models import HarnessConfig
    from repopilot.verification.contextual.assessment import acceptance

    def red(func, line):
        return classify(
            1,
            f"src/logic.py:{line}: in {func}\nFAILED a.py::test_case - KeyError: k\n1 failed in 1s",
        )

    assert compare(red("parse", 10), red("render", 10)) == "regression"
    assert compare(red("parse", 10), red("parse", 12)) == "known"
    green = classify(0, "tests/test_a.py::test_a PASSED\n1 passed in 1s")
    verdict, evidence = acceptance(
        green, green, HarnessConfig(), "base", "Check tests/test_b.py::test_b."
    )
    assert verdict == "inconclusive" and evidence["missing"] == ["tests/test_b.py::test_b"]
