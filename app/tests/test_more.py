"""Крайні випадки формул, завдань і перевірки пакета (Н-11: рушій балів, рівень і формули — 100 % рядків)."""

import ast
import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest

from raund import formula as F
from raund import tasks as T
from raund.topics import load_dir, validate

APP = Path(__file__).resolve().parent.parent
PACKS = {p["id"]: p for p in load_dir(APP / "topics")}


def test_formula_guards():
    assert F.fmt(F.evaluate("[x == 1, not 0, not 'a', not []]", {"x": 1})) == "так, так, ні, так"
    assert F.fmt(F.evaluate("when('', 1, 2)")) == "2" and F.fmt(F.evaluate("when([1], 1, 2)")) == "1"
    assert F._truthy(None) is False
    for bad in (lambda: F._check(object()), lambda: F._call("nope", []),
                lambda: F._binop(ast.MatMult(), Decimal(1), Decimal(1)), lambda: F._ev(ast.Pass(), {}),
                lambda: F.evaluate("0 ** 0")):
        with pytest.raises(F.FormulaError):
            bad()


def test_task_data_paths():
    t = {"variants": [{"data": {"x": i}} for i in range(9)]}
    assert len(T.all_data(t)) == 9 and T.all_data(t)[3] == ({"x": 3}, 3)
    big = {"params": {"a": {"int": [1, 100]}, "b": {"int": [1, 100]}}}
    assert len(T.all_data(big)) == 500
    assert T.render("{x} і {y} {s}", {"x": "текст", "s": [1, 2.5]}) == "текст і {y} 1, 2.5"
    pack = copy.deepcopy(PACKS["py-demo"])
    pack["check"]["previous"] = {"from": ["stats-demo", "немає"], "count": 2}
    xs = T.build_instances(pack, "s" * 64, 3, {"stats-demo": PACKS["stats-demo"]})
    prev = [i for i in xs if i["src"] == "stats-demo"]
    assert len(prev) == 2 and all(i["prev"] and i["id"].startswith("stats-demo:") for i in prev)
    assert T.clean_answer(xs[0], None) is None


def test_variant_plain_answers_and_numeric_oneof():
    t = {"id": "V", "level": 1, "type": "result", "variants": [{"data": {"x": 2}, "answers": [4, "так"]}] * 8,
         "parts": [{"ask": "x²", "criterion": "L1.a"}, {"ask": "?", "criterion": "L1.a"}]}
    i = T.make_instance(t, "s" * 64, 1)
    assert T.student_view(i)["parts"][0]["kind"] == "number"
    assert T.grade(i, ["4,0", "Так"]) == [1, 1] and T.grade(i, ["5", "ні"]) == [0, 0]
    assert T.expected_text(i) == ["4", "так"]
    o = {"id": "O", "level": 1, "type": "result", "parts": [{"ask": "a", "criterion": "L1.a", "answer": {"oneof": ["0", "нуль"]}}]}
    assert T.grade(T.make_instance(o, "s" * 64, 1), ["0,0"]) == [1]


def _mut(fn):
    p = copy.deepcopy(PACKS["stats-demo"])
    fn(p)
    return validate(p)


