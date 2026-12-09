"""Вузол подій (частина 2, 3.1): три канали — учень, учитель, екран. Кожна подія має номер;
після розриву сторінка надсилає номер останньої отриманої, і сервер досилає пропущене
або каже взяти знімок. Раз на 15 секунд — порожня подія, щоб проксі не закрив з'єднання."""

import asyncio
import json
import time
from collections import deque

BUFFER = 300
PING_SEC = 15


class Sub:
    __slots__ = ("lesson_id", "kind", "student_id", "owner", "queue", "lost")

    def __init__(self, lesson_id, kind, student_id=None, owner=None):
        self.lesson_id = lesson_id
        self.kind = kind                # teacher | student | screen
        self.student_id = student_id
        self.owner = owner              # пристрій учня або номер учителя — для обмеження кількості потоків
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.lost = False               # черга переповнилась: сторінка має взяти знімок

    def wants(self, to) -> bool:
        if to == "all":
            return True
        if to == "teacher":
            return self.kind == "teacher"
        if to == "students":
            return self.kind in ("student", "teacher")
        if isinstance(to, tuple) and to[0] == "student":
            return self.kind == "student" and self.student_id == to[1]
        return False


class Hub:
    def __init__(self):
        self.subs: dict[int, set[Sub]] = {}
        self.buf: dict[int, deque] = {}
        self.seq: dict[int, int] = {}
        self.beats: dict[int, float] = {}
        self.knocks: dict[tuple[int, int], float] = {}      # (урок, учень) → коли просився з іншого пристрою
        self.loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop):
        self.loop = loop

    def subscribe(self, sub: Sub):
        self.subs.setdefault(sub.lesson_id, set()).add(sub)

    def unsubscribe(self, sub: Sub):
        s = self.subs.get(sub.lesson_id)
        if s:
            s.discard(sub)
            if not s:
                del self.subs[sub.lesson_id]

    def online(self, lesson_id) -> set[int]:
        return {s.student_id for s in self.subs.get(lesson_id, ()) if s.kind == "student"}

    def count(self, lesson_id, kind, owner=None) -> int:
        return sum(1 for s in self.subs.get(lesson_id, ()) if s.kind == kind and (owner is None or s.owner == owner))

    def knock(self, lesson_id: int, student_id: int):
        if len(self.knocks) > 500:
            old = time.time() - 600
            self.knocks = {k: t for k, t in self.knocks.items() if t > old}
        self.knocks[(lesson_id, student_id)] = time.time()

    def beat(self, device_id: int):
        """Сторінка учня на екрані: код тримає цей пристрій, навіть якщо учень лише думає (Ф-05)."""
        if len(self.beats) > 2000:
            old = time.time() - 600
            self.beats = {k: t for k, t in self.beats.items() if t > old}
        self.beats[device_id] = time.time()

    def publish(self, lesson_id: int, etype: str, data: dict, to="all"):
        """Можна кликати з будь-якого потоку: подія потрапляє в цикл подій сервера."""
        if self.loop and self.loop.is_running():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is self.loop:
                self._publish(lesson_id, etype, data, to)
            else:
                self.loop.call_soon_threadsafe(self._publish, lesson_id, etype, data, to)

    def _publish(self, lesson_id, etype, data, to):
        n = self.seq.get(lesson_id, 0) + 1
        self.seq[lesson_id] = n
        ev = {"id": n, "type": etype, "data": data, "to": to}
        self.buf.setdefault(lesson_id, deque(maxlen=BUFFER)).append(ev)
        for sub in list(self.subs.get(lesson_id, ())):
            if sub.wants(to):
                try:
                    sub.queue.put_nowait(ev)
                except asyncio.QueueFull:
                    sub.lost = True      # повільний клієнт візьме знімок

    def missed(self, sub: Sub, last_id: int | None):
        """Пропущені події або None, якщо треба взяти знімок."""
        if last_id is None:
            return []
        buf = self.buf.get(sub.lesson_id) or deque()
        cur = self.seq.get(sub.lesson_id, 0)
        if last_id > cur:
            return None                  # сервер перезапускався — лічба почалася знову
        if buf and last_id < buf[0]["id"] - 1:
            return None
        return [ev for ev in buf if ev["id"] > last_id and sub.wants(ev["to"])]


def sse(ev: dict) -> str:
    return f"id: {ev['id']}\nevent: {ev['type']}\ndata: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"


async def stream(request, hub: Hub, sub: Sub, last_id: int | None, on_close=None, alive=None):
    """alive — чи чинний ще сеанс: вихід учителя чи зміна пристрою учня закриває й потік."""
    hub.subscribe(sub)
    try:
        yield "retry: 2000\n\n"
        missed = hub.missed(sub, last_id)
        if missed is None:
            yield sse({"id": hub.seq.get(sub.lesson_id, 0), "type": "resync", "data": {}})
        else:
            for ev in missed:
                yield sse(ev)
        while True:
            try:
                ev = await asyncio.wait_for(sub.queue.get(), timeout=PING_SEC)
            except asyncio.TimeoutError:
                if await request.is_disconnected() or (alive and not await alive()):
                    break
                yield "event: ping\ndata: {}\n\n"          # іменована: сторінка бачить, що потік живий
                continue
            if sub.lost:
                sub.lost = False
                while not sub.queue.empty():
                    sub.queue.get_nowait()
                yield sse({"id": hub.seq.get(sub.lesson_id, 0), "type": "resync", "data": {}})
                continue
            yield sse(ev)
    finally:
        hub.unsubscribe(sub)
        if on_close:
            on_close()
