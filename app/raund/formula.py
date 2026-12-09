"""Формули відповідей (частина 2, 6.3).

Формулу пише автор теми, тому вона не виконується як програма: вираз розбирається
на дерево, і обчислюється лише білий список — числа й рядки, імена даних, дії
+ − * / // % **, порівняння й функції зі списку. Межі перевіряються на кожному кроці.
Обчислення — у десяткових дробах; round округлює половину від нуля (2,5 → 3).
"""

import ast
import re
from decimal import (ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal,
                     InvalidOperation, localcontext)

MAX_LEN = 300
MAX_NODES = 100
MAX_NUM = Decimal(10) ** 12
MAX_POW_BASE = Decimal(10) ** 6
MAX_STR = 200
MAX_LIST = 100
CTX = Context(prec=34, rounding=ROUND_HALF_UP)

FUNCS = {"round", "abs", "min", "max", "sum", "len", "mean", "median", "mode", "sorted",
         "int", "float", "str", "upper", "lower", "concat", "count", "when"}

_STRUCT = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp, ast.Call,
           ast.Name, ast.Constant, ast.List, ast.Tuple)
_OPS = (ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
        ast.USub, ast.UAdd, ast.Not, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
        ast.And, ast.Or)


class FormulaError(ValueError):
    pass


def parse(expr: str) -> ast.Expression:
    if not isinstance(expr, str):
        raise FormulaError("формула має бути рядком")
    if len(expr) > MAX_LEN:
        raise FormulaError(f"формула довша за {MAX_LEN} знаків")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        raise FormulaError("помилка запису формули") from None
    nodes = 0
    for node in ast.walk(tree):
        if isinstance(node, _OPS):
            continue
        if not isinstance(node, _STRUCT):
            raise FormulaError(f"недозволений елемент формули: {type(node).__name__}")
        nodes += 1
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCS:
                raise FormulaError("недозволена функція")
            if node.keywords:
                raise FormulaError("іменовані аргументи не дозволено")
        if isinstance(node, ast.Constant) and (
                node.value is None or not isinstance(node.value, (bool, int, float, str))):
            raise FormulaError("недозволене значення")
    if nodes > MAX_NODES:
        raise FormulaError(f"формула має понад {MAX_NODES} вузлів")
    return tree


# ---------- значення ----------

def _num(d: Decimal) -> Decimal:
    if not d.is_finite() or abs(d) > MAX_NUM:
        raise FormulaError("число поза межами (до 10¹²)")
    return d


def _check(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, Decimal):
        return _num(v)
    if isinstance(v, str):
        if len(v) > MAX_STR:
            raise FormulaError(f"рядок довший за {MAX_STR} знаків")
        return v
    if isinstance(v, list):
        if len(v) > MAX_LIST:
            raise FormulaError(f"список довший за {MAX_LIST} елементів")
        for e in v:
            if isinstance(e, list):
                raise FormulaError("вкладені списки не дозволено")
            _check(e)
        return v
    raise FormulaError("недозволене значення")


def to_value(x):
    """Дані з пакета (int, float, Decimal, str, bool, список) → значення формули."""
    if isinstance(x, bool):
        return x
    if isinstance(x, (int, float, Decimal)):
        return _num(Decimal(str(x)))
    if isinstance(x, str):
        return _check(x)
    if isinstance(x, (list, tuple)):
        return _check([to_value(e) for e in x])
    raise FormulaError("недозволене значення даних")


def fmt(v) -> str:
    """Як значення показується людині й порівнюється з відповіддю."""
    if isinstance(v, bool):
        return "так" if v else "ні"
    if isinstance(v, Decimal):
        if v == v.to_integral_value():
            s = str(int(v))
        else:
            s = format(v.normalize(), "f")
        return "0" if s in ("-0", "") else s
    if isinstance(v, list):
        return ", ".join(fmt(e) for e in v)
    return str(v)


def _is_num(v):
    return isinstance(v, Decimal) and not isinstance(v, bool)


def _need_num(v, what="дія"):
    if not _is_num(v):
        raise FormulaError(f"{what}: потрібне число")
    return v


def _need_list(v, what):
    if not isinstance(v, list):
        raise FormulaError(f"{what}: потрібен список")
    return v


def _truthy(v):
    if isinstance(v, bool):
        return v
    if _is_num(v):
        return v != 0
    if isinstance(v, (str, list)):
        return len(v) > 0
    return bool(v)


def _parse_num_str(s: str) -> Decimal:
    d = parse_number(s)
    if d is None:
        raise FormulaError(f"«{s}» — не число")
    return d


