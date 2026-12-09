"""Режим сервера: застосунок в інтернеті за зворотним проксі (частина 2, 8.2 і 10)."""

import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from raund import accounts, backup as B
from raund.app import create_app
from raund.util import local

from conftest import PASSWORD, new_lesson, rev, topic_id

URL = "https://raund.example.ua"
JSON = {"Content-Type": "application/json"}


@pytest.fixture
def srv(tmp_path):
    app = create_app(tmp_path / "s.db", backup_dir=tmp_path / "b", background=False, server=True, public_url=URL)
    app.state.db.sync(lambda c: accounts.create(c, "owner", PASSWORD))
    with TestClient(app, base_url=URL) as c:
        yield app, c
    app.state.db.close()


def login(c, pw=PASSWORD, who="owner", **kw):
    return c.post("/api/t/login", json={"login": who, "password": pw}, **kw)


def test_needs_https_address(tmp_path):
    for bad in ("", "http://raund.example.ua"):
        with pytest.raises(SystemExit):
            create_app(tmp_path / "x.db", background=False, server=True, public_url=bad)


def test_owner_is_never_created_from_the_web(tmp_path):
    """За проксі на тій самій машині всі запити мають адресу 127.0.0.1 — створювати власника не можна нікому."""
    app = create_app(tmp_path / "e.db", backup_dir=tmp_path / "b", background=False, server=True, public_url=URL)
    with TestClient(app, base_url=URL, client=("127.0.0.1", 5000)) as c:
        assert c.get("/api/t/me").json() == {"setup": True, "local": False}
        r = c.post("/api/t/setup", json={"login": "intruder", "password": "x" * 12})
        assert r.status_code == 403
    assert app.state.db.sync(lambda c: c.execute("SELECT COUNT(*) FROM teacher").fetchone()[0]) == 0
    app.state.db.close()


