"""Пакети тем (частина 2, 5.3): перевірка під час збереження й перенесення тем «Раунду» (Ф-10, Ф-11)."""

import json
import re
from pathlib import Path

from .config import CODE_MAX, TOPIC_SIZE_LIMIT
from .formula import FormulaError, evaluate
from .sim import correct_answer
from .tasks import ALL_TYPES, PART_TYPES, _PH, all_data, grade, has_data, param_values, part_spec, variant_count

SCHEMA = "raund.topic/1"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
STATUS_TEXT = {
    "draft": "чернетка: не готова до раундів",
    "rounds": "готова до раундів; перевірка — вручну",
    "auto": "готова до автоматичної перевірки",
}


def criteria_ids(pack: dict) -> dict[str, int]:
    out = {}
    for L in pack.get("levels") or []:
        for c in L.get("criteria") or []:
            out[c.get("id")] = int(L.get("n") or 0)
    return out


def criterion_text(pack: dict) -> dict[str, dict]:
    out = {}
    for L in pack.get("levels") or []:
        for c in L.get("criteria") or []:
            out[c.get("id")] = {"text": c.get("text", ""), "advice": c.get("advice", ""),
                                "level": int(L.get("n") or 0), "test": bool(c.get("test"))}
    return out


def _check_rounds(pack: dict, problems: list):
    if pack.get("schema") != SCHEMA:
        problems.append(f"schema має бути «{SCHEMA}»")
    if not SLUG_RE.match(str(pack.get("id", ""))):
        problems.append("id теми — латиниця, цифри, «-» чи «_», до 40 знаків")
    if not str(pack.get("title", "")).strip():
        problems.append("немає назви теми")
    levels = pack.get("levels") or []
    if [int(L.get("n") or 0) for L in levels] != [1, 2, 3]:
        problems.append("рівнів має бути три: 1, 2, 3")
    seen = set()
    for L in levels:
        cs = L.get("criteria") or []
        if not 2 <= len(cs) <= 3:
            problems.append(f"рівень {L.get('n')}: дві-три ознаки")
        if not any(c.get("test") for c in cs):
            problems.append(f"рівень {L.get('n')}: серед ознак має бути тест")
        for c in cs:
            cid = c.get("id")
            if not cid or cid in seen:
                problems.append(f"рівень {L.get('n')}: ознака без позначення або повторне «{cid}»")
            seen.add(cid)
            if not str(c.get("text", "")).strip():
                problems.append(f"ознака {cid}: порожній текст")
    roles = pack.get("roles") or {}
    for r in ("author", "tester", "reviewer"):
        if not (roles.get(r) or {}).get("name"):
            problems.append(f"немає ролі «{r}»")
    if not [r for r in pack.get("rounds") or [] if str(r.get("task", "")).strip()]:
        problems.append("немає жодного завдання раунду")
    if not pack.get("rubric"):
        problems.append("немає рубрики")


