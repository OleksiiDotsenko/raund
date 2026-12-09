"""Перевірка lesson.sh («Урок» з MacBook) так, ніби його запустили подвійним клацанням:
у псевдотерміналі, з підставним tailscale. Справжнього Tailscale й мережі не чіпає; порт 8791.

    cd app && .venv/bin/python ../deploy/mac/lesson-check/check.py
"""
import http.client
import json
import os
import pty
import re
import secrets
import select
import shutil
import signal
import socket
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[2] / "app"
SCR = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.mkdtemp(prefix="raund-lesson-"))
LESSON = APP / "lesson.sh"
STUB = HERE / "tailscale-stub"
PORT = 8791
HOST = "raund.tail-test.ts.net"
PW = "t-" + secrets.token_hex(8)         # пароль лише для тимчасової бази перевірки
LOGIN = "vchytel"
fails = []


def check(ok, what, note=""):
    if not ok:
        fails.append(what)
    print(("  ✓ " if ok else "  ✗ ") + what + (f" — {note}" if note else ""), flush=True)


class Run:
    def __init__(self, extra):
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": os.environ["HOME"], "LANG": "uk_UA.UTF-8",
               "TERM": "xterm-256color", "RAUND_PORT": str(PORT), "RAUND_NO_BROWSER": "1",
               "RAUND_SKIP_PUBLIC_CHECK": "1", **extra}
        self.out = ""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execve("/bin/bash", ["/bin/bash", str(LESSON)], env)

    def pump(self, t):
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.1)
            if not r:
                continue
            try:
                data = os.read(self.fd, 4096)
            except OSError:
                return False
            if not data:
                return False
            self.out += data.decode("utf-8", "replace")
        return True

    def until(self, pattern, timeout=60):
        end = time.time() + timeout
        while time.time() < end and not re.search(pattern, self.out):
            if not self.pump(0.2):
                break
        return bool(re.search(pattern, self.out))

    def send(self, s):
        os.write(self.fd, s.encode())

    def finish(self, timeout=40):
        end, code = time.time() + timeout, None
        while time.time() < end:
            self.pump(0.2)
            pid, st = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                code = os.waitstatus_to_exitcode(st)
                break
        self.pump(0.5)
        os.close(self.fd)
        return code


