"""Завдання: особисті дані, вигляд без ключа, оцінювання частин, код відповідей (і збіг із JavaScript)."""

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from raund import answer_code as AC
from raund import tasks as T
from raund.sim import correct_answer, wrong_answer
from raund.topics import load_dir, validate

APP = Path(__file__).resolve().parent.parent
PACKS = {p["id"]: p for p in load_dir(APP / "topics")}
SECRET = "a" * 64


def insts(slug, sid=7):
    return T.build_instances(PACKS[slug], SECRET, sid, {})


def test_personal_data_is_stable_and_personal():
    a, b = insts("py-demo", 7), insts("py-demo", 7)
    assert [i["data"] for i in a] == [i["data"] for i in b]
    datas = {json.dumps([i["data"] for i in insts("py-demo", sid)]) for sid in range(1, 30)}
    assert len(datas) > 5                       # різні учні — різні дані
    assert [i["level"] for i in a if not i["prev"]] == sorted(i["level"] for i in a if not i["prev"])
    assert a[-1]["prev"]                        # завдання з попередніх тем — наприкінці


def test_view_has_no_key():
    for slug in PACKS:
        for inst in insts(slug):
            v = json.dumps(T.student_view(inst), ensure_ascii=False)
            assert '"answer"' not in v and "expr" not in v and "criterion" not in v


def test_variant_counts():
    k1 = next(t for t in PACKS["stats-demo"]["check"]["tasks"] if t["id"] == "K1")
    assert T.variant_count(k1) == 10 and T.has_data(k1)
    assert T.variant_count({"params": {"a": {"int": [1, 4]}, "b": {"step": [0, 1, 0.5]}}}) == 12
    assert T.param_values({"step": [0, 1, 0.5]}) == [0, 0.5, 1]
    assert T.variant_count({"variants": [{"data": {}}] * 9}) == 9
    with pytest.raises(ValueError):
        T.param_values({"weird": 1})


@pytest.mark.parametrize("slug", ["py-demo", "stats-demo"])
def test_correct_and_wrong_grading(slug):
    rng = random.Random(1)
    for sid in range(1, 25):
        for inst in insts(slug, sid):
            good = T.grade(inst, T.clean_answer(inst, correct_answer(inst)))
            assert all(r in (1, None) for r in good), (inst["id"], inst["data"], good)
            kinds = [T.part_kind(inst["def"], p) for p in inst["def"].get("parts") or []]
            assert [r is None for r in good] == ([k == "explain" for k in kinds] if kinds else [False])
            bad = T.grade(inst, T.clean_answer(inst, wrong_answer(inst, rng)))
            assert 0 in bad or inst["type"] == "explain"


def test_all_types_and_edges():
    base = {"id": "Z", "level": 1, "criterion": "L1.a"}
    single = {**base, "type": "single", "options": ["a", "b", "c"], "answer": 2}
    multi = {**base, "type": "multi", "options": ["a", "b", "c"], "answer": [0, 2]}
    inp = {**base, "type": "input", "answer": ["Медіана", "median"]}
    match = {**base, "type": "match", "left": ["x", "y"], "right": ["1", "2", "3"], "answer": [2, 0]}
    order = {**base, "type": "order", "options": ["a", "b", "c", "d"]}
    expl = {**base, "type": "explain", "parts": [{"ask": "чому", "criterion": "L1.a"}, {"ask": "як", "criterion": "L1.b"}]}
    one = {**base, "type": "explain", "answer_field": "one", "parts": [{"ask": "a", "criterion": "L1.a"}, {"ask": "b", "criterion": "L1.b"}]}
    var = {**base, "type": "result", "variants": [{"data": {"x": 1}, "answers": [{"oneof": ["один"]}]}] * 8,
           "parts": [{"ask": "{x}", "criterion": "L1.a"}]}
    val = {**base, "type": "result", "parts": [{"ask": "q", "answer": {"value": 5}, "criterion": "L1.a"},
                                               {"ask": "t", "answer": {"value": "Так"}, "criterion": "L1.a"},
                                               {"ask": "e", "answer": {"expr": "1/0"}, "criterion": "L1.a"},
                                               {"ask": "s", "answer": {"expr": "concat('a', 1)", "type": "text"}, "criterion": "L1.a"}]}
    for t in (single, multi, inp, match, order, expl, one, var, val):
        i = T.make_instance(t, SECRET, 1)
        ok = T.clean_answer(i, correct_answer(i))
        res = T.grade(i, ok)
        if t is val:
            assert res == [1, 1, None, 1]          # формула з помилкою → вирішує вчитель
        else:
            assert all(r in (1, None) for r in res)
        assert T.grade(i, None) == [0] * T.n_parts(i)
        assert len(T.expected_text(i)) == T.n_parts(i) and len(T.answer_text(i, ok)) == T.n_parts(i)
        assert T.answer_text(i, None) == [""] * T.n_parts(i)
        T.student_view(i)
    i = T.make_instance(order, SECRET, 1)
    assert i["perm"] != [0, 1, 2, 3]            # незайману правильну розкладку не показуємо
    assert T.grade(T.make_instance(expl, SECRET, 1), ["", "так"]) == [0, None]
    assert T.grade(T.make_instance(one, SECRET, 1), [" "]) == [0, 0]
    for bad, t in [(5, single), (True, single), ([9], multi), (3, inp), ([0], match), ([0, 0, 1, 2], order), ("x", expl),
                   ([1, 2, 3], expl)]:
        with pytest.raises(T.AnswerError):
            T.clean_answer(T.make_instance(t, SECRET, 1), bad)
    assert T.clean_answer(T.make_instance(inp, SECRET, 1), "  ") is None
    assert T.clean_answer(T.make_instance(multi, SECRET, 1), []) is None
    assert T.clean_answer(T.make_instance(match, SECRET, 1), [None, None]) is None
    assert T.clean_answer(T.make_instance(expl, SECRET, 1), ["", ""]) is None
    assert T.clean_answer(T.make_instance(expl, SECRET, 1), ["a"]) == ["a", ""]