def _check_task(t: dict, crit: dict, problems: list, warnings: list):
    tid = t.get("id") or "?"
    ty = t.get("type")
    if ty not in ALL_TYPES:
        problems.append(f"{tid}: невідомий вид «{ty}»")
        return
    lvl = int(t.get("level") or 0)
    if not t.get("prev") and lvl not in (1, 2, 3):
        problems.append(f"{tid}: рівень 1, 2 або 3")
    texts = [t.get("prompt", "")] + [p.get("ask", "") for p in t.get("parts") or []] + list(t.get("options") or []) \
        + list(t.get("left") or []) + list(t.get("right") or [])
    if not all(isinstance(x, str) for x in texts):
        problems.append(f"{tid}: умова, запитання й варіанти — текст")
        return
    if not t.get("prompt", "").strip():
        problems.append(f"{tid}: немає умови")
    names = set(t.get("params") or {}) | {k for v in t.get("variants") or [] for k in (v.get("data") or {})}
    unknown = {m for x in texts for m in _PH.findall(x)} - names
    if unknown and has_data(t):
        problems.append(f"{tid}: у тексті є дані, яких немає в описі: {', '.join(sorted(unknown))}")
    if ty in ("single", "multi", "order"):
        opts = t.get("options") or []
        if len(opts) < 2:
            problems.append(f"{tid}: щонайменше два варіанти")
        if len(set(opts)) != len(opts):
            problems.append(f"{tid}: варіанти повторюються")
        if ty == "single" and not (isinstance(t.get("answer"), int) and 0 <= t["answer"] < len(opts)):
            problems.append(f"{tid}: ключ — номер варіанта")
        if ty == "multi" and not (isinstance(t.get("answer"), list) and t["answer"]
                                  and all(isinstance(x, int) and 0 <= x < len(opts) for x in t["answer"])):
            problems.append(f"{tid}: ключ — список номерів варіантів")
    if ty == "input" and not (isinstance(t.get("answer"), list) and t["answer"]
                              and all(isinstance(x, str) and x.strip() for x in t["answer"])):
        problems.append(f"{tid}: ключ — список прийнятних відповідей")
    if ty == "match":
        left, right, ans = t.get("left") or [], t.get("right") or [], t.get("answer") or []
        if len(left) < 2 or len(right) < len(left) or len(ans) != len(left) or not all(
                isinstance(x, int) and 0 <= x < len(right) for x in ans):
            problems.append(f"{tid}: відповідність — left, right і ключ на кожен рядок left")
    if ty in PART_TYPES:
        parts = t.get("parts") or []
        if not parts:
            problems.append(f"{tid}: немає частин")
        for i, p in enumerate(parts, 1):
            c = p.get("criterion")
            if not t.get("prev"):
                if c not in crit:
                    problems.append(f"{tid}, частина {i}: ознака «{c}» не існує")
                elif crit[c] != lvl:
                    warnings.append(f"{tid}, частина {i}: ознака {c} — з іншого рівня")
    elif not t.get("prev"):
        c = t.get("criterion")
        if c not in crit:
            problems.append(f"{tid}: ознака «{c}» не існує")
    if ty == "result":
        for i, p in enumerate(t.get("parts") or [], 1):
            a = part_spec(t, p, i - 1)
            if a is None:
                continue                         # частину оцінює вчитель
            if not isinstance(a, dict) or not any(k in a for k in ("expr", "oneof", "value")):
                problems.append(f"{tid}, частина {i}: ключ — expr, oneof або value")
                return
            if "oneof" in a and not (isinstance(a["oneof"], list) and a["oneof"]
                                     and all(isinstance(x, str) and x.strip() for x in a["oneof"])):
                problems.append(f"{tid}, частина {i}: oneof — список текстів")
                return
        for k, v in enumerate(t.get("variants") or [], 1):
            if v.get("answers") is not None and len(v["answers"]) != len(t.get("parts") or []):
                problems.append(f"{tid}, варіант {k}: відповідей {len(v['answers'])}, а частин {len(t.get('parts') or [])}")
                return
    if has_data(t):
        try:
            n = variant_count(t)
            if t.get("variants"):
                n = len({json.dumps(v.get("data") or {}, sort_keys=True, ensure_ascii=False) for v in t["variants"]})
            else:
                for spec in (t.get("params") or {}).values():
                    if not param_values(spec):
                        raise ValueError("порожній перелік значень")
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as e:
            problems.append(f"{tid}: {e}")
            return
        if n < 8:
            problems.append(f"{tid}: варіантів даних {n}, потрібно щонайменше вісім")
    if ty == "result":
        for i, p in enumerate(t.get("parts") or []):
            spec = part_spec(t, p, i)
            tol = spec.get("tol", 0) if isinstance(spec, dict) else 0
            if isinstance(tol, bool) or not isinstance(tol, (int, float)) or tol < 0:
                problems.append(f"{tid}: допуск tol — число, не менше нуля")
                return
        for data, vi in all_data(t):
            for i, p in enumerate(t.get("parts") or [], 1):
                a = p.get("answer") or {}
                if "expr" in a:
                    try:
                        evaluate(a["expr"], data)
                    except FormulaError as e:
                        problems.append(f"{tid}, частина {i}: формула не обчислюється для {data}: {e}")
                        return
        for data, vi in all_data(t, limit=200, sample=100):      # правильну відповідь можна ввести, і її буде зараховано
            inst = {"id": tid, "level": lvl, "type": ty, "prev": False, "data": data, "variant": vi, "perm": None, "def": t}
            got = grade(inst, correct_answer(inst))
            if any(r == 0 for r in got):
                k = got.index(0) + 1
                problems.append(f"{tid}, частина {k}: правильну відповідь для {data} не вдається ввести точно —"
                                " додайте round(…) у формулу або допуск tol")
                return


def _code_estimate(tasks: list[dict]) -> int:
    """Груба верхня межа довжини коду відповідей для автоматичних відповідей (5.4)."""
    seg = 0
    for t in tasks:
        ty = t.get("type")
        if ty == "single":
            seg += 1
        elif ty in ("multi", "order"):
            seg += len(t.get("options") or [])
        elif ty == "match":
            seg += len(t.get("left") or [])
        elif ty == "input":
            seg += 2 * max((len(x) for x in t.get("answer") or [""]), default=0)
        elif ty == "result":
            for p in t.get("parts") or []:
                a = p.get("answer") or {}
                if isinstance(a, dict) and isinstance(a.get("oneof"), list) and a["oneof"]:
                    seg += 2 * max(len(str(x)) for x in a["oneof"])
                elif a:
                    seg += 12
                seg += 1
        seg += 1
    return len("R1.ZZZZ.A00.ZZZZZZZZ..") + (seg * 8 + 4) // 5 + 14


