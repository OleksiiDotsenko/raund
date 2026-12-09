"""Завдання перевірки: особисті дані, вигляд для учня, оцінювання частин (частина 2, розділ 6).

Екземпляр завдання — це визначення з пакета теми плюс особисті дані учня й порядок варіантів.
Він зберігається в спробі, тож оцінювання не залежить від пізніших змін теми (Ф-18).
Правильних відповідей учень не отримує: варіанти перемішано, а ключ лишається на сервері.
"""

import hashlib
import hmac
import itertools
import random
import re
from decimal import Decimal

from .formula import FormulaError, evaluate, fmt, parse_number, same_number, same_text

AUTO_TYPES = ("single", "multi", "input", "match", "order")
PART_TYPES = ("result", "explain")
ALL_TYPES = AUTO_TYPES + PART_TYPES
MAX_TEXT = 2000
MAX_VALUES = 5000          # значень одного параметра: більше не потрібно, а пам'ять сервера мала
_PH = re.compile(r"\{([A-Za-z_]\w*)\}")


def task_rng(secret: str, student_id: int, key: str) -> random.Random:
    """Зерно — HMAC від таємного ключа уроку, номера учня й позначення завдання (6.2)."""
    d = hmac.new(secret.encode(), f"{student_id}:{key}".encode(), hashlib.sha256).digest()
    return random.Random(int.from_bytes(d[:8], "big"))


# ---------- дані ----------

def param_values(spec: dict) -> list:
    """Усі можливі значення одного параметра (для перебору під час перевірки пакета)."""
    if "int" in spec:
        a, b = (int(x) for x in spec["int"])
        if not 1 <= b - a + 1 <= MAX_VALUES:
            raise ValueError(f"значень параметра має бути від 1 до {MAX_VALUES}")
        return list(range(a, b + 1))
    if "step" in spec:
        a, b, s = (Decimal(str(x)) for x in spec["step"])
        if s <= 0 or not 0 <= (b - a) / s < MAX_VALUES:
            raise ValueError(f"значень параметра має бути від 1 до {MAX_VALUES}")
        n = int((b - a) / s) + 1
        return [_jsonable(a + s * i) for i in range(n)]
    if "choice" in spec:
        return list(spec["choice"])
    if "pick" in spec:
        return list(spec["pick"])
    raise ValueError("невідомий опис даних: потрібно int, step, choice або pick")


def _jsonable(d: Decimal):
    return int(d) if d == d.to_integral_value() else float(d)


def variant_count(t: dict) -> int:
    if t.get("variants"):
        return len(t["variants"])
    n = 1
    for spec in (t.get("params") or {}).values():
        n *= len(param_values(spec))
    return n


def has_data(t: dict) -> bool:
    return bool(t.get("params") or t.get("variants"))


def gen_data(t: dict, rng: random.Random):
    """(дані, номер варіанта)."""
    if t.get("variants"):
        i = rng.randrange(len(t["variants"]))
        return dict(t["variants"][i].get("data") or {}), i
    return {name: rng.choice(param_values(spec)) for name, spec in (t.get("params") or {}).items()}, None


def all_data(t: dict, limit: int = 2000, sample: int = 500, seed: int = 7):
    """Набори даних для перевірки пакета: усі, якщо їх до limit, інакше вибірка (5.3)."""
    if t.get("variants"):
        return [(dict(v.get("data") or {}), i) for i, v in enumerate(t["variants"])]
    params = t.get("params") or {}
    names = list(params)
    pools = [param_values(params[n]) for n in names]
    total = 1
    for p in pools:
        total *= len(p)
    if total <= limit:
        return [(dict(zip(names, combo)), None) for combo in itertools.product(*pools)]
    rng = random.Random(seed)
    return [({n: rng.choice(p) for n, p in zip(names, pools)}, None) for _ in range(sample)]


def render(text: str, data: dict) -> str:
    def sub(m):
        k = m.group(1)
        if k not in data:
            return m.group(0)
        v = data[k]
        if isinstance(v, (list, tuple)):
            return ", ".join(_show(x) for x in v)
        return _show(v)
    return _PH.sub(sub, text or "")


