import pytest
from calculator.math_ops import DivisionByZeroError, add, divide


def test_add():
    assert add(2, 3) == 5


def test_divide():
    assert divide(10, 2) == 5


def test_divide_negative():
    assert divide(-9, 3) == -3


def test_divide_by_zero_raises_documented_error():
    with pytest.raises(DivisionByZeroError):
        divide(10, 0)