def call(method, path, body=None, host=HOST, xff="203.0.113.50", origin=f"https://{HOST}", cookies=None):
    h = {"Host": host}
    if xff:
        h.update({"X-Forwarded-For": xff, "X-Forwarded-Proto": "https", "X-Forwarded-Host": host})
    if method != "GET" and origin:
        h["Origin"] = origin
    if body is not None:
        h["Content-Type"] = "application/json"
        body = json.dumps(body)
    if cookies:
        h["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r, data


def cookies_of(r, jar):
    for sc in r.msg.get_all("Set-Cookie") or []:
        k, v = sc.split(";", 1)[0].split("=", 1)
        jar[k] = v
    return jar


def port_free():
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", PORT)) != 0


def stub_env(data, state, log, name="raund", backend="Running"):
    Path(state).write_text(name + "\n")
    Path(log).write_text("")
    return {"TAILSCALE": str(STUB), "RAUND_DATA": str(data), "TS_STUB_STATE": str(state),
            "TS_STUB_LOG": str(log), "TS_STUB_BACKEND": backend}


def server_checks():
    r, b = call("GET", "/healthz")
    check(r.status == 200 and json.loads(b) == {"ok": True}, "через тунель /healthz — лише «працюю»")
    r, b = call("GET", "/healthz", host=f"127.0.0.1:{PORT}", xff=None)
    check("version" in json.loads(b), "на самому Mac /healthz — з подробицями")
    r, b = call("GET", "/healthz", xff=None)
    check(json.loads(b) == {"ok": True}, "тунель без адреси учня — подробиць теж не видно")
    r, b = call("GET", "/t/")
    check(r.status == 200 and "text/html" in r.getheader("Content-Type", ""), "кабінет учителя відкривається")
    check("max-age" in (r.getheader("Strict-Transport-Security") or ""), "режим сервера: заголовок HTTPS")
    r, _ = call("POST", "/api/t/setup", {"login": "x", "password": "y" * 12})
    check(r.status == 403, "власника з мережі створити не можна", str(r.status))
    r, _ = call("POST", "/api/t/login", {"login": LOGIN, "password": "wrong-password"})
    check(r.status in (401, 403), "чужий пароль — відмова", str(r.status))
    r, b = call("POST", "/api/t/login", {"login": LOGIN, "password": PW})
    raw = " | ".join(r.msg.get_all("Set-Cookie") or [])
    check(r.status == 200 and "__Host-rt=" in raw and "Secure" in raw and "HttpOnly" in raw,
          "вхід учителя: кукі __Host-, Secure, HttpOnly", str(r.status))
    jar = cookies_of(r, {})
    r, b = call("POST", "/api/t/classes", {"label": "Т-1", "year": "2026/27", "codes": 3}, cookies=jar)
    cid = json.loads(b)["id"]
    _, b = call("GET", "/api/t/topics", cookies=jar)
    tid = next(t["id"] for t in json.loads(b) if t["slug"] == "stats-demo")
    _, b = call("POST", "/api/t/lessons", {"class_id": cid, "topic_id": tid, "scenario": "check", "condition": "progress"},
                cookies=jar)
    lid = json.loads(b)["id"]
    _, b = call("GET", f"/api/t/lessons/{lid}", cookies=jar)
    st = json.loads(b)
    check(st["link"].startswith(f"https://{HOST}/u/"), "посилання для учнів — на адресу тунелю", st["link"].split("/u/")[0])
    check(st["screen"].startswith(f"https://{HOST}/e/"), "«Екран для класу» — на адресу тунелю")
    r, b = call("GET", f"/api/t/lessons/{lid}/qr.svg", cookies=jar)
    check(r.status == 200 and b.lstrip().startswith(b"<?xml"), "QR-код уроку")
    r, _ = call("POST", "/api/t/classes", {"label": "X", "year": "2026/27", "codes": 1}, cookies=jar,
                origin="https://evil.example")
    check(r.status == 403, "запит з чужого сайта — відмова", str(r.status))
    r, _ = call("GET", "/", host="evil.example")
    check(r.status == 421, "чуже ім'я сайта — відмова", str(r.status))
    call("POST", f"/api/t/lessons/{lid}/open", {"rev": st["lesson"]["rev"]}, cookies=jar)
    _, b = call("GET", f"/api/t/lessons/{lid}", cookies=jar)
    join = json.loads(b)["lesson"]["join_code"]
    _, b = call("GET", f"/api/t/classes/{cid}", cookies=jar)
    code = json.loads(b)["students"][0]["code"]
    sj = {}
    r, _ = call("GET", f"/u/{join}")
    check(r.status == 200, "сторінка учня відкривається")
    r, b = call("POST", f"/api/s/{join}/join", {"code": code}, cookies=sj)
    check(r.status == 200, "учень увійшов кодом", str(r.status))
    cookies_of(r, sj)
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
    c.request("GET", f"/api/s/{join}/events", headers={"Host": HOST, "X-Forwarded-For": "203.0.113.51",
                                                       "Cookie": "; ".join(f"{k}={v}" for k, v in sj.items())})
    r = c.getresponse()
    first = r.read1(200) if r.status == 200 else b""
    c.close()
    check(r.status == 200 and b"retry:" in first, "потік подій учня йде одразу", str(r.status))


def main():
    for p in SCR.glob("lesson-*"):
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()
    data = SCR / "lesson-data"
    state, log = SCR / "lesson-ts.state", SCR / "lesson-ts.log"

    print("А. Tailscale не встановлено")
    r = Run({"RAUND_DATA": str(data)})
    r.until(r"Tailscale ще не встановлено", 60)
    code = r.finish()
    check("tailscale.com/download/mac" in r.out and code == 1, "підказка, звідки встановити", f"код {code}")

    print("Б. Tailscale чекає входу")
    r = Run(stub_env(data, state, log, backend="NeedsLogin"))
    code = r.finish()
    check("чекає входу" in r.out and code == 1, "зупинка з поясненням", f"код {code}")
    check("funnel" not in log.read_text(), "доступ не відкривався")

    print("В. Перше налаштування: назва Mac, обліковий запис, урок, Control-C")
    r = Run(stub_env(data, state, log, name="macbook-air"))
    check(r.until(r"Enter — назвати", 60), "пропонує назвати Mac «raund»")
    r.send("\n")
    check(r.until(r"Логін", 30), "пропонує створити обліковий запис")
    r.send(LOGIN + "\n")
    check(r.until(r"Пароль \(від", 30), "запит пароля")
    r.send(PW + "\n")
    check(r.until(r"Ще раз:", 15), "повтор пароля")
    r.send(PW + "\n")
    started = r.until(r"відкрито для учнів", 90)
    check(started, "урок запущено")
    if not started:
        print(r.out[-2500:])
    check(f"https://{HOST}" in r.out, "адреса для учнів — з новою назвою", HOST)
    if started:
        server_checks()
    calls = log.read_text()
    check(f"funnel --bg --yes --https=443 http://127.0.0.1:{PORT}" in calls, "Funnel відкрито на 127.0.0.1")
    r.send("\x03")
    code = r.finish()
    calls = log.read_text()
    check("funnel --https=443 off" in calls, "після Control-C доступ закрито")
    check("доступ з інтернету закрито" in r.out and "Копія" in r.out and "зупинено" in r.out, "повідомлення після уроку")
    check(port_free(), "сервер зупинився")
    backups = list((data / "backups").glob("*"))
    check(len(backups) >= 1, "копію бази зроблено", f"{len(backups)} файл(и)")
    check(not (Path(str(state) + ".funnel")).exists(), "у Tailscale не лишилося відкритого доступу")

    print("Г. Порт зайнято")
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", PORT))
        s.listen()
        r = Run(stub_env(data, state, log))
        code = r.finish()
    check("уже зайнято" in r.out and code == 1, "зупинка з поясненням", f"код {code}")
    check("funnel --bg" not in log.read_text(), "доступ не відкривався")

    print("Ґ. Закрили вікно Термінала посеред уроку")
    n0 = len(list((data / "backups").glob("*")))
    r = Run(stub_env(data, state, log))
    check(r.until(r"відкрито для учнів", 90), "урок запущено вдруге (без запитань)")
    check("Логін" not in r.out and "Enter — назвати" not in r.out, "налаштування не повторюється")
    os.close(r.fd)                               # як закрити вікно: термінал зникає, процес дістає SIGHUP
    end, gone = time.time() + 30, False
    while time.time() < end:
        pid, _ = os.waitpid(r.pid, os.WNOHANG)
        if pid:
            gone = True
            break
        time.sleep(0.2)
    check(gone, "скрипт завершився")
    check("funnel --https=443 off" in log.read_text(), "доступ закрито")
    check(port_free(), "сервер зупинився")
    check(len(list((data / "backups").glob("*"))) > n0, "копію бази зроблено")

    print()
    print("УСЕ ГАРАЗД" if not fails else f"ПОМИЛКИ: {len(fails)} — " + "; ".join(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
