import json
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

from fastapi.testclient import TestClient  # noqa: E402

from raund.app import create_app  # noqa: E402
from raund.util import jload  # noqa: E402

PASSWORD = "test-password-1"     # тестовий пароль лише для тимчасової бази тестів
LOCAL = ("127.0.0.1", 50000)      # запит із цього самого комп'ютера


def make_app(tmp_path):
    return create_app(tmp_path / "t.db", backup_dir=tmp_path / "backups", background=False)


@pytest.fixture
def env(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app, client=LOCAL) as teacher:
        r = teacher.post("/api/t/setup", json={"login": "owner", "password": PASSWORD})
        assert r.status_code == 200, r.text
        yield app, teacher
    app.state.db.close()


def topic_id(teacher, slug):
    return next(t["id"] for t in teacher.get("/api/t/topics").json() if t["slug"] == slug)


def new_lesson(teacher, slug="py-demo", codes=6, scenario="check", condition="progress", label="8-А"):
    cid = teacher.post("/api/t/classes", json={"label": label, "year": "2026/27", "codes": codes}).json()["id"]
    lid = teacher.post("/api/t/lessons", json={"class_id": cid, "topic_id": topic_id(teacher, slug),
                                               "scenario": scenario, "condition": condition}).json()["id"]
    st = teacher.get(f"/api/t/lessons/{lid}").json()
    assert teacher.post(f"/api/t/lessons/{lid}/open", json={"rev": st["lesson"]["rev"]}).status_code == 200
    return cid, lid, teacher.get(f"/api/t/lessons/{lid}").json()["lesson"]["join_code"]


def student(app, join, code):
    c = TestClient(app)
    r = c.post(f"/api/s/{join}/join", json={"code": code})
    assert r.status_code == 200, r.text
    return c


def insts_of(app, lid, code):
    return app.state.db.sync(lambda c: jload(c.execute(
        "SELECT a.tasks_json FROM attempt a JOIN student s ON s.id=a.student_id WHERE a.lesson_id=? AND s.code=?",
        (lid, code)).fetchone()[0]))


def rev(teacher, lid):
    return teacher.get(f"/api/t/lessons/{lid}").json()["lesson"]["rev"]


__all__ = ["LOCAL", "make_app", "topic_id", "new_lesson", "student", "insts_of", "rev", "json"]
