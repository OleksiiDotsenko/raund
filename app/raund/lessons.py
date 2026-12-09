"""Рушій уроку й перевірки. Усі функції працюють у потоці бази: перший аргумент — з'єднання.

Урок етапу 1 — перевірка: учитель відкриває урок, учні входять кодом, учитель відкриває
перевірку, завдання приходять у цю мить (Ф-50), кожна відповідь зберігається одразу (Ф-55),
після часу перевірка закривається сама (Ф-56), пояснення підтверджує вчитель (Ф-57),
«Оприлюднити» фіксує бали й розсилає результати (Ф-71), «Закрити» відкриває доперевірку.
"""

import hashlib
import hmac
import secrets

from . import answer_code as AC
from . import scoring
from . import tasks as T
from . import topics as TP
from .config import (ALLOW_SEC, CHECK_GRACE_SEC, DEFAULT_CLASS_PARAMS, DEFAULT_LESSON_PARAMS, DEVICE_SILENT_SEC,
                     TOPIC_SIZE_LIMIT, TOUCH_SEC)
from .db import row, rows, tx, val
from .util import (CODE_LETTERS, ApiError, code_to_lat, jdump, jload, new_join_code, norm_code,
                   now, school_year_end, short_day, token)

SCENARIOS = {"check": "Урок-перевірка", "entry": "Вхідна перевірка", "retake": "Повторна спроба"}
LATER_SCENARIOS = {"full": "Повний раунд (етап 2)", "light": "Легка версія (етап 2)"}
KIND = {"check": "lesson", "entry": "entry", "retake": "retake"}
LESSON_SCEN = ("check", "full", "light")
CONDITIONS = {"progress": "поступ", "usual": "звичайна"}

NOTIFY = None          # app.py ставить сюди hub.publish


def emit(lesson_id, etype, data=None, to="all"):
    if NOTIFY:
        NOTIFY(lesson_id, etype, data or {}, to)


def audit(c, actor, action, lesson_id=None, **meta):
    c.execute("INSERT INTO audit(at, actor, action, lesson_id, meta_json) VALUES (?,?,?,?,?)",
              (now(), str(actor), action, lesson_id, jdump(meta)))


# ---------- теми ----------

def save_topic(c, teacher_id: int, pack: dict, origin: str = "") -> dict:
    if not TP.SLUG_RE.fullmatch(str(pack.get("id", ""))) or not str(pack.get("title", "")).strip():
        raise ApiError(400, "validation", "У пакеті немає назви теми або id (латиниця, цифри, «-» чи «_», до 40 знаків)")
    body = jdump(pack)
    if len(body.encode()) > TOPIC_SIZE_LIMIT:
        raise ApiError(400, "validation", f"Пакет теми більший за {TOPIC_SIZE_LIMIT // 1024} КБ")
    v = TP.validate(pack)
    t = now()
    old = row(c, "SELECT * FROM topic WHERE teacher_id=? AND slug=?", teacher_id, pack["id"])
    if old:
        if old["pack_json"] == body:
            return {**old, "validation": v}
        ver = old["version"] + 1
        c.execute("UPDATE topic SET title=?, grade=?, version=?, status=?, pack_json=?, updated_at=? WHERE id=?",
                  (pack["title"], pack.get("grade", ""), ver, v["status"], body, t, old["id"]))
        tid = old["id"]
    else:
        ver = 1
        cur = c.execute("INSERT INTO topic(teacher_id, slug, title, grade, version, status, pack_json, origin, updated_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?)",
                        (teacher_id, pack["id"], pack["title"], pack.get("grade", ""), ver, v["status"], body,
                         origin or pack.get("origin", ""), t))
        tid = cur.lastrowid
    c.execute("INSERT INTO topic_version(topic_id, version, pack_json, created_at) VALUES (?,?,?,?)",
              (tid, ver, body, t))
    return {**row(c, "SELECT * FROM topic WHERE id=?", tid), "validation": v}


def topic_pack(c, topic_id: int, version: int | None = None) -> dict:
    if version is None:
        return jload(val(c, "SELECT pack_json FROM topic WHERE id=?", topic_id))
    return jload(val(c, "SELECT pack_json FROM topic_version WHERE topic_id=? AND version=?", topic_id, version))


def lesson_pack(c, lesson: dict) -> dict:
    return topic_pack(c, lesson["topic_id"], lesson["topic_version"])


# ---------- класи ----------

def class_params(cls: dict) -> dict:
    return {**DEFAULT_CLASS_PARAMS, **jload(cls.get("params_json"), {})}


def create_class(c, teacher_id, label, year, n_codes=24, prefix="А") -> int:
    label, year = str(label).strip()[:40], str(year).strip()[:12]
    if not label or not year:
        raise ApiError(400, "validation", "Потрібні назва класу й навчальний рік")
    cur = c.execute("INSERT INTO class(teacher_id, label, year, params_json, retention_until, created_at)"
                    " VALUES (?,?,?,?,?,?)", (teacher_id, label, year, "{}", school_year_end(year), now()))
    add_codes(c, cur.lastrowid, n_codes, prefix)
    return cur.lastrowid


def add_codes(c, class_id, n, prefix="А") -> list[str]:
    prefix = norm_code(prefix)[:1] or "А"
    if prefix not in CODE_LETTERS:
        raise ApiError(400, "validation", "Літера коду — лише та, що однакова в кирилиці й латиниці: "
                       + ", ".join(CODE_LETTERS))
    n = max(0, min(int(n), 60))
    nums = [int(r["code"][1:]) for r in rows(c, "SELECT code FROM student WHERE class_id=?", class_id)
            if r["code"].startswith(prefix) and r["code"][1:].isdigit()]
    start = max(nums, default=0) + 1
    made = []
    for i in range(start, start + n):
        code = f"{prefix}{i:02d}"
        c.execute("INSERT INTO student(class_id, code) VALUES (?,?)", (class_id, code))
        made.append(code)
    return made


# ---------- уроки ----------

def create_lesson(c, teacher_id, class_id, topic_id, scenario, condition, params=None) -> int:
    if scenario not in SCENARIOS:
        raise ApiError(400, "validation", "На етапі 1 доступні сценарії: " + ", ".join(SCENARIOS.values()))
    if condition not in CONDITIONS:
        raise ApiError(400, "validation", "Умова — «поступ» або «звичайна»")
    cls = row(c, "SELECT * FROM class WHERE id=? AND teacher_id=?", class_id, teacher_id)
    top = row(c, "SELECT * FROM topic WHERE id=? AND teacher_id=?", topic_id, teacher_id)
    if not cls or not top:
        raise ApiError(404, "not_found", "Немає такого класу чи теми")
    if top["status"] == "draft":
        raise ApiError(400, "validation", "Тема ще не готова: " + TP.STATUS_TEXT["draft"])
    pack = jload(top["pack_json"])
    ready = TP.validate(pack)
    if not ready["check_ready"]:          # інакше збій стався б на уроці, у мить відкриття перевірки
        raise ApiError(400, "validation", "Перевірку цієї теми не можна відкрити: " + "; ".join(ready["problems"][:3]))
    p = {**DEFAULT_LESSON_PARAMS, **class_params(cls), "check_minutes": TP.check_minutes(pack)}
    for k, v in (params or {}).items():
        if k == "check_minutes":
            p[k] = max(3, min(int(v), 30))
        elif k == "makeup_days":
            p[k] = max(0, min(int(v), 7))
    while True:
        code = new_join_code()
        if not val(c, "SELECT 1 FROM lesson WHERE join_code=?", code):
            break
    cur = c.execute("INSERT INTO lesson(class_id, topic_id, topic_version, scenario, condition, status, join_code,"
                    " screen_key, secret, params_json, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (class_id, topic_id, top["version"], scenario, condition, "draft", code,
                     secrets.token_urlsafe(9), secrets.token_hex(32), jdump(p), now()))
    return cur.lastrowid


def lparams(lesson) -> dict:
    return {**DEFAULT_LESSON_PARAMS, **DEFAULT_CLASS_PARAMS, **jload(lesson.get("params_json"), {})}