def test_foreign_host_origin_and_body(srv):
    app, c = srv
    assert c.get("/u/", headers={"Host": "evil.example"}).status_code == 421
    assert c.get("/healthz", headers={"Host": "127.0.0.1:8770"}).status_code == 200      # перевірка самого сервера
    assert login(c, headers={"Origin": URL}).status_code == 200
    assert login(c, headers={"Origin": "https://evil.example"}).status_code == 403
    assert login(c, headers={"Origin": "http://raund.example.ua"}).status_code == 403     # без https — чужий
    assert login(c, headers={"Origin": "null"}).status_code == 403
    assert login(c, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/t/login", content="login=a", headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 415
    assert c.post("/api/t/login", content="x" * 600_000, headers=JSON).status_code == 413

    def chunks():                                  # без Content-Length межа теж діє
        for _ in range(30):
            yield b"y" * 20_000
    assert c.post("/api/t/login", content=chunks(), headers=JSON).status_code == 413
    assert c.post("/api/s/ZZZZZZ/join", content=b"z" * 70_000, headers=JSON).status_code == 413
    assert c.post("/api/t/login", content=b"[" * 5000, headers=JSON).status_code == 400   # глибока вкладеність — не збій


def test_headers_and_public_surface(srv):
    app, c = srv
    r = c.get("/u/")
    assert "default-src 'self'" in r.headers["content-security-policy"] and "unsafe" not in r.headers["content-security-policy"]
    for k, v in (("x-content-type-options", "nosniff"), ("x-frame-options", "DENY"), ("referrer-policy", "same-origin"), ("x-robots-tag", "noindex")):
        assert r.headers[k] == v
    assert "max-age" in r.headers["strict-transport-security"]
    assert c.get("/healthz").json() == {"ok": True}                       # назовні — без подробиць
    for path in ("/docs", "/openapi.json", "/redoc", "/static/../raund/config.py", "/static/%2e%2e/raund/config.py"):
        assert c.get(path).status_code == 404
    assert c.get("/", follow_redirects=False).headers["location"] == "/u/"
    assert "Які дані зберігаються" in c.get("/about").text
    assert c.get("/api/time").headers["cache-control"] == "no-store"
    assert c.get("/static/student/student.js").headers["cache-control"] == "no-cache"


def test_cookies_are_secure_and_session_can_be_closed(srv):
    app, c = srv
    r = login(c)
    got = [v for k, v in r.headers.multi_items() if k == "set-cookie"]
    ses = next(x for x in got if x.startswith("__Host-rt="))
    for flag in ("HttpOnly", "Secure", "Path=/", "SameSite=lax"):
        assert flag.lower() in ses.lower()
    assert "domain" not in ses.lower()
    other = TestClient(app, base_url=URL)
    assert login(other).status_code == 200 and other.get("/api/t/classes").status_code == 200
    assert c.post("/api/t/logout-all", json={}).json() == {"closed": 1}
    assert other.get("/api/t/classes").status_code == 401 and c.get("/api/t/classes").status_code == 200

    assert c.post("/api/t/password", json={"old": "not-it-not-it", "new": "n" * 12}).status_code == 403
    assert c.post("/api/t/password", json={"old": PASSWORD, "new": "short"}).status_code == 400
    assert login(other).status_code == 200
    assert c.post("/api/t/password", json={"old": PASSWORD, "new": "new-password-22"}).status_code == 200
    assert other.get("/api/t/classes").status_code == 401 and c.get("/api/t/classes").status_code == 200   # інші сеанси закрито
    assert login(TestClient(app, base_url=URL)).status_code == 401
    assert login(TestClient(app, base_url=URL), "new-password-22").status_code == 200


def test_login_limits_do_not_lock_the_teacher_out(srv):
    app, c = srv
    assert login(c).status_code == 200                                     # цей пристрій уже входив
    pupil = TestClient(app, base_url=URL, client=("203.0.113.7", 1))
    codes = [login(pupil, "wrong-wrong").status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429] * 2               # чужі спроби зупинено
    assert login(pupil).status_code == 429                                 # навіть із правильним паролем
    assert login(TestClient(app, base_url=URL, client=("198.51.100.2", 1))).status_code == 200   # з іншої адреси — можна
    c.post("/api/t/logout", json={})
    home = TestClient(app, base_url=URL, client=("203.0.113.7", 1), cookies=c.cookies)   # та сама мережа, знайомий пристрій
    assert login(home).status_code == 200
    assert login(TestClient(app, base_url=URL), "x" * 12, "nobody").status_code == 401


def test_class_behind_one_address_is_not_blocked(srv):
    """Клас сидить за однією адресою: чужі помилки в коді не зупиняють решту (8.2)."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=12)
    wrong = TestClient(app, base_url=URL, client=("203.0.113.9", 1))
    wrong.get(f"/api/s/{join}/info")                                      # сторінка входу дає позначку пристрою
    got = [wrong.post(f"/api/s/{join}/join", json={"code": f"Z{i}"}).status_code for i in range(7)]
    assert got[:5] == [404] * 5 and got[5:] == [429] * 2
    for k in range(1, 9):
        ok = TestClient(app, base_url=URL, client=("203.0.113.9", 1))
        ok.get(f"/api/s/{join}/info")
        r = ok.post(f"/api/s/{join}/join", json={"code": f"А{k:02d}"})
        assert r.status_code == 200, r.text
        dev = next(v for kk, v in r.headers.multi_items() if kk == "set-cookie" and v.startswith("rs_"))
        assert "secure" in dev.lower() and f"path=/api/s/{join}".lower() in dev.lower()


def test_screen_on_holds_the_code(srv, monkeypatch):
    """Учень дивиться на завдання й нічого не натискає: код тримає його пристрій (Ф-05)."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    s = TestClient(app, base_url=URL)
    s.post(f"/api/s/{join}/join", json={"code": "А01"})
    t0 = time.time()
    other = TestClient(app, base_url=URL)
    for shift in (20, 40, 60):
        monkeypatch.setattr("raund.util.now", lambda: t0 + shift)
        monkeypatch.setattr("raund.lessons.now", lambda: t0 + shift)
        monkeypatch.setattr("raund.events.time.time", lambda: t0 + shift)
        assert s.post(f"/api/s/{join}/ping", json={}).status_code == 200
        assert other.post(f"/api/s/{join}/join", json={"code": "А01"}).json()["error"]["code"] == "code_taken"
    monkeypatch.setattr("raund.lessons.now", lambda: t0 + 60 + 31)        # 31 с мовчання — код може перейти
    assert other.post(f"/api/s/{join}/join", json={"code": "А01"}).json()["taken_over"] is True
    assert s.post(f"/api/s/{join}/ping", json={}).status_code == 401


def test_links_lead_to_the_public_address(srv):
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    st = T.get(f"/api/t/lessons/{lid}").json()
    assert st["link"] == f"{URL}/u/{join}"
    assert "raund.example.ua" in T.get(f"/api/t/classes/{cid}/print/codes").text
    assert T.get(f"/U/{join}", follow_redirects=False).headers["location"] == f"/u/{join}"


def test_unknown_lessons_are_limited(srv):
    app, c = srv
    got = [c.get("/api/s/QQQQQQ/info").status_code for _ in range(62)]
    assert got[0] == 404 and got[-1] == 429


def test_bad_numbers_and_packs_are_refused_politely(srv):
    app, T = srv
    login(T)
    assert T.post("/api/t/classes", json={"label": "8-А", "year": "2026/27", "codes": "багато"}).status_code == 400
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    for path, d in ((f"/api/t/lessons/{lid}/check/open", {"rev": "x"}), (f"/api/t/lessons/{lid}/check/open", {"minutes": []}),
                    (f"/api/t/lessons/{lid}/codes", {"codes": 5}), (f"/api/t/lessons/{lid}/manual", {"rows": ["a", 1]}),
                    ("/api/t/lessons", {"class_id": "a"})):
        assert T.post(path, json=d).status_code in (200, 400), path
    for pack in ({"levels": 5}, {"levels": [1, 2]}, {"id": "x", "title": "t", "check": {"tasks": ["a"]}}, [1, 2], {"pack": "a"}):
        assert T.post("/api/t/topics/import", json=pack).status_code == 400, pack
    huge = {"schema": "raund.topic/1", "id": "huge", "title": "t", "check": {"tasks": [
        {"id": "K1", "level": 1, "type": "result", "params": {"n": {"int": [0, 10 ** 12]}}, "parts": [{"ask": "", "answer": {"expr": "n"}}]}]}}
    t0 = time.time()
    r = T.post("/api/t/topics/import", json=huge)
    assert time.time() - t0 < 2 and r.status_code in (200, 400)


def test_dates_are_kyiv_dates(srv):
    """Сервер у дата-центрі може жити за UTC: дата уроку — київська."""
    winter = datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc).timestamp()
    summer = datetime(2026, 7, 1, 21, 30, tzinfo=timezone.utc).timestamp()
    assert local(winter).strftime("%d.%m %H:%M") == "02.12 00:30" and local(summer).strftime("%d.%m %H:%M") == "02.07 00:30"
    app, T = srv
    login(T)
    name = T.post("/api/t/admin/backup", json={}).json()["file"]
    assert name.startswith("raund-" + local().strftime("%Y%m%d"))
    assert abs(B.listing(app.state.backup_dir)[0]["at"] - time.time()) < 5
    assert oct((app.state.backup_dir / name).stat().st_mode)[-3:] == "600"
    assert not list(app.state.backup_dir.glob(".*part"))


