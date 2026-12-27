"""Minimized captures from the SymPy 11400 testbed's bin/test --verbose."""

import pytest

from repopilot.verification.common.checks import classify
from repopilot.verification.contextual.assessment import compare

SCOPE = (
    "PYTHONWARNINGS='ignore::UserWarning,ignore::SyntaxWarning' "
    "bin/test -C --verbose sympy/printing/tests/test_ccode.py"
)
GREEN = """============================= test process starts ==============================
random seed: 42367927
sympy/printing/tests/test_ccode.py[2]
test_printmethod ok
test_ccode_sqrt ok                                              [OK]

================== tests finished: 2 passed, in 0.25 seconds ==================
/testbed/sympy/core/basic.py:3: DeprecationWarning: deprecated
"""
MIXED = """============================= test process starts ==============================
sympy/printing/tests/test_probe.py[5]
test_pass ok
test_skip not available s
test_broken F
test_error E
test_expected f                                                           [FAIL]

_______________ sympy/printing/tests/test_probe.py:test_error ____________
  File "/testbed/sympy/printing/tests/test_probe.py", line 13, in test_error
    raise ValueError('unavailable')
ValueError: unavailable
_______________ sympy/printing/tests/test_probe.py:test_broken ___________
  File "/testbed/sympy/printing/tests/test_probe.py", line 10, in test_broken
    assert False
AssertionError: assertion failure

 tests finished: 1 passed, 1 failed, 1 skipped, 1 expected to fail,
1 exceptions, in 0.01 seconds
DO *NOT* COMMIT!
"""


def test_native():
    green = classify(0, GREEN, scope=SCOPE)
    assert green.status == "passed" and green.collected == green.executed == 2
    assert (
        green.runner == "sympy"
        and "sympy/printing/tests/test_ccode.py::test_ccode_sqrt" in green.executed_ids
    )
    assert (
        compare(green, classify(0, GREEN.replace("sqrt", "dummy"), scope=SCOPE)) == "inconclusive"
    )
    mixed = classify(1, MIXED, scope=SCOPE)
    assert mixed.status == "failures" and mixed.collected == 5
    assert (mixed.executed, mixed.errors, mixed.skipped) == (2, 1, 2)
    assert len(mixed.failures) == 2 and len(mixed.skipped_ids) == 2
    assert compare(mixed, mixed) == "inconclusive"


@pytest.mark.parametrize(
    "code,text",
    [
        (1, GREEN),
        (0, MIXED),
        (0, GREEN + GREEN),
        (0, GREEN.replace("[2]", "[3]")),
        (0, GREEN.replace("[OK]", "[FAIL]")),
        (0, GREEN.replace("test_ccode_sqrt", "test_printmethod")),
        (0, GREEN.replace("2 passed", "1 passed")),
        (0, GREEN.replace("test_printmethod ok", "")),
        (0, GREEN.replace("test_printmethod ok", "test_printmethod F")),
        (0, GREEN.replace("test_printmethod ok", "test_printmethod s")),
        (0, GREEN + "1 passed in 0.1s"),
        (1, MIXED.replace("1 failed", "1 skipped")),
        (1, MIXED.replace(".py:test_error", ".py:test_unknown")),
        (0, "tests finished: 30 passed, in 0.25 seconds"),
        (0, GREEN + "test_trailing F\n"),
    ],
)
def test_native_conflicts(code, text):
    assert classify(code, text, scope=SCOPE).status == "inconclusive"


def test_unsupported_separate():
    assert classify(0, "everything fine", scope="./custom-test").status == "unsupported_runner"
    assert classify(127, "not found", scope="./custom-test").status == "setup"
    assert classify(0, GREEN, scope="python -m pytest").status != "passed"