def validate(pack: dict) -> dict:
    problems, warnings = [], []
    size = len(json.dumps(pack, ensure_ascii=False).encode())
    if size > TOPIC_SIZE_LIMIT:
        problems.append(f"пакет більший за {TOPIC_SIZE_LIMIT // 1024} КБ")
    _check_rounds(pack, problems)
    status = "draft" if problems else "rounds"
    auto_problems = []
    crit = criteria_ids(pack)
    tasks = (pack.get("check") or {}).get("tasks") or []
    if not tasks:
        auto_problems.append("немає завдань перевірки")
    ids = [t.get("id") for t in tasks]
    if len(ids) != len(set(ids)):
        auto_problems.append("позначення завдань перевірки повторюються")
    for k in (1, 2, 3):
        if not [t for t in tasks if int(t.get("level") or 0) == k and not t.get("prev")]:
            auto_problems.append(f"немає завдання перевірки рівня {k}")
    for t in tasks:
        _check_task(t, crit, auto_problems, warnings)
    est = _code_estimate(tasks)
    if est > CODE_MAX:
        auto_problems.append(f"відповіді не вміщаються в код відповідей: ≈{est} знаків із {CODE_MAX}")
    manual_only = tasks and all(t.get("type") == "explain" for t in tasks if not t.get("prev"))
    if status == "rounds" and not auto_problems and not manual_only:
        status = "auto"
    if manual_only and not problems:
        warnings.append("усі завдання перевірки — пояснення: кожну ознаку вирішує вчитель")
    return {"status": status, "status_text": STATUS_TEXT[status], "problems": problems + auto_problems,
            "warnings": warnings, "check_ready": not auto_problems, "code_estimate": est}


# ---------- перенесення тем «Раунду» ----------

def from_raund(p: dict) -> dict:
    """Тема «Раунду» → пакет raund.topic/1 (5.3: «Теми «Раунду» переносяться автоматично»)."""
    levels = []
    for k, L in enumerate(p["levels"], 1):
        crits, letters = [], iter("abcdefgh")
        for text in L["c"]:
            m = re.match(r"^\s*Тест\s*:\s*(.*)$", text)
            if m:
                crits.append({"id": f"L{k}.t", "test": True, "text": m.group(1).strip()})
            else:
                crits.append({"id": f"L{k}.{next(letters)}", "text": text})
        levels.append({"n": k, "name": L["n"], "criteria": crits})
    roles = {r: {"name": v["n"], "product": v["p"]} for r, v in p["roles"].items()}
    tasks = [{"id": f"K{k}", "level": k, "type": "explain", "answer_field": "one", "prompt": text,
              "parts": [{"ask": c["text"], "criterion": c["id"]} for c in levels[k - 1]["criteria"]]}
             for k, text in enumerate(p["check"], 1)]
    return {
        "schema": SCHEMA, "id": p["id"], "title": p["title"], "grade": p.get("grade", ""),
        "authors": list(p.get("authors") or []), "license": p.get("license", "CC BY 4.0"), "note": p.get("note", ""),
        "levels": levels, "roles": roles,
        "rounds": [{"task": t, "speak": p.get("speak", ""), "tags": []} for t in p["tasks"]],
        "rubric": [{"id": f"R{i}", "text": t} for i, t in enumerate(p["rubric"], 1)],
        "check": {"minutes": 8, "tasks": tasks},
        "fallback": {"oral": ""},
        "modes": {"remote": p.get("zoom", "")},
        "origin": "перенесено зі старого формату «Раунду» (одна HTML-сторінка)",
    }


def load_dir(path: Path) -> list[dict]:
    packs = []
    for f in sorted(Path(path).glob("*.json")):
        packs.append(json.loads(f.read_text(encoding="utf-8")))
    return packs


def summary(pack: dict) -> dict:
    """Короткий опис для списків і для учня (рівні й ознаки — без завдань перевірки)."""
    return {"id": pack.get("id"), "title": pack.get("title"), "grade": pack.get("grade"),
            "levels": [{"n": L["n"], "name": L.get("name", ""),
                        "criteria": [{"id": c["id"], "text": c["text"], "test": bool(c.get("test"))}
                                     for c in L.get("criteria") or []]} for L in pack.get("levels") or []]}


def check_minutes(pack: dict) -> int:
    m = int((pack.get("check") or {}).get("minutes") or 8)
    return max(3, min(m, 30))

