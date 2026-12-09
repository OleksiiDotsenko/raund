"""Формули: правильні вирази, власне округлення, межі на кожному кроці й навмисно шкідливі вирази."""

from decimal import Decimal

import pytest

from raund.formula import FormulaError, evaluate, fmt, norm_text, parse_number, same_number, same_text


@pytest.mark.parametrize("expr,data,expect", [
    ("0.1 + 0.2", {}, "0.3"),
    ("2 + n + n * m", {"n": 3, "m": 4}, "17"),
    ("(2 * x - 5) / (x ** 2 + 1)", {"x": 1}, "-1.5"),
    ("(2 * x - 5) / x * x + 1", {"x": 1}, "-2"),
    ("round(2.5)", {}, "3"), ("round(-2.5)", {}, "-3"), ("round(0.125, 2)", {}, "0.13"), ("round(3.14159, 3)", {}, "3.142"),
    ("-7 // 2", {}, "-4"), ("-7 % 2", {}, "1"), ("7 // 2", {}, "3"), ("7 % -2", {}, "-1"),
    ("mean(s)", {"s": [2, 3, 3, 4, 13]}, "5"), ("median(s)", {"s": [2, 3, 3, 4, 13]}, "3"),
    ("median([1, 2, 3, 4])", {}, "2.5"), ("mode(s)", {"s": [2, 3, 3, 4, 13]}, "3"),
    ("max(s) - min(s)", {"s": [5, 1, 9]}, "8"), ("max(3, 7, 2)", {}, "7"), ("sum(s)", {"s": [1, 2, 3]}, "6"),
    ("len(s)", {"s": [1, 2, 3]}, "3"), ("len('абв')", {}, "3"), ("abs(-4)", {}, "4"),
    ("sorted(s)", {"s": [3, 1, 2]}, "1, 2, 3"), ("count(s, 3)", {"s": [3, 1, 3]}, "2"),
    ("int(7.9)", {}, "7"), ("int(-7.9)", {}, "-7"), ("int('12')", {}, "12"), ("float('2,5')", {}, "2.5"),
    ("str(2.50)", {}, "2.5"), ("upper('ab')", {}, "AB"), ("lower('АБ')", {}, "аб"),
    ("concat('x', 1, '=', 2.0)", {}, "x1=2"), ("'а' + 'б'", {}, "аб"), ("s + [4]", {"s": [1]}, "1, 4"),
    ("when(x > 0, 'плюс', 'мінус')", {"x": 1}, "плюс"), ("when(x > 0, 1, 1 / 0)", {"x": 1}, "1"),
    ("when(x > 0, 1, 2)", {"x": -1}, "2"), ("1 < x <= 3", {"x": 3}, "так"), ("1 < x < 3", {"x": 3}, "ні"),
    ("x == 2 and not y", {"x": 2, "y": False}, "так"), ("x != 2 or y", {"x": 2, "y": True}, "так"),
    ("'a' < 'b'", {}, "так"), ("-x", {"x": 2}, "-2"), ("+x", {"x": 2}, "2"), ("2 ** 10", {}, "1024"),
    ("(10 ** 6) ** 2", {}, "1000000000000"), ("x", {"x": 1.25}, "1.25"), ("n", {"n": Decimal("3")}, "3"),
    ("(1, 2)", {}, "1, 2"), ("min('b', 'a')", {}, "a"),
])
def test_valid(expr, data, expect):
    assert fmt(evaluate(expr, data)) == expect


@pytest.mark.parametrize("expr,data", [
    ("__import__('os').system('ls')", {}), ("().__class__", {}), ("[x for x in s]", {"s": [1]}), ("lambda: 1", {}),
    ("s.append(1)", {"s": []}), ("open('x')", {}), ("s[0]", {"s": [1]}), ("x if x else 0", {"x": 1}),
    ("f'{x}'", {"x": 1}), ("print(1)", {}), ("round(x=1)", {}), ("None", {}), ("b'x'", {}), ("1j", {}),
    ("{1: 2}", {}), ("y", {}), ("1 / 0", {}), ("1 // 0", {}), ("1 % 0", {}), ("10 ** 11", {}), ("2 ** 0.5", {}),
    ("(10 ** 6 + 1) ** 2", {}), ("10 ** 12 + 1", {}), ("'ab' * 3", {}), ("[1] * 3", {}), ("'a' + 1", {}),
    ("'a' - 'b'", {}), ("'a' < 1", {}), ("mode([1, 1, 2, 2])", {}), ("mean([])", {}), ("max([])", {}),
    ("max(1, 'a')", {}), ("sum(1)", {}), ("abs(1, 2)", {}), ("len(5)", {}), ("int(1, 2)", {}), ("float(1, 2)", {}),
    ("str(1, 2)", {}), ("upper(1)", {}), ("count(1)", {}), ("count(1, 2)", {}), ("round(1, 2, 3)", {}),
    ("round(1, 11)", {}), ("round(1, 0.5)", {}), ("round('a')", {}), ("int('x')", {}), ("when(1, 2)", {}),
    ("-'a'", {}), ("mean(s)", {"s": [1, "a"]}), ("[[1]]", {}), ("1 +", {}), ("x" * 301, {}),
    ("+".join(["1"] * 60), {}), ("concat(" + ",".join(["'abcdefghij'"] * 21) + ")", {}),
    ("s + s", {"s": list(range(60))}), ("x", {"x": 10 ** 13}), ("x", {"x": object()}), ("x", {"x": [[1]]}),
    ("x", {"x": "я" * 201}), (123, {}),
])
def test_rejected(expr, data):
    with pytest.raises(FormulaError):
        evaluate(expr, data)


def test_compare_answers():
    assert parse_number(" −1,50 ") == Decimal("-1.50")
    assert parse_number("1 000") == Decimal("1000")
    assert parse_number("5.") == Decimal("5")
    assert parse_number("abc") is None and parse_number("1e5") is None and parse_number("") is None
    assert same_number("0,176", Decimal("0.17647"), 0.001)
    assert not same_number("0.18", Decimal("0.17647"), 0.001)
    assert same_number("-5.0", -5) and not same_number("x", 1) and not same_number("1", "abc")
    assert same_text("  МЕДІАНА ", "медіана") and same_text("=МЕДІАНА(A1 : A5)", "=медіана(a1:a5)")
    assert same_text("з’ясувати", "з'ясувати") and norm_text("H₂O.") == "ho"
    assert not same_text("медіана", "середнє")