def _items(args, what):
    vals = args[0] if len(args) == 1 and isinstance(args[0], list) else list(args)
    if not vals:
        raise FormulaError(f"{what}: порожній список")
    if all(_is_num(x) for x in vals) or all(isinstance(x, str) for x in vals):
        return vals
    raise FormulaError(f"{what}: змішано числа й рядки")


def _median(xs):
    s = sorted(_need_num(x, "median") for x in xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _mode(xs):
    counts = {}
    for x in xs:
        counts[x] = counts.get(x, 0) + 1
    top = max(counts.values())
    modes = [k for k, c in counts.items() if c == top]
    if len(modes) != 1:
        raise FormulaError("мода не єдина: такі дані в пакеті не зберігаються")
    return modes[0]


def _call(name, args):
    if name == "round":
        if not 1 <= len(args) <= 2:
            raise FormulaError("round: один або два аргументи")
        x = _need_num(args[0], "round")
        n = args[1] if len(args) == 2 else Decimal(0)
        if not _is_num(n) or n != n.to_integral_value() or not 0 <= n <= 10:
            raise FormulaError("round: знаків після коми — ціле від 0 до 10")
        return x.quantize(Decimal(1).scaleb(-int(n)), rounding=ROUND_HALF_UP)
    if name == "abs":
        return abs(_need_num(args[0], "abs")) if len(args) == 1 else _bad(name)
    if name in ("min", "max"):
        vals = _items(args, name)
        return min(vals) if name == "min" else max(vals)
    if name == "sum":
        xs = _need_list(args[0], "sum") if len(args) == 1 else _bad(name)
        total = Decimal(0)
        for x in xs:
            total = _num(total + _need_num(x, "sum"))
        return total
    if name == "len":
        if len(args) != 1 or not isinstance(args[0], (list, str)):
            raise FormulaError("len: потрібен список або рядок")
        return Decimal(len(args[0]))
    if name == "mean":
        xs = _items(args, "mean")
        return sum((_need_num(x, "mean") for x in xs), Decimal(0)) / len(xs)
    if name == "median":
        return _median(_items(args, "median"))
    if name == "mode":
        return _mode(_items(args, "mode"))
    if name == "sorted":
        return sorted(_items(args, "sorted"))
    if name == "int":
        if len(args) != 1:
            _bad(name)
        x = _parse_num_str(args[0]) if isinstance(args[0], str) else _need_num(args[0], "int")
        return x.to_integral_value(rounding=ROUND_DOWN)
    if name == "float":
        if len(args) != 1:
            _bad(name)
        return _parse_num_str(args[0]) if isinstance(args[0], str) else _need_num(args[0], "float")
    if name == "str":
        return fmt(args[0]) if len(args) == 1 else _bad(name)
    if name in ("upper", "lower"):
        if len(args) != 1 or not isinstance(args[0], str):
            raise FormulaError(f"{name}: потрібен рядок")
        return args[0].upper() if name == "upper" else args[0].lower()
    if name == "concat":
        return "".join(fmt(a) for a in args)
    if name == "count":
        if len(args) != 2:
            _bad(name)
        return Decimal(sum(1 for e in _need_list(args[0], "count") if e == args[1]))
    raise FormulaError("недозволена функція")


def _bad(name):
    raise FormulaError(f"{name}: неправильна кількість аргументів")


def _binop(op, a, b):
    if isinstance(op, ast.Add):
        if _is_num(a) and _is_num(b):
            return a + b
        if isinstance(a, str) and isinstance(b, str):
            return a + b
        if isinstance(a, list) and isinstance(b, list):
            return a + b
        raise FormulaError("додавати можна числа до чисел, рядки до рядків")
    if isinstance(op, ast.Mult) and (isinstance(a, (str, list)) or isinstance(b, (str, list))):
        raise FormulaError("множення рядка чи списку на число заборонено")
    a, b = _need_num(a), _need_num(b)
    if isinstance(op, ast.Sub):
        return a - b
    if isinstance(op, ast.Mult):
        return a * b
    if isinstance(op, (ast.Div, ast.FloorDiv, ast.Mod)) and b == 0:
        raise FormulaError("ділення на нуль")
    if isinstance(op, ast.Div):
        return a / b
    if isinstance(op, ast.FloorDiv):        # як у Python: униз, а не до нуля
        return (a / b).to_integral_value(rounding=ROUND_FLOOR)
    if isinstance(op, ast.Mod):
        return a - b * (a / b).to_integral_value(rounding=ROUND_FLOOR)
    if isinstance(op, ast.Pow):
        if b != b.to_integral_value() or not 0 <= b <= 10:
            raise FormulaError("показник степеня — ціле від 0 до 10")
        if abs(a) > MAX_POW_BASE:
            raise FormulaError("основа степеня — до 10⁶")
        return a ** int(b)
    raise FormulaError("недозволена дія")


def _compare(op, a, b):
    if isinstance(op, ast.Eq):
        return a == b
    if isinstance(op, ast.NotEq):
        return a != b
    if not ((_is_num(a) and _is_num(b)) or (isinstance(a, str) and isinstance(b, str))):
        raise FormulaError("порівнювати можна числа з числами, рядки з рядками")
    return {ast.Lt: a < b, ast.LtE: a <= b, ast.Gt: a > b, ast.GtE: a >= b}[type(op)]


def _ev(node, env):
    if isinstance(node, ast.Constant):
        return to_value(node.value)
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise FormulaError(f"невідоме ім'я: {node.id}")
        return env[node.id]
    if isinstance(node, (ast.List, ast.Tuple)):
        return _check([_ev(e, env) for e in node.elts])
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, env)
        if isinstance(node.op, ast.Not):
            return not _truthy(v)
        v = _need_num(v)
        return _check(-v if isinstance(node.op, ast.USub) else +v)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_truthy(_ev(v, env)) for v in node.values)
        return any(_truthy(_ev(v, env)) for v in node.values)
    if isinstance(node, ast.Compare):
        left = _ev(node.left, env)
        for op, comp in zip(node.ops, node.comparators):
            right = _ev(comp, env)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BinOp):
        return _check(_binop(node.op, _ev(node.left, env), _ev(node.right, env)))
    if isinstance(node, ast.Call):
        name = node.func.id
        if name == "when":                     # лінивий вибір: обчислюється лише потрібна гілка
            if len(node.args) != 3:
                raise FormulaError("when(умова, якщо_так, якщо_ні)")
            branch = node.args[1] if _truthy(_ev(node.args[0], env)) else node.args[2]
            return _ev(branch, env)
        return _check(_call(name, [_ev(a, env) for a in node.args]))
    raise FormulaError("недозволений елемент формули")


