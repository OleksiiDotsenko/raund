"""Сценарій уроку від входу до закриття через ті самі запити, що й сторінки (частина 2, 11.1)."""

import random
import time

from fastapi.testclient import TestClient

from raund import answer_code as AC
from raund import lessons as L
from raund.sim import correct_answer, wrong_answer
from raund.util import jload

from conftest import LOCAL, insts_of, make_app, new_lesson, rev, student

CSV_HEAD = "клас;тема;умова;дата;код;команда;базовий;досягнутий;бали;бал_команди;роль_р1;роль_р2;пояснював;взаємооцінка;перевірка_с;джерело"


def answer_all(app, s, lid, join, code, good=True, seq0=1):
    rng = random.Random(code)
    for k, inst in enumerate(insts_of(app, lid, code)):
        a = correct_answer(inst) if good else wrong_answer(inst, rng)
        r = s.put(f"/api/s/{join}/answer", json={"task": inst["id"], "answer": a, "seq": seq0 + k})
        assert r.status_code == 200 and r.json()["saved"], r.text


def test_full_check_lesson(env, monkeypatch):
    app, T = env
    me = T.get("/api/t/me").json()
    assert me["login"] == "owner" and me["role"] == "owner"
    topics = T.get("/api/t/topics").json()
    assert len(topics) == 3 and {t["slug"]: t["status"] for t in topics}["py-demo"] == "auto"
    cid, lid, join = new_lesson(T, "py-demo", codes=6)

    # учень до входу бачить лише назву теми й клас
    anon = TestClient(app)
    info = anon.get(f"/api/s/{join.lower()}/info").json()
    assert info["title"].startswith("Python") and info["class_label"] == "8-А" and info["join"] == join
    assert anon.get(f"/api/s/{join}/state").status_code == 401
    assert anon.post(f"/api/s/{join}/join", json={"code": "Z99"}).json()["error"]["code"] == "code_unknown"

    # вхід: латиниця й малі літери не розрізняються (словник); код тримає перший пристрій (Ф-05)
    s1 = student(app, join, "a01")
    assert s1.get(f"/api/s/{join}/state").json()["me"]["code"] == "А01"
    assert TestClient(app).post(f"/api/s/{join}/join", json={"code": "А01"}).json()["error"]["code"] == "code_taken"
    s2, s3, s4 = (student(app, join, c) for c in ("А02", "А03", "А04"))
    st = T.get(f"/api/t/lessons/{lid}").json()
    a05 = next(x for x in st["students"] if x["code"] == "А05")
    assert T.put(f"/api/t/lessons/{lid}/presence", json={"student_id": a05["id"], "marked": "absent"}).status_code == 200
    assert TestClient(app).post(f"/api/s/{join}/join", json={"code": "А05"}).json()["error"]["code"] == "absent"   # Ф-08
    assert st["counts"]["joined"] == 4

    # Ф-50: завдання приходять лише після відкриття перевірки
    assert s1.get(f"/api/s/{join}/state").json()["check"] is None
    assert T.post(f"/api/t/lessons/{lid}/check/open", json={"rev": 1}).json()["error"]["code"] == "rev_conflict"
    assert T.post(f"/api/t/lessons/{lid}/check/open", json={"rev": rev(T, lid), "minutes": 8}).status_code == 200
    v = s1.get(f"/api/s/{join}/state").json()
    assert len(v["check"]["tasks"]) == 5 and v["check"]["deadline_at"] > time.time() + 7 * 60
    assert '"answer"' not in str(v["check"]["tasks"]).replace("'", '"') and "expr" not in str(v["check"]["tasks"])

    # А01 — усе правильно; А02 — усе неправильно; А03 — без зв'язку, код у чат; А04 так і не взяв завдань
    answer_all(app, s1, lid, join, "А01", good=True)
    s2.get(f"/api/s/{join}/state")
    answer_all(app, s2, lid, join, "А02", good=False)
    k1 = insts_of(app, lid, "А01")[0]
    stale = s1.put(f"/api/s/{join}/answer", json={"task": k1["id"], "answer": ["0", "0"], "seq": 0}).json()
    assert stale == {"saved": False, "seq": 1}                     # запізнілий повтор нічого не затирає
    assert s1.put(f"/api/s/{join}/answer", json={"task": "нема", "answer": 1, "seq": 9}).status_code == 404
    assert s1.put(f"/api/s/{join}/answer", json={"task": k1["id"], "answer": 5, "seq": 9}).status_code == 400
    assert s1.post(f"/api/s/{join}/submit", json={"idem": "x1"}).json() == {"ok": True}
    assert s1.post(f"/api/s/{join}/submit", json={"idem": "x1"}).json()["repeat"]
    assert s2.post(f"/api/s/{join}/submit", json={"idem": "x2"}).status_code == 200

    v3 = s3.get(f"/api/s/{join}/state").json()
    insts3 = insts_of(app, lid, "А03")
    ans3 = {i["id"]: correct_answer(i) for i in insts3}
    code3 = AC.encode(v3["me"]["lesson_id"], v3["me"]["code_lat"], insts3, ans3, v3["check"]["mac_key"])
    chat = f"10:41 Учень Іван: {code3}\n10:42 хтось: привіт R1.ZZ.A09.1.AAAA.AAAAAAAAAAAAA"
    found = AC.extract(chat)
    res = T.post(f"/api/t/lessons/{lid}/codes", json={"codes": found}).json()["results"]
    assert res[0]["ok"] and res[0]["student"] == "А03" and not res[1]["ok"]
    assert not T.post(f"/api/t/lessons/{lid}/codes", json={"codes": [code3]}).json()["results"][0]["ok"]   # один раз

    # перевірку закриває таймер; А01 і А03 ще чекають рішення вчителя
    real = time.time
    monkeypatch.setattr(L, "now", lambda: real() + 9 * 60 + 61)
    app.state.db.sync(L.tick)
    monkeypatch.setattr(L, "now", real)
    st = T.get(f"/api/t/lessons/{lid}").json()
    by = {x["code"]: x for x in st["students"]}
    assert st["lesson"]["phase"] == "after"
    assert by["А01"]["attempt"]["lo"] == 2 and by["А01"]["attempt"]["waiting"] == [3] and by["А01"]["attempt"]["pending"] == 1
    assert by["А02"]["attempt"]["level"] == 0
    assert by["А03"]["attempt"]["offline_state"] == "pending" and by["А03"]["attempt"]["level"] is None
    assert by["А04"]["attempt"]["status"] == "active" and by["А04"]["attempt"]["deadline_at"] is None

    q = T.get(f"/api/t/lessons/{lid}/queue").json()
    assert [x["code"] for x in q] == ["А01", "А03"]
    t3 = q[0]["tasks"][0]
    assert t3["id"] == "K3" and t3["parts"][0]["criterion"] == "L3.t"
    assert T.post(f"/api/t/attempts/{q[0]['attempt_id']}/explain",
                  json={"decisions": [{"task": "K3", "part": t3["parts"][0]["i"], "ok": True}]}).status_code == 200
    assert T.post(f"/api/t/attempts/{q[1]['attempt_id']}/offline", json={"accept": True}).status_code == 200
    a3 = T.get(f"/api/t/lessons/{lid}").json()
    a3 = next(x for x in a3["students"] if x["code"] == "А03")["attempt"]
    assert a3["source"] == "code" and a3["pending"] == 1      # пояснення з коду не передається — вирішує вчитель

    # до оприлюднення учень результату не бачить
    assert s1.get(f"/api/s/{join}/state").json()["result"] is None
    assert T.post(f"/api/t/lessons/{lid}/publish", json={"rev": rev(T, lid), "pending": "fail"}).status_code == 200
    r1 = s1.get(f"/api/s/{join}/state").json()["result"]
    r2 = s2.get(f"/api/s/{join}/state").json()["result"]
    r3 = s3.get(f"/api/s/{join}/state").json()["result"]
    assert r1["level"] == 3 and r1["base"] == 1 and r1["unmet"] is None and not r1["retake"]
    assert r2["level"] == 0 and r2["unmet"]["level"] == 1 and r2["unmet"]["criteria"] and r2["unmet"]["advice"]
    assert r3["level"] == 2 and r3["unmet"]["level"] == 3          # пояснення рівня 3 не зараховано
    st = T.get(f"/api/t/lessons/{lid}").json()
    by = {x["code"]: x["attempt"] for x in st["students"] if x["attempt"]}
    assert (by["А01"]["points"], by["А02"]["points"], by["А03"]["points"]) == (30, 0, 20)
    assert by["А02"]["points_note"].startswith("нижче бази")

    # Ф-58: зміна рівня з причиною; Ф-72: учень бачить лише себе
    assert T.patch(f"/api/t/attempts/{by['А02']['id']}", json={"level": 1}).status_code == 400
    assert T.patch(f"/api/t/attempts/{by['А02']['id']}", json={"level": 1, "reason": "пояснив усно"}).status_code == 200
    r2 = s2.get(f"/api/s/{join}/state").json()
    assert r2["result"]["level"] == 1 and "А01" not in str(r2)
    detail = T.get(f"/api/t/attempts/{by['А01']['id']}").json()
    assert len(detail["tasks"]) == 5 and detail["tasks"][0]["parts"][0]["expected"]

    # файл для заміру (Ф-104) і таблиця «код × ознака»
    csv = T.get(f"/api/t/lessons/{lid}/export.csv").text.lstrip("﻿").splitlines()
    assert csv[0] == CSV_HEAD and len(csv) == 5
    row1 = next(r for r in csv if ";А01;" in r).split(";")
    assert row1[:3] == ["8-А", "Python: програма з формулою (демо)", "поступ"] and row1[6:10] == ["1", "3", "30", ""]
    assert row1[15] == "online" and row1[14].isdigit()
    crit = T.get(f"/api/t/lessons/{lid}/criteria.csv").text.lstrip("﻿").splitlines()
    assert crit[0].startswith("код;L1.a;L1.b;L1.t")
    assert T.get(f"/api/t/lessons/{lid}/criteria").json()[0]["missed"] >= 1

    # закриття: копія бази; доперевірка для А04 (М-21, 7.8); перерахунок (Ф-76)
    assert T.post(f"/api/t/lessons/{lid}/close", json={"rev": rev(T, lid)}).status_code == 200
    assert list((app.state.backup_dir).glob("raund-*.db"))
    v4 = s4.get(f"/api/s/{join}/state").json()
    assert v4["check"] is None and v4["can_start"]["minutes"] == 8               # годинник іде лише після «Почати»
    assert s4.post(f"/api/s/{join}/start", json={}).status_code == 200
    v4 = s4.get(f"/api/s/{join}/state").json()
    assert v4["check"] and v4["attempt"]["kind"] == "makeup"
    answer_all(app, s4, lid, join, "А04", good=True)
    s4.post(f"/api/s/{join}/submit", json={"idem": "x4"})
    att4 = next(x for x in T.get(f"/api/t/lessons/{lid}").json()["students"] if x["code"] == "А04")["attempt"]
    T.post(f"/api/t/attempts/{att4['id']}/explain", json={"all_ok": True})
    assert s4.get(f"/api/s/{join}/state").json()["result"]["level"] == 3
    assert T.post(f"/api/t/lessons/{lid}/recalc", json={}).status_code == 200

    # зведення за темою (Ф-75): база для наступного уроку — рівень цієї перевірки
    prog = T.get(f"/api/t/classes/{cid}/progress?topic={topic_of(T, lid)}").json()
    rows = {r["code"]: r for r in prog["rows"]}
    assert rows["А01"]["best"] == 3 and rows["А01"]["best_name"] == "високий" and rows["А02"]["base"] == 1
    assert rows["А06"]["best"] is None and rows["А06"]["base"] == 1

    # повторна спроба (М-17): база — рівень уроку, зараховується кращий
    lid2 = T.post("/api/t/lessons", json={"class_id": cid, "topic_id": topic_of(T, lid), "scenario": "retake",
                                         "condition": "progress"}).json()["id"]
    T.post(f"/api/t/lessons/{lid2}/open", json={})
    join2 = T.get(f"/api/t/lessons/{lid2}").json()["lesson"]["join_code"]
    s2b = student(app, join2, "А02")
    T.post(f"/api/t/lessons/{lid2}/check/open", json={})
    answer_all(app, s2b, lid2, join2, "А02", good=True)
    s2b.post(f"/api/s/{join2}/submit", json={"idem": "r2"})
    att = next(x for x in T.get(f"/api/t/lessons/{lid2}").json()["students"] if x["code"] == "А02")["attempt"]
    assert att["kind"] == "retake" and att["base"] == 1 and "урок" in att["base_note"]
    T.post(f"/api/t/attempts/{att['id']}/explain", json={"all_ok": True})
    assert T.post(f"/api/t/lessons/{lid2}/publish", json={"pending": "defer"}).json()["error"]["code"] == "phase_mismatch"
    T.post(f"/api/t/lessons/{lid2}/check/close", json={})
    assert T.post(f"/api/t/lessons/{lid2}/publish", json={"pending": "defer"}).status_code == 200
    rows = {r["code"]: r for r in T.get(f"/api/t/classes/{cid}/progress?topic={topic_of(T, lid)}").json()["rows"]}
    assert rows["А02"]["best"] == 3 and "повторна" in rows["А02"]["base_note"]

    # клас: вивантаження й видалення (Ф-116)
    exp = T.get(f"/api/t/classes/{cid}/export").json()
    assert exp["format"] == "raund.class-export/1" and len(exp["attempts"]) >= 5 and "token" not in str(exp)
    assert T.request("DELETE", f"/api/t/classes/{cid}", json={"confirm": "не те"}).status_code == 400
    assert T.request("DELETE", f"/api/t/classes/{cid}", json={"confirm": "8-А"}).status_code == 200
    assert T.get(f"/api/t/lessons/{lid}").status_code == 404


