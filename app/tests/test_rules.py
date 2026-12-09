"""Правила й дані: знахідки незалежної перевірки 01.12.2026. Кожен тест — те, що колись зламалося."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from raund import answer_code as AC
from raund import lessons as L
from raund import topics as TP
from raund.db import DB, MIGRATIONS, SchemaError
from raund.sim import correct_answer, wrong_answer
from raund.util import jload

from conftest import insts_of, new_lesson, rev, student, topic_id

import random


def brief(T, lid, code):
    return next(x for x in T.get(f"/api/t/lessons/{lid}").json()["students"] if x["code"] == code)


def lesson(T, cid, slug="py-demo", scenario="check", condition="progress"):
    lid = T.post("/api/t/lessons", json={"class_id": cid, "topic_id": topic_id(T, slug), "scenario": scenario,
                                         "condition": condition}).json()["id"]
    assert T.post(f"/api/t/lessons/{lid}/open", json={}).status_code == 200
    return lid, T.get(f"/api/t/lessons/{lid}").json()["lesson"]["join_code"]


def run(app, T, lid, join, want: dict, publish=True, close=True):
    """Провести перевірку: want = {код: рівень 0–3}; пояснення зараховує вчитель."""
    clients = {c: student(app, join, c) for c in want}
    assert T.post(f"/api/t/lessons/{lid}/check/open", json={}).status_code == 200
    for code, level in want.items():
        s = clients[code]
        s.get(f"/api/s/{join}/state")
        for k, inst in enumerate(insts_of(app, lid, code)):
            good = not inst["prev"] and inst["level"] <= level
            a = correct_answer(inst) if good else wrong_answer(inst, random.Random(1))
            assert s.put(f"/api/s/{join}/answer", json={"task": inst["id"], "answer": a, "seq": k + 1}).status_code == 200
        assert s.post(f"/api/s/{join}/submit", json={"idem": code}).status_code == 200
    for code in want:
        T.post(f"/api/t/attempts/{brief(T, lid, code)['attempt']['id']}/explain", json={"all_ok": True})
    assert T.post(f"/api/t/lessons/{lid}/check/close", json={}).status_code == 200
    if publish:
        assert T.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"}).status_code == 200
    if close:
        assert T.post(f"/api/t/lessons/{lid}/close", json={}).status_code == 200
    return clients


def begin(s, join):
    """Доперевірка йде лише після «Почати»: до того — ні завдань, ні таймера."""
    st = s.get(f"/api/s/{join}/state").json()
    assert st["check"] is None and st["can_start"]["minutes"] == 8
    assert s.post(f"/api/s/{join}/start", json={}).status_code == 200
    st = s.get(f"/api/s/{join}/state").json()
    assert st["check"]["deadline_at"] > time.time() + 7 * 60 and st["can_start"] is None
    return st


def make_class(T, n=4, label="8-А"):
    return T.post("/api/t/classes", json={"label": label, "year": "2026/27", "codes": n}).json()["id"]


# ---------- база (5, 6, 28) ----------

def test_base_takes_best_of_several_retakes(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 1})
    lid2, join2 = lesson(T, cid, scenario="retake")
    run(app, T, lid2, join2, {"А01": 3})
    lid3, join3 = lesson(T, cid, scenario="retake")
    s = student(app, join3, "А01")                                     # друга повторна: увійшов і не відповідав
    T.post(f"/api/t/lessons/{lid3}/check/open", json={})
    s.get(f"/api/s/{join3}/state")
    s.post(f"/api/s/{join3}/submit", json={"idem": "e"})
    T.post(f"/api/t/lessons/{lid3}/check/close", json={})
    T.post(f"/api/t/lessons/{lid3}/publish", json={"pending": "fail"})
    assert brief(T, lid3, "А01")["attempt"]["level"] is None           # не відповідав — не спроба
    assert s.get(f"/api/s/{join3}/state").json()["result"] is None
    T.post(f"/api/t/lessons/{lid3}/close", json={})
    lid4, join4 = lesson(T, cid)
    run(app, T, lid4, join4, {"А01": 1})
    a = brief(T, lid4, "А01")["attempt"]
    assert a["base"] == 3 and a["points"] == 0


def test_retake_shows_best_and_gives_no_points(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 2})
    lid2, join2 = lesson(T, cid, scenario="retake")
    c = run(app, T, lid2, join2, {"А01": 1}, close=False)
    r = c["А01"].get(f"/api/s/{join2}/state").json()["result"]
    assert r["level"] == 2 and r["this_time"] == 1
    assert brief(T, lid2, "А01")["attempt"]["points"] is None
    line = next(x for x in T.get(f"/api/t/lessons/{lid2}/export.csv").text.splitlines() if ";А01;" in x).split(";")
    assert line[7] == "1" and line[8] == ""


def test_base_ignores_later_lessons(env):
    """Доперевірка уроку 1, пройдена після уроку 2, не бере бази з уроку 2."""
    app, T = env
    cid = make_class(T)
    lid1, join1 = lesson(T, cid)
    run(app, T, lid1, join1, {"А02": 1}, close=False)
    lid2, join2 = lesson(T, cid)
    run(app, T, lid2, join2, {"А01": 3, "А02": 2})
    T.post(f"/api/t/lessons/{lid1}/manual", json={"rows": [{"code": "А01", "level": 2}]})
    a = brief(T, lid1, "А01")["attempt"]
    assert a["base"] == 1 and a["points"] == 20


def test_unpublished_lesson_is_announced_and_recalc_moves_the_base(env):
    app, T = env
    cid = make_class(T)
    lid1, join1 = lesson(T, cid)
    run(app, T, lid1, join1, {"А01": 3}, publish=False, close=False)
    lid2, join2 = lesson(T, cid)
    assert T.get(f"/api/t/lessons/{lid2}").json()["unpublished_before"]["id"] == lid1
    run(app, T, lid2, join2, {"А01": 2}, close=False)
    assert brief(T, lid2, "А01")["attempt"]["base"] == 1 and brief(T, lid2, "А01")["attempt"]["points"] == 20
    T.post(f"/api/t/lessons/{lid1}/publish", json={"pending": "fail"})
    r = T.post(f"/api/t/lessons/{lid2}/recalc", json={}).json()
    assert r["changed"] == 1
    a = brief(T, lid2, "А01")["attempt"]
    assert a["base"] == 3 and a["points"] == 0
    note = [x for x in T.get("/api/t/admin/audit").json() if x["action"] == "lesson.recalc"][0]["meta_json"]
    assert json.loads(note)["changed"][0]["before"]["base_level"] == 1
    assert T.get(f"/api/t/lessons/{lid2}").json()["unpublished_before"] is None


def test_recalc_applies_new_default_base(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 1}, close=False)
    assert brief(T, lid, "А01")["attempt"]["points"] == 10
    T.patch(f"/api/t/classes/{cid}", json={"params": {"default_base": 0}})
    T.post(f"/api/t/lessons/{lid}/recalc", json={})
    a = brief(T, lid, "А01")["attempt"]
    assert a["base"] == 0 and a["points"] == 20


# ---------- вхідна, відсутні, доперевірка (7, 8, 19) ----------

def test_late_entry_check_stays_ungraded(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid, scenario="entry")
    run(app, T, lid, join, {"А01": 2})
    s = student(app, join, "А02")
    st = begin(s, join)
    assert st["attempt"]["kind"] == "entry"
    for k, inst in enumerate(insts_of(app, lid, "А02")):
        s.put(f"/api/s/{join}/answer", json={"task": inst["id"], "answer": correct_answer(inst), "seq": k + 1})
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    T.post(f"/api/t/attempts/{brief(T, lid, 'А02')['attempt']['id']}/explain", json={"all_ok": True})
    assert s.get(f"/api/s/{join}/state").json()["result"] == {"entry": True}
    line = next(x for x in T.get(f"/api/t/lessons/{lid}/export.csv").text.splitlines() if ";А02;" in x).split(";")
    assert line[8] == ""


def test_absent_cancels_answers_given_under_the_code(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 2, "А03": 2}, publish=False, close=False)
    a03 = brief(T, lid, "А03")
    T.put(f"/api/t/lessons/{lid}/presence", json={"student_id": a03["id"], "marked": "absent"})
    T.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"})
    assert brief(T, lid, "А03")["attempt"]["voided"] and brief(T, lid, "А03")["attempt"]["level"] is None
    assert ";А03;" not in T.get(f"/api/t/lessons/{lid}/export.csv").text
    assert "А03" not in T.get(f"/api/t/lessons/{lid}/criteria.csv").text
    prog = T.get(f"/api/t/classes/{cid}/progress?topic={topic_id(T, 'py-demo')}").json()["rows"]
    assert next(r for r in prog if r["code"] == "А03")["best"] is None
    T.post(f"/api/t/lessons/{lid}/close", json={})
    assert TestClient(app).post(f"/api/s/{join}/join", json={"code": "А03"}).status_code == 409    # спершу дозвіл учителя
    T.post(f"/api/t/lessons/{lid}/students/{a03['id']}/allow", json={})
    s = student(app, join, "А03")                                      # справжній учень на доперевірці — чиста спроба
    st = begin(s, join)
    assert st["attempt"]["kind"] == "makeup" and st["check"]["answers"] == {} and st["result"] is None


def test_absent_mark_can_be_taken_back(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 2}, close=False)
    sid = brief(T, lid, "А01")["id"]
    T.put(f"/api/t/lessons/{lid}/presence", json={"student_id": sid, "marked": "absent"})
    assert brief(T, lid, "А01")["attempt"]["level"] is None
    T.put(f"/api/t/lessons/{lid}/presence", json={"student_id": sid, "marked": None})
    assert brief(T, lid, "А01")["attempt"]["level"] == 2 and brief(T, lid, "А01")["attempt"]["points"] == 20


def test_reopen_clears_manual_level_and_gives_tasks(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    c = run(app, T, lid, join, {"А01": 1}, close=False)
    aid = brief(T, lid, "А01")["attempt"]["id"]
    T.patch(f"/api/t/attempts/{aid}", json={"level": 0, "reason": "тривога"})
    assert T.post(f"/api/t/attempts/{aid}/reopen", json={}).status_code == 200
    st = begin(c["А01"], join)
    assert st["result"] is None and len(st["check"]["tasks"]) == 5 and len(st["check"]["answers"]) == 5
    T.post(f"/api/t/lessons/{lid}/manual", json={"rows": [{"code": "А04", "level": 1}, {"code": "А02", "level": "2.9"},
                                                         {"code": "А02", "level": 5}]})
    assert brief(T, lid, "А02")["attempt"] is None
    m = brief(T, lid, "А04")
    T.post(f"/api/t/attempts/{m['attempt']['id']}/reopen", json={})
    T.post(f"/api/t/lessons/{lid}/students/{m['id']}/allow", json={})
    s = student(app, join, "А04")
    assert len(begin(s, join)["check"]["tasks"]) == 5


# ---------- відповіді й коди з чату (1, 3, 4, 14, 22, 23) ----------

def test_answers_on_the_way_are_taken_after_submit(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    xs = insts_of(app, lid, "А01")
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    for k, inst in enumerate(xs):                                      # «Здати» обігнало чергу
        r = s.put(f"/api/s/{join}/answer", json={"task": inst["id"], "answer": correct_answer(inst), "seq": k + 1})
        assert r.status_code == 200 and r.json()["saved"]
    T.post(f"/api/t/attempts/{brief(T, lid, 'А01')['attempt']['id']}/explain", json={"all_ok": True})
    assert brief(T, lid, "А01")["attempt"]["level"] == 3


def test_not_after_a_minute_nor_after_publishing(env, monkeypatch):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    x = insts_of(app, lid, "А01")[0]
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    real = time.time
    monkeypatch.setattr(L, "now", lambda: real() + 61)
    assert s.put(f"/api/s/{join}/answer", json={"task": x["id"], "answer": correct_answer(x), "seq": 1}).status_code == 409
    monkeypatch.setattr(L, "now", real)
    T.post(f"/api/t/lessons/{lid}/check/close", json={})
    T.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"})
    assert s.put(f"/api/s/{join}/answer", json={"task": x["id"], "answer": correct_answer(x), "seq": 1}).status_code == 409


def test_stale_number_is_reported(env):
    """Годинник другого пристрою відстає: сервер каже, що новішу відповідь не записано."""
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    x = insts_of(app, lid, "А01")[0]
    put = lambda a, seq: s.put(f"/api/s/{join}/answer", json={"task": x["id"], "answer": a, "seq": seq}).json()
    assert put(["1", "1"], 1000) == {"saved": True, "seq": 1000}
    assert put(["2", "2"], 900) == {"saved": False, "seq": 1000}
    assert put(["2", "2"], 1001)["saved"] and put(["2", "2"], 1001)["saved"]      # повтор того самого — гаразд


def code_for(app, T, lid, s, join, answers: dict, gen):
    me = s.get(f"/api/s/{join}/state").json()
    xs = insts_of(app, lid, me["me"]["code"])
    key = app.state.db.sync(lambda c: c.execute("SELECT a.mac_key FROM attempt a JOIN student s ON s.id=a.student_id WHERE"
                                                " a.lesson_id=? AND s.code=?", (lid, me["me"]["code"])).fetchone()[0])
    return AC.encode(me["me"]["lesson_id"], me["me"]["code_lat"], xs, answers, key, gen)


def test_chat_code_never_erases_a_level(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    xs = insts_of(app, lid, "А01")
    for k, inst in enumerate(xs):
        s.put(f"/api/s/{join}/answer", json={"task": inst["id"], "answer": correct_answer(inst), "seq": 100 + k})
    k1 = xs[0]
    bad = {k1["id"]: wrong_answer(k1, random.Random(1))}
    code = code_for(app, T, lid, s, join, bad, 5000)                   # складено після розриву, новіший за сервер
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    aid = brief(T, lid, "А01")["attempt"]["id"]
    T.post(f"/api/t/attempts/{aid}/explain", json={"all_ok": True})
    assert brief(T, lid, "А01")["attempt"]["level"] == 3
    res = T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [code]}).json()["results"][0]
    assert res["ok"] and res["answers"] == 1
    a = brief(T, lid, "А01")["attempt"]
    assert a["offline_state"] == "pending" and a["level"] == 3         # до рішення рівень не змінюється
    T.post(f"/api/t/attempts/{aid}/offline", json={"accept": False})
    a = brief(T, lid, "А01")["attempt"]
    assert a["level"] == 3 and a["pending"] == 0 and a["source"] == "online"     # рішення за пояснення ціле
    again = T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [code]}).json()["results"][0]
    assert again["ok"]                                                 # помилкове «ні» можна виправити
    T.post(f"/api/t/attempts/{aid}/offline", json={"accept": True})
    a = brief(T, lid, "А01")["attempt"]
    assert a["level"] == 3 and a["source"] == "code"                   # K1 хибне, але рівень 3 — найвищий виконаний
    assert T.post(f"/api/t/attempts/{aid}/offline", json={"accept": True}).status_code == 409


def test_older_code_does_not_beat_a_newer_answer(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    xs = insts_of(app, lid, "А01")
    k1 = xs[0]
    code = code_for(app, T, lid, s, join, {k1["id"]: wrong_answer(k1, random.Random(1))}, 2000)
    put = lambda inst, a, seq: s.put(f"/api/s/{join}/answer", json={"task": inst["id"], "answer": a, "seq": seq})
    assert put(k1, correct_answer(k1), 3000).json()["saved"]           # виправив онлайн уже після коду
    explain = [i for i in xs if L.manual_parts(i)]
    for i in explain:
        put(i, correct_answer(i), 3100)
    r = T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [code]}).json()["results"][0]
    assert not r["ok"] and "вже надійшли" in r["message"]


def test_rejecting_a_second_code_keeps_the_first(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    xs = insts_of(app, lid, "А01")
    good = {i["id"]: correct_answer(i) for i in xs}
    c1 = code_for(app, T, lid, s, join, good, 2000)
    c2 = code_for(app, T, lid, s, join, {xs[0]["id"]: wrong_answer(xs[0], random.Random(1))}, 2500)
    aid = brief(T, lid, "А01")["attempt"]["id"]
    assert T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [c1]}).json()["results"][0]["ok"]
    T.post(f"/api/t/attempts/{aid}/offline", json={"accept": True})
    assert T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [c2]}).json()["results"][0]["ok"]
    T.post(f"/api/t/attempts/{aid}/offline", json={"accept": False})
    d = T.get(f"/api/t/attempts/{aid}").json()
    k1 = d["tasks"][0]
    assert all(p["r"] == 1 for p in k1["parts"])


def test_codes_are_refused_after_the_lesson_is_archived(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    xs = insts_of(app, lid, "А01")
    code = code_for(app, T, lid, s, join, {i["id"]: correct_answer(i) for i in xs}, 10)
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    T.post(f"/api/t/lessons/{lid}/check/close", json={})
    T.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"})
    T.post(f"/api/t/lessons/{lid}/close", json={})
    T.post(f"/api/t/lessons/{lid}/archive", json={})
    r = T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [code, "R1.1.A01.1.AAAA.AAAAAAAAAAAAA", "сміття"]}).json()["results"]
    assert not any(x["ok"] for x in r) and "закрито" in r[0]["message"]
    assert brief(T, lid, "А01")["attempt"]["level"] == 0


def test_publish_without_waiting_drops_codes(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    xs = insts_of(app, lid, "А01")
    code = code_for(app, T, lid, s, join, {i["id"]: correct_answer(i) for i in xs}, 10)
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [code]})
    T.post(f"/api/t/lessons/{lid}/check/close", json={})
    T.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"})
    a = brief(T, lid, "А01")["attempt"]
    assert a["offline_state"] == "rejected" and a["level"] == 0


def test_oral_explanation_can_be_accepted_and_taken_back(env):
    """Пояснення дали усно: поле порожнє, а рішення є. Хибне натискання виправляється."""
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 2}, publish=False, close=False)
    aid = brief(T, lid, "А01")["attempt"]["id"]
    app.state.db.sync(lambda c: c.execute("DELETE FROM answer WHERE attempt_id=? AND task_id='K3'", (aid,)))
    say = lambda ok: T.post(f"/api/t/attempts/{aid}/explain", json={"decisions": [{"task": "K3", "part": 2, "ok": ok}]})
    say(True)
    d = next(t for t in T.get(f"/api/t/attempts/{aid}").json()["tasks"] if t["id"] == "K3")
    assert [p["r"] for p in d["parts"]] == [0, 0, 1] and "усно" in d["parts"][2]["answer"]
    say(False)
    d = next(t for t in T.get(f"/api/t/attempts/{aid}").json()["tasks"] if t["id"] == "K3")
    assert d["parts"][2]["r"] == 0


# ---------- пульти, вивантаження, копії, схема (10, 15, 25, 11) ----------

def test_two_panels_at_once(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    les = app.state.db.sync(lambda c: dict(c.execute("SELECT * FROM lesson WHERE id=?", (lid,)).fetchone()))
    app.state.db.sync(lambda c: L.open_check(c, les, "перший", les["rev"], 8))
    with pytest.raises(Exception) as e:                               # другий пульт тримає той самий старий стан
        app.state.db.sync(lambda c: L.open_check(c, les, "другий", les["rev"], 8))
    assert e.value.code == "rev_conflict"
    n = app.state.db.sync(lambda c: c.execute("SELECT COUNT(*) FROM audit WHERE action='check.open'").fetchone()[0])
    assert n == 1


def test_criteria_table_skips_those_who_saw_no_tasks(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=3)
    s = {c: student(app, join, c) for c in ("А01", "А02", "А03")}
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s["А01"].get(f"/api/s/{join}/state")
    s["А01"].post(f"/api/s/{join}/submit", json={"idem": "1"})
    lines = T.get(f"/api/t/lessons/{lid}/criteria.csv").text.lstrip("﻿").splitlines()
    assert len(lines) == 2 and lines[1].startswith("А01")
    assert all(x["of"] == 1 for x in T.get(f"/api/t/lessons/{lid}/criteria").json())


def test_purge_shows_the_list_and_keeps_a_copy(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 3})
    assert T.get("/api/t/admin/purge").json() == []
    T.patch(f"/api/t/classes/{cid}", json={"retention_until": "2026-01-01"})
    assert [x["id"] for x in T.get("/api/t/admin/purge").json()] == [lid]
    before = len(T.get("/api/t/admin/status").json()["backups"])
    assert T.post("/api/t/admin/purge", json={}).json() == {"lessons": 1}
    assert len(T.get("/api/t/admin/status").json()["backups"]) >= max(before, 1)
    prog = T.get(f"/api/t/classes/{cid}/progress?topic={topic_id(T, 'py-demo')}").json()["rows"][0]
    assert prog["best"] == 3 and prog["base"] == 3                     # зведення лишається й задає базу
    lid2, join2 = lesson(T, cid)
    run(app, T, lid2, join2, {"А01": 1})
    prog = T.get(f"/api/t/classes/{cid}/progress?topic={topic_id(T, 'py-demo')}").json()["rows"][0]
    assert prog["best"] == 3                                           # новий урок не стирає кращого


def test_newer_database_is_refused_and_old_one_is_copied(tmp_path):
    path = tmp_path / "v.db"
    db = DB(path)
    db.sync(lambda c: c.execute("DELETE FROM schema_version WHERE v>1"))
    db.sync(lambda c: [c.execute(f"ALTER TABLE {t} DROP COLUMN {col}") for t, col in
                       (("presence", "allow_until"), ("attempt", "voided"), ("attempt", "offline_gen"))])
    db.sync(lambda c: [c.execute(f"DROP INDEX {i}") for i in ("attempt_by_student", "lesson_by_class")])
    db.close()
    DB(path).close()
    assert (tmp_path / f"v.before-schema-{MIGRATIONS[-1][0]}.db").exists()
    db = DB(path)
    db.sync(lambda c: c.execute("INSERT INTO schema_version(v) VALUES (99)"))
    db.close()
    with pytest.raises(SchemaError):
        DB(path)


def test_unready_topic_cannot_be_planned(env):
    app, T = env
    pack = T.get(f"/api/t/topics/{topic_id(T, 'py-demo')}").json()["pack"]
    pack["id"] = "broken"
    pack["check"]["tasks"][2]["options"] = []
    r = T.post("/api/t/topics/import", json=pack).json()
    assert r["validation"]["status"] == "rounds" and not r["validation"]["check_ready"]
    cid = make_class(T)
    r = T.post("/api/t/lessons", json={"class_id": cid, "topic_id": r["id"], "scenario": "check", "condition": "progress"})
    assert r.status_code == 400 and "не можна відкрити" in r.json()["error"]["message"]


@pytest.mark.parametrize("change, frag", [
    (lambda t: t.update(prompt="Знайдіть {невідоме} для {x}", params={"x": {"int": [1, 9]}, "y": {"int": [1, 9]}}), None),
    (lambda t: t.update(prompt="Знайдіть {zzz}"), "яких немає"),
    (lambda t: t["parts"][0].update(answer={"expr": "x / 3", "type": "number"}), "не вдається ввести точно"),
    (lambda t: t["parts"][0].update(answer={"expr": "1 / 0", "type": "number"}), "не обчислюється"),
    (lambda t: t["parts"][1].update(answer={"oneof": [0]}), "oneof"),
    (lambda t: t["parts"][0].update(answer={"щось": 1}), "expr, oneof або value"),
    (lambda t: (t.pop("params"), t.update(variants=[{"data": {"x": 3}}] * 9)), "варіантів даних 1"),
])
def test_package_faults_are_found_before_the_lesson(env, change, frag):
    app, T = env
    pack = T.get(f"/api/t/topics/{topic_id(T, 'py-demo')}").json()["pack"]
    t = json.loads(json.dumps(pack["check"]["tasks"][0]))
    change(t)
    pack["check"]["tasks"][0] = t
    v = TP.validate(pack)
    if frag:
        assert v["status"] != "auto" and any(frag in x for x in v["problems"]), v["problems"]


def test_same_data_in_two_tasks_and_lookalike_letters(env):
    app, T = env
    _, lid, join = new_lesson(T, "stats-demo", codes=3)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    xs = {i["id"]: i for i in insts_of(app, lid, "А01")}
    assert xs["K1"]["data"]["s"] == xs["K2"]["data"]["s"]
    good = correct_answer(xs["K1"])
    for f in ("=МЕДІАНА(А1:А5)", "=медіана($A$1:$A$5)", "МЕДІАНА(A1:A5)"):
        good[3] = f
        s.put(f"/api/s/{join}/answer", json={"task": "K1", "answer": good, "seq": int(time.time() * 1000)})
        d = T.get(f"/api/t/attempts/{brief(T, lid, 'А01')['attempt']['id']}").json()["tasks"][0]
        assert [p["r"] for p in d["parts"]] == [1, 1, 1, 1], f
        time.sleep(0.002)
    assert rev(T, lid) and jload("[]") == []


# ---------- доперевірка, рішення, автоздача (знахідки рецензента сторінок) ----------

def test_closing_the_lesson_starts_nobodys_clock(env):
    """Учень увійшов після перевірки; урок закрито — сам собою час не йде, рівня 0 немає."""
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    run(app, T, lid, join, {"А01": 2}, close=False)
    late = student(app, join, "А02")
    assert late.get(f"/api/s/{join}/state").json()["can_start"] is None        # до закриття уроку
    T.post(f"/api/t/lessons/{lid}/close", json={})
    for _ in range(3):
        st = late.get(f"/api/s/{join}/state").json()
        assert st["can_start"] and st["check"] is None
    assert brief(T, lid, "А02")["attempt"] is None
    assert ";А02;" in T.get(f"/api/t/lessons/{lid}/export.csv").text            # увійшов, результату немає
    begin(late, join)
    assert brief(T, lid, "А02")["attempt"]["kind"] == "makeup"
    T.post(f"/api/t/lessons/{lid}/archive", json={})
    assert late.post(f"/api/s/{join}/start", json={}).status_code == 410


def test_nobody_starts_before_the_check(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    assert s.post(f"/api/s/{join}/start", json={}).status_code == 409
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    assert s.post(f"/api/s/{join}/start", json={}).status_code == 409           # уже здано


def test_student_without_connection_at_opening_starts_later(env):
    """Був без зв'язку, коли відкрили перевірку, і повернувся після її закриття (3.3, М-21)."""
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    T.post(f"/api/t/lessons/{lid}/check/close", json={})
    st = begin(s, join)
    assert st["attempt"]["kind"] == "lesson" and len(st["check"]["tasks"]) == 5


