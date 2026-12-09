"""Віртуальні учні для локальної перевірки (попередник демо-класу Ф-111 з етапу 3).

Сторінка учня правильних відповідей не знає, тож віртуальний учень бере свої завдання з бази
(лише читання) і з заданою часткою помилок відповідає через ті самі запити, що й телефон.
"""

import random
from decimal import Decimal

from .formula import FormulaError, evaluate, fmt
from .tasks import part_kind


def correct_answer(inst: dict):
    t, perm = inst["def"], inst.get("perm")
    ty = t["type"]
    if ty == "single":
        return perm.index(t["answer"])
    if ty == "multi":
        return sorted(perm.index(x) for x in t["answer"])
    if ty == "input":
        return t["answer"][0]
    if ty == "match":
        return [perm.index(x) for x in t["answer"]]
    if ty == "order":
        return [perm.index(i) for i in range(len(t["options"]))]
    if ty == "explain":
        return ["Пояснення віртуального учня."] if t.get("answer_field") == "one" else \
            ["Пояснення віртуального учня." for _ in t.get("parts") or []]
    out = []
    variant = (t.get("variants") or [None])[inst["variant"]] if inst.get("variant") is not None else None
    for i, p in enumerate(t.get("parts") or []):
        own = (variant or {}).get("answers") or []
        spec = own[i] if i < len(own) else p.get("answer")
        if part_kind(t, p, i) == "explain" or spec is None:
            out.append("Пояснення віртуального учня.")
        elif isinstance(spec, dict) and "oneof" in spec:
            out.append(spec["oneof"][0])
        elif isinstance(spec, dict) and "expr" in spec:
            try:
                v = evaluate(spec["expr"], inst["data"])
                out.append(fmt(v.quantize(Decimal("0.0001")) if isinstance(v, Decimal) and v != v.to_integral_value() else v))
            except FormulaError:
                out.append("?")
        else:
            out.append(str(spec.get("value") if isinstance(spec, dict) else spec))
    return out


def wrong_answer(inst: dict, rng: random.Random):
    t = inst["def"]
    ty = t["type"]
    good = correct_answer(inst)
    if ty == "single":
        return (good + 1 + rng.randrange(len(t["options"]) - 1)) % len(t["options"])
    if ty == "multi":
        return [x for x in range(len(t["options"])) if x not in good][:1] or [0]
    if ty == "input":
        return "не знаю"
    if ty in ("match", "order"):
        return list(reversed(good))
    if ty == "explain":
        return good
    out = []
    for i, (p, g) in enumerate(zip(t.get("parts") or [], good)):
        kind = part_kind(t, p, i)
        out.append("не знаю" if kind != "number" else fmt(Decimal(g) + 1000) if g.lstrip("-").replace(".", "").isdigit() else "-999")
    return out


def answers_for(insts: list[dict], error_rate: float, rng: random.Random) -> dict:
    return {i["id"]: (wrong_answer(i, rng) if rng.random() < error_rate else correct_answer(i)) for i in insts}


def main(argv=None):
    """python -m raund.cli sim --join КОД --n 24 --error 0.3 — віртуальний клас для пульта."""
    import argparse
    import http.cookiejar
    import json
    import sqlite3
    import threading
    import time
    import urllib.request

    from .config import DB_PATH

    ap = argparse.ArgumentParser(prog="raund sim")
    ap.add_argument("--url", default="http://127.0.0.1:8770")
    ap.add_argument("--join", required=True, help="код уроку з пульта")
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--error", type=float, default=0.3, help="частка неправильних відповідей")
    ap.add_argument("--prefix", default="А")
    ap.add_argument("--db", default=str(DB_PATH))
    a = ap.parse_args(argv)

    def student(k):
        code = f"{a.prefix}{k:02d}"
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        rng = random.Random(k)

        def call(method, path, body=None):
            req = urllib.request.Request(a.url + path, method=method,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json"})
            with op.open(req, timeout=10) as r:
                return json.loads(r.read() or b"null")
        try:
            time.sleep(rng.random() * 3)
            call("POST", f"/api/s/{a.join}/join", {"code": code})
            print(code, "увійшов")
            while True:
                st = call("GET", f"/api/s/{a.join}/state")
                if st.get("check"):
                    break
                if st.get("attempt") or not st["lesson"]["accepting"]:
                    return
                time.sleep(2)
            con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
            row = con.execute("SELECT a.tasks_json FROM attempt a JOIN student s ON s.id=a.student_id"
                              " JOIN lesson l ON l.id=a.lesson_id WHERE l.join_code=? AND s.code=?",
                              (a.join.upper(), code)).fetchone()
            con.close()
            insts = json.loads(row[0])
            for i, (tid, ans) in enumerate(answers_for(insts, a.error, rng).items(), 1):
                time.sleep(2 + rng.random() * 6)
                call("PUT", f"/api/s/{a.join}/answer", {"task": tid, "answer": ans, "seq": i})
            call("POST", f"/api/s/{a.join}/submit", {"idem": f"sim-{code}"})
            print(code, "здав")
        except Exception as e:                  # віртуальний учень просто виходить
            print(code, "вийшов:", e)

    ths = [threading.Thread(target=student, args=(k,)) for k in range(1, a.n + 1)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