def bump(c, lesson_id):
    c.execute("UPDATE lesson SET rev=rev+1 WHERE id=?", (lesson_id,))


def check_rev(lesson, rev):
    if rev is not None and int(rev) != lesson["rev"]:
        raise ApiError(409, "rev_conflict", "Стан уроку змінився на іншому пульті — оновлюю.")


def fresh(c, lesson, rev=None) -> dict:
    """Урок на цю мить: запити йдуть один за одним, тож два пульти не зроблять того самого двічі."""
    now_ = row(c, "SELECT * FROM lesson WHERE id=?", lesson["id"])
    if not now_:
        raise ApiError(404, "not_found", "Немає такого уроку")
    check_rev(now_, rev)
    return now_


def open_lesson(c, lesson, actor, rev=None):
    lesson = fresh(c, lesson, rev)
    if lesson["status"] != "draft":
        raise ApiError(409, "phase_mismatch", "Урок уже відкрито")
    t = now()
    with tx(c):
        # вікно доперевірки триває до наступного уроку цього класу (3.3)
        c.execute("UPDATE lesson SET makeup_until=? WHERE class_id=? AND status='closed' AND makeup_until>?",
                  (t, lesson["class_id"], t))
        c.execute("UPDATE lesson SET status='open', opened_at=? WHERE id=?", (t, lesson["id"]))
        bump(c, lesson["id"])
        audit(c, actor, "lesson.open", lesson["id"])
    emit(lesson["id"], "lesson.state")


def accepting(lesson, t=None) -> bool:
    t = t or now()
    return lesson["status"] == "open" or (lesson["status"] == "closed" and (lesson["makeup_until"] or 0) > t)


# ---------- вхід учня ----------

def join(c, lesson, code_raw, old_token_hash, new_token_hash, beats=None):
    """Повертає (учень, хеш пристрою, перейшов_з_іншого). beats — коли сторінка пристрою востаннє була на екрані."""
    t = now()
    if lesson["status"] == "draft":
        raise ApiError(409, "not_open", "Урок ще не відкрито. Зачекайте, поки вчитель його відкриє.")
    if not accepting(lesson, t):
        raise ApiError(410, "lesson_closed", "Урок закрито.")
    code = norm_code(code_raw)
    st = row(c, "SELECT * FROM student WHERE class_id=? AND code=? AND active=1", lesson["class_id"], code)
    if not st:
        raise ApiError(404, "code_unknown", "Такого коду в класі немає. Перевірте код або спитайте вчителя.")
    pres = row(c, "SELECT * FROM presence WHERE lesson_id=? AND student_id=?", lesson["id"], st["id"])
    if lesson["status"] == "open" and pres and pres["marked"] == "absent":
        raise ApiError(403, "absent", "Учитель позначив цей код як відсутній на уроці. Скажіть учителеві.")
    allowed = bool(pres and (pres["allow_until"] or 0) > t)          # учитель натиснув «Пустити»
    with tx(c):
        dev = row(c, "SELECT * FROM device WHERE lesson_id=? AND student_id=? AND active=1 ORDER BY last_seen DESC",
                  lesson["id"], st["id"])
        took = False
        if dev and old_token_hash and dev["token_hash"] == old_token_hash:
            c.execute("UPDATE device SET last_seen=? WHERE id=?", (t, dev["id"]))
            token_hash = old_token_hash
        else:
            # До перевірки мовчазний код переходить сам (Ф-05). Коли спроба вже є, чужий пристрій побачив би відповіді
            # й результат — тож новий пристрій пускає лише вчитель.
            fresh = dev and t - max(dev["last_seen"], (beats or {}).get(dev["id"], 0)) < DEVICE_SILENT_SEC
            if not allowed and (fresh or attempt_of(c, lesson["id"], st["id"])):
                e = ApiError(409, "code_taken", "Цей код уже працює на іншому пристрої. Попросіть учителя пустити вас"
                             " і натисніть «Увійти» ще раз.")
                e.student_id = st["id"]
                raise e
            if dev:
                c.execute("UPDATE device SET active=0 WHERE id=?", (dev["id"],))
                took = not allowed
            c.execute("INSERT INTO device(student_id, lesson_id, token_hash, first_seen, last_seen, taken_over_at)"
                      " VALUES (?,?,?,?,?,?)", (st["id"], lesson["id"], new_token_hash, t, t, t if took else None))
            token_hash = new_token_hash
        c.execute("INSERT INTO presence(lesson_id, student_id, joined_at, last_seen) VALUES (?,?,?,?)"
                  " ON CONFLICT(lesson_id, student_id) DO UPDATE SET last_seen=excluded.last_seen,"
                  " joined_at=COALESCE(presence.joined_at, excluded.joined_at), allow_until=NULL",
                  (lesson["id"], st["id"], t, t))
        if took:
            audit(c, f"student:{st['code']}", "device.takeover", lesson["id"], code=st["code"])
    emit(lesson["id"], "presence", {"student_id": st["id"]}, "teacher")
    return st, token_hash, took


def device_student(c, lesson, token_hash):
    if not token_hash:
        return None
    d = row(c, "SELECT d.*, s.code, s.active AS s_active FROM device d JOIN student s ON s.id=d.student_id"
               " WHERE d.token_hash=? AND d.lesson_id=?", token_hash, lesson["id"])
    if not d or not d["active"] or not d["s_active"]:
        return None
    return d


def touch(c, lesson_id, dev):
    """Коли пристрій востаннє озивався. Не частіше ніж раз на 10 секунд: кожен запис — звернення до диска."""
    t = now()
    if t - dev["last_seen"] < TOUCH_SEC:
        return
    c.execute("UPDATE device SET last_seen=? WHERE id=?", (t, dev["id"]))
    c.execute("UPDATE presence SET last_seen=? WHERE lesson_id=? AND student_id=?", (t, lesson_id, dev["student_id"]))


def _allow(c, lesson_id, student_id):
    c.execute("UPDATE device SET active=0 WHERE lesson_id=? AND student_id=?", (lesson_id, student_id))
    c.execute("INSERT INTO presence(lesson_id, student_id, allow_until) VALUES (?,?,?)"
              " ON CONFLICT(lesson_id, student_id) DO UPDATE SET allow_until=excluded.allow_until",
              (lesson_id, student_id, now() + ALLOW_SEC))


def allow_device(c, lesson, student_id, actor):
    """«Пустити»: учень може ввійти цим кодом з іншого пристрою (десять хвилин)."""
    if not val(c, "SELECT 1 FROM student WHERE id=? AND class_id=?", student_id, lesson["class_id"]):
        raise ApiError(404, "not_found", "Немає такого учня")
    with tx(c):
        _allow(c, lesson["id"], student_id)
        audit(c, actor, "device.allow", lesson["id"], student_id=student_id)
    emit(lesson["id"], "presence", {"student_id": student_id}, "teacher")
    emit(lesson["id"], "state", {}, ("student", student_id))


def leave(c, lesson, dev):
    """Учень вийшов на спільному комп'ютері: пристрій більше не бачить його результату."""
    c.execute("UPDATE device SET active=0 WHERE id=?", (dev["id"],))
    emit(lesson["id"], "presence", {"student_id": dev["student_id"]}, "teacher")


def mark_presence(c, lesson, student_id, marked, actor):
    if marked not in ("absent", "present", None):
        raise ApiError(400, "validation", "Позначка — absent, present або порожньо")
    if not val(c, "SELECT 1 FROM student WHERE id=? AND class_id=?", student_id, lesson["class_id"]):
        raise ApiError(404, "not_found", "Немає такого учня")
    with tx(c):
        c.execute("INSERT INTO presence(lesson_id, student_id, marked) VALUES (?,?,?)"
                  " ON CONFLICT(lesson_id, student_id) DO UPDATE SET marked=excluded.marked",
                  (lesson["id"], student_id, marked))
        att = attempt_of(c, lesson["id"], student_id)
        if marked == "absent":
            c.execute("UPDATE device SET active=0 WHERE lesson_id=? AND student_id=?", (lesson["id"], student_id))
        if att and bool(att["voided"]) != (marked == "absent"):     # хто відповідав під кодом відсутнього — без результату
            c.execute("UPDATE attempt SET voided=? WHERE id=?", (1 if marked == "absent" else 0, att["id"]))
            recompute(c, att["id"])
        audit(c, actor, "presence.mark", lesson["id"], student_id=student_id, marked=marked)
    emit(lesson["id"], "presence", {"student_id": student_id}, "teacher")
    emit(lesson["id"], "state", {}, ("student", student_id))