def test_page_learns_about_automatic_submit(env, monkeypatch):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    got = []
    monkeypatch.setattr(L, "NOTIFY", lambda lid_, t, d, to: got.append((t, to)))
    real = time.time
    monkeypatch.setattr(L, "now", lambda: real() + 8 * 60 + 62)
    app.state.db.sync(L.tick)
    sid = brief(T, lid, "А01")["id"]
    assert ("state", ("student", sid)) in got
    assert brief(T, lid, "А01")["attempt"]["status"] == "submitted"


def test_decision_can_be_undone(env):
    app, T = env
    cid = make_class(T)
    lid, join = lesson(T, cid)
    s = student(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    s.get(f"/api/s/{join}/state")
    for k, inst in enumerate(insts_of(app, lid, "А01")):
        s.put(f"/api/s/{join}/answer", json={"task": inst["id"], "answer": correct_answer(inst), "seq": k + 1})
    s.post(f"/api/s/{join}/submit", json={"idem": "1"})
    aid = brief(T, lid, "А01")["attempt"]["id"]
    say = lambda **d: T.post(f"/api/t/attempts/{aid}/explain", json={"decisions": [{"task": "K3", "part": 2, **d}]})
    c = T.get(f"/api/t/lessons/{lid}").json()["counts"]
    assert c["pending_students"] == 1 and c["working"] == 0
    say(ok=True)
    assert brief(T, lid, "А01")["attempt"]["level"] == 3
    say(undo=True)
    a = brief(T, lid, "А01")["attempt"]
    assert a["level"] is None and a["pending"] == 1 and len(T.get(f"/api/t/lessons/{lid}/queue").json()) == 1
    T.post(f"/api/t/attempts/{aid}/explain", json={"decisions": [{"task": "K1", "part": 0, "undo": True}]})
    d = T.get(f"/api/t/attempts/{aid}").json()["tasks"][0]
    assert [p["r"] for p in d["parts"]] == [1, 1]                               # автоматичне скасувати не можна


def test_class_screen_shows_only_group_progress(env):
    """Екран для класу: поступ класу — лише сума й кількість і лише від п'яти рішень; ні кодів, ні рівнів."""
    app, T = env

    def screen(lid):
        key = T.get(f"/api/t/lessons/{lid}").json()["screen"].rsplit("/", 1)[1]
        return TestClient(app).get(f"/api/e/{key}/state").json()

    small = T.post("/api/t/classes", json={"label": "9-Б", "year": "2026/27", "codes": 4}).json()["id"]
    lid, join = lesson(T, small)
    run(app, T, lid, join, {"А01": 3, "А02": 2, "А03": 1, "А04": 3}, close=False)
    d = screen(lid)
    assert d["published"] and d["submitted"] == 4 and d["progress"] is None

    big = T.post("/api/t/classes", json={"label": "9-В", "year": "2026/27", "codes": 6}).json()["id"]
    lid, join = lesson(T, big)
    run(app, T, lid, join, {"А01": 3, "А02": 3, "А03": 2, "А04": 1, "А05": 1, "А06": 0}, close=False)
    rows = app.state.db.sync(lambda c: c.execute(
        "SELECT level, base_level FROM attempt WHERE lesson_id=? AND voided=0", (lid,)).fetchall())
    d = screen(lid)
    assert d["progress"] == {"decided": 6, "rose": sum(l > b for l, b in rows), "steps": sum(max(l - b, 0) for l, b in rows)}
    assert d["progress"]["rose"] >= 2
    text = json.dumps(d, ensure_ascii=False)
    assert "А01" not in text and '"level"' not in text
