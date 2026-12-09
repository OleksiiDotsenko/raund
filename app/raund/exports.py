"""Вивантаження: файл для заміру (5.5, Ф-104), таблиця «код × ознака», зведення за темою (Ф-75),
усі дані класу одним файлом (Ф-116), картки кодів для друку (Ф-03)."""

import html

from . import lessons as L
from . import scoring
from . import tasks as T
from . import topics as TP
from .db import row, rows
from .util import LEVEL_NAMES, day, jload, short_day

MEASURE_COLS = ["клас", "тема", "умова", "дата", "код", "команда", "базовий", "досягнутий", "бали", "бал_команди",
                "роль_р1", "роль_р2", "пояснював", "взаємооцінка", "перевірка_с", "джерело"]


def _cell(x) -> str:
    x = "" if x is None else str(x)
    if x[:1] in ("=", "+", "-", "@", "\t", "\r") and not x.lstrip("+-").replace(",", "").replace(".", "").isdigit():
        x = "'" + x                    # Excel не має прийняти текст за формулу
    return '"' + x.replace('"', '""') + '"' if any(ch in x for ch in ';"\n') else x


def to_csv(table: list[list]) -> str:
    return "\n".join(";".join(_cell(x) for x in r) for r in table)


def measure_rows(c, lesson) -> list[list]:
    pack = L.lesson_pack(c, lesson)
    cls = row(c, "SELECT * FROM class WHERE id=?", lesson["class_id"])
    cond = L.CONDITIONS[lesson["condition"]]
    date = day(lesson["opened_at"] or lesson["created_at"])
    out = [MEASURE_COLS]
    q = ("SELECT s.code, a.* FROM student s LEFT JOIN attempt a ON a.student_id=s.id AND a.lesson_id=?"
         " LEFT JOIN presence p ON p.student_id=s.id AND p.lesson_id=? WHERE s.class_id=?"
         " AND ((a.id IS NOT NULL AND a.voided=0) OR (a.id IS NULL AND p.joined_at IS NOT NULL"
         " AND COALESCE(p.marked,'')<>'absent')) ORDER BY s.code")
    for r in rows(c, q, lesson["id"], lesson["id"], lesson["class_id"]):
        has = r["id"] is not None
        base = r["base_level"] if has else None
        level = r["level"] if has else None
        pts = scoring.pts(base, level) if has and level is not None and r["kind"] not in ("entry", "retake") else None
        dur = L.attempt_brief(r)["duration"] if has else None
        out.append([cls["label"], pack.get("title"), cond, date, r["code"], "", "" if base is None else base,
                    "" if level is None else level, "" if pts is None else pts, "", "", "", "", "",
                    "" if dur is None else dur, r["source"] if has else ""])
    return out


def criteria_rows(c, lesson) -> list[list]:
    pack = L.lesson_pack(c, lesson)
    ids = [cr["id"] for lv in pack.get("levels") or [] for cr in lv.get("criteria") or []]
    out = [["код"] + ids]
    for att in rows(c, "SELECT a.*, s.code FROM attempt a JOIN student s ON s.id=a.student_id WHERE a.lesson_id=?"
                       " AND a.voided=0 AND a.started_at IS NOT NULL ORDER BY s.code", lesson["id"]):
        ans = L.answers_of(c, att["id"])
        got: dict[str, list] = {}
        for inst in jload(att["tasks_json"], []):
            if inst["prev"]:
                continue
            for r, cid in zip(L._results(inst, att, ans.get(inst["id"])), T.part_criteria(inst)):
                got.setdefault(cid, []).append(r)
        line = [att["code"]]
        for cid in ids:
            v = got.get(cid)
            line.append("" if not v or any(x is None for x in v) else (1 if all(x == 1 for x in v) else 0))
        out.append(line)
    return out


def criteria_summary(c, lesson) -> list[dict]:
    """Ф-100 (етап 4, поки — простий підрахунок): які ознаки найчастіше лишилися невиконаними."""
    tab = criteria_rows(c, lesson)
    if len(tab) < 2:
        return []
    crit = TP.criterion_text(L.lesson_pack(c, lesson))
    out = []
    for j, cid in enumerate(tab[0][1:], 1):
        vals = [r[j] for r in tab[1:] if r[j] != ""]
        if vals:
            miss = sum(1 for v in vals if v == 0)
            out.append({"id": cid, "level": crit.get(cid, {}).get("level"), "text": crit.get(cid, {}).get("text", ""),
                        "missed": miss, "of": len(vals)})
    return sorted(out, key=lambda x: (-x["missed"], x["id"]))


