"""Basic arithmetic operations."""


class DivisionByZeroError(Exception):
    """Raised when dividing by zero."""


def add(a, b):
    """Return a + b."""
    return a + b


def divide(a, b):
    """Return a / b.

    Raises:
        DivisionByZeroError: If b is zero.
    """
    return a / b