def test_submit_key_is_per_attempt(srv):
    """Однаковий ключ повтору в іншого учня не з'їдає його здачі."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    a, b = TestClient(app, base_url=URL), TestClient(app, base_url=URL)
    for s, code in ((a, "А01"), (b, "А02")):
        assert s.post(f"/api/s/{join}/join", json={"code": code}).status_code == 200
    T.post(f"/api/t/lessons/{lid}/check/open", json={"rev": rev(T, lid)})
    for s in (a, b):
        s.get(f"/api/s/{join}/state")
        assert s.post(f"/api/s/{join}/submit", json={"idem": "same"}).json() == {"ok": True}
    st = {x["code"]: x["attempt"]["status"] for x in T.get(f"/api/t/lessons/{lid}").json()["students"] if x["attempt"]}
    assert st == {"А01": "submitted", "А02": "submitted"}
    assert topic_id(T, "py-demo")


def enter(app, join, code):
    c = TestClient(app, base_url=URL)
    return c, c.post(f"/api/s/{join}/join", json={"code": code})


def sid_of(T, lid, code):
    return next(x for x in T.get(f"/api/t/lessons/{lid}").json()["students"] if x["code"] == code)


def test_started_check_moves_only_with_teachers_word(srv, monkeypatch):
    """Коли спроба вже є, мовчазний код сам не переходить: чужий пристрій побачив би відповіді й результат."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=4)
    a, r = enter(app, join, "А01")
    assert r.status_code == 200
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    assert a.get(f"/api/s/{join}/state").json()["check"]
    t0 = time.time()
    monkeypatch.setattr("raund.lessons.now", lambda: t0 + 120)               # дві хвилини тиші
    thief, r = enter(app, join, "А01")
    assert r.status_code == 409 and r.json()["error"]["code"] == "code_taken" and "student_id" not in r.text
    s = sid_of(T, lid, "А01")
    assert s["knock"] and T.get(f"/api/t/lessons/{lid}").json()["counts"]["knocks"] == 1
    assert a.get(f"/api/s/{join}/state").status_code == 200                  # власник працює далі
    assert T.post(f"/api/t/lessons/{lid}/students/{s['id']}/allow", json={}).status_code == 200
    s = sid_of(T, lid, "А01")
    assert s["allowed"] and not s["knock"]
    assert a.get(f"/api/s/{join}/state").status_code == 401                  # старий пристрій код відпустив
    b, r = enter(app, join, "А01")
    assert r.status_code == 200 and r.json()["taken_over"] is False
    assert b.get(f"/api/s/{join}/state").json()["check"]["answers"] == {}
    assert enter(app, join, "А01")[1].status_code == 409                     # дозвіл — на один вхід