def release_student(c, student_id, actor):
    with tx(c):
        c.execute("UPDATE device SET active=0 WHERE student_id=?", (student_id,))
        for l in rows(c, "SELECT l.id FROM lesson l JOIN student s ON s.class_id=l.class_id WHERE s.id=?"
                         " AND l.status IN ('open','closed')", student_id):
            _allow(c, l["id"], student_id)
        audit(c, actor, "student.release", None, student_id=student_id,
              class_id=val(c, "SELECT class_id FROM student WHERE id=?", student_id))


# ---------- база ----------

def base_for(c, lesson, student_id) -> tuple[int, str]:
    """База (розділ 7, М-12) на мить створення спроби."""
    cid, tid, lid = lesson["class_id"], lesson["topic_id"], lesson["id"]
    p = lparams(lesson)
    at = lesson.get("opened_at") or lesson.get("created_at") or now()       # лише те, що було раніше за цей урок
    q = ("SELECT l.id, COALESCE(l.opened_at, l.created_at) AS at, a.level FROM lesson l JOIN attempt a"
         " ON a.lesson_id=l.id WHERE l.class_id=? AND l.topic_id=? AND l.id<>? AND a.student_id=?"
         " AND a.level IS NOT NULL AND a.voided=0 AND COALESCE(l.opened_at, l.created_at)<?")
    last = row(c, q + " AND l.scenario IN ('check','full','light') AND l.published_at IS NOT NULL"
               " ORDER BY at DESC LIMIT 1", cid, tid, lid, student_id, at)
    retake = entry = prev = None
    if last:
        r = row(c, q + " AND l.scenario='retake' AND l.published_at IS NOT NULL AND COALESCE(l.opened_at, l.created_at)>?"
                       " ORDER BY a.level DESC, at DESC LIMIT 1", cid, tid, lid, student_id, at, last["at"])
        if r:
            retake = (r["level"], short_day(r["at"]))
    elif val(c, "SELECT 1 FROM lesson WHERE class_id=? AND topic_id=? AND purged=1", cid, tid) and (
            kept := val(c, "SELECT last_level FROM topic_progress WHERE student_id=? AND topic_id=?", student_id, tid)) is not None:
        return kept, f"зведення за темою (докладні дані очищено): {kept}"
    else:
        e = row(c, q + " AND l.scenario='entry' ORDER BY at DESC LIMIT 1", cid, tid, lid, student_id, at)
        if e:
            entry = (e["level"], f"вхідна перевірка {short_day(e['at'])}")
        pt = row(c, "SELECT l.topic_id, t.title FROM lesson l JOIN topic t ON t.id=l.topic_id WHERE l.class_id=?"
                    " AND l.topic_id<>? AND l.status IN ('closed','archived') AND COALESCE(l.opened_at, l.created_at)<?"
                    " ORDER BY COALESCE(l.closed_at, l.created_at) DESC LIMIT 1", cid, tid, at)
        if pt:
            best = val(c, "SELECT best_level FROM topic_progress WHERE student_id=? AND topic_id=?", student_id,
                       pt["topic_id"])
            if best is not None:
                prev = (best, f"попередня тема «{pt['title']}»")
    return scoring.resolve_base(
        last=(last["level"], f"урок {short_day(last['at'])}") if last else None,
        retake=retake, entry=entry, prev_topic=prev, default=int(p.get("default_base", 1)))


# ---------- спроби ----------

def prev_packs(c, lesson, pack) -> dict:
    slugs = ((pack.get("check") or {}).get("previous") or {}).get("from") or []
    if not slugs:
        return {}
    teacher = val(c, "SELECT teacher_id FROM topic WHERE id=?", lesson["topic_id"])
    out = {}
    for s in slugs:
        pj = val(c, "SELECT pack_json FROM topic WHERE teacher_id=? AND slug=?", teacher, s)
        if pj:
            out[s] = jload(pj)
    return out


def late_kind(lesson, kind=None) -> str:
    """Вид спроби: урок-перевірка, пройдена після закриття, — доперевірка; вхідна й повторна лишаються собою."""
    kind = kind or KIND[lesson["scenario"]]
    return "makeup" if kind == "lesson" and lesson["status"] == "closed" else kind


def create_attempt(c, lesson, student_id, source="online", tasks=True) -> dict:
    pack = lesson_pack(c, lesson)
    kind = late_kind(lesson)
    insts = T.build_instances(pack, lesson["secret"], student_id, prev_packs(c, lesson, pack)) if tasks else []
    base, note = base_for(c, lesson, student_id)
    seed = hmac.new(lesson["secret"].encode(), str(student_id).encode(), hashlib.sha256).hexdigest()[:16]
    c.execute("INSERT INTO attempt(lesson_id, student_id, topic_id, kind, status, seed, mac_key, tasks_json,"
              " base_level, base_note, source, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (lesson["id"], student_id, lesson["topic_id"], kind, "active" if tasks else "submitted", seed,
               secrets.token_hex(16), jdump(insts), base, note, source, now()))
    return row(c, "SELECT * FROM attempt WHERE lesson_id=? AND student_id=?", lesson["id"], student_id)


def attempt_of(c, lesson_id, student_id):
    return row(c, "SELECT * FROM attempt WHERE lesson_id=? AND student_id=?", lesson_id, student_id)


def answers_of(c, attempt_id) -> dict:
    return {r["task_id"]: r for r in rows(c, "SELECT * FROM answer WHERE attempt_id=?", attempt_id)}


def effective(att, ans_row):
    """Відповідь, що діє. Відповіді з коду в чаті стають нею, лише коли вчитель їх зарахує."""
    return None if ans_row is None else jload(ans_row.get("answer_json"))


def _results(inst, att, ans_row) -> list:
    if ans_row is None or effective(att, ans_row) is None:
        return [0] * T.n_parts(inst)
    parts = jload(ans_row["parts_json"], [])
    res = [p.get("r") for p in parts][:T.n_parts(inst)]
    return res + [0] * (T.n_parts(inst) - len(res))


def summarize(att, answers: dict, staircase=False) -> dict:
    insts = jload(att["tasks_json"], [])
    by_level, by_crit = {1: [], 2: [], 3: []}, {1: [], 2: [], 3: []}
    answered = pending = 0
    for inst in insts:
        r = answers.get(inst["id"])
        res = _results(inst, att, r)
        if r is not None and effective(att, r) is not None:
            answered += 1
        pending += sum(1 for x in res if x is None)
        if not inst["prev"] and inst["level"] in by_level:
            by_level[inst["level"]] += res
            by_crit[inst["level"]] += list(zip(res, T.part_criteria(inst)))
    lo, waiting = scoring.level_from_parts(by_level, staircase)
    unmet_level, unmet = scoring.lowest_unmet(by_crit)
    return {"answered": answered, "total": len(insts), "pending": pending, "lo": lo, "waiting": waiting,
            "unmet_level": unmet_level, "unmet": unmet}


