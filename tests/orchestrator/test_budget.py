"""Tests for repopilot.orchestrator.budget and the StagnationDetector."""

from __future__ import annotations

import pytest

from repopilot.exceptions import BudgetExhausted, StagnationDetected
from repopilot.models import BudgetConfig
from repopilot.orchestrator.budget import BudgetManager
from repopilot.orchestrator.state_machine import StagnationDetector


@pytest.fixture
def budget() -> BudgetManager:
    return BudgetManager(
        BudgetConfig(max_steps=3, max_retries=2, max_total_tokens=5000, max_step_tokens=1000)
    )


# --- Plan §13.4 ---


def test_initial_budget_values(budget: BudgetManager) -> None:
    assert (budget.steps_remaining, budget.retries_remaining) == (3, 2)
    assert (budget.tokens_consumed, budget.tokens_remaining) == (0, 5000)
    assert budget.exhausted is None


def test_consume_step_decrements(budget: BudgetManager) -> None:
    budget.consume_step()
    assert budget.steps_remaining == 2
    assert budget.steps_used == 1


def test_consume_step_raises_at_limit(budget: BudgetManager) -> None:
    for _ in range(3):
        budget.consume_step()
    assert budget.steps_remaining == 0
    with pytest.raises(BudgetExhausted, match="Step budget exhausted: 3 steps allowed"):
        budget.consume_step()
    assert budget.exhausted == "steps"
    assert budget.steps_remaining == 0  # Never negative.


def test_consume_retry_raises_at_limit(budget: BudgetManager) -> None:
    budget.consume_retry()
    budget.consume_retry()
    with pytest.raises(BudgetExhausted, match="Retry budget exhausted: 2 retries allowed"):
        budget.consume_retry()
    assert budget.exhausted == "retries"


def test_consume_tokens_accumulates(budget: BudgetManager) -> None:
    budget.consume_tokens(1000, 0)
    budget.consume_tokens(1500, 500)
    assert budget.tokens_consumed == 3000
    assert budget.tokens_remaining == 2000


def test_consume_tokens_raises_at_limit(budget: BudgetManager) -> None:
    budget.consume_tokens(4000, 900)
    with pytest.raises(BudgetExhausted, match="5,100 of 5,000 tokens used"):
        budget.consume_tokens(100, 100)
    assert budget.exhausted == "tokens"
    assert budget.tokens_consumed == 5100  # Recorded before raising.
    assert budget.tokens_remaining == 0


def test_consume_tokens_raises_when_exactly_reached(budget: BudgetManager) -> None:
    with pytest.raises(BudgetExhausted):
        budget.consume_tokens(4000, 1000)


def test_negative_tokens_rejected(budget: BudgetManager) -> None:
    with pytest.raises(ValueError):
        budget.consume_tokens(-1, 0)


def test_step_token_limit_is_advisory(budget: BudgetManager) -> None:
    assert budget.exceeds_step_limit(1001)
    assert not budget.exceeds_step_limit(1000)
    budget.consume_tokens(1500, 0)  # A big single call doesn't raise by itself.


def test_budget_summary_is_readable(budget: BudgetManager) -> None:
    budget.consume_step()
    budget.consume_retry()
    budget.consume_tokens(1200, 34)
    assert budget.get_budget_summary() == (
        "Steps: 1/3 used (2 left) | Retries: 1/2 used (1 left) | "
        "Tokens: 1,234/5,000 used (3,766 left)"
    )


# --- StagnationDetector (plan §13.3 / §13.4) ---


def test_stagnation_detector_allows_different_errors() -> None:
    detector = StagnationDetector()
    detector.record_error("aaaa")
    detector.record_error("bbbb")
    detector.record_error("aaaa")  # Not consecutive with the first "aaaa".


def test_stagnation_detector_raises_on_consecutive_same() -> None:
    detector = StagnationDetector()
    detector.record_error("aaaa")
    with pytest.raises(StagnationDetected, match=r"hash aaaa.*2 times in a row"):
        detector.record_error("aaaa")


def test_stagnation_detector_reset_clears_history() -> None:
    detector = StagnationDetector()
    detector.record_error("aaaa")
    detector.reset()
    detector.record_error("aaaa")  # Counts as the first again.
    with pytest.raises(StagnationDetected):
        detector.record_error("aaaa")


def test_stagnation_threshold_is_configurable() -> None:
    detector = StagnationDetector(max_consecutive_duplicates=3)
    detector.record_error("x")
    detector.record_error("x")
    with pytest.raises(StagnationDetected):
        detector.record_error("x")
    with pytest.raises(ValueError):
        StagnationDetector(max_consecutive_duplicates=1)
