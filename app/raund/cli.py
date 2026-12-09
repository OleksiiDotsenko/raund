"""Команди для сервера: python -m raund.cli <команда>.

create-owner ЛОГІН  — обліковий запис власника (на сервері; локально — сторінка першого запуску)
passwd ЛОГІН        — новий пароль; усі відкриті сеанси закриваються
status              — версія, база, копії
backup              — копія бази зараз          verify-backup [файл] — перевірка відновлення
restore ФАЙЛ        — повернути базу з копії (сервер має бути зупинено)
sim                 — віртуальні учні для пульта (див. raund/sim.py)
"""

import getpass
import shutil
import sys
from pathlib import Path

from . import __version__
from . import backup as B
from .config import BACKUP_DIR, DB_PATH, PASSWORD_MIN, SERVER
from .db import DB, val
from .util import ApiError, local


def ask_password() -> str:
    pw = getpass.getpass(f"Пароль (від {PASSWORD_MIN} знаків): ")
    if pw != getpass.getpass("Ще раз: "):
        sys.exit("Паролі не збігаються")
    if len(pw) < PASSWORD_MIN:
        sys.exit(f"Пароль коротший за {PASSWORD_MIN} знаків")
    return pw


def with_db(fn):
    db = DB(DB_PATH)
    try:
        return db.sync(fn)
    except ApiError as e:
        sys.exit(e.message)
    finally:
        db.close()


def find_backup(arg: str) -> Path:
    """Повний шлях або лише назва файла в теці копій."""
    p = Path(arg)
    return p if p.exists() else BACKUP_DIR / p.name


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv.pop(0) if argv else "help"
    if cmd == "create-owner":
        from . import accounts
        login = (argv[0] if argv else input("Логін: ")).strip().lower()
        pw = ask_password()
        tid = with_db(lambda c: accounts.create(c, login, pw))
        print("Створено власника", login, "#", tid)
    elif cmd == "passwd":
        from . import accounts
        login = (argv[0] if argv else input("Логін: ")).strip().lower()
        pw = ask_password()
        n = with_db(lambda c: accounts.set_password(c, login, pw))
        print(f"Пароль змінено, закрито сеансів: {n}")
    elif cmd == "status":
        def go(c):
            return {k: val(c, f"SELECT COUNT(*) FROM {k}") for k in ("teacher", "class", "student", "lesson", "attempt")}
        n = with_db(go)
        items = B.listing(BACKUP_DIR)
        print(f"Версія {__version__} · режим {'сервер' if SERVER else 'локальний'} · база {DB_PATH.stat().st_size // 1024} КБ")
        print(f"учителів {n['teacher']}, класів {n['class']}, кодів {n['student']}, уроків {n['lesson']}, спроб {n['attempt']}")
        print("остання копія:", local(items[0]["at"]).strftime("%d.%m.%Y %H:%M") if items else "ще немає",
              f"(усього {len(items)})")
    elif cmd == "backup":
        print("Копія:", with_db(lambda c: B.make(c, BACKUP_DIR, "команда")))
    elif cmd == "verify-backup":
        items = B.listing(BACKUP_DIR)
        path = find_backup(argv[0]) if argv else (BACKUP_DIR / items[0]["name"] if items else None)
        if not path or not path.exists():
            sys.exit("Копій немає")
        print(B.verify(path))
    elif cmd == "restore":
        if not argv:
            sys.exit("Вкажіть файл копії")
        src = find_backup(argv[0])
        if not src.exists():
            sys.exit("Немає такого файла")
        info = B.verify(src)
        if not info["integrity"]:
            sys.exit("Копію пошкоджено — не відновлюю")
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DB_PATH.with_suffix(".restore")
        shutil.copyfile(src, tmp)                # спершу відкласти копію: ротація могла б її прибрати
        tmp.chmod(0o600)
        if DB_PATH.exists():                     # теперішню базу зберігаємо цілком, разом із журналом WAL
            with_db(lambda c: B.make(c, BACKUP_DIR, "перед відновленням"))
        for suffix in ("-wal", "-shm"):
            Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
        tmp.replace(DB_PATH)
        print("Відновлено з", src.name, info["counts"])
    elif cmd == "sim":
        from .sim import main as sim_main
        sim_main(argv)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
