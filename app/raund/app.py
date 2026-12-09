"""Сервер застосунку: запити учня (5.1), учителя (5.2), службові, сторінки й потоки подій."""

import asyncio
import io
import ipaddress
import json
import os
import secrets
import shutil
import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import segno
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from . import accounts
from . import auth
from . import backup as B
from . import exports as X
from . import lessons as L
from . import topics as TP
from .config import (BACKUP_DIR, DB_PATH, DEFAULT_CLASS_PARAMS, JOIN_FAILS_PER_MIN, JOIN_HOST_FAILS, LOGIN_ALL_FAILS,
                     LOGIN_FAILS, LOGIN_HOST_FAILS, LOOKUP_FAILS, NIGHTLY_BACKUP_HOUR, PASSWORD_MIN, PUBLIC_URL, SERVER,
                     SESSION_DAYS, SSE_PER_DEVICE, SSE_PER_LESSON, SSE_PER_TEACHER, STATIC_DIR, STUDENT_BODY_LIMIT,
                     SCREEN_MIN_GROUP, STUDENT_PER_MIN, TEACHER_BODY_LIMIT, TOPICS_DIR)
from .db import DB, row, rows, scrub, tx, val
from .events import Hub, Sub, stream
from .util import ApiError, h, jdump, jload, local, norm_code, norm_join, now, token
from .web import LOCAL_HOSTS, Guard, host_name


def err(status, code, message, **extra):
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)


def num(d: dict, key: str, default=0, lo: int | None = None, hi: int | None = None) -> int:
    """Ціле число з тіла запиту: помилкове значення — зрозуміла відмова, а не збій сервера."""
    try:
        v = int(d.get(key, default))
    except (TypeError, ValueError, OverflowError):
        raise ApiError(400, "validation", f"«{key}» має бути числом") from None
    if lo is not None:
        v = max(lo, v)
    return v if hi is None else min(hi, v)