def topic_of(T, lid):
    return T.get(f"/api/t/lessons/{lid}").json()["topic"]["topic_id"]


def test_restart_keeps_answers(tmp_path):
    """3.4, Н-05: перезапуск посеред перевірки не губить жодної підтвердженої відповіді."""
    app = make_app(tmp_path)
    with TestClient(app, client=LOCAL) as T:
        T.post("/api/t/setup", json={"login": "owner", "password": "test-password-1"})
        _, lid, join = new_lesson(T, "stats-demo", codes=3)
        s = student(app, join, "А01")
        T.post(f"/api/t/lessons/{lid}/check/open", json={})
        s.get(f"/api/s/{join}/state")
        answer_all(app, s, lid, join, "А01", good=True)
        cookies = dict(s.cookies)
    app.state.db.close()
    app2 = make_app(tmp_path)                                  # «новий процес» на тому самому файлі
    with TestClient(app2) as T2:
        s2 = TestClient(app2, cookies=cookies)
        v = s2.get(f"/api/s/{join}/state").json()
        assert len(v["check"]["answers"]) == len(v["check"]["tasks"]) == 4
        assert T2.get("/api/t/lessons").status_code == 401      # сеанс учителя — у cookie іншого клієнта
    app2.state.db.close()


def test_security_basics(env):
    app, T = env
    _, lid, join = new_lesson(T, "py-demo", codes=2)
    assert T.post(f"/api/t/lessons/{lid}/open", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    r = T.get("/t/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    anon = TestClient(app)
    assert anon.get("/api/t/classes").status_code == 401
    assert anon.post("/api/t/setup", json={"login": "x", "password": "y" * 8}).status_code == 403     # не з цього комп'ютера
    assert TestClient(app, client=LOCAL).post("/api/t/setup", json={"login": "x", "password": "y" * 8}).status_code == 409
    for _ in range(6):
        anon.post("/api/t/login", json={"login": "owner", "password": "bad"})
    assert anon.post("/api/t/login", json={"login": "owner", "password": "bad"}).status_code == 429
    s = TestClient(app)
    for k in range(5):
        s.post(f"/api/s/{join}/join", json={"code": f"Х{k}"})
    assert s.post(f"/api/s/{join}/join", json={"code": "А01"}).status_code == 429   # 8.2: невдалі входи
    assert T.get("/healthz").json()["ok"] and T.get(f"/api/t/lessons/{lid}/qr.svg").text.startswith("<?xml")
    assert T.post("/api/t/admin/backup", json={}).status_code == 200
    v = T.post("/api/t/admin/backup/verify", json={}).json()
    assert v["integrity"] and v["counts"]["topic"] == 3
    assert "html" in T.get(f"/api/t/classes/1/print/codes").text
    assert jload("[1]") == [1]
