"""Tests for repopilot.exceptions."""

from __future__ import annotations

import pytest

from repopilot.exceptions import (
    BudgetExhausted,
    GovernanceViolation,
    ModelError,
    RepoPilotError,
    ReproductionNotConfirmed,
    SandboxError,
    StagnationDetected,
)

SUBCLASSES = [
    GovernanceViolation,
    BudgetExhausted,
    SandboxError,
    StagnationDetected,
    ReproductionNotConfirmed,
    ModelError,
]


def test_base_is_exception() -> None:
    assert issubclass(RepoPilotError, Exception)


@pytest.mark.parametrize("exc_cls", SUBCLASSES)
def test_subclasses_derive_from_base(exc_cls: type[Exception]) -> None:
    assert isinstance(exc_cls(), RepoPilotError)
    assert exc_cls.__bases__ == (RepoPilotError,)


@pytest.mark.parametrize("exc_cls", SUBCLASSES)
def test_caught_by_base_class_with_message(exc_cls: type[Exception]) -> None:
    with pytest.raises(RepoPilotError, match="details here"):
        raise exc_cls("details here")


def test_subclasses_are_distinct() -> None:
    with pytest.raises(GovernanceViolation):
        try:
            raise GovernanceViolation("blocked")
        except BudgetExhausted:  # pragma: no cover - must not match
            pytest.fail("GovernanceViolation was caught as BudgetExhausted")