def recompute(c, att_id, notify=True) -> dict:
    """Перерахувати спробу: попередній рівень, частини, що чекають, остаточний рівень, бал."""
    att = row(c, "SELECT * FROM attempt WHERE id=?", att_id)
    lesson = row(c, "SELECT * FROM lesson WHERE id=?", att["lesson_id"])
    s = summarize(att, answers_of(c, att_id), bool(lparams(lesson).get("staircase")))
    final = None
    if att["voided"]:
        pass                     # «відсутній»: хтось відповідав під цим кодом — результату немає
    elif att["override_level"] is not None:
        final = att["override_level"]
    elif att["kind"] == "retake" and not s["answered"] and att["offline_state"] != "pending":
        pass                     # лише відкрив повторну й не відповідав — це не спроба
    elif att["status"] == "submitted" and s["total"] and (s["pending"] == 0 or not s["waiting"]) \
            and (att["offline_state"] != "pending" or att["level"] is not None):
        final = s["lo"]          # частини, що чекають, рівня вже не змінять — рішення вчителя не потрібне
    points = note = None
    if final is not None and lesson["published_at"] and att["kind"] not in ("entry", "retake"):
        points, note = scoring.pts(att["base_level"], final), scoring.pts_note(att["base_level"], final)
    was = att["level"]
    c.execute("UPDATE attempt SET auto_level=?, waiting_json=?, pending=?, level=?, points=?, points_note=?,"
              " decided_at=CASE WHEN ? IS NOT NULL AND level IS NULL THEN ? ELSE decided_at END WHERE id=?",
              (s["lo"], jdump(s["waiting"]), s["pending"], final, points, note, final, now(), att_id))
    if lesson["published_at"] and (final is not None or was is not None):
        update_progress(c, att["student_id"], att["topic_id"])
    if notify:
        emit(lesson["id"], "check.progress", {"student_id": att["student_id"]}, "teacher")
        if lesson["published_at"] and final != was:
            emit(lesson["id"], "result.ready", {}, ("student", att["student_id"]))
    return s


def start(c, lesson, dev) -> None:
    """«Почати»: доперевірка або перевірка, яку учень пропустив разом із класом. Годинник іде від цієї миті."""
    lesson = fresh(c, lesson)
    sid = dev["student_id"]
    if not accepting(lesson):
        raise ApiError(410, "lesson_closed", "Урок закрито.")
    att = attempt_of(c, lesson["id"], sid)
    with tx(c):
        if not att:
            if lesson["status"] != "closed" or not lesson["check_opened_at"]:
                raise ApiError(409, "phase_mismatch", "Перевірку ще не відкрито.")
            att = create_attempt(c, lesson, sid)
        elif att["voided"]:
            if lesson["status"] != "closed":
                raise ApiError(409, "phase_mismatch", "Скажіть учителеві: цей код позначено відсутнім.")
            _clean(c, lesson, att)
            att = attempt_of(c, lesson["id"], sid)
        if att["status"] != "active":
            raise ApiError(409, "check_closed", "Перевірку вже здано.")
        deliver(c, lesson, att)
    emit(lesson["id"], "check.progress", {"student_id": sid}, "teacher")


def deliver(c, lesson, att) -> dict:
    """Завдання прийшли на пристрій: від цієї миті рахується час учня (Ф-61, 3.3)."""
    if att["status"] != "active" or att["started_at"]:
        return att
    t = now()
    dl = t + int(lparams(lesson)["check_minutes"]) * 60
    kind = late_kind(lesson, att["kind"])
    if lesson["status"] == "closed" and lesson["makeup_until"]:
        dl = min(dl, lesson["makeup_until"])          # не довше за вікно доперевірки
    c.execute("UPDATE attempt SET started_at=?, deadline_at=?, kind=? WHERE id=?", (t, dl, kind, att["id"]))
    return row(c, "SELECT * FROM attempt WHERE id=?", att["id"])


def save_answer(c, lesson, att, task_id, answer, seq) -> dict:
    t = now()
    in_flight = (att["status"] == "submitted" and att["submitted_at"] and t <= att["submitted_at"] + CHECK_GRACE_SEC
                 and not lesson["published_at"] and att["override_level"] is None)      # ще 60 с — на відповіді в дорозі
    if not accepting(lesson, t) or att["voided"] or not (att["status"] == "active" or in_flight):
        raise ApiError(409, "check_closed", "Перевірку вже здано або закрито.")
    if att["deadline_at"] and t > att["deadline_at"] + CHECK_GRACE_SEC:
        raise ApiError(409, "time_over", "Час перевірки вийшов.")
    insts = {i["id"]: i for i in jload(att["tasks_json"], [])}
    inst = insts.get(task_id)
    if not inst:
        raise ApiError(404, "not_found", "Немає такого завдання")
    try:
        seq = int(seq)
        clean = T.clean_answer(inst, answer)
    except (T.AnswerError, TypeError, ValueError) as e:
        raise ApiError(400, "validation", f"Відповідь не прийнято: {e}") from None
    with tx(c):
        old = row(c, "SELECT * FROM answer WHERE attempt_id=? AND task_id=?", att["id"], task_id)
        if old and old["answer_json"] is not None and old["seq"] >= seq:
            return {"saved": old["seq"] == seq, "seq": old["seq"]}     # запізнілий повтор нічого не затирає (14)
        res = T.grade(inst, clean) if clean is not None else [0] * T.n_parts(inst)
        parts = [{"r": r, "by": "auto" if r is not None else None} for r in res]
        c.execute("INSERT INTO answer(attempt_id, task_id, answer_json, parts_json, seq, saved_at) VALUES (?,?,?,?,?,?)"
                  " ON CONFLICT(attempt_id, task_id) DO UPDATE SET answer_json=excluded.answer_json,"
                  " parts_json=excluded.parts_json, seq=excluded.seq, saved_at=excluded.saved_at",
                  (att["id"], task_id, jdump(clean), jdump(parts), seq, t))
        recompute(c, att["id"])
    return {"saved": True, "seq": seq}


def submit(c, lesson, att) -> bool:
    """Здати перевірку. False — її вже здано раніше або закрито."""
    if att["status"] != "active" or not accepting(lesson):
        return False
    with tx(c):
        c.execute("UPDATE attempt SET status='submitted', submitted_at=? WHERE id=?", (now(), att["id"]))
        recompute(c, att["id"])
    return True


def open_check(c, lesson, actor, rev=None, minutes=None):
    lesson = fresh(c, lesson, rev)
    if lesson["status"] != "open" or lesson["phase"] != "join":
        raise ApiError(409, "phase_mismatch", "Перевірку можна відкрити один раз, коли урок відкрито.")
    if lesson["published_at"]:
        raise ApiError(409, "phase_mismatch", "Результати цього уроку вже оприлюднено. Створіть новий урок.")
    p = lparams(lesson)
    if minutes:
        p["check_minutes"] = max(3, min(int(minutes), 30))
    t = now()
    with tx(c):
        c.execute("UPDATE lesson SET phase='check', check_opened_at=?, check_ends_at=?, params_json=? WHERE id=?",
                  (t, t + p["check_minutes"] * 60, jdump(p), lesson["id"]))
        bump(c, lesson["id"])
        les = row(c, "SELECT * FROM lesson WHERE id=?", lesson["id"])
        present = rows(c, "SELECT p.student_id FROM presence p JOIN student s ON s.id=p.student_id WHERE p.lesson_id=?"
                          " AND p.joined_at IS NOT NULL AND COALESCE(p.marked,'')<>'absent' AND s.active=1",
                       lesson["id"])
        for pr in present:
            if not attempt_of(c, lesson["id"], pr["student_id"]):
                create_attempt(c, les, pr["student_id"])
        audit(c, actor, "check.open", lesson["id"], minutes=p["check_minutes"], students=len(present))
    emit(lesson["id"], "lesson.state")


def close_check(c, lesson, actor, rev=None, by_timer=False):
    """Закрити перевірку класу. За таймером — кожен учень, який отримав завдання пізніше,
    допрацьовує свій час (3.3); якщо закриває вчитель — час закінчується зараз.
    В обох випадках відповіді, що чекали зв'язку, приймаються ще 60 секунд (Ф-56).
    Хто ще не отримав завдань (був без зв'язку), отримає їх, коли повернеться (М-21)."""
    lesson = fresh(c, lesson, rev)
    if lesson["phase"] != "check":
        raise ApiError(409, "phase_mismatch", "Перевірку не відкрито.")
    t = now()
    with tx(c):
        c.execute("UPDATE lesson SET phase='after', check_closed_at=? WHERE id=?", (t, lesson["id"]))
        if not by_timer:
            c.execute("UPDATE attempt SET deadline_at=MIN(deadline_at, ?) WHERE lesson_id=? AND status='active'"
                      " AND deadline_at IS NOT NULL", (t, lesson["id"]))
        bump(c, lesson["id"])
        audit(c, actor, "check.close", lesson["id"], by_timer=by_timer)
    emit(lesson["id"], "lesson.state")


