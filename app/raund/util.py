"""Дрібні спільні речі: коди, час, ключі."""

import hashlib
import json
import re
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import TZ_NAME

try:
    TZ = ZoneInfo(TZ_NAME)
except (ZoneInfoNotFoundError, ValueError):      # немає бази часових поясів — лишається годинник системи
    TZ = None

# Літери, однакові в кирилиці й латиниці (Ф-02). Зберігаємо кириличний запис.
LAT2CYR = {"A": "А", "B": "В", "E": "Е", "K": "К", "M": "М", "H": "Н", "O": "О",
           "P": "Р", "C": "С", "T": "Т", "X": "Х", "I": "І"}
CYR2LAT = {v: k for k, v in LAT2CYR.items()}
CODE_LETTERS = "".join(LAT2CYR.values())
JOIN_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"   # без 0, 1, I, L, O

LEVEL_NAMES = {0: "початковий", 1: "середній", 2: "достатній", 3: "високий"}   # М-16


def now() -> float:
    return time.time()


def local(ts: float | None = None) -> datetime:
    """Дата й час у поясі школи, хоч би де стояв сервер."""
    return datetime.fromtimestamp(time.time() if ts is None else ts, TZ)


def norm_code(s: str) -> str:
    """Код учня: кирилиця й латиниця та регістр не розрізняються (словник)."""
    s = re.sub(r"[\s\-_.]", "", str(s or "")).upper()
    return "".join(LAT2CYR.get(ch, ch) for ch in s)


def code_to_lat(code: str) -> str:
    return "".join(CYR2LAT.get(ch, ch) for ch in code)


def norm_join(s: str) -> str:
    s = re.sub(r"[\s\-]", "", str(s or "")).upper()
    return "".join(CYR2LAT.get(ch, ch) for ch in s)


def new_join_code() -> str:
    return "".join(secrets.choice(JOIN_ALPHABET) for _ in range(6))


def token() -> str:
    return secrets.token_urlsafe(32)


def h(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def jdump(x) -> str:
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def jload(s, default=None):
    if s is None or s == "":
        return default
    return json.loads(s)


def day(ts: float | None) -> str:
    return local(ts).strftime("%Y-%m-%d") if ts else ""


def short_day(ts: float | None) -> str:
    return local(ts).strftime("%d.%m") if ts else ""


def school_year_end(year_label: str) -> str:
    """«2026/27» → 2027-08-31 (Ф-117: до кінця навчального року)."""
    m = re.match(r"\s*(\d{4})", year_label or "")
    y = int(m.group(1)) + 1 if m else local().year + 1
    return f"{y}-08-31"


class ApiError(Exception):
    """Помилка для відповіді JSON: {"error": {"code", "message"}} (частина 2, розділ 5)."""

    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}
