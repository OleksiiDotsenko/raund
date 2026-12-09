#!/usr/bin/env python3
"""Проба навантаження «Раунду» (Н-01, Н-03, Н-04): N віртуальних учнів заходять, тримають потік подій і відповідають.

    python3 load.py https://raund.example.ua КОД_УРОКУ --n 40

Створіть для проби окремий клас на N кодів (А01…), відкрийте урок, запустіть цю команду, а коли «увійшло N» —
відкрийте перевірку на пульті. Після проби клас видаліть. Лише стандартна бібліотека Python.
"""

import argparse
import json
import random
import ssl
import statistics
import threading
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

lat, errs, joined_at, tasks_at = [], [], [], []
lock = threading.Lock()


def student(url, join, k, stop, spread, pause):
    code = f"А{k:02d}"
    jar = CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),
                                     urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    rng = random.Random(k)

    def call(method, path, body=None, timeout=15):
        t0 = time.time()
        req = urllib.request.Request(url + path, method=method, headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with op.open(req, timeout=timeout) as r:
                data = json.loads(r.read() or b"null")
            with lock:
                lat.append(time.time() - t0)
            return data
        except (urllib.error.URLError, OSError, ValueError) as e:
            with lock:
                errs.append(f"{code} {method} {path.split('/')[-1]}: {getattr(e, 'code', '') or type(e).__name__}")
            return None

    wake = threading.Event()

    def stream():
        while not stop.is_set():
            try:
                with op.open(urllib.request.Request(f"{url}/api/s/{join}/events"), timeout=40) as r:
                    for line in r:
                        if line.startswith(b"event: lesson.state"):
                            wake.set()
                        if stop.is_set():
                            return
            except (urllib.error.URLError, OSError):
                time.sleep(1 + rng.random())

    time.sleep(rng.random() * spread)
    t0 = time.time()
    call("GET", f"/api/s/{join}/info")
    if not call("POST", f"/api/s/{join}/join", {"code": code}):
        return
    call("GET", f"/api/s/{join}/state")
    with lock:
        joined_at.append(time.time() - t0)
    threading.Thread(target=stream, daemon=True).start()
    st = None
    while not stop.is_set():
        wake.wait(5)
        wake.clear()
        st = call("GET", f"/api/s/{join}/state")
        if st and (st.get("check") or st.get("attempt")):
            break
    if not st or not st.get("check"):
        return
    with lock:
        tasks_at.append(time.time())
    for i, t in enumerate(st["check"]["tasks"], 1):
        time.sleep(pause * (0.5 + rng.random()))
        kind = t["type"]
        a = (rng.randrange(len(t["options"])) if kind == "single" else [0] if kind == "multi"
             else list(range(len(t["options"]))) if kind == "order" else [0] * len(t["left"]) if kind == "match"
             else "проба" if kind == "input" else ["1"] * len(t["parts"]))
        call("PUT", f"/api/s/{join}/answer", {"task": t["id"], "answer": a, "seq": i})
        if rng.random() < 0.5:
            call("POST", f"/api/s/{join}/ping", {})
    call("POST", f"/api/s/{join}/submit", {"idem": f"load-{k}"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("join")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--spread", type=float, default=20, help="за скільки секунд входять усі")
    ap.add_argument("--pause", type=float, default=3, help="середня пауза між відповідями, с")
    ap.add_argument("--wait", type=float, default=180, help="найдовше чекати, с")
    a = ap.parse_args()
    stop = threading.Event()
    ths = [threading.Thread(target=student, args=(a.url.rstrip("/"), a.join.upper(), k, stop, a.spread, a.pause), daemon=True)
           for k in range(1, a.n + 1)]
    for t in ths:
        t.start()
    end = time.time() + a.wait
    for t in ths:
        t.join(max(0.1, end - time.time()))
    stop.set()
    print(f"учнів {a.n}: увійшло {len(joined_at)}, дістали завдання {len(tasks_at)}, запитів {len(lat)}, помилок {len(errs)}")
    if joined_at:
        print(f"вхід (три запити): медіана {statistics.median(joined_at) * 1000:.0f} мс, найдовше {max(joined_at) * 1000:.0f} мс")
    if len(lat) > 20:
        q = sorted(lat)
        print(f"запит: медіана {q[len(q) // 2] * 1000:.0f} мс, 95 % до {q[int(len(q) * 0.95)] * 1000:.0f} мс, найдовше {q[-1] * 1000:.0f} мс")
    if len(tasks_at) > 1:
        print(f"завдання дійшли до всіх за {max(tasks_at) - min(tasks_at):.1f} с")
    for e in errs[:8]:
        print("  ", e)


if __name__ == "__main__":
    main()