def topic_progress(c, class_id, topic_id) -> dict:
    cls = row(c, "SELECT * FROM class WHERE id=?", class_id)
    top = row(c, "SELECT * FROM topic WHERE id=?", topic_id)
    pseudo = {"id": 0, "class_id": class_id, "topic_id": topic_id, "params_json": cls["params_json"]}
    lessons = rows(c, "SELECT * FROM lesson WHERE class_id=? AND topic_id=? AND published_at IS NOT NULL"
                      " ORDER BY COALESCE(opened_at, created_at)", class_id, topic_id)
    heads = [{"id": l["id"], "date": short_day(l["opened_at"] or l["created_at"]), "scenario": l["scenario"]}
             for l in lessons]
    out = []
    for s in rows(c, "SELECT * FROM student WHERE class_id=? AND active=1 ORDER BY code", class_id):
        levels = {}
        for a in rows(c, "SELECT lesson_id, level FROM attempt WHERE student_id=? AND topic_id=?", s["id"], topic_id):
            levels[a["lesson_id"]] = a["level"]
        base, note = L.base_for(c, pseudo, s["id"])
        best = row(c, "SELECT best_level FROM topic_progress WHERE student_id=? AND topic_id=?", s["id"], topic_id)
        b = best["best_level"] if best else None
        out.append({"code": s["code"], "base": base, "base_note": note,
                    "levels": [levels.get(h["id"]) for h in heads],
                    "best": b, "best_name": LEVEL_NAMES.get(b, "") if b is not None else ""})
    return {"class": cls["label"], "topic": top["title"], "lessons": heads, "rows": out}


def class_export(c, class_id) -> dict:
    cls = row(c, "SELECT id, label, year, params_json, retention_until, archived, created_at FROM class WHERE id=?",
              class_id)
    studs = rows(c, "SELECT id, code, active FROM student WHERE class_id=?", class_id)
    lessons = rows(c, "SELECT id, topic_id, topic_version, scenario, condition, status, phase, created_at, opened_at,"
                      " published_at, closed_at FROM lesson WHERE class_id=?", class_id)
    lids = [l["id"] for l in lessons] or [0]
    marks = ",".join("?" * len(lids))
    atts = rows(c, f"SELECT id, lesson_id, student_id, kind, status, base_level, base_note, auto_level, level,"
                   f" override_level, override_reason, points, source, started_at, submitted_at, tasks_json"
                   f" FROM attempt WHERE lesson_id IN ({marks})", *lids)
    aids = [a["id"] for a in atts] or [0]
    answers = rows(c, f"SELECT attempt_id, task_id, answer_json, offline_json, parts_json, seq, saved_at FROM answer"
                      f" WHERE attempt_id IN ({','.join('?' * len(aids))})", *aids)
    prog = rows(c, "SELECT tp.* FROM topic_progress tp JOIN student s ON s.id=tp.student_id WHERE s.class_id=?",
                class_id)
    return {"format": "raund.class-export/1", "class": cls, "students": studs, "lessons": lessons,
            "attempts": atts, "answers": answers, "topic_progress": prog}


def codes_page(label: str, year: str, codes: list[str], site: str) -> str:
    cards = "".join(
        f'<div class="card"><div class="k">Ваш код</div><div class="code">{html.escape(code)}</div>'
        f'<div class="k">Код уроку дає вчитель. Сайт:</div><div class="site">{html.escape(site.split("://", 1)[-1])}</div>'
        f'<div class="name">Ім\'я: </div><div class="cls">{html.escape(label)} · {html.escape(year)}</div></div>'
        for code in codes)
    return (f'<!doctype html><html lang="uk"><head><meta charset="utf-8"><title>Картки кодів · {html.escape(label)}'
            f'</title><link rel="stylesheet" href="/static/teacher/print.css"></head><body>'
            f'<p class="hint">Друк: ⌘P або Ctrl+P. Ім\'я вписуєте рукою — у платформу воно не потрапляє.</p>'
            f'<main class="cards">{cards}</main></body></html>')
