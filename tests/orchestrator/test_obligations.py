import ast
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from repopilot.models import HarnessConfig
from repopilot.verification.common.checks import classify
from repopilot.verification.contextual.requirements import assess, circular_checks, visible_cases


def test_literal_data_only():
    assert visible_cases("render(1, 'a') and render( 1,\"a\" ) or render(-2,False)") == {
        "render(1, 'a')",
        "render(-2, False)",
    }
    assert "render" not in str(visible_cases("render(x + dangerous())"))
    assert "<case limit exceeded>" in visible_cases(" ".join(f"fn({i})" for i in range(40)))


def test_correlated_producer():
    source = """
for arg in cases:
    expected = printer(expand(arg))
    actual = printer(arg)
    assert actual == expected
"""
    assert list(circular_checks(ast.parse(source))) == [5]
    assert not list(
        circular_checks(ast.parse(source.replace("printer(expand(arg))", "reference(arg)")))
    )
    assert list(circular_checks(ast.parse("assert show(x) == show(y)")))


async def evaluate(
    script,
    source="",
    status="PASSED",
    links=None,
    issue="parse(0) and parse(2) must raise InvalidInputError.",
):
    loop = SimpleNamespace(
        issue_text=issue,
        example=SimpleNamespace(script=script),
        config=HarnessConfig(case_tests=links or {}),
    )
    box = SimpleNamespace(get_file_content=AsyncMock(return_value=source))
    check = classify(0, f"tests/test_ok.py::test_parse {status}\n1 passed in 0.2s")
    return await assess(loop, SimpleNamespace(sandbox=box, container_id="c"), True, check)


SCRIPT = (
    "try:\n    parse(2)\nexcept InvalidInputError:\n    pass\nelse:\n    raise AssertionError()"
)
TEST = "def test_parse():\n    with pytest.raises(InvalidInputError):\n        parse(0)"


async def test_two_distinct_observations():
    result = await evaluate(SCRIPT, TEST)
    assert result["complete"]
    assert result["covered"] == {
        "parse(2)": "example:2",
        "parse(0)": "tests/test_ok.py::test_parse",
    }
    assert (await evaluate(SCRIPT, TEST.replace("parse(0)", "parse(2)")))["missing"] == ["parse(0)"]


@pytest.mark.parametrize(
    "source",
    [
        "def test_parse():\n    parse(0)",
        "def test_parse():\n    assert parse(0) == 42",
        "def test_parse():\n    assert parse(0)",
        "def test_parse():\n    if False:\n        assert parse(0)",
        TEST.replace("InvalidInputError", "Exception"),
        TEST.replace("test_parse", "test_different"),
        "def test_parse(",
        "def test_parse():\n    return\n    assert parse(0)",
    ],
)
async def test_no_credit_for_unchecked_inputs(source):
    assert not (await evaluate(SCRIPT, source))["complete"]


async def test_explicit_obligation():
    assert not (await evaluate(SCRIPT, TEST, links={"parse(0)": "missing"}))["complete"]
    assert (await evaluate(SCRIPT, links={"parse(0)": "tests/test_ok.py::test_parse"}))["complete"]


async def test_expected_exceptions_are_case_specific():
    issue = "parse(2) must raise InvalidInputError. parse(0) should raise WrongTypeError."
    assert (await evaluate(SCRIPT, TEST, issue=issue))["missing"] == ["parse(0)"]
    source = TEST.replace("InvalidInputError", "WrongTypeError")
    assert (await evaluate(SCRIPT, source, issue=issue))["complete"]
    issue = "parse(2) must raise InvalidInputError. parse(0) should work."
    assert (await evaluate(SCRIPT + "\nassert parse(0) == 1", issue=issue))["complete"]
    issue = "It must raise InvalidInputError for both parse(0) and parse(2)."
    assert (await evaluate(SCRIPT + "\nassert parse(0) == 1", issue=issue))["missing"] == [
        "parse(0)"
    ]


ROUND_TRIP = """
values = Box(range_of(3))
original = Group({'values': values})
packed = original.encode()
unused = packed.decode('other')
assert original.identical(packed.decode('x'))
"""


@pytest.mark.parametrize(
    "comparison", ["original.identical(packed.decode('x'))", "original == packed.decode('x')"]
)
async def test_round_trip_uses_only_the_asserted_path(comparison):
    issue = "Round trip with range_of(3) and packed.decode('x')."
    script = ROUND_TRIP.split("assert ")[0] + "assert " + comparison
    assert (await evaluate(script, issue=issue))["complete"]
    evidence = await evaluate(script, issue=issue + " Also check packed.decode('other').")
    assert evidence["missing"] == ["packed.decode('other')"]


@pytest.mark.parametrize(
    "change",
    [
        "original.identical(original)",
        "original.ignore(packed.decode('x'))",
        "original.identical(something.decode('x'))",
        "original.identical(packed.decode('x')) if False else True",
    ],
)
async def test_unrelated_inputs_do_not_establish_a_round_trip(change):
    issue = "Round trip with range_of(3) and packed.decode('x')."
    script = ROUND_TRIP.split("assert ")[0] + "assert " + change
    assert not (await evaluate(script, issue=issue))["complete"]


async def test_round_trip_reassignment_invalidates_origin():
    issue = "Round trip with range_of(3) and packed.decode('x')."
    script = ROUND_TRIP.replace("assert ", "original = empty()\nassert ")
    assert not (await evaluate(script, issue=issue))["complete"]
    issue = "packed.decode('x') must raise FormatError."
    assert not (await evaluate(ROUND_TRIP, issue=issue))["complete"]
