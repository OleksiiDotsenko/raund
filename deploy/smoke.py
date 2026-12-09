#!/usr/bin/env python3
"""Перевірка «Раунду» після розміщення: сертифікат, заголовки, межі, захист. Лише безпечні запити.

    python3 smoke.py https://raund.example.ua

Працює з будь-якого комп'ютера, без сторонніх бібліотек. Код виходу 0 — усе гаразд.
"""

import http.client
import json
import socket
import ssl
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

bad = 0


def line(ok, what, note=""):
    global bad
    mark = "✓" if ok else "✗"
    if not ok:
        bad += 1
    print(f"{mark} {what}" + (f" — {note}" if note else ""))


def req(u, method="GET", path="/", headers=None, body=None, plain=False):
    if plain or u.scheme == "http":
        con = http.client.HTTPConnection(u.hostname, 80 if plain else (u.port or 80), timeout=15)
    else:
        con = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=15, context=ssl.create_default_context())
    con.request(method, path, body=body, headers={"User-Agent": "raund-smoke", **(headers or {})})
    r = con.getresponse()
    data = r.read()
    con.close()
    return r, data


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    u = urlsplit(sys.argv[1].rstrip("/"))
    print(f"== {u.scheme}://{u.netloc} ==")

    if u.scheme == "https":
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((u.hostname, u.port or 443), timeout=15) as s, \
                    ctx.wrap_socket(s, server_hostname=u.hostname) as t:
                exp = datetime.strptime(t.getpeercert()["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                days = (exp - datetime.now(timezone.utc)).days
                line(days > 10, "сертифікат дійсний", f"ще {days} дн., {t.version()}")
        except OSError as e:
            line(False, "сертифікат", str(e))
            sys.exit(1)
        try:
            r, _ = req(u, plain=True)
            line(r.status in (301, 302, 307, 308) and r.getheader("Location", "").startswith("https://"),
                 "http переводить на https", str(r.status))
        except OSError as e:
            line(True, "http закрито", type(e).__name__)
    else:
        print("· без https: перевіряю лише застосунок")

    r, data = req(u, path="/healthz")
    ok = r.status == 200 and json.loads(data).get("ok") is True
    line(ok, "/healthz відповідає", data.decode()[:80])
    if u.scheme == "https":
        line("last_backup" not in json.loads(data), "/healthz назовні не показує подробиць")

    r, data = req(u, path="/u/")
    low = {k.lower(): v for k, v in r.getheaders()}
    line(r.status == 200 and "text/html" in low.get("content-type", ""), "сторінка учня відкривається")
    line("default-src 'self'" in low.get("content-security-policy", ""), "правило безпеки сторінки (CSP)")
    line(low.get("x-content-type-options") == "nosniff" and low.get("x-frame-options") == "DENY", "заголовки захисту")
    if u.scheme == "https":
        line("max-age" in low.get("strict-transport-security", ""), "HSTS")
        line("server" not in low, "сервер не називає своєї програми", low.get("server", ""))

    for path, want in (("/t/", 200), ("/about", 200), ("/static/student/student.js", 200), ("/u/sw.js", 200),
                       ("/e/x", 200), ("/api/e/x/state", 404), ("/docs", 404), ("/openapi.json", 404), ("/static/..%2f..%2fraund%2fconfig.py", 404),
                       ("/api/t/classes", 401), ("/api/t/admin/status", 401), ("/api/s/ZZZZZZ/info", 404)):
        r, _ = req(u, path=path)
        line(r.status == want, f"{path} → {want}", "" if r.status == want else f"насправді {r.status}")

    js = {"Content-Type": "application/json"}
    r, _ = req(u, "POST", "/api/t/setup", js, json.dumps({"login": "smoke", "password": "x"}))
    line(r.status in (403, 404, 409) if u.scheme == "https" else r.status in (400, 403, 409),
         "першого власника з мережі створити не можна", str(r.status))
    r, _ = req(u, "POST", "/api/t/login", {**js, "Origin": "https://evil.example"}, json.dumps({"login": "a", "password": "b"}))
    line(r.status == 403, "запит з чужого сайта відхилено", str(r.status))
    r, _ = req(u, "POST", "/api/t/login", {"Content-Type": "text/plain"}, json.dumps({"login": "a", "password": "b"}))
    line(r.status == 415, "тіло не JSON відхилено", str(r.status))
    try:
        r, _ = req(u, "POST", "/api/t/login", js, "x" * 700_000)
        line(r.status in (413, 400), "завелике тіло відхилено", str(r.status))
    except OSError:
        line(True, "завелике тіло відхилено", "з'єднання закрито")

    r, data = req(u, path="/static/student/student.js", headers={"Accept-Encoding": "gzip, zstd"})
    line(bool(r.getheader("Content-Encoding")) or u.scheme == "http", "стиснення", r.getheader("Content-Encoding", "немає"))
    t0 = time.time()
    r, data = req(u, path="/api/time")
    ms = (time.time() - t0) * 1000
    drift = abs(json.loads(data)["t"] - time.time())
    line(r.status == 200 and drift < 30, "годинник сервера", f"різниця {drift:.1f} с; відповідь за {ms:.0f} мс")

    print("== гаразд ==" if not bad else f"== не гаразд: {bad} ==")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