def _show(x) -> str:
    if isinstance(x, (int, float, Decimal)) and not isinstance(x, bool):
        return fmt(Decimal(str(x)))
    return str(x)


# ---------- екземпляри ----------

def make_instance(t: dict, secret: str, student_id: int, key: str | None = None, prev_src: str | None = None) -> dict:
    key = key or t["id"]
    rng = task_rng(secret, student_id, key)
    data, variant = gen_data(t, rng)
    perm = None
    ty = t["type"]
    if ty in ("single", "multi"):
        perm = list(range(len(t["options"])))
        rng.shuffle(perm)
    elif ty == "match":
        perm = list(range(len(t["right"])))
        rng.shuffle(perm)
    elif ty == "order":
        n = len(t["options"])
        perm = list(range(n))
        for _ in range(20):            # як у тренажері: незайману правильну розкладку не показуємо
            rng.shuffle(perm)
            if n < 2 or perm != sorted(perm):
                break
    return {"id": key, "level": int(t.get("level") or 0), "type": ty,
            "prev": bool(prev_src) or bool(t.get("prev")), "src": prev_src or t.get("from"),
            "data": data, "variant": variant, "perm": perm, "def": t}


def build_instances(pack: dict, secret: str, student_id: int, prev_packs: dict | None = None) -> list[dict]:
    """Завдання спроби: основні за рівнями, потім одне-два з попередніх тем (М-09)."""
    check = pack.get("check") or {}
    tasks = [t for t in check.get("tasks") or []]
    main = sorted([t for t in tasks if not t.get("prev")], key=lambda t: int(t.get("level") or 0))
    insts = [make_instance(t, secret, student_id) for t in main]
    by_id = {i["id"]: i for i in insts}
    for inst in insts:                           # «той самий ряд»: дані беруться з іншого завдання
        src = by_id.get(inst["def"].get("same_as"))
        if src:
            inst["data"].update({k: v for k, v in src["data"].items() if k in inst["data"]})
    insts += [make_instance(t, secret, student_id) for t in tasks if t.get("prev")]
    prev = check.get("previous") or {}
    if prev.get("from") and prev_packs:
        pool = []
        for slug in prev["from"]:
            p = prev_packs.get(slug)
            if not p:
                continue
            for t in (p.get("check") or {}).get("tasks") or []:
                if t.get("type") != "explain" and not t.get("prev"):
                    pool.append((slug, t))
        rng = task_rng(secret, student_id, "previous")
        for slug, t in rng.sample(pool, min(int(prev.get("count") or 1), len(pool))):
            insts.append(make_instance(t, secret, student_id, key=f"{slug}:{t['id']}", prev_src=slug))
    return insts


def n_parts(inst: dict) -> int:
    t = inst["def"]
    if t["type"] in PART_TYPES:
        return len(t.get("parts") or [])
    return 1


def one_field(t: dict) -> bool:
    """Завдання, перенесені з «Раунду»: одне поле відповіді, а ознаки вирішує вчитель."""
    return t["type"] == "explain" and t.get("answer_field") == "one"


def part_spec(t: dict, p: dict, i: int | None = None):
    """Як перевіряється частина: її answer або відповідь із готових варіантів (6.2)."""
    if p.get("answer"):
        return p["answer"]
    vs = t.get("variants") or []
    if i is not None and vs and len(vs[0].get("answers") or []) > i:
        a = vs[0]["answers"][i]
        return a if isinstance(a, dict) else {"value": a}
    return None


def part_kind(t: dict, p: dict, i: int | None = None) -> str:
    a = part_spec(t, p, i)
    if t["type"] == "explain" or not a:
        return "explain"
    if "expr" in a:
        return "number" if a.get("type", "number") == "number" else "text"
    if "value" in a:
        return "number" if isinstance(a["value"], (int, float)) else "text"
    return "text"