def tick(c) -> list[int]:
    """Фонова робота щосекунди: закрити перевірки, час яких вийшов, і здати прострочені спроби."""
    t = now()
    touched = []
    for l in rows(c, "SELECT * FROM lesson WHERE phase='check' AND check_ends_at<=?", t):
        close_check(c, l, "таймер", by_timer=True)
        touched.append(l["id"])
    due = rows(c, "SELECT id, lesson_id, student_id FROM attempt WHERE status='active' AND deadline_at IS NOT NULL"
                  " AND deadline_at+?<?", CHECK_GRACE_SEC, t)
    for a in due:
        with tx(c):
            c.execute("UPDATE attempt SET status='submitted', submitted_at=COALESCE(submitted_at, deadline_at)"
                      " WHERE id=?", (a["id"],))
            recompute(c, a["id"])
        emit(a["lesson_id"], "state", {}, ("student", a["student_id"]))
        touched.append(a["lesson_id"])
    for l in rows(c, "SELECT id FROM lesson WHERE status='closed' AND makeup_until IS NOT NULL AND makeup_until<?", t):
        c.execute("UPDATE lesson SET status='archived' WHERE id=?", (l["id"],))
        emit(l["id"], "lesson.state")
    return touched


# ---------- рішення вчителя ----------

def decide(c, att, decisions: list, all_ok: bool, actor):
    att = row(c, "SELECT * FROM attempt WHERE id=?", att["id"])
    insts = {i["id"]: i for i in jload(att["tasks_json"], [])}
    with tx(c):
        have = answers_of(c, att["id"])
        for d in decisions or []:              # пояснення дано усно: поля порожні, а рішення є
            inst = insts.get(d.get("task"))
            if inst and d.get("ok") and effective(att, have.get(inst["id"])) is None and manual_parts(inst):
                _oral(c, att, inst, have.get(inst["id"]))
        for r in rows(c, "SELECT * FROM answer WHERE attempt_id=?", att["id"]):
            if r["task_id"] not in insts:
                continue
            parts = jload(r["parts_json"], [])
            changed = False
            for d in decisions or []:
                if d.get("task") == r["task_id"] and 0 <= int(d.get("part", -1)) < len(parts):
                    k = int(d["part"])
                    if d.get("undo"):              # скасувати рішення: частина знову чекає (лише ту, що вирішує вчитель)
                        if k in manual_parts(insts[r["task_id"]]):
                            parts[k] = {"r": None, "by": None}
                    else:
                        parts[k] = {"r": 1 if d.get("ok") else 0, "by": "teacher"}
                    changed = True
            if all_ok:
                for i, p in enumerate(parts):
                    if p.get("r") is None and effective(att, r) is not None:
                        parts[i] = {"r": 1, "by": "teacher"}
                        changed = True
            if changed:
                c.execute("UPDATE answer SET parts_json=? WHERE id=?", (jdump(parts), r["id"]))
        audit(c, actor, "attempt.decide", att["lesson_id"], attempt=att["id"], n=len(decisions or []), all=all_ok)
        recompute(c, att["id"])


def manual_parts(inst) -> list[int]:
    """Номери частин, які оцінює вчитель."""
    t = inst["def"]
    if t["type"] not in T.PART_TYPES:
        return []
    if T.one_field(t):
        return list(range(T.n_parts(inst)))
    return [i for i, q in enumerate(t.get("parts") or []) if T.part_kind(t, q, i) == "explain"]


def _oral(c, att, inst, old):
    """Рядок відповіді для усного пояснення: інші частини лишаються порожніми, тобто невиконаними."""
    t, k = inst["def"], T.n_parts(inst)
    hand = manual_parts(inst)
    ans = [ORAL] if T.one_field(t) else [ORAL if i in hand else "" for i in range(k)]
    parts = [{"r": None if i in hand else 0, "by": None if i in hand else "auto"} for i in range(k)]
    c.execute("INSERT INTO answer(attempt_id, task_id, answer_json, parts_json, seq, saved_at) VALUES (?,?,?,?,0,?)"
              " ON CONFLICT(attempt_id, task_id) DO UPDATE SET answer_json=excluded.answer_json,"
              " parts_json=excluded.parts_json", (att["id"], inst["id"], jdump(ans), jdump(parts), now()))


def override(c, att, level, reason, actor):
    if level is not None and (not isinstance(level, int) or not 0 <= level <= 3):
        raise ApiError(400, "validation", "Рівень — від 0 до 3")
    reason = str(reason or "").strip()[:300]
    if level is not None and not reason:
        raise ApiError(400, "validation", "Поясніть причину зміни рівня")
    with tx(c):
        c.execute("UPDATE attempt SET override_level=?, override_reason=? WHERE id=?",
                  (level, reason or None, att["id"]))
        audit(c, actor, "attempt.override", att["lesson_id"], attempt=att["id"], level=level, reason=reason,
              auto=att["auto_level"])
        recompute(c, att["id"])


def _clean(c, lesson, att):
    """Чиста спроба: нові завдання, без відповідей, зміни рівня й позначки «відсутній»."""
    pack = lesson_pack(c, lesson)
    insts = T.build_instances(pack, lesson["secret"], att["student_id"], prev_packs(c, lesson, pack))
    c.execute("DELETE FROM answer WHERE attempt_id=?", (att["id"],))
    c.execute("UPDATE attempt SET status='active', kind=?, tasks_json=?, voided=0, started_at=NULL, deadline_at=NULL,"
              " submitted_at=NULL, override_level=NULL, override_reason=NULL, offline_state=NULL, offline_gen=NULL,"
              " source='online' WHERE id=?", (late_kind(lesson), jdump(insts), att["id"]))


def reopen(c, lesson, att, actor):
    """«Дозволити доперевірку»: перервану перевірку учень проходить пізніше (М-21). Його відповіді лишаються."""
    lesson = fresh(c, lesson)
    if not accepting(lesson):
        raise ApiError(410, "lesson_closed", "Вікно доперевірки закрито.")
    with tx(c):
        if att["voided"] or not jload(att["tasks_json"], []):      # відповідав не він або рівень внесено вручну
            _clean(c, lesson, att)
        else:
            c.execute("UPDATE attempt SET status='active', kind=?, started_at=NULL, deadline_at=NULL, submitted_at=NULL,"
                      " override_level=NULL, override_reason=NULL WHERE id=?", (late_kind(lesson, att["kind"]), att["id"]))
        audit(c, actor, "attempt.reopen", lesson["id"], attempt=att["id"])
        recompute(c, att["id"])
    emit(lesson["id"], "state", {}, ("student", att["student_id"]))


# ---------- коди відповідей і ручне внесення ----------

