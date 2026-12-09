"""Вхід учителя й обмеження частоти (частина 2, 8.2)."""

import hashlib
import hmac
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher()          # Argon2id із типовими параметрами бібліотеки
_DUMMY = _ph.hash("немає такого логіна")      # невідомий логін перевіряється так само довго, як відомий
MAX_KEYS = 5000                 # скільки ключів обмежувач тримає в пам'яті


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def check_password(stored: str, pw: str) -> bool:
    try:
        return _ph.verify(stored, pw)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def check_unknown(pw: str) -> bool:
    check_password(_DUMMY, pw)
    return False


def device_mark(secret: str, teacher: dict) -> str:
    """Позначка «з цього пристрою вже входили»: чужі невдалі спроби не замикають учителеві вхід."""
    msg = f"{teacher['id']}:{teacher['pass_hash']}".encode()
    return f"{teacher['id']}.{hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:40]}"


class Limiter:
    """Ковзне вікно: не більше `limit` подій за `window` секунд для одного ключа."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)

    def _trim(self, key, now):
        q = self.hits[key]
        while q and q[0] <= now - self.window:
            q.popleft()
        return q

    def blocked(self, *keys) -> bool:
        now = time.monotonic()
        return any(k[:120] in self.hits and len(self._trim(k[:120], now)) >= self.limit for k in keys if k)

    def hit(self, *keys):
        now = time.monotonic()
        if len(self.hits) > MAX_KEYS:
            for k in [k for k, q in self.hits.items() if not q or q[-1] <= now - self.window]:
                del self.hits[k]
            if len(self.hits) > 4 * MAX_KEYS:        # пам'ять малого сервера важливіша за точну лічбу
                self.hits.clear()
        for k in keys:
            if k:
                self._trim(k[:120], now).append(now)

    def clear(self, *keys):
        for k in keys:
            self.hits.pop(k[:120], None)