def student_view(inst: dict) -> dict:
    """Що бачить учень: умова з його даними, варіанти в його порядку, без ключа."""
    t, d = inst["def"], inst["data"]
    v = {"id": inst["id"], "level": inst["level"], "type": t["type"], "prev": inst["prev"],
         "prompt": render(t.get("prompt", ""), d)}
    if t["type"] in ("single", "multi", "order"):
        v["options"] = [render(t["options"][i], d) for i in inst["perm"]]
    elif t["type"] == "match":
        v["left"] = [render(x, d) for x in t["left"]]
        v["right"] = [render(t["right"][i], d) for i in inst["perm"]]
    if t["type"] in PART_TYPES:
        if one_field(t):
            v["parts"] = [{"ask": "", "kind": "explain"}]
        else:
            v["parts"] = [{"ask": render(p.get("ask", ""), d), "kind": part_kind(t, p, i)}
                          for i, p in enumerate(t.get("parts") or [])]
    return v


# ---------- відповіді ----------

class AnswerError(ValueError):
    pass


def clean_answer(inst: dict, a):
    """Перевірка форми відповіді з пристрою учня. Повертає нормалізовану відповідь або None (порожня)."""
    t = inst["def"]
    ty = t["type"]
    if a is None:
        return None
    if ty == "single":
        if not isinstance(a, int) or isinstance(a, bool) or not 0 <= a < len(t["options"]):
            raise AnswerError("вибір поза межами")
        return a
    if ty == "multi":
        if not isinstance(a, list) or not all(isinstance(x, int) and 0 <= x < len(t["options"]) for x in a):
            raise AnswerError("вибір поза межами")
        return sorted(set(a)) or None
    if ty == "input":
        if not isinstance(a, str):
            raise AnswerError("потрібен текст")
        return a[:200] if a.strip() else None
    if ty == "match":
        n, m = len(t["left"]), len(t["right"])
        if not isinstance(a, list) or len(a) != n or not all(x is None or (isinstance(x, int) and 0 <= x < m) for x in a):
            raise AnswerError("відповідність поза межами")
        return a if any(x is not None for x in a) else None
    if ty == "order":
        n = len(t["options"])
        if not isinstance(a, list) or sorted(a) != list(range(n)):
            raise AnswerError("послідовність має містити кожен рядок один раз")
        return a
    # result / explain — список текстів за частинами
    k = 1 if one_field(t) else len(t.get("parts") or [])
    if not isinstance(a, list) or len(a) > k or not all(isinstance(x, str) for x in a):
        raise AnswerError("потрібен список відповідей за частинами")
    a = [x[:MAX_TEXT] for x in a] + [""] * (k - len(a))
    return a if any(x.strip() for x in a) else None


def _expected_value(p: dict, data: dict, variant_answer=None):
    spec = variant_answer if variant_answer is not None else p.get("answer")
    if spec is None:
        return None
    if not isinstance(spec, dict):
        return {"value": spec}
    return spec


def check_part(p: dict, data: dict, text: str, variant_answer=None) -> int:
    spec = _expected_value(p, data, variant_answer)
    if "oneof" in spec:
        for o in spec["oneof"]:
            if same_text(text, o):
                return 1
            if parse_number(o) is not None and same_number(text, parse_number(o), spec.get("tol", 0)):
                return 1
        return 0
    if "expr" in spec:
        val = evaluate(spec["expr"], data)
        kind = spec.get("type", "number")
    else:
        val = spec.get("value")
        kind = "number" if isinstance(val, (int, float)) and not isinstance(val, bool) else "text"
    if kind == "number" and isinstance(val, (int, float, Decimal)) and not isinstance(val, bool):
        return 1 if same_number(text, val, spec.get("tol", 0)) else 0
    return 1 if same_text(text, fmt(val) if isinstance(val, Decimal) else str(val)) else 0