def create_app(db_path=None, backup_dir=None, background=True, server=None, public_url=None) -> FastAPI:
    server = SERVER if server is None else server
    public = (PUBLIC_URL if public_url is None else public_url).rstrip("/")
    if server:
        if not public.startswith("https://"):
            raise SystemExit("У режимі сервера потрібна адреса сайта: RAUND_PUBLIC_URL=https://…")
        if db_path is None and "RAUND_DATA" not in os.environ:
            raise SystemExit("У режимі сервера вкажіть теку бази: RAUND_DATA=…")
        os.umask(0o077)                          # база й копії — лише для власника процесу
    db = DB(db_path or DB_PATH)
    hub = Hub()
    bdir = Path(backup_dir or BACKUP_DIR)
    join_fails = auth.Limiter(JOIN_FAILS_PER_MIN, 60)
    join_host = auth.Limiter(JOIN_HOST_FAILS, 60)
    dev_rate = auth.Limiter(STUDENT_PER_MIN, 60)
    lookup_fails = auth.Limiter(LOOKUP_FAILS, 60)
    login_fails = auth.Limiter(LOGIN_FAILS, 300)
    login_host = auth.Limiter(LOGIN_HOST_FAILS, 300)
    login_all = auth.Limiter(LOGIN_ALL_FAILS, 300)
    argon_gate = asyncio.Semaphore(1)           # перевірка пароля бере багато пам'яті — лише одна водночас
    tasks: list[asyncio.Task] = []
    cookie_t = "__Host-rt" if server else "rt"
    cookie_k = "__Host-rk" if server else "rk"  # «з цього пристрою вже входили»

    async def ticker():
        last_nightly = last_error = None
        while True:
            await asyncio.sleep(1)
            try:
                await db(L.tick)
                d = local()
                if d.hour == NIGHTLY_BACKUP_HOUR and last_nightly != d.date():
                    await db(B.make, bdir, "щоночі")
                    last_nightly = d.date()      # після збою спроба повториться
                    await db(lambda c: c.execute("DELETE FROM tsession WHERE expires_at<?", (now(),)))
            except Exception as e:                    # фонова робота не має падати й засипати журнал
                if type(e).__name__ != last_error:
                    last_error = type(e).__name__
                    print("фонова робота:", last_error, flush=True)
                await asyncio.sleep(30)

    @asynccontextmanager
    async def lifespan(app):
        hub.bind(asyncio.get_running_loop())
        L.NOTIFY = hub.publish
        if background:
            tasks.append(asyncio.create_task(ticker()))
        yield
        for t in tasks:
            t.cancel()
        L.NOTIFY = None
        await db(lambda c: c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall())   # база — один цілий файл

    app = FastAPI(title="Раунд", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.db, app.state.hub, app.state.backup_dir = db, hub, bdir
    app.add_middleware(Guard, server=server, public_url=public, student_limit=STUDENT_BODY_LIMIT,
                       teacher_limit=TEACHER_BODY_LIMIT)

    @app.exception_handler(ApiError)
    async def api_error(request, e: ApiError):
        return err(e.status, e.code, e.message, **e.extra)

    async def body(request: Request) -> dict:
        try:
            data = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
            raise ApiError(400, "validation", "Тіло запиту — JSON") from None
        if not isinstance(data, dict):
            raise ApiError(400, "validation", "Тіло запиту — об'єкт JSON")
        try:
            jdump(data).encode()                 # обірвані символи («\ud800») база не прийме
        except (UnicodeEncodeError, RecursionError):
            raise ApiError(400, "validation", "Тіло запиту містить непридатні символи") from None
        return data

    # ---------- учитель: сеанс ----------

    async def teacher(request: Request) -> dict:
        tok = request.cookies.get(cookie_t)
        if tok:
            t = await db(lambda c: row(c, "SELECT t.* FROM tsession s JOIN teacher t ON t.id=s.teacher_id"
                                          " WHERE s.token_hash=? AND s.expires_at>? AND t.disabled=0", h(tok), now()))
            if t:
                return t
        raise ApiError(401, "forbidden", "Увійдіть як учитель")

    def set_session(resp, tok):
        resp.set_cookie(cookie_t, tok, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", path="/",
                        secure=server)

    def client_host(request) -> str:
        return request.client.host if request.client else ""

    def loopback(request) -> bool:
        """Запит з цього самого комп'ютера. За проксі так виглядають усі, тож у режимі сервера — ніколи."""
        if server:
            return False
        try:
            return ipaddress.ip_address(client_host(request)).is_loopback
        except ValueError:
            return False

    def device_secret(c) -> str:
        s = val(c, "SELECT value FROM setting WHERE key='device_secret'")
        if not s:
            s = secrets.token_hex(32)
            c.execute("INSERT OR IGNORE INTO setting(key, value) VALUES ('device_secret', ?)", (s,))
            s = val(c, "SELECT value FROM setting WHERE key='device_secret'")
        return s

    def new_session(c, teacher_id) -> str:
        tok = token()
        c.execute("INSERT INTO tsession VALUES (?,?,?,?)",
                  (h(tok), teacher_id, now(), now() + SESSION_DAYS * 86400))
        return tok

    @app.get("/api/t/me")
    async def t_me(request: Request):
        n = await db(lambda c: val(c, "SELECT COUNT(*) FROM teacher"))
        if n == 0:
            return {"setup": True, "local": loopback(request)}
        t = await teacher(request)
        return {"id": t["id"], "login": t["login"], "role": t["role"]}

    @app.post("/api/t/setup")
    async def t_setup(request: Request):
        """Перший запуск на своєму комп'ютері: обліковий запис власника. На сервері — команда cli create-owner."""
        d = await body(request)
        if not loopback(request):
            raise ApiError(403, "forbidden", "Власника створюють командою на сервері")

        def go(c):
            if val(c, "SELECT COUNT(*) FROM teacher"):
                raise ApiError(409, "forbidden", "Власника вже створено")
            return new_session(c, accounts.create(c, d.get("login", ""), d.get("password", "")))
        tok = await db(go)
        resp = JSONResponse({"ok": True})
        set_session(resp, tok)
        return resp

    @app.post("/api/t/login")
    async def t_login(request: Request):
        d = await body(request)
        login, pw, who = str(d.get("login", "")).strip().lower()[:60], str(d.get("password", ""))[:400], client_host(request)

        def find(c):
            t = row(c, "SELECT * FROM teacher WHERE login=? AND disabled=0", login)
            return t, auth.device_mark(device_secret(c), t) if t else None
        t, mark = await db(find)
        known = bool(mark) and secrets.compare_digest(request.cookies.get(cookie_k, ""), mark)
        pair = f"k:{login}" if known else f"lh:{login}|{who}"
        def blocked():
            return login_fails.blocked(pair) or (not known and (login_host.blocked(who) or login_all.blocked(login)))
        too_many = ApiError(429, "rate_limited", "Забагато невдалих спроб. Зачекайте п'ять хвилин.")
        if blocked() or len(getattr(argon_gate, "_waiters", None) or ()) > 20:
            raise too_many
        async with argon_gate:
            if blocked():                        # поки чекали черги, інші спроби вже вичерпали межу
                raise too_many
            ok = await asyncio.get_running_loop().run_in_executor(
                None, *((auth.check_password, t["pass_hash"], pw) if t else (auth.check_unknown, pw)))
        if not ok:
            login_fails.hit(pair)
            if not known:
                login_host.hit(who)
                login_all.hit(login)
            raise ApiError(401, "forbidden", "Неправильний логін або пароль")
        login_fails.clear(pair)
        tok = await db(new_session, t["id"])
        resp = JSONResponse({"ok": True})
        set_session(resp, tok)
        resp.set_cookie(cookie_k, mark, max_age=180 * 86400, httponly=True, samesite="strict", path="/", secure=server)
        return resp

    @app.post("/api/t/password")
    async def t_password(request: Request):
        """Новий пароль; усі інші сеанси цього вчителя закриваються."""
        t = await teacher(request)
        d = await body(request)
        old, new = str(d.get("old", ""))[:400], str(d.get("new", ""))
        if not PASSWORD_MIN <= len(new) <= 200:
            raise ApiError(400, "validation", f"Новий пароль — від {PASSWORD_MIN} знаків")
        pair = f"pw:{t['id']}"
        if login_fails.blocked(pair):
            raise ApiError(429, "rate_limited", "Забагато невдалих спроб. Зачекайте п'ять хвилин.")
        loop = asyncio.get_running_loop()
        async with argon_gate:
            ok = await loop.run_in_executor(None, auth.check_password, t["pass_hash"], old)
            hashed = await loop.run_in_executor(None, auth.hash_password, new) if ok else None
        if not ok:
            login_fails.hit(pair)
            raise ApiError(403, "forbidden", "Старий пароль неправильний")

        def go(c):
            with tx(c):
                c.execute("UPDATE teacher SET pass_hash=? WHERE id=?", (hashed, t["id"]))
                c.execute("DELETE FROM tsession WHERE teacher_id=?", (t["id"],))
                L.audit(c, t["login"], "teacher.password", None)
                return new_session(c, t["id"]), auth.device_mark(device_secret(c), {"id": t["id"], "pass_hash": hashed})
        tok, mark = await db(go)
        resp = JSONResponse({"ok": True})
        set_session(resp, tok)
        resp.set_cookie(cookie_k, mark, max_age=180 * 86400, httponly=True, samesite="strict", path="/", secure=server)
        return resp

    @app.post("/api/t/logout-all")
    async def t_logout_all(request: Request):
        """Вийти на всіх пристроях, крім цього."""
        t = await teacher(request)
        keep = h(request.cookies.get(cookie_t, ""))

        def go(c):
            n = c.execute("DELETE FROM tsession WHERE teacher_id=? AND token_hash<>?", (t["id"], keep)).rowcount
            L.audit(c, t["login"], "teacher.logout_all", None, sessions=n)
            return n
        return {"closed": await db(go)}

    @app.post("/api/t/logout")
    async def t_logout(request: Request):
        tok = request.cookies.get(cookie_t)
        if tok:
            await db(lambda c: c.execute("DELETE FROM tsession WHERE token_hash=?", (h(tok),)))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(cookie_t, path="/", secure=server, httponly=True, samesite="lax")
        return resp

    # ---------- учитель: класи ----------

    async def own_class(t, class_id) -> dict:
        cls = await db(lambda c: row(c, "SELECT * FROM class WHERE id=? AND teacher_id=?", class_id, t["id"]))
        if not cls:
            raise ApiError(404, "not_found", "Немає такого класу")
        return cls

    @app.get("/api/t/classes")
    async def classes(request: Request):
        t = await teacher(request)
        return await db(lambda c: rows(c, "SELECT c.id, c.label, c.year, c.archived,"
                                          " (SELECT COUNT(*) FROM student s WHERE s.class_id=c.id AND s.active=1) AS n"
                                          " FROM class c WHERE c.teacher_id=? ORDER BY c.archived, c.label", t["id"]))

    @app.post("/api/t/classes")
    async def class_new(request: Request):
        t = await teacher(request)
        d = await body(request)

        def go(c):
            with tx(c):
                cid = L.create_class(c, t["id"], d.get("label", ""), d.get("year", ""), num(d, "codes", 24),
                                     d.get("prefix", "А"))
                L.audit(c, t["login"], "class.create", None, class_id=cid)
                return cid
        return {"id": await db(go)}

    @app.get("/api/t/classes/{cid}")
    async def class_get(cid: int, request: Request):
        t = await teacher(request)
        cls = await own_class(t, cid)

        def go(c):
            studs = rows(c, "SELECT s.id, s.code, s.active, (SELECT MAX(last_seen) FROM device d WHERE"
                            " d.student_id=s.id) AS last_seen FROM student s WHERE s.class_id=? ORDER BY s.code", cid)
            les = rows(c, "SELECT l.id, l.scenario, l.condition, l.status, l.created_at, l.opened_at, l.published_at,"
                          " t.title FROM lesson l JOIN topic t ON t.id=l.topic_id WHERE l.class_id=?"
                          " ORDER BY l.created_at DESC", cid)
            tops = rows(c, "SELECT DISTINCT t.id, t.title FROM lesson l JOIN topic t ON t.id=l.topic_id"
                           " WHERE l.class_id=?", cid)
            return studs, les, tops
        studs, les, tops = await db(go)
        return {"class": {k: cls[k] for k in ("id", "label", "year", "archived", "retention_until")},
                "params": {**DEFAULT_CLASS_PARAMS, **jload(cls["params_json"], {})},
                "students": studs, "lessons": les, "topics": tops}

    @app.patch("/api/t/classes/{cid}")
    async def class_patch(cid: int, request: Request):
        t = await teacher(request)
        await own_class(t, cid)
        d = await body(request)

        if "retention_until" in d:
            try:
                until = date.fromisoformat(str(d["retention_until"]).strip()).isoformat()
            except ValueError:
                raise ApiError(400, "validation", "Строк зберігання — дата у вигляді рік-місяць-день, напр. 2027-08-31") from None
            d["retention_until"] = until

        def go(c):
            cls = row(c, "SELECT * FROM class WHERE id=?", cid)
            params = {**jload(cls["params_json"], {})}
            for k in ("staircase", "default_base"):
                if k in (d.get("params") or {}):
                    v = d["params"][k]
                    params[k] = bool(v) if k == "staircase" else num({k: v}, k, 1, 0, 3)
            with tx(c):
                c.execute("UPDATE class SET label=?, year=?, archived=?, params_json=?, retention_until=? WHERE id=?",
                          (str(d.get("label", cls["label"]))[:40], str(d.get("year", cls["year"]))[:12],
                           1 if d.get("archived", cls["archived"]) else 0, jdump(params),
                           str(d.get("retention_until", cls["retention_until"]))[:10], cid))
                L.audit(c, t["login"], "class.update", None, class_id=cid, params=params)
        await db(go)
        return {"ok": True}

    @app.delete("/api/t/classes/{cid}")
    async def class_delete(cid: int, request: Request):
        t = await teacher(request)
        cls = await own_class(t, cid)
        d = await body(request)
        if str(d.get("confirm", "")).strip() != cls["label"]:
            raise ApiError(400, "validation", "Щоб видалити, впишіть точну назву класу")

        def go(c):
            with tx(c):
                lids = [r["id"] for r in rows(c, "SELECT id FROM lesson WHERE class_id=?", cid)]
                for lid in lids:
                    c.execute("DELETE FROM audit WHERE lesson_id=?", (lid,))
                c.execute("DELETE FROM audit WHERE json_extract(meta_json, '$.class_id')=?", (cid,))
                c.execute("DELETE FROM class WHERE id=?", (cid,))
                L.audit(c, t["login"], "class.delete", None, lessons=len(lids))
            scrub(c)                             # видаленого не лишається ні у файлі бази, ні в нових копіях
        await db(go)
        return {"ok": True}

    @app.post("/api/t/classes/{cid}/codes")
    async def class_codes(cid: int, request: Request):
        t = await teacher(request)
        await own_class(t, cid)
        d = await body(request)

        def go(c):
            with tx(c):
                return L.add_codes(c, cid, num(d, "n", 1), d.get("prefix", "А"))
        return {"codes": await db(go)}

    @app.patch("/api/t/students/{sid}")
    async def student_patch(sid: int, request: Request):
        t = await teacher(request)
        d = await body(request)

        def go(c):
            s = row(c, "SELECT s.* FROM student s JOIN class k ON k.id=s.class_id WHERE s.id=? AND k.teacher_id=?",
                    sid, t["id"])
            if not s:
                raise ApiError(404, "not_found", "Немає такого коду")
            with tx(c):
                c.execute("UPDATE student SET active=? WHERE id=?", (1 if d.get("active") else 0, sid))
                if not d.get("active"):
                    c.execute("UPDATE device SET active=0 WHERE student_id=?", (sid,))
                L.audit(c, t["login"], "student.active", None, code=s["code"], active=bool(d.get("active")), class_id=s["class_id"])
        await db(go)
        return {"ok": True}

    @app.post("/api/t/students/{sid}/release")
    async def student_release(sid: int, request: Request):
        t = await teacher(request)

        def go(c):
            if not val(c, "SELECT 1 FROM student s JOIN class k ON k.id=s.class_id WHERE s.id=? AND k.teacher_id=?",
                       sid, t["id"]):
                raise ApiError(404, "not_found", "Немає такого коду")
            L.release_student(c, sid, t["login"])
        await db(go)
        return {"ok": True}

    @app.get("/api/t/classes/{cid}/export")
    async def class_export(cid: int, request: Request):
        t = await teacher(request)
        cls = await own_class(t, cid)
        data = await db(X.class_export, cid)
        return Response(jdump(data), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="class-{cls["id"]}.json"'})

    @app.get("/api/t/classes/{cid}/print/codes", response_class=HTMLResponse)
    async def class_print(cid: int, request: Request):
        t = await teacher(request)
        cls = await own_class(t, cid)
        codes = await db(lambda c: [r["code"] for r in rows(c, "SELECT code FROM student WHERE class_id=? AND active=1"
                                                              " ORDER BY code", cid)])
        site = site_url(request)
        return HTMLResponse(X.codes_page(cls["label"], cls["year"], codes, site))

    @app.get("/api/t/classes/{cid}/progress")
    async def class_progress(cid: int, topic: int, request: Request):
        t = await teacher(request)
        await own_class(t, cid)
        await own_topic(t, topic)
        return await db(X.topic_progress, cid, topic)

    # ---------- учитель: теми ----------

    async def own_topic(t, tid) -> dict:
        top = await db(lambda c: row(c, "SELECT * FROM topic WHERE id=? AND teacher_id=?", tid, t["id"]))
        if not top:
            raise ApiError(404, "not_found", "Немає такої теми")
        return top

    @app.get("/api/t/topics")
    async def topic_list(request: Request):
        t = await teacher(request)
        items = await db(lambda c: rows(c, "SELECT id, slug, title, grade, version, status, origin, updated_at FROM topic"
                                           " WHERE teacher_id=? ORDER BY CAST(grade AS INTEGER), title", t["id"]))
        for it in items:
            it["status_text"] = TP.STATUS_TEXT.get(it["status"], it["status"])
        return items

    @app.post("/api/t/topics/import")
    async def topic_import(request: Request):
        t = await teacher(request)
        d = await body(request)
        pack = d.get("pack", d)

        if not isinstance(pack, dict):
            raise ApiError(400, "validation", "Пакет теми — об'єкт JSON")

        def go(c):
            with tx(c):
                try:
                    r = L.save_topic(c, t["id"], pack, "завантажено з файла")
                except (AttributeError, TypeError, KeyError, ValueError, IndexError, RecursionError, ArithmeticError):
                    raise ApiError(400, "validation", "Пакет теми пошкоджено: структура не та, що в raund.topic/1") from None
                L.audit(c, t["login"], "topic.import", None, slug=pack.get("id"), version=r["version"])
                return {"id": r["id"], "version": r["version"], "validation": r["validation"]}
        return await db(go)

    @app.post("/api/t/topics/sync")
    async def topic_sync(request: Request):
        """Теми з комплекту: новіші стають новою версією, минулі уроки тримають свою (Ф-18)."""
        t = await teacher(request)
        packs = await asyncio.to_thread(TP.load_dir, TOPICS_DIR)

        def go(c):
            out = []
            with tx(c):
                for pack in packs:
                    old = val(c, "SELECT version FROM topic WHERE teacher_id=? AND slug=?", t["id"], pack["id"]) or 0
                    r = L.save_topic(c, t["id"], pack, pack.get("origin", ""))
                    if r["version"] != old:
                        out.append(r["title"])
                L.audit(c, t["login"], "topic.sync", None, changed=len(out))
            return out
        return {"updated": await db(go)}

    @app.get("/api/t/topics/{tid}")
    async def topic_get(tid: int, request: Request):
        t = await teacher(request)
        top = await own_topic(t, tid)
        pack = jload(top["pack_json"])
        vers = await db(lambda c: rows(c, "SELECT version, created_at FROM topic_version WHERE topic_id=?"
                                          " ORDER BY version DESC", tid))
        return {"topic": {k: top[k] for k in ("id", "slug", "title", "grade", "version", "status", "origin")},
                "pack": pack, "validation": await asyncio.to_thread(TP.validate, pack), "versions": vers}

    @app.get("/api/t/topics/{tid}/export")
    async def topic_export(tid: int, request: Request):
        t = await teacher(request)
        top = await own_topic(t, tid)
        return Response(json.dumps(jload(top["pack_json"]), ensure_ascii=False, indent=1),
                        media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{top["slug"]}.json"'})

    @app.post("/api/t/topics/{tid}/validate")
    async def topic_validate(tid: int, request: Request):
        t = await teacher(request)
        top = await own_topic(t, tid)
        return await asyncio.to_thread(TP.validate, jload(top["pack_json"]))

    @app.delete("/api/t/topics/{tid}")
    async def topic_delete(tid: int, request: Request):
        t = await teacher(request)
        await own_topic(t, tid)

        def go(c):
            if val(c, "SELECT COUNT(*) FROM lesson WHERE topic_id=?", tid):
                raise ApiError(409, "forbidden", "З цією темою вже є уроки — видалити не можна")
            with tx(c):
                c.execute("DELETE FROM topic WHERE id=?", (tid,))
                L.audit(c, t["login"], "topic.delete", None, topic=tid)
        await db(go)
        return {"ok": True}

    # ---------- учитель: уроки ----------

    async def own_lesson(t, lid) -> dict:
        les = await db(lambda c: row(c, "SELECT l.* FROM lesson l JOIN class k ON k.id=l.class_id WHERE l.id=?"
                                        " AND k.teacher_id=?", lid, t["id"]))
        if not les:
            raise ApiError(404, "not_found", "Немає такого уроку")
        return les

    def site_url(request) -> str:
        return public or f"{request.url.scheme}://{request.url.netloc}"

    def link(request, les) -> str:
        return f"{site_url(request)}/u/{les['join_code']}"

    def qr(text: str) -> Response:
        buf = io.BytesIO()
        segno.make(text, error="m").save(buf, kind="svg", scale=8, border=2, dark="#17223B")
        return Response(buf.getvalue(), media_type="image/svg+xml")

    @app.get("/api/t/lessons")
    async def lesson_list(request: Request):
        t = await teacher(request)
        return await db(lambda c: rows(
            c, "SELECT l.id, l.scenario, l.condition, l.status, l.phase, l.join_code, l.created_at, l.opened_at,"
               " l.published_at, l.closed_at, k.label AS class_label, tp.title AS topic_title,"
               " (SELECT COUNT(*) FROM attempt a WHERE a.lesson_id=l.id) AS attempts"
               " FROM lesson l JOIN class k ON k.id=l.class_id JOIN topic tp ON tp.id=l.topic_id"
               " WHERE k.teacher_id=? ORDER BY l.created_at DESC LIMIT 100", t["id"]))

    @app.post("/api/t/lessons")
    async def lesson_new(request: Request):
        t = await teacher(request)
        d = await body(request)

        def go(c):
            with tx(c):
                params = d.get("params") if isinstance(d.get("params"), dict) else {}
                params = {k: num(params, k) for k in ("check_minutes", "makeup_days") if k in params}
                lid = L.create_lesson(c, t["id"], num(d, "class_id"), num(d, "topic_id"),
                                      d.get("scenario", "check"), d.get("condition", "progress"), params)
                L.audit(c, t["login"], "lesson.create", lid)
                return lid
        return {"id": await db(go)}

    @app.get("/api/t/lessons/{lid}")
    async def lesson_get(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        st = await db(L.teacher_lesson, les, hub.online(lid), hub.knocks)
        st["link"] = link(request, les)
        st["screen"] = f"{site_url(request)}/e/{les['screen_key']}"
        return st

    async def lesson_action(request, lid, fn, *args):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        d = await body(request)
        await db(fn, les, t["login"], *args, **({"rev": num(d, "rev")} if d.get("rev") is not None else {}))
        return {"ok": True}

    def rev_of(d):
        return num(d, "rev") if d.get("rev") is not None else None

    @app.post("/api/t/lessons/{lid}/open")
    async def lesson_open(lid: int, request: Request):
        return await lesson_action(request, lid, L.open_lesson)

    @app.post("/api/t/lessons/{lid}/check/open")
    async def check_open(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        d = await body(request)
        await db(L.open_check, les, t["login"], rev_of(d), num(d, "minutes") if d.get("minutes") else None)
        return {"ok": True}

    @app.post("/api/t/lessons/{lid}/check/close")
    async def check_close(lid: int, request: Request):
        return await lesson_action(request, lid, L.close_check)

    @app.post("/api/t/lessons/{lid}/publish")
    async def lesson_publish(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        d = await body(request)
        await db(L.publish, les, d.get("pending", "defer"), t["login"], rev_of(d))
        return {"ok": True}

    @app.post("/api/t/lessons/{lid}/close")
    async def lesson_close(lid: int, request: Request):
        r = await lesson_action(request, lid, L.close_lesson)
        try:                                     # Н-06: копія після кожного закритого уроку; її збій уроку не скасовує
            await db(B.make, bdir, "після закриття уроку")
        except (OSError, sqlite3.Error) as e:
            print("копія після уроку не зробилась:", type(e).__name__, flush=True)
            r["backup"] = False
        return r

    @app.post("/api/t/lessons/{lid}/archive")
    async def lesson_archive(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        await db(L.archive_lesson, les, t["login"])
        return {"ok": True}

    @app.post("/api/t/lessons/{lid}/recalc")
    async def lesson_recalc(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        return {"ok": True, **await db(L.recalc, les, t["login"])}

    @app.put("/api/t/lessons/{lid}/presence")
    async def lesson_presence(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        d = await body(request)
        await db(L.mark_presence, les, num(d, "student_id"), d.get("marked"), t["login"])
        return {"ok": True}

    @app.post("/api/t/lessons/{lid}/students/{sid}/allow")
    async def lesson_allow(lid: int, sid: int, request: Request):
        """«Пустити»: учень заходить цим кодом з іншого пристрою."""
        t = await teacher(request)
        les = await own_lesson(t, lid)
        await db(L.allow_device, les, sid, t["login"])
        hub.knocks.pop((lid, sid), None)
        return {"ok": True}

    @app.get("/api/t/lessons/{lid}/queue")
    async def lesson_queue(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        return await db(L.queue, les)

    @app.post("/api/t/lessons/{lid}/codes")
    async def lesson_codes(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        d = await body(request)
        codes = [str(x) for x in d.get("codes") or []] if isinstance(d.get("codes"), list) else []
        return {"results": await db(L.accept_codes, les, codes, t["login"])}

    @app.post("/api/t/lessons/{lid}/manual")
    async def lesson_manual(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        d = await body(request)
        items = [x for x in d.get("rows") or [] if isinstance(x, dict)] if isinstance(d.get("rows"), list) else []
        return {"results": await db(L.manual, les, items, t["login"])}

    @app.get("/api/t/lessons/{lid}/criteria")
    async def lesson_criteria(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        return await db(X.criteria_summary, les)

    @app.get("/api/t/lessons/{lid}/export.csv")
    async def lesson_csv(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        text = X.to_csv(await db(X.measure_rows, les))
        return Response("﻿" + text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="zamir-{lid}.csv"'})

    @app.get("/api/t/lessons/{lid}/criteria.csv")
    async def lesson_crit_csv(lid: int, request: Request):
        t = await teacher(request)
        les = await own_lesson(t, lid)
        text = X.to_csv(await db(X.criteria_rows, les))
        return Response("﻿" + text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="oznaky-{lid}.csv"'})

    @app.get("/api/t/lessons/{lid}/qr.svg")
    async def lesson_qr(lid: int, request: Request):
        t = await teacher(request)
        return qr(link(request, await own_lesson(t, lid)))

    @app.get("/api/t/lessons/{lid}/events")
    async def lesson_events(lid: int, request: Request):
        t = await teacher(request)
        await own_lesson(t, lid)
        if hub.count(lid, "teacher", t["id"]) >= SSE_PER_TEACHER:
            raise ApiError(429, "rate_limited", "Забагато відкритих пультів цього уроку")
        sub = Sub(lid, "teacher", owner=t["id"])

        async def alive():
            try:
                await teacher(request)
                return True
            except ApiError:
                return False
        return StreamingResponse(stream(request, hub, sub, last_id(request), alive=alive),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def own_attempt(t, aid) -> dict:
        a = await db(lambda c: row(c, "SELECT a.* FROM attempt a JOIN lesson l ON l.id=a.lesson_id JOIN class k"
                                      " ON k.id=l.class_id WHERE a.id=? AND k.teacher_id=?", aid, t["id"]))
        if not a:
            raise ApiError(404, "not_found", "Немає такої спроби")
        return a

    @app.get("/api/t/attempts/{aid}")
    async def attempt_get(aid: int, request: Request):
        t = await teacher(request)
        return await db(L.attempt_detail, await own_attempt(t, aid))

    @app.post("/api/t/attempts/{aid}/explain")
    async def attempt_explain(aid: int, request: Request):
        t = await teacher(request)
        a = await own_attempt(t, aid)
        d = await body(request)
        items = [{**x, "part": num(x, "part", -1)} for x in d.get("decisions") or [] if isinstance(x, dict)] \
            if isinstance(d.get("decisions"), list) else []
        await db(L.decide, a, items, bool(d.get("all_ok")), t["login"])
        return {"ok": True}

    @app.patch("/api/t/attempts/{aid}")
    async def attempt_patch(aid: int, request: Request):
        t = await teacher(request)
        a = await own_attempt(t, aid)
        d = await body(request)
        lv = d.get("level")
        await db(L.override, a, None if lv in (None, "") else num(d, "level"), d.get("reason"), t["login"])
        return {"ok": True}

    @app.post("/api/t/attempts/{aid}/reopen")
    async def attempt_reopen(aid: int, request: Request):
        t = await teacher(request)
        a = await own_attempt(t, aid)
        les = await db(lambda c: row(c, "SELECT * FROM lesson WHERE id=?", a["lesson_id"]))
        await db(L.reopen, les, a, t["login"])
        return {"ok": True}

    @app.post("/api/t/attempts/{aid}/offline")
    async def attempt_offline(aid: int, request: Request):
        t = await teacher(request)
        a = await own_attempt(t, aid)
        d = await body(request)
        await db(L.offline_decision, a, bool(d.get("accept")), t["login"])
        return {"ok": True}

    # ---------- учитель: копії й стан ----------

    def status_info(c):
        last = (B.listing(bdir) or [None])[0]
        du = shutil.disk_usage(Path(db.path).parent)
        size = sum(f.stat().st_size for f in (Path(db.path), Path(str(db.path) + "-wal")) if f.exists())
        return {"version": __version__, "db_bytes": size,
                "free_mb": du.free // (1024 * 1024), "last_backup": last,
                "counts": {k: val(c, f"SELECT COUNT(*) FROM {k}") for k in ("class", "student", "lesson", "attempt")}}

    @app.api_route("/healthz", methods=["GET", "HEAD"])
    async def healthz(request: Request):
        info = await db(status_info)
        try:
            near = ipaddress.ip_address(client_host(request)).is_loopback
        except ValueError:
            near = not server
        # За тунелем на цьому ж комп'ютері (Tailscale Funnel, «Урок» з Mac) запити ззовні теж ідуть із 127.0.0.1,
        # але на публічне ім'я сайта. Тож «зблизька» — лише запит і з цієї машини, і до її локального імені.
        near = near and host_name(request.headers.get("host", "")) in LOCAL_HOSTS
        if server and not near:                # назовні — лише «працюю»; подробиці — на самому сервері й у кабінеті
            return {"ok": True}
        return {"ok": True, "free_mb": info["free_mb"], "last_backup": info["last_backup"], "version": __version__}

    async def owner(request) -> dict:
        t = await teacher(request)
        if t["role"] != "owner":
            raise ApiError(403, "forbidden", "Це може лише власник платформи")
        return t

    @app.get("/api/t/admin/status")
    async def admin_status(request: Request):
        await owner(request)
        info = await db(status_info)
        info["backups"] = B.listing(bdir)[:30]
        return info

    @app.post("/api/t/admin/backup")
    async def admin_backup(request: Request):
        t = await owner(request)
        p = await db(B.make, bdir, "кнопка")
        await db(L.audit, t["login"], "backup.make", None, file=p.name)
        return {"file": p.name}

    @app.post("/api/t/admin/backup/verify")
    async def admin_verify(request: Request):
        await owner(request)
        items = B.listing(bdir)
        if not items:
            raise ApiError(404, "not_found", "Копій ще немає")
        return await asyncio.to_thread(B.verify, bdir / items[0]["name"])

    def purge_list(c, teacher_id) -> list[dict]:
        today = local().strftime("%Y-%m-%d")
        return rows(c, "SELECT l.id, l.created_at, k.label AS class_label, k.retention_until, tp.title FROM lesson l"
                       " JOIN class k ON k.id=l.class_id JOIN topic tp ON tp.id=l.topic_id WHERE k.teacher_id=?"
                       " AND k.retention_until GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' AND k.retention_until<?"
                       " AND l.purged=0 ORDER BY k.label, l.created_at", teacher_id, today)

    @app.get("/api/t/admin/purge")
    async def admin_purge_list(request: Request):
        t = await teacher(request)
        return await db(purge_list, t["id"])

    @app.post("/api/t/admin/purge")
    async def admin_purge(request: Request):
        """Ф-117: після строку лишаються тільки зведення за темами. Перед очищенням — копія бази."""
        t = await teacher(request)

        def go(c):
            n = 0
            if purge_list(c, t["id"]):
                B.make(c, bdir, "перед очищенням")
            with tx(c):
                for les in purge_list(c, t["id"]):
                    c.execute("DELETE FROM attempt WHERE lesson_id=?", (les["id"],))
                    c.execute("DELETE FROM presence WHERE lesson_id=?", (les["id"],))
                    c.execute("DELETE FROM device WHERE lesson_id=?", (les["id"],))
                    c.execute("DELETE FROM audit WHERE lesson_id=?", (les["id"],))
                    c.execute("UPDATE lesson SET purged=1, status='archived' WHERE id=?", (les["id"],))
                    n += 1
                L.audit(c, t["login"], "admin.purge", None, lessons=n)
            if n:
                scrub(c)
            return n
        return {"lessons": await db(go)}

    @app.get("/api/t/admin/audit")
    async def admin_audit(request: Request):
        await owner(request)
        return await db(lambda c: rows(c, "SELECT at, actor, action, lesson_id, meta_json FROM audit"
                                          " ORDER BY id DESC LIMIT 200"))

    # ---------- учень ----------

    async def lesson_by_join(join, request=None) -> dict:
        who = client_host(request) if request is not None else ""
        if lookup_fails.blocked(who):
            raise ApiError(429, "rate_limited", "Забагато невідомих кодів уроку. Зачекайте хвилину.")
        les = await db(lambda c: row(c, "SELECT * FROM lesson WHERE join_code=?", norm_join(join)[:12]))
        if not les:
            lookup_fails.hit(who)
            raise ApiError(404, "not_found", "Такого уроку немає. Перевірте код або посилання.")
        return les

    def dev_cookie(les) -> str:
        return f"rs_{les['join_code']}"

    async def student(request, join):
        les = await lesson_by_join(join, request)
        tok = request.cookies.get(dev_cookie(les))
        dev = await db(L.device_student, les, h(tok) if tok else None)
        if not dev:
            raise ApiError(401, "need_join", "Введіть свій код")
        dkey = str(dev["id"])
        if dev_rate.blocked(dkey):
            raise ApiError(429, "rate_limited", "Забагато запитів. Зачекайте хвилину.")
        dev_rate.hit(dkey)
        return les, dev

    def last_id(request) -> int | None:
        v = request.headers.get("last-event-id", "")
        return int(v) if v.isascii() and v.isdigit() and len(v) < 12 else None

    @app.get("/api/time")
    async def server_time():
        return {"t": now()}

    @app.get("/api/s/{join}/info")
    async def s_info(join: str, request: Request):
        les = await lesson_by_join(join, request)

        def go(c):
            pack = L.lesson_pack(c, les)
            label = val(c, "SELECT label FROM class WHERE id=?", les["class_id"])
            return {"title": pack.get("title"), "class_label": label, "status": les["status"],
                    "accepting": L.accepting(les), "scenario": les["scenario"], "join": les["join_code"]}
        resp = JSONResponse(await db(go))
        if not request.cookies.get("rdev"):     # випадкова позначка пристрою — лише для лічби невдалих входів (8.2)
            resp.set_cookie("rdev", secrets.token_urlsafe(9), httponly=True, samesite="lax", path="/api/s/", secure=server)
        return resp

    @app.post("/api/s/{join}/join")
    async def s_join(join: str, request: Request):
        les = await lesson_by_join(join, request)
        d = await body(request)
        code = str(d.get("code", ""))[:12]
        # клас сидить за однією адресою, тож лічимо за пристроєм і за кодом, а не за адресою (8.2)
        devkey = "d:" + (request.cookies.get("rdev", "")[:40] or client_host(request))
        codekey = f"c:{les['id']}:{norm_code(code)}"
        if join_fails.blocked(devkey, codekey) or join_host.blocked(client_host(request)):
            raise ApiError(429, "rate_limited", "Забагато невдалих спроб. Зачекайте хвилину.")
        old = request.cookies.get(dev_cookie(les))
        new = token()
        try:
            st, tok_hash, took = await db(L.join, les, code, h(old) if old else None, h(new), hub.beats)
        except ApiError as e:
            if e.code == "code_unknown":
                join_fails.hit(devkey, codekey)
                join_host.hit(client_host(request))
            elif e.code == "code_taken":         # учень проситься з іншого пристрою — учитель побачить це на пульті
                hub.knock(les["id"], e.student_id)
                hub.publish(les["id"], "presence", {"student_id": e.student_id}, "teacher")
            raise
        hub.knocks.pop((les["id"], st["id"]), None)
        resp = JSONResponse({"ok": True, "code": st["code"], "taken_over": took})
        if tok_hash == h(new):
            resp.set_cookie(dev_cookie(les), new, max_age=10 * 86400, httponly=True, samesite="lax",
                            path="/api/s/" + les["join_code"], secure=server)
        return resp

    @app.post("/api/s/{join}/ping")
    async def s_ping(join: str, request: Request):
        """Сторінка на екрані: раз на 15 секунд. Без запису в базу."""
        _, dev = await student(request, join)
        hub.beat(dev["id"])
        return {"ok": True}

    @app.post("/api/s/{join}/start")
    async def s_start(join: str, request: Request):
        les, dev = await student(request, join)
        await db(L.start, les, dev)
        return {"ok": True}

    @app.post("/api/s/{join}/leave")
    async def s_leave(join: str, request: Request):
        les, dev = await student(request, join)
        await db(L.leave, les, dev)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(dev_cookie(les), path="/api/s/" + les["join_code"], secure=server, httponly=True, samesite="lax")
        return resp

    @app.get("/api/s/{join}/state")
    async def s_state(join: str, request: Request):
        les, dev = await student(request, join)
        return await db(L.student_state, les, dev)

    @app.put("/api/s/{join}/answer")
    async def s_answer(join: str, request: Request):
        les, dev = await student(request, join)
        d = await body(request)

        def go(c):
            att = L.attempt_of(c, les["id"], dev["student_id"])
            if not att:
                raise ApiError(409, "check_closed", "Перевірку не відкрито")
            L.touch(c, les["id"], dev)
            return L.save_answer(c, les, att, str(d.get("task", ""))[:80], d.get("answer"), num(d, "seq", 0, 0, 2 ** 53))
        return await db(go)

    @app.post("/api/s/{join}/submit")
    async def s_submit(join: str, request: Request):
        les, dev = await student(request, join)
        d = await body(request)
        key = str(d.get("idem", ""))[:64]

        def go(c):
            att = L.attempt_of(c, les["id"], dev["student_id"])
            if not att:
                raise ApiError(409, "check_closed", "Перевірку не відкрито")
            full = f"submit:{att['id']}:{key}"         # ключ повтору діє в межах однієї спроби
            if key and val(c, "SELECT 1 FROM idem WHERE key=?", full):
                return {"ok": True, "repeat": True}
            if not L.submit(c, les, att):
                return {"ok": True, "repeat": True}
            if key:
                c.execute("INSERT OR IGNORE INTO idem(key, scope, created_at) VALUES (?,?,?)", (full, "submit", now()))
            return {"ok": True}
        return await db(go)

    @app.get("/api/s/{join}/events")
    async def s_events(join: str, request: Request):
        les, dev = await student(request, join)
        lid, sid = les["id"], dev["student_id"]
        if hub.count(lid, "student", dev["id"]) >= SSE_PER_DEVICE or hub.count(lid, "student") >= SSE_PER_LESSON:
            raise ApiError(429, "rate_limited", "Забагато відкритих сторінок цього уроку")
        sub = Sub(lid, "student", sid, owner=dev["id"])
        hub.publish(lid, "presence", {"student_id": sid}, "teacher")

        def closed():
            hub.publish(lid, "presence", {"student_id": sid}, "teacher")

        async def alive():
            try:
                await student(request, join)
                return True
            except ApiError:
                return False
        return StreamingResponse(stream(request, hub, sub, last_id(request), closed, alive),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # ---------- екран для класу ----------

    async def lesson_by_screen(key) -> dict:
        les = await db(lambda c: row(c, "SELECT * FROM lesson WHERE screen_key=?", key[:40]))
        if not les:
            raise ApiError(404, "not_found", "Такого екрана немає")
        return les

    @app.get("/api/e/{key}/state")
    async def screen_state(key: str, request: Request):
        """Лише загальне: ні кодів учнів, ні рівнів, ні балів на спільний екран сервер не надсилає (Ф-81)."""
        les = await lesson_by_screen(key)

        def go(c):
            return {"title": L.lesson_pack(c, les).get("title"),
                    "class_label": val(c, "SELECT label FROM class WHERE id=?", les["class_id"]),
                    "joined": val(c, "SELECT COUNT(*) FROM presence WHERE lesson_id=? AND joined_at IS NOT NULL"
                                     " AND COALESCE(marked,'')<>'absent'", les["id"]),
                    "students": val(c, "SELECT COUNT(*) FROM student s LEFT JOIN presence p ON p.student_id=s.id AND"
                                       " p.lesson_id=? WHERE s.class_id=? AND s.active=1 AND COALESCE(p.marked,'')<>'absent'",
                                    les["id"], les["class_id"]),
                    "status": les["status"], "phase": les["phase"], "accepting": L.accepting(les),
                    "published": bool(les["published_at"]), "check_ends_at": les["check_ends_at"],
                    "join_code": les["join_code"], "link": link(request, les), "server_time": now(),
                    "submitted": val(c, "SELECT COUNT(*) FROM attempt WHERE lesson_id=? AND voided=0 AND submitted_at IS NOT NULL",
                                     les["id"]),
                    "progress": class_progress(c) if les["published_at"] else None}

        def class_progress(c):
            """Поступ класу разом — лише сума й кількість, і лише коли рішень щонайменше SCREEN_MIN_GROUP:
            так з екрана не вгадати, хто піднявся."""
            r = c.execute("SELECT COUNT(*), SUM(level > base_level), SUM(MAX(level - base_level, 0)) FROM attempt"
                          " WHERE lesson_id=? AND voided=0 AND level IS NOT NULL AND base_level IS NOT NULL",
                          (les["id"],)).fetchone()
            if not r or (r[0] or 0) < SCREEN_MIN_GROUP:
                return None
            return {"decided": r[0], "rose": int(r[1] or 0), "steps": int(r[2] or 0)}
        return await db(go)

    @app.get("/api/e/{key}/qr.svg")
    async def screen_qr(key: str, request: Request):
        return qr(link(request, await lesson_by_screen(key)))

    @app.api_route("/e/{key}", methods=["GET", "HEAD"])
    async def screen_page(key: str):
        return FileResponse(STATIC_DIR / "screen" / "index.html", headers={"Cache-Control": "no-cache"})

    # ---------- сторінки ----------

    @app.api_route("/", methods=["GET", "HEAD"])
    async def root():
        return RedirectResponse("/u/")

    @app.api_route("/about", methods=["GET", "HEAD"])
    async def about_page():
        """«Які дані зберігаються» — відкрита для учнів, батьків і адміністрації (8.1)."""
        return FileResponse(STATIC_DIR / "common" / "about.html", headers={"Cache-Control": "no-cache"})

    @app.api_route("/t", methods=["GET", "HEAD"])
    async def teacher_short():
        return RedirectResponse("/t/")

    @app.api_route("/t/", methods=["GET", "HEAD"])
    async def teacher_page():
        return FileResponse(STATIC_DIR / "teacher" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico")
    async def favicon():
        return FileResponse(STATIC_DIR / "common" / "icon.svg", media_type="image/svg+xml")

    @app.get("/u/sw.js")
    async def sw():
        return FileResponse(STATIC_DIR / "student" / "sw.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache"})

    @app.api_route("/u/", methods=["GET", "HEAD"])
    async def student_home():
        return FileResponse(STATIC_DIR / "student" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/U/{join}")
    async def student_page_caps(join: str):
        return RedirectResponse("/u/" + norm_join(join)[:12])       # код з паперу великими літерами

    @app.api_route("/u/{join}", methods=["GET", "HEAD"])
    async def student_page(join: str):
        return FileResponse(STATIC_DIR / "student" / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