def accept_codes(c, lesson, codes: list[str], actor) -> list[dict]:
    """Коди з чату (Ф-59). Відповіді з коду чекають рішення вчителя й до нього нічого не змінюють."""
    lesson = fresh(c, lesson)
    out = []
    for code in codes[:200]:
        res = {"code": code[:24] + ("…" if len(code) > 24 else ""), "ok": False}
        try:
            p = AC.parse(code)
            if p["lesson_id"] != lesson["id"]:
                raise AC.CodeError("код з іншого уроку")
            if not accepting(lesson):
                raise AC.CodeError("урок закрито — коди вже не приймаються")
            st = row(c, "SELECT * FROM student WHERE class_id=? AND code=?", lesson["class_id"],
                     norm_code(p["code_lat"]))
            if not st:
                raise AC.CodeError("немає такого коду учня")
            res["student"] = st["code"]
            att = attempt_of(c, lesson["id"], st["id"])
            if not att or not jload(att["tasks_json"], []) or att["voided"]:
                raise AC.CodeError("учень не отримував завдань")
            if not AC.verify(p, att["mac_key"]):
                raise AC.CodeError("підпис не збігається")
            key = "code:" + hashlib.sha256(code.encode()).hexdigest()
            if val(c, "SELECT 1 FROM idem WHERE key=?", key):
                raise AC.CodeError("цей код уже прийнято")
            insts = jload(att["tasks_json"], [])
            by_id = {i["id"]: i for i in insts}
            online = answers_of(c, att["id"])
            got = with_oral(insts, AC.answers_of(p, insts), online)
            clean = {}
            for tid, a in got.items():
                have = online.get(tid)
                if have and have["answer_json"] not in (None, "null") and have["seq"] > p["gen"]:
                    continue                          # з пристрою вже надійшла новіша відповідь (5.2)
                v = T.clean_answer(by_id[tid], a)
                if v is not None and not (have and jload(have["answer_json"]) == v):
                    clean[tid] = v
            if not clean:
                raise AC.CodeError("усі ці відповіді вже надійшли з пристрою — код не потрібен")
            with tx(c):
                c.execute("UPDATE answer SET offline_json=NULL WHERE attempt_id=?", (att["id"],))
                for tid, v in clean.items():
                    c.execute("INSERT INTO answer(attempt_id, task_id, offline_json, saved_at) VALUES (?,?,?,?)"
                              " ON CONFLICT(attempt_id, task_id) DO UPDATE SET offline_json=excluded.offline_json",
                              (att["id"], tid, jdump(v), now()))
                c.execute("UPDATE attempt SET offline_state='pending', offline_gen=? WHERE id=?", (p["gen"], att["id"]))
                c.execute("INSERT INTO idem(key, scope, created_at) VALUES (?,?,?)", (key, f"code:{att['id']}", now()))
                audit(c, actor, "code.accept", lesson["id"], student=st["code"], answers=len(clean))
                recompute(c, att["id"])
            res.update(ok=True, answers=len(clean))
        except (AC.CodeError, T.AnswerError) as e:
            res["message"] = str(e)
        except (TypeError, ValueError, KeyError, IndexError):
            res["message"] = "код пошкоджено"
        out.append(res)
    return out


ORAL = "(усно або в чаті)"


def with_oral(insts, got: dict, online: dict) -> dict:
    """Пояснень у коді немає (5.4): учень дає їх усно або в чаті, а вчитель позначає на пульті.
    Тож у відповідях із коду такі частини беруться з того, що дійшло раніше, або чекають рішення вчителя."""
    out = dict(got)
    for inst in insts:
        hand = manual_parts(inst)
        if not hand:
            continue
        r = online.get(inst["id"])
        was = jload(r["answer_json"]) if r else None
        if inst["id"] not in got and was:
            continue                                  # відповідь уже на сервері, у коді її немає
        if T.one_field(inst["def"]):
            out[inst["id"]] = was if was and was[0].strip() else [ORAL]
            continue
        vals = list(got.get(inst["id"]) or [""] * T.n_parts(inst))
        for i in hand:
            if not vals[i].strip():
                vals[i] = was[i] if was and i < len(was) and was[i].strip() else ORAL
        out[inst["id"]] = vals
    return out


def _drop_offline(c, att, state):
    c.execute("DELETE FROM answer WHERE attempt_id=? AND offline_json IS NOT NULL AND answer_json IS NULL", (att["id"],))
    c.execute("UPDATE answer SET offline_json=NULL WHERE attempt_id=?", (att["id"],))
    c.execute("UPDATE attempt SET offline_state=? WHERE id=?", (state, att["id"]))


def offline_decision(c, att, accept: bool, actor):
    """Зарахувати відповіді з коду чи ні — вирішує вчитель (3.3, Ф-59). Відхилення нічого не переоцінює."""
    att = row(c, "SELECT * FROM attempt WHERE id=?", att["id"])
    if att["offline_state"] != "pending":
        raise ApiError(409, "phase_mismatch", "Коду, що чекає рішення, вже немає.")
    insts = {i["id"]: i for i in jload(att["tasks_json"], [])}
    gen = att["offline_gen"] or 0
    with tx(c):
        if accept:
            taken = 0
            for r in rows(c, "SELECT * FROM answer WHERE attempt_id=? AND offline_json IS NOT NULL", att["id"]):
                inst = insts.get(r["task_id"])
                if not inst or (r["answer_json"] not in (None, "null") and r["seq"] > gen):
                    continue                          # поки чекали рішення, з пристрою надійшла новіша
                a = jload(r["offline_json"])
                res = T.grade(inst, a) if a is not None else [0] * T.n_parts(inst)
                c.execute("UPDATE answer SET answer_json=offline_json, parts_json=?, seq=MAX(seq, ?) WHERE id=?",
                          (jdump([{"r": x, "by": "auto" if x is not None else None} for x in res]), gen, r["id"]))
                taken += 1
            if taken:
                c.execute("UPDATE attempt SET source='code' WHERE id=?", (att["id"],))
            _drop_offline(c, att, "accepted")
            if att["status"] == "active" and (att["deadline_at"] or 0) + CHECK_GRACE_SEC < now():
                c.execute("UPDATE attempt SET status='submitted', submitted_at=COALESCE(deadline_at, ?) WHERE id=?",
                          (now(), att["id"]))
        else:
            _drop_offline(c, att, "rejected")
            c.execute("DELETE FROM idem WHERE scope=?", (f"code:{att['id']}",))     # помилкове «ні» можна виправити
        audit(c, actor, "code.decision", att["lesson_id"], attempt=att["id"], accept=accept)
        recompute(c, att["id"])


def manual(c, lesson, entries: list[dict], actor) -> list[dict]:
    """Ф-60: ручне внесення «код — рівень»."""
    lesson = fresh(c, lesson)
    out = []
    with tx(c):
        for e in entries[:100]:
            code = norm_code(e.get("code", ""))
            lv = str(e.get("level", "")).strip()
            if lv not in ("0", "1", "2", "3"):
                out.append({"code": code, "ok": False, "message": "рівень — число від 0 до 3"})
                continue
            level = int(lv)
            st = row(c, "SELECT * FROM student WHERE class_id=? AND code=?", lesson["class_id"], code)
            if not st:
                out.append({"code": code, "ok": False, "message": "немає такого коду"})
                continue
            att = attempt_of(c, lesson["id"], st["id"]) or create_attempt(c, lesson, st["id"], source="manual",
                                                                           tasks=False)
            c.execute("UPDATE attempt SET override_level=?, override_reason=?, voided=0, source=CASE WHEN tasks_json='[]'"
                      " THEN 'manual' ELSE source END WHERE id=?", (level, "внесено вручну", att["id"]))
            audit(c, actor, "attempt.manual", lesson["id"], student=st["code"], level=level)
            recompute(c, att["id"])
            out.append({"code": code, "ok": True})
    return out


# ---------- оприлюднення й закриття ----------

def publish(c, lesson, mode, actor, rev=None):
    lesson = fresh(c, lesson, rev)
    if lesson["status"] not in ("open", "closed") or lesson["phase"] == "check":
        raise ApiError(409, "phase_mismatch", "Спершу закрийте перевірку.")
    if lesson["published_at"]:
        raise ApiError(409, "phase_mismatch", "Результати вже оприлюднено.")
    if mode not in ("fail", "defer"):
        raise ApiError(400, "validation", "Як бути з тими, що чекають: fail або defer")
    if not val(c, "SELECT 1 FROM attempt WHERE lesson_id=?", lesson["id"]):
        raise ApiError(409, "phase_mismatch", "Результатів ще немає.")
    t = now()
    with tx(c):
        if mode == "fail":
            for att in rows(c, "SELECT * FROM attempt WHERE lesson_id=? AND offline_state='pending'", lesson["id"]):
                _drop_offline(c, att, "rejected")
            for att in rows(c, "SELECT * FROM attempt WHERE lesson_id=? AND pending>0 AND level IS NULL", lesson["id"]):
                for r in rows(c, "SELECT * FROM answer WHERE attempt_id=?", att["id"]):
                    parts = [p if p.get("r") is not None else {"r": 0, "by": "publish"}
                             for p in jload(r["parts_json"], [])]
                    c.execute("UPDATE answer SET parts_json=? WHERE id=?", (jdump(parts), r["id"]))
        c.execute("UPDATE lesson SET published_at=? WHERE id=?", (t, lesson["id"]))
        bump(c, lesson["id"])
        for att in rows(c, "SELECT id FROM attempt WHERE lesson_id=?", lesson["id"]):
            recompute(c, att["id"], notify=False)
        audit(c, actor, "lesson.publish", lesson["id"], mode=mode)
    emit(lesson["id"], "lesson.state")


