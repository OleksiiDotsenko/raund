"""Облікові записи вчителя: створення, пароль, сеанси. Спільне для сторінок і команд сервера."""

from . import auth
from . import lessons as L
from . import topics as TP
from .config import PASSWORD_MIN, TOPICS_DIR
from .db import row, tx, val
from .util import ApiError, now


def check_new(login: str, pw: str) -> str:
    login = str(login).strip().lower()
    if not (3 <= len(login) <= 40) or not PASSWORD_MIN <= len(str(pw)) <= 200:
        raise ApiError(400, "validation", f"Логін — від 3 знаків, пароль — від {PASSWORD_MIN}")
    return login


def create(c, login: str, pw: str, role: str = "owner") -> int:
    """Новий обліковий запис із сімома темами «Раунду» (10.3)."""
    login = check_new(login, pw)
    if val(c, "SELECT 1 FROM teacher WHERE login=?", login):
        raise ApiError(409, "validation", "Такий логін уже є")
    with tx(c):
        tid = c.execute("INSERT INTO teacher(login, pass_hash, role, created_at) VALUES (?,?,?,?)",
                        (login, auth.hash_password(str(pw)), role, now())).lastrowid
    for pack in TP.load_dir(TOPICS_DIR):
        with tx(c):
            L.save_topic(c, tid, pack, pack.get("origin", ""))
    return tid


def set_password(c, login: str, pw: str) -> int:
    """Новий пароль; усі відкриті сеанси закриваються. Повертає кількість закритих сеансів."""
    login = check_new(login, pw)
    t = row(c, "SELECT * FROM teacher WHERE login=?", login)
    if not t:
        raise ApiError(404, "not_found", "Такого логіна немає")
    with tx(c):
        c.execute("UPDATE teacher SET pass_hash=? WHERE id=?", (auth.hash_password(str(pw)), t["id"]))
        n = c.execute("DELETE FROM tsession WHERE teacher_id=?", (t["id"],)).rowcount
        L.audit(c, "cli", "teacher.password", None, login=login, sessions=n)
    return n
