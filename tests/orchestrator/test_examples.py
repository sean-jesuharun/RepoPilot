from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from repopilot.verification.common.examples import Example


@pytest.mark.parametrize(
    "err", ["NameError: not defined", "ModuleNotFoundError: not installed", "AssertionError", "bad"]
)
def test_reject_invalid(err):
    with pytest.raises(ValueError):
        Example("import sys\nprint(sys.version)", err, "plan")


async def test_case():
    script = "import calculator\nassert calculator.f(), 'not fixed'"
    expected = "AssertionError: not fixed"
    case = Example(script, expected, "base")
    assert case.key != Example(script + "\n", expected, "base").key
    execute = AsyncMock()
    loop = SimpleNamespace(
        plan=SimpleNamespace(fingerprint="base"),
        container_id="cid",
        sandbox=SimpleNamespace(exec_as_agent=execute),
    )
    traceback = (
        'repopilot-checkout-loaded\nTraceback (most recent call last):\n  File "<string>", line 2\n'
    )
    for code, text, ok in [
        (1, traceback + expected, True),
        (124, traceback + expected, False),
        (1, expected, False),
        (1, traceback + "ValueError: wrong", False),
    ]:
        execute.return_value = (code, "", text)
        assert (await case.run(loop, base=True))[0] == ok
    execute.return_value = (0, "", "")
    assert not (await case.run(loop, base=False))[0]
    loop.plan.fingerprint = "changed"
    with pytest.raises(ValueError):
        await case.run(loop, base=True)
