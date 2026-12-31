"""Tests for the calculate tool's expression evaluator."""

import math

import pytest

from app.mcp.tools import _evaluate_expression, calculate


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 2", 4),
        ("7 // 2", 3),
        ("7 % 4", 3),
        ("-3 * (2 + 1)", -9),
        ("2 ** 10", 1024),
        ("pow(2, 10)", 1024),
        ("pow(2, 10, 1000)", 24),
        ("sqrt(16)", 4.0),
        ("max(1, 2, 3)", 3),
        ("sum([1, 2, 3])", 6),
        ("round(pi, 2)", 3.14),
        ("abs(-5)", 5),
        ("  1 + 1  ", 2),
    ],
)
def test_evaluates_arithmetic(expression: str, expected: float) -> None:
    assert _evaluate_expression(expression) == expected


def test_evaluates_float_functions() -> None:
    assert math.isclose(_evaluate_expression("sin(pi / 2) + log(e)"), 2.0)


@pytest.mark.timeout(10)
@pytest.mark.parametrize(
    "expression",
    [
        "round(1, -999999999)",
        "round(-1, -999999999)",
        "round(0, -999999999)",
        "round(9 ** 100, -999999999)",
        "round(1, -(10 ** 100))",
    ],
)
def test_round_does_not_compute_a_huge_power_of_ten(expression: str) -> None:
    assert _evaluate_expression(expression) == 0


@pytest.mark.parametrize("number", [0, 1, 4, 5, 6, 15, 25, 50, 51, 99, 500, 501, 12345, 10**20])
@pytest.mark.parametrize("ndigits", [-80, -21, -20, -5, -4, -3, -2, -1, 0, 1, 400])
def test_round_matches_the_builtin(number: int, ndigits: int) -> None:
    assert _evaluate_expression(f"round({number}, {ndigits})") == round(number, ndigits)
    assert _evaluate_expression(f"round(-{number}, {ndigits})") == round(-number, ndigits)
    assert _evaluate_expression(f"round({number}.5, {ndigits})") == round(number + 0.5, ndigits)


@pytest.mark.parametrize(
    "expression",
    [
        "().__class__.__base__.__subclasses__()",
        "(1).__class__",
        "__import__('os').system('true')",
        "open('/etc/passwd')",
        "[x for x in (1, 2)]",
        "(lambda: 1)()",
        "max.__self__",
        "'a' * 3",
        "pi[0]",
        "round(1.234, ndigits=1)",
        "1 if 2 else 3",
        "True",
        "unknown_name",
        "1 << 100",
    ],
)
def test_rejects_anything_but_arithmetic(expression: str) -> None:
    with pytest.raises((ValueError, SyntaxError)):
        _evaluate_expression(expression)


@pytest.mark.parametrize(
    "expression",
    ["9 ** 9 ** 9", "pow(9, 9 ** 9)", "(9 ** 100) ** 100", "2 ** 101", "1 + " * 150 + "1"],
)
def test_rejects_expressions_that_could_exhaust_resources(expression: str) -> None:
    with pytest.raises(ValueError):
        _evaluate_expression(expression)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("sum([5] * 4)", 20),
        ("sum([100] * 12)", 1200),
        ("max([1] * 2)", 1),
        ("[1, 2] * 3", [1, 2, 1, 2, 1, 2]),
        ("3 * (1, 2)", [1, 2, 1, 2, 1, 2]),
        ("[[1, 2]] * 2", [[1, 2], [1, 2]]),
        ("[1, 2] * 0", []),
        ("[1, 2] * -1", []),
        ("[] * 10**9", []),
        ("sum([1] * 1000)", 1000),
    ],
)
def test_evaluates_bounded_list_repetition(expression: str, expected: object) -> None:
    assert _evaluate_expression(expression) == expected


@pytest.mark.parametrize(
    "expression",
    [
        "[0] * 1001",
        "[0] * 999999999",
        "[0] * 10**9",
        "10**9 * [0]",
        "(0, 0) * 10**9",
        "10**9 * (0, 0)",
        "sum([0] * 10**9)",
        "max([0], [1]) * 10**9",
        "[[0] * 10**6] * 10**6",
        # Empty lists still take up an element each.
        "[[]] * 10**9",
        # Every level is within the limit; only the nested total is over it.
        "[[0] * 1000] * 1000",
        "[[[0] * 10] * 10] * 10",
    ],
)
def test_rejects_oversized_list_repetition(expression: str) -> None:
    with pytest.raises(ValueError, match="repeated list is too large"):
        _evaluate_expression(expression)


def test_calculate_reports_oversized_list_repetition_as_tool_error() -> None:
    response = calculate({"expression": "[0] * 10**9"})
    assert response.isError is True
    assert "repeated list is too large" in response.content[0].text


def test_calculate_reports_result() -> None:
    response = calculate({"expression": "2 + 2"})
    assert response.isError is False
    assert response.content[0].text.startswith("Result: 4")


def test_calculate_reports_rejected_expression_as_tool_error() -> None:
    response = calculate({"expression": "().__class__"})
    assert response.isError is True
    assert "Error evaluating expression" in response.content[0].text
