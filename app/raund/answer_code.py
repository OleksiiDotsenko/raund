"""Код відповідей (частина 2, 5.4): R1.<урок>.<код учня латиницею>.<мить>.<відповіді>.<підпис>.

Мить — коли код складено, за годинником пристрою (той самий відлік, що й у номерів відповідей): якщо з пристрою
пізніше надійшла новіша відповідь, код її не затирає. У коді лише відповіді, яких сервер ще не підтвердив.
Відповіді — короткий запис за завданнями в порядку спроби, закодований base32;
підпис — HMAC-SHA256 ключем спроби, перші 8 байтів. Ключ учень отримує разом із завданнями,
тож скласти дійсний код може лише той, хто їх отримав, і лише від власного імені.
Пояснення й тексти, довші за 40 знаків, у код не входять. Той самий запис робить сторінка учня
(static/student/code.js) — формати мусять збігатися.
"""

import base64
import hashlib
import hmac
import re

from .config import CODE_MAX, LONG_TEXT
from .tasks import PART_TYPES, n_parts, one_field, part_kind

B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
CODE_RE = re.compile(r"R1\.[0-9A-Z]{1,8}\.[0-9A-Z]{1,12}\.[0-9A-Z]{1,11}\.[A-Z2-7]*\.[A-Z2-7]{13}")


class CodeError(ValueError):
    pass


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("|", "\\|").replace("~", "\\~")


def _split(s: str, sep: str) -> list[str]:
    out, cur, i = [], [], 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            cur.append(s[i + 1])
            i += 2
            continue
        if ch == sep:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def _b36(n: int) -> str:
    if n == 0:
        return "0"
    s = ""
    while n:
        n, r = divmod(n, 36)
        s = B36[r] + s
    return s


def _short(text: str) -> str:
    return "" if len(text) > LONG_TEXT else _esc(text)


def serialize(insts: list[dict], answers: dict) -> str:
    segs = []
    for inst in insts:
        t = inst["def"]
        a = answers.get(inst["id"])
        ty = t["type"]
        if a is None:
            segs.append("")
        elif ty == "single":
            segs.append(B36[a])
        elif ty == "multi":
            segs.append("".join(B36[x] for x in sorted(a)))
        elif ty in ("match", "order"):
            segs.append("".join("_" if x is None else B36[x] for x in a))
        elif ty == "input":
            segs.append(_short(a))
        elif one_field(t):
            segs.append("")
        else:
            parts = t.get("parts") or []
            segs.append("~".join("" if part_kind(t, p, i) == "explain" or i >= len(a) else _short(a[i])
                                 for i, p in enumerate(parts)))
    return "|".join(segs)


def deserialize(insts: list[dict], text: str) -> dict:
    segs = text.split("|") if "\\" not in text else _split_top(text)
    out = {}
    for inst, seg in zip(insts, segs):
        t = inst["def"]
        ty = t["type"]
        if seg == "" and ty not in PART_TYPES:
            continue
        try:
            if ty == "single":
                out[inst["id"]] = B36.index(seg)
            elif ty == "multi":
                out[inst["id"]] = sorted(B36.index(ch) for ch in seg)
            elif ty in ("match", "order"):
                out[inst["id"]] = [None if ch == "_" else B36.index(ch) for ch in seg]
            elif ty == "input":
                out[inst["id"]] = _split(seg, "\x00")[0]
            elif not one_field(t):
                vals = _split(seg, "~")
                vals = (vals + [""] * n_parts(inst))[:n_parts(inst)]
                if any(v.strip() for v in vals):
                    out[inst["id"]] = vals
        except ValueError:
            raise CodeError("код пошкоджено") from None
    return out


def _split_top(text: str) -> list[str]:
    """Розбити за «|», не розкриваючи екранування всередині частин (його розкриє _split)."""
    segs, cur, i = [], [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            cur.append(text[i:i + 2])
            i += 2
            continue
        if ch == "|":
            segs.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    segs.append("".join(cur))
    return segs


def _b32(b: bytes) -> str:
    return base64.b32encode(b).decode().rstrip("=")


def _unb32(s: str) -> bytes:
    try:
        return base64.b32decode(s + "=" * (-len(s) % 8))
    except Exception:
        raise CodeError("код пошкоджено") from None


def sign(mac_key: str, body: str) -> str:
    return _b32(hmac.new(bytes.fromhex(mac_key), body.encode(), hashlib.sha256).digest()[:8])


def encode(lesson_id: int, code_lat: str, insts: list[dict], answers: dict, mac_key: str, gen: int = 1) -> str:
    payload = _b32(serialize(insts, answers).encode())
    body = f"R1.{_b36(lesson_id)}.{code_lat}.{_b36(int(gen))}.{payload}"
    out = f"{body}.{sign(mac_key, body)}"
    return out


def parse(code: str) -> dict:
    code = code.strip()
    if not CODE_RE.fullmatch(code) or len(code) > CODE_MAX + 100:
        raise CodeError("це не код відповідей")
    _, lid, who, gen, payload, sig = code.split(".")
    return {"lesson_id": int(lid, 36), "code_lat": who, "gen": int(gen, 36), "payload": payload, "sig": sig,
            "body": f"R1.{lid}.{who}.{gen}.{payload}"}


def verify(parsed: dict, mac_key: str) -> bool:
    return hmac.compare_digest(sign(mac_key, parsed["body"]), parsed["sig"])


def answers_of(parsed: dict, insts: list[dict]) -> dict:
    try:
        text = _unb32(parsed["payload"]).decode()
    except UnicodeDecodeError:
        raise CodeError("код пошкоджено") from None
    return deserialize(insts, text)


def extract(text: str) -> list[str]:
    """Знайти коди в тексті чату (так само робить браузер учителя)."""
    seen = []
    for m in CODE_RE.finditer(text or ""):
        if m.group(0) not in seen:
            seen.append(m.group(0))
    return seen
