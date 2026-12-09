"""Шляхи й сталі параметри. Усе, що можна змінити без програміста, — тут або в параметрах класу й уроку."""

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("RAUND_DATA", APP_DIR / "data"))
DB_PATH = Path(os.environ.get("RAUND_DB", DATA_DIR / "raund.db"))
BACKUP_DIR = Path(os.environ.get("RAUND_BACKUPS", DATA_DIR / "backups"))
TOPICS_DIR = Path(os.environ.get("RAUND_TOPICS", APP_DIR / "topics"))
STATIC_DIR = APP_DIR / "static"

# Режим: local — на своєму комп'ютері (типово); server — в інтернеті за зворотним проксі з HTTPS.
# У режимі server: власника створює лише команда, файли cookie мають позначку Secure,
# приймаються лише запити до адреси RAUND_PUBLIC_URL, посилання й QR-код ведуть на неї.
SERVER = os.environ.get("RAUND_ENV", "local").strip().lower() == "server"
PUBLIC_URL = os.environ.get("RAUND_PUBLIC_URL", "").strip().rstrip("/")     # https://raund.example.ua
TZ_NAME = os.environ.get("RAUND_TZ", "Europe/Kyiv")                          # дати уроків і копій — за цим часом

CHECK_GRACE_SEC = 60          # Ф-56: відповіді, що чекали зв'язку, приймаються ще 60 секунд
DEVICE_SILENT_SEC = 30        # Ф-05: після 30 секунд мовчання код може перейти на інший пристрій
ALLOW_SEC = 600               # «Пустити»: скільки діє дозвіл увійти з іншого пристрою
TOUCH_SEC = 10                # як часто записувати, що пристрій на зв'язку
STUDENT_PER_MIN = 300         # запитів одного пристрою учня за хвилину
JOIN_HOST_FAILS = 120         # невдалі входи з однієї адреси за хвилину (клас сидить за однією адресою)
MAKEUP_DAYS = 7               # 3.3: вікно доперевірки — не довше семи днів
SESSION_DAYS = 14             # сеанс учителя
JOIN_FAILS_PER_MIN = 5        # 8.2: невдалі входи на пристрій і на код учня
LOGIN_FAILS = 5               # 8.2: затримка після п'яти невдалих спроб (логін разом з адресою)
LOGIN_HOST_FAILS = 30         # невдалі входи вчителя з однієї адреси за п'ять хвилин
LOGIN_ALL_FAILS = 100         # невдалі входи під один логін звідусіль за п'ять хвилин
PASSWORD_MIN = 10             # довжина нового пароля
LOOKUP_FAILS = 60             # невідомі коди уроку з однієї адреси за хвилину
SSE_PER_DEVICE = 4            # відкритих потоків подій на пристрій учня
SSE_PER_LESSON = 200          # … на урок
SSE_PER_TEACHER = 12          # … на вчителя
BACKUP_KEEP_HOURS = 48        # 10.4: останні дві доби — усі копії, далі 14 денних і 8 тижневих
BACKUP_KEEP_DAILY = 14
BACKUP_KEEP_WEEKLY = 8
NIGHTLY_BACKUP_HOUR = 3       # щоночі о 03:xx за київським часом
STUDENT_BODY_LIMIT = 64 * 1024
TEACHER_BODY_LIMIT = 512 * 1024
TOPIC_SIZE_LIMIT = 200 * 1024
LONG_TEXT = 40                # 5.4: довші тексти в код відповідей не входять
SCREEN_MIN_GROUP = 5          # екран для класу показує поступ класу лише від п'яти рішень
CODE_MAX = 500                # код відповідей: сторінка вкорочує його сама, прибираючи найдовші тексти

DEFAULT_CLASS_PARAMS = {
    "staircase": False,   # М-11: правило «сходинки» вимкнено (питання 1)
    "default_base": 1,    # М-12: база, якщо взяти нізвідки
}
DEFAULT_LESSON_PARAMS = {
    "check_minutes": 8,   # М-10: 7–10 хвилин; типово — з теми
    "honor_lo": 15,       # Ф-73 (етап 2)
    "honor_hi": 25,
    "makeup_days": MAKEUP_DAYS,
}