def close_lesson(c, lesson, actor, rev=None):
    lesson = fresh(c, lesson, rev)
    if lesson["status"] != "open":
        raise ApiError(409, "phase_mismatch", "Урок не відкрито.")
    if not lesson["published_at"]:
        raise ApiError(409, "phase_mismatch", "Спершу оприлюдніть результати.")
    t = now()
    days = int(lparams(lesson).get("makeup_days", 7))
    with tx(c):
        c.execute("UPDATE lesson SET status='closed', closed_at=?, makeup_until=? WHERE id=?",
                  (t, t + days * 86400, lesson["id"]))
        bump(c, lesson["id"])
        audit(c, actor, "lesson.close", lesson["id"], makeup_days=days)
    emit(lesson["id"], "lesson.state")


def archive_lesson(c, lesson, actor):
    with tx(c):
        c.execute("UPDATE lesson SET status='archived', makeup_until=MIN(COALESCE(makeup_until, ?), ?) WHERE id=?",
                  (now(), now(), lesson["id"]))
        audit(c, actor, "lesson.archive", lesson["id"])
    emit(lesson["id"], "lesson.state")


def recalc(c, lesson, actor):
    """Ф-76: перерахунок — окрема дія з записом у журнал (параметри класу на цю мить)."""
    cls = row(c, "SELECT * FROM class WHERE id=?", lesson["class_id"])
    old = lparams(lesson)
    new = {**old, **{k: v for k, v in class_params(cls).items() if k in ("staircase", "default_base")}}
    with tx(c):
        c.execute("UPDATE lesson SET params_json=? WHERE id=?", (jdump(new), lesson["id"]))
        lesson = row(c, "SELECT * FROM lesson WHERE id=?", lesson["id"])
        n, moved = 0, []
        for att in rows(c, "SELECT * FROM attempt WHERE lesson_id=?", lesson["id"]):
            base, note = base_for(c, lesson, att["student_id"])
            if (base, note) != (att["base_level"], att["base_note"]):
                c.execute("UPDATE attempt SET base_level=?, base_note=? WHERE id=?", (base, note, att["id"]))
            recompute(c, att["id"], notify=False)
            after = row(c, "SELECT base_level, level, points FROM attempt WHERE id=?", att["id"])
            if any(after[k] != att[k] for k in after):
                moved.append({"attempt": att["id"], "before": {k: att[k] for k in after}, "after": after})
            n += 1
        audit(c, actor, "lesson.recalc", lesson["id"], before={k: old.get(k) for k in ("staircase", "default_base")},
              after={k: new.get(k) for k in ("staircase", "default_base")}, attempts=n, changed=moved)
    emit(lesson["id"], "lesson.state")
    return {"attempts": n, "changed": len(moved)}


def update_progress(c, student_id, topic_id):
    lv = rows(c, "SELECT a.level FROM attempt a JOIN lesson l ON l.id=a.lesson_id WHERE a.student_id=? AND a.topic_id=?"
                 " AND a.level IS NOT NULL AND a.voided=0 AND l.published_at IS NOT NULL AND l.scenario<>'entry'"
                 " ORDER BY COALESCE(l.opened_at, l.created_at)", student_id, topic_id)
    levels = [r["level"] for r in lv]
    old = row(c, "SELECT * FROM topic_progress WHERE student_id=? AND topic_id=?", student_id, topic_id)
    purged = val(c, "SELECT 1 FROM lesson l JOIN student s ON s.class_id=l.class_id WHERE s.id=? AND l.topic_id=?"
                    " AND l.purged=1", student_id, topic_id)
    if not levels:
        if old and not purged:             # єдиний результат скасовано — зведення теж порожнє
            c.execute("DELETE FROM topic_progress WHERE student_id=? AND topic_id=?", (student_id, topic_id))
        return
    if purged and old and old["best_level"] is not None:          # докладні дані очищено, але кращий рівень лишається
        levels = [old["best_level"]] + levels
    c.execute("INSERT INTO topic_progress(student_id, topic_id, last_level, best_level, updated_at) VALUES (?,?,?,?,?)"
              " ON CONFLICT(student_id, topic_id) DO UPDATE SET last_level=excluded.last_level,"
              " best_level=excluded.best_level, updated_at=excluded.updated_at",
              (student_id, topic_id, levels[-1], max(levels), now()))


# ---------- стан для учня ----------

def student_state(c, lesson, dev) -> dict:
    sid = dev["student_id"]
    t = now()
    touch(c, lesson["id"], dev)
    takes = accepting(lesson, t)
    att = attempt_of(c, lesson["id"], sid)
    together = lesson["status"] == "open" and lesson["phase"] == "check" and (lesson["check_ends_at"] or 0) > t
    if not att and together:
        att = create_attempt(c, lesson, sid)                       # прийшов посеред перевірки
    if att and att["status"] == "active" and not att["voided"] and together:
        att = deliver(c, lesson, att)
    # пропустив разом із класом — може почати сам, коли готовий (7.8, М-21)
    later = takes and not together and (
        (att and att["status"] == "active" and not att["started_at"] and not att["voided"])
        or (lesson["status"] == "closed" and lesson["check_opened_at"] and (not att or att["voided"])))
    pack = lesson_pack(c, lesson)
    cls = row(c, "SELECT label FROM class WHERE id=?", lesson["class_id"])
    out = {"lesson": {"title": pack.get("title"), "class_label": cls["label"], "scenario": lesson["scenario"],
                      "condition": lesson["condition"], "status": lesson["status"], "phase": lesson["phase"],
                      "published": bool(lesson["published_at"]), "accepting": takes,
                      "check_ends_at": lesson["check_ends_at"]},
           "me": {"code": dev["code"], "code_lat": code_to_lat(dev["code"]), "lesson_id": lesson["id"]},
           "server_time": t, "check": None, "attempt": None, "result": None,
           "can_start": {"minutes": int(lparams(lesson)["check_minutes"])} if later else None}
    if lesson["status"] == "open" and lesson["phase"] == "join":     # М-02: рівні, ознаки й тест — до початку роботи
        progress = lesson["condition"] == "progress" and lesson["scenario"] != "entry"
        out["levels"] = {"items": TP.summary(pack)["levels"],
                         "base": base_for(c, lesson, sid)[0] if progress else None}
    if not att or att["voided"]:
        return out
    out["attempt"] = {"status": att["status"], "kind": att["kind"]}
    insts = jload(att["tasks_json"], [])
    if att["status"] == "active" and insts and takes and att["started_at"]:
        ans = answers_of(c, att["id"])
        out["check"] = {"tasks": [T.student_view(i) for i in insts],
                        "answers": {k: {"a": jload(r["answer_json"]), "seq": r["seq"]}
                                    for k, r in ans.items() if r["answer_json"] is not None},
                        "deadline_at": att["deadline_at"], "mac_key": att["mac_key"],
                        "grace": CHECK_GRACE_SEC}
    if att["kind"] == "entry":
        out["result"] = {"entry": True} if att["status"] == "submitted" else None
    elif lesson["published_at"] and att["level"] is not None and att["status"] == "submitted":
        crit = TP.criterion_text(pack)
        s = summarize(att, answers_of(c, att["id"]), bool(lparams(lesson).get("staircase")))
        unmet = None
        if s["unmet_level"] and att["override_level"] is None and att["level"] < 3:
            unmet = {"level": s["unmet_level"],
                     "criteria": [crit.get(x, {}).get("text", x) for x in s["unmet"]],
                     "advice": [crit[x]["advice"] for x in s["unmet"] if crit.get(x, {}).get("advice")]}
        best = max(att["level"], att["base_level"] or 0) if att["kind"] == "retake" else att["level"]
        out["result"] = {"level": best, "this_time": att["level"] if att["kind"] == "retake" else None,
                         "base": att["base_level"] if lesson["condition"] == "progress" else None,
                         "unmet": unmet, "retake": best < 3}
    return out


# ---------- стан для вчителя ----------

