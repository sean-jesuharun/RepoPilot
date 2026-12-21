"""Token, step, and retry budget enforcement (Module 10)."""

from __future__ import annotations

from repopilot.exceptions import BudgetExhausted
from repopilot.models import BudgetConfig


class BudgetManager:
    """Tracks and enforces step, retry, and token budgets.

    Each ``consume_*`` call records usage first, then raises :class:`BudgetExhausted` if
    the limit is passed. ``max_steps`` steps and ``max_retries`` retries are allowed;
    the next one raises. Tokens raise once the running total reaches
    ``max_total_tokens``. :attr:`exhausted` names the budget that ran out (``"steps"``,
    ``"retries"`` or ``"tokens"``) for telemetry.

    ``max_step_tokens`` is not enforced as an error, since one long prompt shouldn't end
    a run. :meth:`exceeds_step_limit` lets the agent loop decide to shrink its context
    instead.
    """

    def __init__(self, config: BudgetConfig) -> None:
        """Start with nothing consumed."""
        self.config = config
        self._steps = 0
        self._retries = 0
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self.exhausted: str | None = None

    def consume_step(self) -> None:
        """Count one agent loop iteration. Raises BudgetExhausted past ``max_steps``."""
        self._steps += 1
        if self._steps > self.config.max_steps:
            self.exhausted = "steps"
            raise BudgetExhausted(f"Step budget exhausted: {self.config.max_steps} steps allowed.")

    def consume_retry(self) -> None:
        """Count one PATCH->VERIFY retry. Raises BudgetExhausted past ``max_retries``."""
        self._retries += 1
        if self._retries > self.config.max_retries:
            self.exhausted = "retries"
            raise BudgetExhausted(
                f"Retry budget exhausted: {self.config.max_retries} retries allowed."
            )

    def consume_tokens(self, prompt_tokens: int, completion_tokens: int) -> None:
        """Add one LLM call's tokens. Raises BudgetExhausted once the total is reached."""
        if prompt_tokens < 0 or completion_tokens < 0:
            raise ValueError("Token counts cannot be negative.")
        self._prompt_tokens += prompt_tokens
        self._completion_tokens += completion_tokens
        if self.tokens_consumed >= self.config.max_total_tokens:
            self.exhausted = "tokens"
            raise BudgetExhausted(
                f"Token budget exhausted: {self.tokens_consumed:,} of "
                f"{self.config.max_total_tokens:,} tokens used."
            )

    def exceeds_step_limit(self, prompt_tokens: int) -> bool:
        """Whether one call's prompt is over ``max_step_tokens``."""
        return prompt_tokens > self.config.max_step_tokens

    @property
    def steps_used(self) -> int:
        """Steps consumed so far."""
        return self._steps

    @property
    def retries_used(self) -> int:
        """Retries consumed so far."""
        return self._retries

    @property
    def steps_remaining(self) -> int:
        """Steps left (never negative)."""
        return max(0, self.config.max_steps - self._steps)

    @property
    def retries_remaining(self) -> int:
        """Retries left (never negative)."""
        return max(0, self.config.max_retries - self._retries)

    @property
    def tokens_consumed(self) -> int:
        """Prompt plus completion tokens used so far."""
        return self._prompt_tokens + self._completion_tokens

    @property
    def tokens_remaining(self) -> int:
        """Tokens left (never negative)."""
        return max(0, self.config.max_total_tokens - self.tokens_consumed)

    def get_budget_summary(self) -> str:
        """Return a human-readable budget status for injection into prompts."""
        c = self.config
        return (
            f"Steps: {min(self._steps, c.max_steps)}/{c.max_steps} used "
            f"({self.steps_remaining} left) | "
            f"Retries: {min(self._retries, c.max_retries)}/{c.max_retries} used "
            f"({self.retries_remaining} left) | "
            f"Tokens: {self.tokens_consumed:,}/{c.max_total_tokens:,} used "
            f"({self.tokens_remaining:,} left)"
        )
