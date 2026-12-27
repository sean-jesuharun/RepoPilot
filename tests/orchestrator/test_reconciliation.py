from unittest.mock import AsyncMock, Mock

import pytest

from repopilot.verification.common import checks as v
from repopilot.verification.common.stages import execute_checks


@pytest.mark.parametrize(
    "text",
    [
        "collected 2 items\nt.py::a PASSED\nt.py::b FAILED\n2 passed in 0.1s",
        "stage 1 failed\n1 passed in 0.1s",
        "step 2 exited with code 1\n1 passed in 0.1s",
        "t.py::a PASSED\nt.py::a SKIPPED\n1 passed, 1 skipped in 1s",
        "t.py::a PASSED\nPASSED t.py::b\n1 passed in 1s",
        "t.py::a FAILED\n1 passed in 0.1s",
        "t.py::a PASSED\n1 passed, 1 passed in 0.1s",
        "test_a (test_a.C) ... FAIL\nRan 1 test in 0.1s\nOK",
        "test_a (C) ... ok\ntest_a (C) ... ok\nRan 2 tests in 0.1s\nOK",
        "test_a (C) ... ok\nRan 2 tests in 0.1s\nOK",
        "test_a (C) ... skipped 'why'\nRan 1 test in 0.1s\nOK",
        "FAILED (failures=1)\n1 passed in 0.1s",
        "folder with space/t.py::test FAILED\n1 passed in 1s",
        "x::t FAILED\n1 passed in 1s",
        "  t.py::a FAILED\n1 passed in 1s",
        "test_a (C) ... FAIL\n1 passed in 1s",
        "test_a (C) ... ok\n1 passed in 1s",
        "FAILED\n1 passed in 1s",
        "SKIPPED [1] t.py:4: not available\n1 passed in 1s",
        "t.py::a PASSED\nt.py::b XFAIL\nXFAIL t.py::c - x\n1 passed, 1 xfailed in 1s",
        "XPASS t.py::a\n1 passed in 1s",
        "t.py::a PASSED\n  FAILED t.py::b - error\n1 passed in 1s",
        "PASSED t.py::x\nRan 1 test in 1s\nOK",
        "t.py::a PASSED\nt.py::b XPASS\n1 passed, 1 xpassed in 1s",
    ],
)
def test_reject_false_green(text):
    assert v.classify(0, text).status == "inconclusive"


@pytest.mark.parametrize(
    "detail",
    [
        "FAILED t.py::other - error\n1 failed",
        "ERROR t.py::a - error\n1 error",
        "FAILED t.py::a - error\nFAILED t.py::a - error\n2 failed",
    ],
)
def test_failure_detail_must_match(detail):
    assert v.classify(1, "t.py::a FAILED\n" + detail + " in 0.2s").status == "inconclusive"


def test_exit_and_identity():
    red = "t.py::a PASSED\nt.py::b FAILED\nFAILED t.py::b - x\n1 failed, 1 passed in 0.2s"
    assert v.classify(1, red).status == "failures"
    assert v.classify(0, red).status == "inconclusive"
    ok = "test_a (t.C) ... ok\ntest_b (t.C) ... skipped 'x'\nRan 2 tests in 0.1s\nOK (skipped=1)"
    check = v.classify(0, ok)
    assert check.executed_ids == ("test_a (t.C)",) and check.skipped_ids == ("test_b (t.C)",)


def test_skip_and_xfail_details():
    log = (
        "t.py::a PASSED\nt.py::b SKIPPED\nt.py::c XFAIL\nSKIPPED [1] t.py:4: offline\n"
        "XFAIL t.py::c - known\n1 passed, 1 skipped, 1 xfailed in 1s"
    )
    assert v.classify(0, log).status == "passed"
    assert v.classify(0, log.replace("[1]", "[2]")).status == "inconclusive"
    assert v.classify(0, "1 passed in 1s", scope="pytest -vv").status == "inconclusive"


async def test_compound_scope():
    sandbox = Mock()
    ok = "a.py::test_a PASSED\n1 passed in 1s"
    other = ok.replace("a.py", "b.py")
    scope = "python -m pytest a.py && pytest b.py"
    sandbox.exec_as_agent = AsyncMock(side_effect=[(0, ok, ""), (0, other, "")])
    code, log, stages = await execute_checks(sandbox, "id", scope)
    assert v.classify(code, log, scope=scope).status == "inconclusive"
    green = v.classify(code, log, scope=scope, stages=stages)
    assert green.status == "passed" and green.executed == 2
    assert [s.exit_code for s in green.stages] == [0, 0]
    sandbox.exec_as_agent = AsyncMock(return_value=(1, "stage 1 failed", ""))
    code, log, stages = await execute_checks(sandbox, "id", scope)
    assert code == 1 and len(stages) == 1 and sandbox.exec_as_agent.await_count == 1
    assert v.classify(code, log, scope=scope, stages=stages).status == "inconclusive"
    assert v.classify(0, ok, scope="false; pytest").status == "inconclusive"
    assert v.classify(0, ok, scope="pytest -k 'a && b'").status == "passed"