def attempt_brief(att, t=None) -> dict:
    t = t or now()
    dur = None
    if att["started_at"]:
        end = att["submitted_at"] or (min(att["deadline_at"], t) if att["deadline_at"] else t)
        dur = max(0, int(end - att["started_at"]))
    total = len(jload(att["tasks_json"], []))
    return {"id": att["id"], "kind": att["kind"], "status": att["status"], "total": total,
            "pending": att["pending"], "lo": att["auto_level"], "waiting": jload(att["waiting_json"], []),
            "level": att["level"], "override_level": att["override_level"], "override_reason": att["override_reason"],
            "base": att["base_level"], "base_note": att["base_note"], "points": att["points"],
            "points_note": att["points_note"], "source": att["source"], "offline_state": att["offline_state"],
            "voided": bool(att["voided"]), "started": bool(att["started_at"]),
            "duration": dur, "deadline_at": att["deadline_at"]}


def teacher_lesson(c, lesson, online: set, knocks: dict | None = None) -> dict:
    pack = lesson_pack(c, lesson)
    cls = row(c, "SELECT * FROM class WHERE id=?", lesson["class_id"])
    t = now()
    studs = rows(c, "SELECT * FROM student WHERE class_id=? ORDER BY code", lesson["class_id"])
    pres = {r["student_id"]: r for r in rows(c, "SELECT * FROM presence WHERE lesson_id=?", lesson["id"])}
    atts = {r["student_id"]: r for r in rows(c, "SELECT * FROM attempt WHERE lesson_id=?", lesson["id"])}
    answered = {r["attempt_id"]: r["n"] for r in rows(
        c, "SELECT attempt_id, COUNT(*) AS n FROM answer WHERE attempt_id IN (SELECT id FROM attempt WHERE lesson_id=?)"
           " AND (answer_json IS NOT NULL AND answer_json<>'null') GROUP BY attempt_id", lesson["id"])}
    took = {r["student_id"] for r in rows(c, "SELECT student_id FROM device WHERE lesson_id=? AND taken_over_at IS NOT NULL",
                                          lesson["id"])}
    out_students = []
    for s in studs:
        p = pres.get(s["id"])
        a = atts.get(s["id"])
        if not s["active"] and not a:
            continue
        item = {"id": s["id"], "code": s["code"], "active": bool(s["active"]),
                "joined": bool(p and p["joined_at"]), "marked": p["marked"] if p else None,
                "last_seen": p["last_seen"] if p else None, "online": s["id"] in online,
                "taken_over": s["id"] in took, "attempt": None,
                "knock": bool(knocks and t - knocks.get((lesson["id"], s["id"]), 0) < 120
                              and not (p and (p["allow_until"] or 0) > t)),
                "allowed": bool(p and (p["allow_until"] or 0) > t)}
        if a:
            item["attempt"] = {**attempt_brief(a, t), "answered": answered.get(a["id"], 0)}
        out_students.append(item)
    with_att = [x["attempt"] for x in out_students if x["attempt"] and not x["attempt"]["voided"]]
    late = row(c, "SELECT l.id, l.opened_at FROM lesson l WHERE l.class_id=? AND l.topic_id=? AND l.id<>? AND l.opened_at<?"
                  " AND l.published_at IS NULL AND l.scenario<>'entry' AND l.status<>'archived' AND EXISTS"
                  " (SELECT 1 FROM attempt a WHERE a.lesson_id=l.id AND a.level IS NOT NULL) ORDER BY l.opened_at DESC",
               lesson["class_id"], lesson["topic_id"], lesson["id"], lesson["opened_at"] or t)
    durs = sorted(x["duration"] for x in with_att if x["duration"] is not None and x["status"] == "submitted")
    return {
        "lesson": {**{k: lesson[k] for k in ("id", "scenario", "condition", "status", "phase", "join_code", "rev",
                                             "created_at", "opened_at", "published_at", "closed_at", "makeup_until",
                                             "check_opened_at", "check_ends_at", "check_closed_at", "topic_version")},
                   "params": lparams(lesson), "scenario_text": SCENARIOS.get(lesson["scenario"], lesson["scenario"]),
                   "condition_text": CONDITIONS[lesson["condition"]], "accepting": accepting(lesson, t)},
        "class": {"id": cls["id"], "label": cls["label"], "year": cls["year"]},
        "topic": {**TP.summary(pack), "topic_id": lesson["topic_id"],
                  "status": TP.STATUS_TEXT.get(val(c, "SELECT status FROM topic WHERE id=?", lesson["topic_id"]), ""),
                  "tasks": len((pack.get("check") or {}).get("tasks") or [])},
        "students": out_students,
        "unpublished_before": {"id": late["id"], "at": late["opened_at"]} if late else None,
        "counts": {"students": sum(1 for x in out_students if x["active"]),
                   "joined": sum(1 for x in out_students if x["joined"]),
                   "online": sum(1 for x in out_students if x["online"]),
                   "attempts": len(with_att),
                   "submitted": sum(1 for x in with_att if x["status"] == "submitted"),
                   "pending": sum(x["pending"] for x in with_att if x["level"] is None and x["waiting"]),
                   "pending_students": sum(1 for x in with_att if x["level"] is None and x["waiting"] and x["pending"]),
                   "working": sum(1 for x in with_att if x["status"] == "active" and x["started"]),
                   "offline": sum(1 for x in with_att if x["offline_state"] == "pending"),
                   "knocks": sum(1 for x in out_students if x["knock"]),
                   "final": sum(1 for x in with_att if x["level"] is not None),
                   "median_sec": durs[len(durs) // 2] if durs else None},
        "server_time": t,
    }


def attempt_detail(c, att) -> dict:
    lesson = row(c, "SELECT * FROM lesson WHERE id=?", att["lesson_id"])
    crit = TP.criterion_text(lesson_pack(c, lesson))
    ans = answers_of(c, att["id"])
    code = val(c, "SELECT code FROM student WHERE id=?", att["student_id"])
    items = []
    for inst in jload(att["tasks_json"], []):
        r = ans.get(inst["id"])
        a = effective(att, r)
        view = T.student_view(inst)
        res = _results(inst, att, r)
        by = [p.get("by") for p in jload(r["parts_json"], [])] if r else []
        asks = [p.get("ask", "") for p in view.get("parts") or []] if view.get("parts") else [""]
        if T.one_field(inst["def"]):
            asks = [""] * T.n_parts(inst)
        cr = T.part_criteria(inst)
        items.append({
            "id": inst["id"], "level": inst["level"], "type": inst["type"], "prev": inst["prev"],
            "prompt": view["prompt"], "one_field": T.one_field(inst["def"]),
            "parts": [{"i": i, "ask": asks[i] if i < len(asks) else "", "criterion": cr[i] if i < len(cr) else "",
                       "criterion_text": crit.get(cr[i], {}).get("text", "") if i < len(cr) else "",
                       "answer": txt, "expected": exp, "r": res[i] if i < len(res) else 0,
                       "by": by[i] if i < len(by) else None}
                      for i, (txt, exp) in enumerate(zip(T.answer_text(inst, a), T.expected_text(inst)))],
            "offline": bool(r and r.get("offline_json") is not None),
        })
    return {"attempt": attempt_brief(att), "code": code, "tasks": items}


def queue(c, lesson) -> list[dict]:
    """Ф-57: черга частин, які чекають рішення вчителя, — за кодами."""
    out = []
    for att in rows(c, "SELECT a.*, s.code FROM attempt a JOIN student s ON s.id=a.student_id WHERE a.lesson_id=?"
                       " AND a.voided=0"
                       " AND ((a.pending>0 AND a.waiting_json<>'[]' AND a.level IS NULL) OR a.offline_state='pending')"
                       " ORDER BY s.code", lesson["id"]):
        d = attempt_detail(c, att)
        pend = [{**{k: t[k] for k in ("id", "level", "prompt", "one_field")},
                 "parts": [p for p in t["parts"] if p["r"] is None]} for t in d["tasks"]
                if any(p["r"] is None for p in t["parts"])]
        out.append({"attempt_id": att["id"], "code": att["code"], "offline_state": att["offline_state"],
                    "lo": att["auto_level"], "waiting": jload(att["waiting_json"], []), "tasks": pend})
    return out