def test_stranger_with_the_link_reads_nothing(srv):
    """Після закриття уроку посилання не відкриває чужих результатів (К3)."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=4)
    a, _ = enter(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    a.get(f"/api/s/{join}/state")
    a.post(f"/api/s/{join}/submit", json={"idem": "1"})
    T.post(f"/api/t/lessons/{lid}/check/close", json={})
    T.post(f"/api/t/lessons/{lid}/manual", json={"rows": [{"code": "А02", "level": 3}]})
    T.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"})
    T.post(f"/api/t/lessons/{lid}/close", json={})
    for code in ("А01", "А02"):
        assert enter(app, join, code)[1].status_code == 409
    assert a.get(f"/api/s/{join}/state").json()["result"]["level"] == 0      # свій — бачить
    absent, r = enter(app, join, "А03")                                      # кого не було — проходить пізніше (7.8)
    assert r.status_code == 200 and absent.get(f"/api/s/{join}/state").json()["can_start"]
    assert absent.post(f"/api/s/{join}/start", json={}).status_code == 200
    assert absent.get(f"/api/s/{join}/state").json()["attempt"]["kind"] == "makeup"


def test_nothing_is_accepted_after_the_window(srv):
    """Урок в архіві: ні завдань, ні відповідей, ні здачі (ТЗ 4.2)."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    a, _ = enter(app, join, "А01")
    b, _ = enter(app, join, "А02")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    tasks = a.get(f"/api/s/{join}/state").json()["check"]["tasks"]
    T.post(f"/api/t/lessons/{lid}/check/close", json={})
    T.post(f"/api/t/lessons/{lid}/publish", json={"pending": "fail"})
    T.post(f"/api/t/lessons/{lid}/close", json={})
    T.post(f"/api/t/lessons/{lid}/archive", json={})
    for c in (a, b):
        st = c.get(f"/api/s/{join}/state").json()
        assert st["check"] is None and st["lesson"]["accepting"] is False
        r = c.put(f"/api/s/{join}/answer", json={"task": tasks[0]["id"], "answer": ["1", "1"], "seq": 5})
        assert r.status_code == 409 and r.json()["error"]["code"] == "check_closed"
        assert c.post(f"/api/s/{join}/submit", json={"idem": "z"}).json() == {"ok": True, "repeat": True}
    n = app.state.db.sync(lambda c: c.execute("SELECT COUNT(*) FROM idem").fetchone()[0])
    assert n == 0                                                            # повторні здачі рядків не додають


def test_leave_on_a_shared_computer(srv):
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    a, _ = enter(app, join, "А01")
    assert a.post(f"/api/s/{join}/leave", json={}).status_code == 200
    assert a.get(f"/api/s/{join}/state").status_code == 401
    assert a.post(f"/api/s/{join}/join", json={"code": "А02"}).status_code == 200      # далі — інший учень
    assert a.get(f"/api/s/{join}/state").json()["me"]["code"] == "А02"


