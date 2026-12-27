"""Custom exception hierarchy for RepoPilot."""

from __future__ import annotations


class RepoPilotError(Exception):
    """Base exception for all RepoPilot errors."""


class GovernanceViolation(RepoPilotError):
    """Raised when the agent attempts a blocked action (edit test file, destructive command)."""


class BudgetExhausted(RepoPilotError):
    """Raised when step, retry, or token budgets are exhausted."""


class SandboxError(RepoPilotError):
    """Raised when Docker sandbox operations fail."""


class SandboxFileNotFoundError(SandboxError):
    """Raised when a file requested from the sandbox does not exist."""


class SandboxPermissionError(SandboxError):
    """Raised when the OS inside the sandbox denies a write (e.g. a locked test file)."""


class StagnationDetected(RepoPilotError):
    """Raised when the agent produces the same error hash consecutively."""


class ReproductionNotConfirmed(RepoPilotError):
    """Raised when trying to transition past REPRODUCE without confirmed reproduction."""


class ModelError(RepoPilotError):
    """Raised when the LLM client encounters an unrecoverable error."""


class RunStopped(Exception):
    """Stop a run with a controlled failure reason."""