@pytest.mark.parametrize("fn,frag", [
    (lambda p: p.update(id="Погано"), "id теми"),
    (lambda p: p.update(title=" "), "назви"),
    (lambda p: p["levels"].pop(), "рівнів має бути три"),
    (lambda p: p["levels"][0]["criteria"].__setitem__(1, dict(p["levels"][0]["criteria"][0])), "повторне"),
    (lambda p: p["levels"][1]["criteria"][0].update(text=""), "порожній текст"),
    (lambda p: p.update(rounds=[]), "завдання раунду"),
    (lambda p: p.update(rubric=[]), "рубрики"),
    (lambda p: p["check"].update(tasks=[]), "немає завдань перевірки"),
    (lambda p: p["check"]["tasks"].append(dict(p["check"]["tasks"][0])), "повторюються"),
    (lambda p: p["check"]["tasks"].__setitem__(2, {**p["check"]["tasks"][2], "level": 2}), "рівня 3"),
    (lambda p: p["check"]["tasks"].append({"id": "S", "level": 1, "type": "single", "options": ["a"], "answer": 3,
                                           "criterion": "L1.a"}), "два варіанти"),
    (lambda p: p["check"]["tasks"].append({"id": "M", "level": 1, "type": "multi", "options": ["a", "b"], "answer": [],
                                           "criterion": "L1.a"}), "список номерів"),
    (lambda p: p["check"]["tasks"].append({"id": "I", "level": 1, "type": "input", "answer": [], "criterion": "L1.a"}),
     "прийнятних"),
    (lambda p: p["check"]["tasks"].append({"id": "X", "level": 1, "type": "match", "left": ["a"], "right": [],
                                           "answer": [], "criterion": "L1.a"}), "відповідність"),
    (lambda p: p["check"]["tasks"].append({"id": "E", "level": 1, "type": "explain"}), "немає частин"),
    (lambda p: p["check"]["tasks"].append({"id": "W", "level": 4, "type": "weird"}), "невідомий вид"),
    (lambda p: p["check"]["tasks"].append({"id": "L", "level": 5, "type": "input", "answer": ["a"], "criterion": "L1.a"}),
     "рівень 1, 2 або 3"),
    (lambda p: p["check"]["tasks"].append({"id": "C", "level": 1, "type": "input", "answer": ["a"], "criterion": "Z"}),
     "«Z» не існує"),
    (lambda p: p["check"]["tasks"].append({"id": "B", "level": 1, "type": "result", "params": {"x": {"oops": 1}},
                                           "parts": [{"ask": "a", "criterion": "L1.a"}]}), "невідомий опис"),
    (lambda p: p["check"]["tasks"].append({"id": "Big", "level": 1, "type": "input", "criterion": "L1.a",
                                           "answer": ["я" * 200]}), "не вміщаються"),
    (lambda p: p.update(note="я" * 210000), "більший за"),
])
def test_validation_problems(fn, frag):
    v = _mut(fn)
    assert v["status"] != "auto" and any(frag in x for x in v["problems"]), v["problems"]


def test_validation_warning_other_level():
    v = _mut(lambda p: p["check"]["tasks"][0]["parts"][0].update(criterion="L2.a"))
    assert v["status"] == "auto" and any("іншого рівня" in w for w in v["warnings"])
    assert json.dumps(v, ensure_ascii=False)


def test_from_raund_migration():
    from raund.topics import from_raund
    preset = {"id": "t1", "grade": "9 клас", "title": "Тема", "note": "н", "zoom": "z", "speak": "Поясни.",
              "levels": [{"n": f"Р{k}", "c": ["Перша ознака", "Друга ознака", "Тест: перевірка"]} for k in (1, 2, 3)],
              "roles": {r: {"n": r.upper(), "p": "продукт"} for r in ("author", "author2", "tester", "reviewer")},
              "tasks": ["Раунд 1", "Раунд 2"], "check": ["Ч1", "Ч2", "Ч3"], "rubric": ["К1", "К2", "К3"]}
    p = from_raund(preset)
    assert [c["id"] for c in p["levels"][0]["criteria"]] == ["L1.a", "L1.b", "L1.t"]
    assert p["levels"][0]["criteria"][2] == {"id": "L1.t", "test": True, "text": "перевірка"}
    assert p["check"]["tasks"][2]["parts"][0]["criterion"] == "L3.a" and p["check"]["tasks"][0]["answer_field"] == "one"
    assert p["rounds"][1] == {"task": "Раунд 2", "speak": "Поясни.", "tags": []} and p["rubric"][0]["id"] == "R1"
    assert validate(p)["status"] == "rounds"