def test_odd_requests_are_refused_not_crashed(srv):
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    a, _ = enter(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    tid = a.get(f"/api/s/{join}/state").json()["check"]["tasks"][0]["id"]
    put = f"/api/s/{join}/answer"
    assert a.put(put, content=b'{"task":"K1","answer":["\\ud800"],"seq":1}', headers=JSON).status_code == 400
    for seq in ("1" + "0" * 30, "1e400", "-5", '"x"', "null"):
        r = a.put(put, content=f'{{"task":"{tid}","answer":["1","2"],"seq":{seq}}}'.encode(), headers=JSON)
        assert r.status_code in (200, 400), (seq, r.text)
    assert a.put(put, json={"task": tid, "answer": ["5", "6"], "seq": 2 ** 53}).status_code == 200
    for bad in ("2027", "31.08.2027", "", "ніколи"):
        assert T.patch(f"/api/t/classes/{cid}", json={"retention_until": bad}).status_code == 400
    assert T.patch(f"/api/t/classes/{cid}", json={"retention_until": "2027-08-31"}).status_code == 200
    for tol in ('"0,1"', "-1", "true"):
        pack = T.get(f"/api/t/topics/{topic_id(T, 'py-demo')}").json()["pack"]
        pack["id"] = "tolbad"
        part = next(p for t in pack["check"]["tasks"] for p in t.get("parts") or [] if (p.get("answer") or {}).get("expr"))
        part["answer"]["tol"] = __import__("json").loads(tol)
        v = T.post("/api/t/topics/import", json=pack).json()["validation"]
        assert v["status"] != "auto" and any("tol" in x for x in v["problems"])
    for bad_id in ("a\r\nb", "Ім'я", "", "x" * 60, "ok\n"):
        pack["id"] = bad_id
        assert T.post("/api/t/topics/import", json=pack).status_code == 400, bad_id


def test_deleted_answers_leave_the_file(srv, tmp_path):
    """Стерте справді стерто: ні у файлі бази, ні в журналі, ні в копії після видалення (П5)."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3, label="9-Я")
    a, _ = enter(app, join, "А01")
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    task = next(t for t in a.get(f"/api/s/{join}/state").json()["check"]["tasks"] if any(p["kind"] == "explain" for p in t.get("parts") or []))
    secret = "Позначка-яка-має-зникнути-7351"
    ans = [secret if p["kind"] == "explain" else "1" for p in task["parts"]]
    assert a.put(f"/api/s/{join}/answer", json={"task": task["id"], "answer": ans, "seq": 1}).status_code == 200
    files = lambda: b"".join(f.read_bytes() for f in tmp_path.glob("s.db*"))
    assert secret.encode() in files()
    assert T.request("DELETE", f"/api/t/classes/{cid}", json={"confirm": "9-Я"}).status_code == 200
    assert secret.encode() not in files()
    name = T.post("/api/t/admin/backup", json={}).json()["file"]
    assert secret.encode() not in (app.state.backup_dir / name).read_bytes()
    assert "9-Я" not in T.get("/api/t/admin/audit").text.split("class.delete")[-1][:200]


def test_class_screen_shows_nothing_personal(srv):
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=5)
    enter(app, join, "А01")
    st = T.get(f"/api/t/lessons/{lid}").json()
    key = st["screen"].rsplit("/", 1)[1]
    anon = TestClient(app, base_url=URL)
    d = anon.get(f"/api/e/{key}/state").json()
    assert d["joined"] == 1 and d["students"] == 5 and d["link"] == st["link"] and d["phase"] == "join"
    assert d["submitted"] == 0 and d["progress"] is None
    assert set(d) == {"title", "class_label", "joined", "students", "status", "phase", "accepting", "published",
                      "check_ends_at", "join_code", "link", "server_time", "submitted", "progress"}
    assert anon.get(f"/api/e/{key}/qr.svg").headers["content-type"] == "image/svg+xml"
    assert anon.get(f"/e/{key}").status_code == 200 and anon.get("/api/e/nema/state").status_code == 404


def test_levels_are_visible_before_the_check(srv):
    """М-02: учень бачить рівні, ознаки й тест до початку роботи; в умові «звичайна» — без своєї бази."""
    app, T = srv
    login(T)
    cid, lid, join = new_lesson(T, "py-demo", codes=3)
    a, _ = enter(app, join, "А01")
    lv = a.get(f"/api/s/{join}/state").json()["levels"]
    assert [x["n"] for x in lv["items"]] == [1, 2, 3] and all(any(c["test"] for c in x["criteria"]) for x in lv["items"])
    assert lv["base"] == 1
    T.post(f"/api/t/lessons/{lid}/check/open", json={})
    assert "levels" not in a.get(f"/api/s/{join}/state").json()              # під час перевірки — ні (Ф-29)
    _, lid2, join2 = new_lesson(T, "py-demo", codes=3, condition="usual", label="8-Б")
    b, _ = enter(app, join2, "А01")
    assert b.get(f"/api/s/{join2}/state").json()["levels"]["base"] is None


def test_tunnel_on_same_machine_sees_no_details(tmp_path):
    """«Урок» з Mac: Tailscale Funnel передає запити ззовні з 127.0.0.1, але на публічне ім'я — подробиць не видно."""
    url = "https://raund.tail-test.ts.net"
    app = create_app(tmp_path / "f.db", backup_dir=tmp_path / "b", background=False, server=True, public_url=url)
    with TestClient(app, base_url=url, client=("127.0.0.1", 50000)) as c:
        assert c.get("/healthz").json() == {"ok": True}                                    # через тунель
        assert "version" in c.get("/healthz", headers={"Host": "127.0.0.1:8770"}).json()    # на самому Mac
        assert c.post("/api/t/setup", json={"login": "x", "password": "y" * 12}).status_code == 403
    app.state.db.close()