def _answers(xs, rng, err=0.0):
    return {i["id"]: T.clean_answer(i, wrong_answer(i, rng) if rng.random() < err else correct_answer(i)) for i in xs}


def test_answer_code_roundtrip_and_signature():
    rng = random.Random(3)
    for slug in ("py-demo", "stats-demo", "slides-demo"):
        xs = insts(slug, 11)
        ans = {k: v for k, v in _answers(xs, rng, 0.4).items() if v is not None}
        code = AC.encode(321, "A11", xs, ans, "0f" * 16)
        assert len(code) <= 300 and AC.extract(f"Учень: {code} дякую {code}") == [code]
        p = AC.parse(code)
        assert p["lesson_id"] == 321 and p["code_lat"] == "A11" and AC.verify(p, "0f" * 16)
        assert not AC.verify(p, "1f" * 16)
        back = AC.answers_of(p, xs)
        for inst in xs:
            a = ans.get(inst["id"])
            if inst["type"] == "explain" or a is None:
                continue
            if inst["type"] == "result":
                kinds = [T.part_kind(inst["def"], q) for q in inst["def"]["parts"]]
                a = ["" if k == "explain" or len(x) > 40 else x for k, x in zip(kinds, a)]
                if not any(x.strip() for x in a):
                    continue
            assert back[inst["id"]] == a, inst["id"]
    tampered = code[:-1] + ("A" if code[-1] != "A" else "B")
    assert not AC.verify(AC.parse(tampered), "0f" * 16)
    for bad in ("не код", "R1.x", code + "Z"):
        with pytest.raises(AC.CodeError):
            AC.parse(bad)
    with pytest.raises(AC.CodeError):
        AC.answers_of({"payload": "1"}, xs)


def test_answer_code_escaping():
    t = {"id": "Z", "level": 1, "type": "result", "parts": [{"ask": "a", "answer": {"value": "x"}, "criterion": "L1.a"},
                                                           {"ask": "b", "answer": {"value": "y"}, "criterion": "L1.a"}]}
    xs = [T.make_instance(t, SECRET, 1), T.make_instance({**t, "id": "Y", "type": "input", "answer": ["a"]}, SECRET, 1)]
    ans = {"Z": ["a|b~c\\d", "дуже довга відповідь, що не влізе в код, бо в ній понад сорок знаків"], "Y": "п|~"}
    p = AC.parse(AC.encode(5, "A01", xs, ans, "ab" * 16))
    assert AC.answers_of(p, xs) == {"Z": ["a|b~c\\d", ""], "Y": "п|~"}


@pytest.mark.skipif(not shutil.which("node"), reason="немає node")
@pytest.mark.skipif(shutil.which("node") is None, reason="на сервері немає Node.js — ця перевірка йде на комп'ютері розробника")
def test_js_code_matches_python(tmp_path):
    """Сторінка учня складає той самий код, що й сервер (raund/answer_code.py ↔ static/student/code.js)."""
    sha = (APP / "static/common/sha256.js").resolve().as_uri()
    js = (APP / "static/student/code.js").read_text().replace("/static/common/sha256.js", sha)
    (tmp_path / "code.mjs").write_text(js)
    rng = random.Random(9)
    cases = []
    for slug in ("py-demo", "stats-demo", "slides-demo"):
        xs = insts(slug, 5)
        ans = {k: v for k, v in _answers(xs, rng, 0.5).items() if v is not None}
        if slug == "py-demo":
            ans["K3"] = ["їжак|~\\", "(x ** 2 + 1)", "пояснення"]
        views = [T.student_view(i) for i in xs]
        cases.append({"views": views, "ans": ans, "py": AC.encode(1234, "A05", xs, ans, "c3" * 16, 1796130000123)})
    (tmp_path / "cases.json").write_text(json.dumps(cases, ensure_ascii=False))
    (tmp_path / "run.mjs").write_text(
        "import { answerCode } from './code.mjs'; import fs from 'fs';\n"
        "const cases = JSON.parse(fs.readFileSync(new URL('./cases.json', import.meta.url)));\n"
        "console.log(JSON.stringify(cases.map(c => answerCode(1234, 'A05', c.views, c.ans, 'c3'.repeat(16), 1796130000123))));\n")
    out = subprocess.run(["node", str(tmp_path / "run.mjs")], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [c["py"] for c in cases]


def test_topics_validate():
    for slug, p in PACKS.items():
        v = validate(p)
        assert v["status"] == ("auto" if slug in ("py-demo", "stats-demo") else "rounds"), (slug, v)
    broken = json.loads(json.dumps(PACKS["py-demo"]))
    broken["levels"][0]["criteria"] = broken["levels"][0]["criteria"][:1]
    broken["check"]["tasks"][0]["params"] = {"x": {"int": [1, 3]}}
    broken["check"]["tasks"][0]["parts"][0]["criterion"] = "L9.z"
    broken["check"]["tasks"][1]["parts"] = [{"ask": "x", "criterion": "L2.b", "answer": {"expr": "1 / n"}}]
    broken["check"]["tasks"][1]["params"] = {"n": {"int": [0, 9]}}
    broken["roles"].pop("tester")
    v = validate(broken)
    assert v["status"] == "draft"
    text = " ".join(v["problems"])
    for frag in ("дві-три ознаки", "тест", "L9.z", "варіантів даних 3", "не обчислюється", "tester"):
        assert frag in text, frag
    assert validate({"schema": "x"})["status"] == "draft"
