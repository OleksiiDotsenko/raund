"""Рушій балів (частина 2, розділ 7) — чисті функції, покриті тестами з таблиці частини 1."""

from typing import Optional


def pts(base: int, level: Optional[int]) -> Optional[int]:
    """Бал за поступ (М-13). Дослівно повторює pts із «Раунду»."""
    if level is None:
        return None
    if level == 3:
        return 30
    d = level - base
    if d < 0:
        return 0
    if d == 0:
        return 10
    if d == 1:
        return 20
    return 30


def pts_note(base: int, level: Optional[int]) -> str:
    """Пояснення балу для вчителя (Ф-70, принцип 6)."""
    if level is None:
        return "немає результату — у середнє не входить"
    p = pts(base, level)
    if level == 3:
        return f"рівень 3 — завжди 30 (база {base})"
    d = level - base
    if d < 0:
        return f"нижче бази: {level} < {base} — 0"
    if d == 0:
        return f"той самий рівень {level} — 10"
    if d == 1:
        return f"на рівень вище: {base} → {level} — 20"
    return f"на {d} рівні вище: {base} → {level} — {p}"


def team_score(points: list[Optional[int]]) -> Optional[float]:
    """Бал команди — середнє балів учасників, які мають результат (М-14). Етап 2."""
    vals = [p for p in points if p is not None]
    return sum(vals) / len(vals) if vals else None


def honor(score: Optional[float], counted: int, lo: float = 15, hi: float = 25) -> Optional[int]:
    """Відзнака: 2 — від hi, 1 — від lo, 0 — немає; None — не показується (менше двох учасників)."""
    if score is None or counted < 2:
        return None
    if score >= hi:
        return 2
    if score >= lo:
        return 1
    return 0


def level_from_parts(by_level: dict[int, list[Optional[int]]], staircase: bool = False):
    """Досягнутий рівень (6.4, М-11).

    by_level: рівень → результати частин його завдань (1 — виконано, 0 — ні, None — чекає вчителя).
    Повертає (рівень, рівні_що_чекають): рівень рахується так, ніби частини, що чекають, не виконано;
    рівні_що_чекають — ті, що стануть виконаними, якщо вчитель зарахує частини, які чекають.
    """
    def done(k):
        parts = by_level.get(k) or []
        return bool(parts) and all(p == 1 for p in parts)

    def maybe(k):
        parts = by_level.get(k) or []
        return bool(parts) and all(p in (1, None) for p in parts) and any(p is None for p in parts)

    achieved = 0
    for k in (1, 2, 3):
        if done(k) and (not staircase or all(done(j) for j in range(1, k))):
            achieved = k
    if not staircase:
        waiting = [k for k in (1, 2, 3) if k > achieved and maybe(k)]
    else:                      # рівень чекає й тоді, коли виконаний, але нижчий ще не вирішено
        waiting = [k for k in (1, 2, 3)
                   if k > achieved and (done(k) or maybe(k))
                   and all(done(j) or maybe(j) for j in range(1, k))
                   and any(maybe(j) for j in range(1, k + 1))]
    return achieved, waiting


def lowest_unmet(by_level_crit: dict[int, list[tuple[Optional[int], str]]]):
    """Найнижчий рівень, де є невиконана частина, і її ознаки (6.4, п. 5; М-18)."""
    for k in (1, 2, 3):
        missed = [crit for r, crit in by_level_crit.get(k, []) if r == 0]
        if missed:
            seen = []
            for c in missed:
                if c not in seen:
                    seen.append(c)
            return k, seen
    return None, []


def resolve_base(last=None, retake=None, entry=None, prev_topic=None, default: int = 1):
    """База (розділ 7, М-12). Кожен аргумент — (рівень, підпис) або None.

    last — рівень перевірки останнього уроку теми; retake — повторна спроба після нього;
    entry — вхідна перевірка теми; prev_topic — найкращий рівень попередньої теми.
    Повертає (база, пояснення).
    """
    if last is not None:
        if retake is not None:
            b = max(last[0], retake[0])
            return b, f"{last[1]}: {last[0]}; повторна {retake[1]}: {retake[0]} → кращий {b}"
        return last[0], f"{last[1]}: {last[0]}"
    have = [x for x in (entry, prev_topic) if x is not None]
    if have:
        b = max(x[0] for x in have)
        note = "; ".join(f"{x[1]}: {x[0]}" for x in have)
        return b, (note + f" → більший {b}") if len(have) > 1 else note
    return default, f"попередніх результатів немає — база {default}"