def evaluate(expr: str, data: dict | None = None):
    tree = parse(expr)
    with localcontext(CTX):
        env = {k: to_value(v) for k, v in (data or {}).items()}
        try:
            return _ev(tree.body, env)
        except (InvalidOperation, OverflowError, RecursionError):
            raise FormulaError("обчислення не вдалося") from None


# ---------- порівняння відповіді учня ----------

_NUM_RE = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
_APOS = str.maketrans({"’": "'", "ʼ": "'", "`": "'", "‘": "'", "–": "-", "—": "-", "−": "-"})
# Літери, однакові на вигляд у кирилиці й латиниці: учень не бачить, якою розкладкою написав «A1» чи «x».
_LOOK = str.maketrans("авекмнорстухі", "abekmhopctyxi")


def parse_number(s) -> Decimal | None:
    t = str(s).strip().replace("−", "-").replace("–", "-").replace("—", "-").replace(",", ".")
    t = re.sub(r"[\s  ]", "", t).rstrip(".")
    if not _NUM_RE.fullmatch(t):
        return None
    try:
        return Decimal(t)
    except InvalidOperation:  # pragma: no cover — шаблон вище вже відсіяв некоректне
        return None


def norm_text(s) -> str:
    """Як у тренажері (normAns): обрізати, звести регістр, прибрати пробіли й крапку в кінці."""
    t = str(s).strip().lower().translate(_APOS).translate(_LOOK)
    t = re.sub(r"[₀-₉]", "", t)
    t = re.sub(r"\s+", "", t).replace(",", ".")
    return t[:-1] if t.endswith(".") else t


def same_number(student, expected, tol=0) -> bool:
    a = parse_number(student)
    if a is None:
        return False
    try:
        e = expected if isinstance(expected, Decimal) else Decimal(str(expected))
    except InvalidOperation:
        return False
    return abs(a - e) <= Decimal(str(tol or 0))


def same_text(student, expected) -> bool:
    a, b = norm_text(student), norm_text(expected)
    if b.startswith("="):                      # формула таблиці: знак «=» на початку не важить,
        a, b = a.lstrip("="), b.lstrip("=")     # а «$» в адресах — лише коли він є в ключі
        if "$" not in b:
            a = a.replace("$", "")
    return a == b
