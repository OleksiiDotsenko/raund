"""Резервні копії (частина 2, 10.4; Ф-115): знімок бази командою резервного копіювання SQLite,
14 денних і 8 тижневих, перевірка відновлення. Шифрування й винесення поза сервер — етап 0 на сервері."""

import os
import sqlite3
from datetime import datetime
from pathlib import Path

from .config import BACKUP_KEEP_DAILY, BACKUP_KEEP_HOURS, BACKUP_KEEP_WEEKLY
from .util import TZ, local, now

TABLES = ("teacher", "class", "student", "topic", "lesson", "attempt", "answer", "topic_progress")


def make(c: sqlite3.Connection, backup_dir: Path, reason: str = "кнопка") -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = local().strftime("%Y%m%d-%H%M%S")
    dest = backup_dir / f"raund-{stamp}.db"
    tmp = backup_dir / f".{dest.name}.part"           # незакінчена копія ніколи не має назви готової
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(str(tmp))
    try:
        c.backup(out)
        out.execute("PRAGMA journal_mode=DELETE")     # копія — рівно один файл
    finally:
        out.close()
    os.chmod(tmp, 0o600)
    os.replace(tmp, dest)
    rotate(backup_dir)
    return dest


def listing(backup_dir: Path) -> list[dict]:
    if not backup_dir.exists():
        return []
    out = []
    for f in sorted(backup_dir.glob("raund-*.db"), reverse=True):
        try:
            at = datetime.strptime(f.stem[6:], "%Y%m%d-%H%M%S").replace(tzinfo=TZ)
        except ValueError:
            continue
        out.append({"name": f.name, "at": at.timestamp(), "size": f.stat().st_size})
    return out


def rotate(backup_dir: Path):
    items = listing(backup_dir)
    keep, days, weeks = set(), [], []
    fresh = now() - BACKUP_KEEP_HOURS * 3600
    for it in items:                                  # від найновішої
        if it["at"] > fresh:                          # останні дві доби — усі копії, зокрема після кожного уроку
            keep.add(it["name"])
        d = local(it["at"])
        dk, wk = d.date(), d.isocalendar()[:2]
        if dk not in days and len(days) < BACKUP_KEEP_DAILY:
            days.append(dk)
            keep.add(it["name"])
        if wk not in weeks and len(weeks) < BACKUP_KEEP_WEEKLY:
            weeks.append(wk)
            keep.add(it["name"])
    for it in items:
        if it["name"] not in keep:
            (backup_dir / it["name"]).unlink(missing_ok=True)


def verify(path: Path) -> dict:
    """Перевірка відновлення: файл відкривається, цілісність гаразд, таблиці на місці."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    finally:
        con.close()
    return {"file": path.name, "integrity": ok, "counts": counts}