def grade(inst: dict, a) -> list:
    """Результат кожної частини: 1 — виконано, 0 — ні, None — вирішує вчитель (6.4)."""
    t = inst["def"]
    ty = t["type"]
    k = n_parts(inst)
    if a is None:
        return [0] * k
    perm = inst.get("perm")
    if ty == "single":
        return [1 if perm[a] == t["answer"] else 0]
    if ty == "multi":
        return [1 if sorted(perm[x] for x in a) == sorted(t["answer"]) else 0]
    if ty == "input":
        return [1 if any(same_text(a, x) for x in t["answer"]) else 0]
    if ty == "match":
        ok = all(x is not None and perm[x] == t["answer"][i] for i, x in enumerate(a))
        return [1 if ok else 0]
    if ty == "order":
        return [1 if [perm[x] for x in a] == list(range(len(t["options"]))) else 0]
    if one_field(t):
        empty = not (a and a[0].strip())
        return [0 if empty else None] * k
    res = []
    variant = (t.get("variants") or [None])[inst["variant"]] if inst.get("variant") is not None else None
    for i, p in enumerate(t.get("parts") or []):
        text = a[i] if i < len(a) else ""
        if not text.strip():
            res.append(0)
            continue
        va = None
        if variant and "answers" in variant and i < len(variant["answers"]):
            va = variant["answers"][i]
        if ty == "explain" or (p.get("answer") is None and va is None):
            res.append(None)
            continue
        try:
            res.append(check_part(p, inst["data"], text, va))
        except (FormulaError, ValueError, TypeError, ArithmeticError, KeyError):
            res.append(None)          # ключ не обчислився — вирішує вчитель
    return res


def part_criteria(inst: dict) -> list[str]:
    t = inst["def"]
    if t["type"] in PART_TYPES:
        return [p.get("criterion", "") for p in t.get("parts") or []]
    return [t.get("criterion", "")]


def expected_text(inst: dict) -> list[str | None]:
    """Правильні відповіді для вчителя — по частинах."""
    t, d = inst["def"], inst["data"]
    ty = t["type"]
    if ty == "single":
        return [render(t["options"][t["answer"]], d)]
    if ty == "multi":
        return ["; ".join(render(t["options"][i], d) for i in t["answer"])]
    if ty == "input":
        return [" / ".join(t["answer"])]
    if ty == "match":
        return ["; ".join(f"{render(l, d)} → {render(t['right'][t['answer'][i]], d)}" for i, l in enumerate(t["left"]))]
    if ty == "order":
        return [" → ".join(render(x, d) for x in t["options"])]
    if one_field(t):
        return [None] * n_parts(inst)
    out = []
    variant = (t.get("variants") or [None])[inst["variant"]] if inst.get("variant") is not None else None
    for i, p in enumerate(t.get("parts") or []):
        va = variant["answers"][i] if variant and "answers" in variant and i < len(variant["answers"]) else None
        spec = _expected_value(p, d, va)
        if ty == "explain" or spec is None:
            out.append(None)
        elif "oneof" in spec:
            out.append(" / ".join(spec["oneof"]))
        elif "expr" in spec:
            try:
                out.append(fmt(evaluate(spec["expr"], d)))
            except FormulaError as e:
                out.append(f"помилка формули: {e}")
        else:
            out.append(str(spec.get("value")))
    return out


def answer_text(inst: dict, a) -> list[str]:
    """Відповідь учня людською мовою — для вчителя."""
    t, d = inst["def"], inst["data"]
    ty = t["type"]
    if a is None:
        return [""] * n_parts(inst)
    perm = inst.get("perm")
    if ty == "single":
        return [render(t["options"][perm[a]], d)]
    if ty == "multi":
        return ["; ".join(render(t["options"][perm[x]], d) for x in a)]
    if ty == "input":
        return [a]
    if ty == "match":
        return ["; ".join(f"{render(l, d)} → {render(t['right'][perm[x]], d) if x is not None else '—'}" for l, x in zip(t["left"], a))]
    if ty == "order":
        return [" → ".join(render(t["options"][perm[x]], d) for x in a)]
    if one_field(t):
        return [a[0]] * n_parts(inst)
    return list(a)
