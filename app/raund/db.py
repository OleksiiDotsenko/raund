"""База: один файл SQLite. Усі звернення йдуть через одну чергу в окремому потоці (10.3),
тож потоки подій ніколи не чекають на запис, а записи не змагаються між собою."""

import asyncio
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

# Зміни схеми — пронумеровані кроки, які застосовуються під час запуску (10.5).
MIGRATIONS = [
    (1, """
CREATE TABLE teacher(
  id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, pass_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'teacher', disabled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE tsession(
  token_hash TEXT PRIMARY KEY, teacher_id INTEGER NOT NULL REFERENCES teacher(id) ON DELETE CASCADE,
  created_at REAL NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE class(
  id INTEGER PRIMARY KEY, teacher_id INTEGER NOT NULL REFERENCES teacher(id),
  label TEXT NOT NULL, year TEXT NOT NULL, pin_required INTEGER NOT NULL DEFAULT 0,
  params_json TEXT NOT NULL DEFAULT '{}', retention_until TEXT NOT NULL,
  archived INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE student(
  id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES class(id) ON DELETE CASCADE,
  code TEXT NOT NULL, pin_hash TEXT, active INTEGER NOT NULL DEFAULT 1, UNIQUE(class_id, code));
CREATE TABLE topic(
  id INTEGER PRIMARY KEY, teacher_id INTEGER NOT NULL REFERENCES teacher(id),
  slug TEXT NOT NULL, title TEXT NOT NULL, grade TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL, pack_json TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL, UNIQUE(teacher_id, slug));
CREATE TABLE topic_version(
  topic_id INTEGER NOT NULL REFERENCES topic(id) ON DELETE CASCADE, version INTEGER NOT NULL,
  pack_json TEXT NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(topic_id, version));
CREATE TABLE topic_progress(
  student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  topic_id INTEGER NOT NULL REFERENCES topic(id) ON DELETE CASCADE,
  base_level INTEGER, last_level INTEGER, best_level INTEGER, updated_at REAL NOT NULL,
  PRIMARY KEY(student_id, topic_id));
CREATE TABLE lesson(
  id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES class(id) ON DELETE CASCADE,
  topic_id INTEGER NOT NULL REFERENCES topic(id), topic_version INTEGER NOT NULL,
  scenario TEXT NOT NULL, condition TEXT NOT NULL, status TEXT NOT NULL,
  join_code TEXT NOT NULL UNIQUE, screen_key TEXT NOT NULL, secret TEXT NOT NULL,
  params_json TEXT NOT NULL DEFAULT '{}', phase TEXT NOT NULL DEFAULT 'join',
  check_opened_at REAL, check_ends_at REAL, check_closed_at REAL, rev INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL, opened_at REAL, published_at REAL, closed_at REAL, makeup_until REAL,
  purged INTEGER NOT NULL DEFAULT 0);
CREATE TABLE device(
  id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  lesson_id INTEGER NOT NULL REFERENCES lesson(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
  taken_over_at REAL, active INTEGER NOT NULL DEFAULT 1);
CREATE INDEX device_by_student ON device(lesson_id, student_id);
CREATE TABLE presence(
  lesson_id INTEGER NOT NULL REFERENCES lesson(id) ON DELETE CASCADE,
  student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  joined_at REAL, last_seen REAL, marked TEXT, PRIMARY KEY(lesson_id, student_id));
CREATE TABLE attempt(
  id INTEGER PRIMARY KEY, lesson_id INTEGER NOT NULL REFERENCES lesson(id) ON DELETE CASCADE,
  student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  topic_id INTEGER NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
  seed TEXT NOT NULL, mac_key TEXT NOT NULL, tasks_json TEXT NOT NULL DEFAULT '[]',
  base_level INTEGER, base_note TEXT, auto_level INTEGER, waiting_json TEXT NOT NULL DEFAULT '[]',
  pending INTEGER NOT NULL DEFAULT 0, level INTEGER, override_level INTEGER, override_reason TEXT,
  points INTEGER, points_note TEXT, source TEXT NOT NULL DEFAULT 'online', offline_state TEXT,
  created_at REAL NOT NULL, started_at REAL, deadline_at REAL, submitted_at REAL, decided_at REAL,
  UNIQUE(lesson_id, student_id));
CREATE TABLE answer(
  id INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempt(id) ON DELETE CASCADE,
  task_id TEXT NOT NULL, answer_json TEXT, offline_json TEXT, parts_json TEXT NOT NULL DEFAULT '[]',
  seq INTEGER NOT NULL DEFAULT 0, saved_at REAL NOT NULL, UNIQUE(attempt_id, task_id));
CREATE TABLE idem(key TEXT PRIMARY KEY, scope TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE audit(
  id INTEGER PRIMARY KEY, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  lesson_id INTEGER, meta_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE setting(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""),
    (2, """
ALTER TABLE presence ADD COLUMN allow_until REAL;
ALTER TABLE attempt ADD COLUMN voided INTEGER NOT NULL DEFAULT 0;
ALTER TABLE attempt ADD COLUMN offline_gen INTEGER;
CREATE INDEX attempt_by_student ON attempt(student_id, topic_id);
CREATE INDEX lesson_by_class ON lesson(class_id, topic_id);
"""),
]


@contextmanager
def tx(c: sqlite3.Connection):
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
    except BaseException:
        c.execute("ROLLBACK")
        raise
    else:
        c.execute("COMMIT")


def rows(c, sql, *args) -> list[dict]:
    return [dict(r) for r in c.execute(sql, args).fetchall()]


def row(c, sql, *args) -> dict | None:
    r = c.execute(sql, args).fetchone()
    return dict(r) if r else None


def val(c, sql, *args):
    r = c.execute(sql, args).fetchone()
    return r[0] if r else None


class SchemaError(RuntimeError):
    pass


def migrate(c: sqlite3.Connection, path: Path | None = None) -> int:
    c.execute("CREATE TABLE IF NOT EXISTS schema_version(v INTEGER NOT NULL)")
    cur = val(c, "SELECT MAX(v) FROM schema_version") or 0
    last = MIGRATIONS[-1][0]
    if cur > last:
        raise SchemaError(f"база новіша за програму (схема {cur}, програма знає {last}): поверніть новішу версію або копію")
    if path and 0 < cur < last:                # перед зміною схеми — копія поруч із базою (10.5)
        keep = path.with_name(f"{path.stem}.before-schema-{last}.db")
        if not keep.exists():
            out = sqlite3.connect(str(keep))
            try:
                c.backup(out)
            finally:
                out.close()
            os.chmod(keep, 0o600)
    for v, sql in MIGRATIONS:
        if v > cur:
            c.execute("BEGIN IMMEDIATE")
            try:
                for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
                    c.execute(stmt)
                c.execute("INSERT INTO schema_version(v) VALUES (?)", (v,))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
            cur = v
    return cur


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    os.chmod(path, 0o600)                     # базу читає лише власник процесу
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=FULL")      # підтверджена відповідь переживає вимкнення живлення
    c.execute("PRAGMA busy_timeout=5000")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA secure_delete=ON")      # видалені відповіді затираються, а не лишаються у вільних сторінках файла
    return c


def scrub(c: sqlite3.Connection):
    """Після видалення класу чи очищення за строком: стиснути базу й журнал, щоб видаленого не було і в копіях."""
    c.execute("VACUUM")
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")


class DB:
    """Один потік — одне з'єднання. `await db(fn, ...)` виконує fn(conn, ...) у цьому потоці."""

    def __init__(self, path):
        self.path = Path(path)
        self._ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="raund-db")
        self._c = None
        self._closed = False
        self._ex.submit(self._open).result()

    def _open(self):
        self._c = connect(self.path)
        migrate(self._c, self.path)

    def _run(self, fn, a, kw):
        return fn(self._c, *a, **kw)

    def sync(self, fn, *a, **kw):
        return self._ex.submit(self._run, fn, a, kw).result()

    async def __call__(self, fn, *a, **kw):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._ex, self._run, fn, a, kw)

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.sync(lambda c: c.close())
        finally:
            self._ex.shutdown(wait=True)
