"""Обгортка всіх запитів (частина 2, 8.2): чужі сайти, чужа адреса, розмір тіла, заголовки безпеки.

Це звичайний шар ASGI, а не BaseHTTPMiddleware: потоки подій проходять крізь нього без буфера,
і розрив з'єднання з боку учня доходить до сервера одразу.
"""

import asyncio
import json
import sys
import traceback
from urllib.parse import urlsplit

CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self';"
       " object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
BODY_TIMEOUT = 20          # секунд на передавання тіла запиту
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def host_name(host: str) -> str:
    """Ім'я без порту: «raund.example.ua:443» → «raund.example.ua», «[::1]:8770» → «::1»."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class Guard:
    def __init__(self, app, server: bool, public_url: str, student_limit: int, teacher_limit: int):
        self.app = app
        self.server = server
        u = urlsplit(public_url) if public_url else None
        self.origin = f"{u.scheme}://{u.netloc}".lower() if u else None
        self.hosts = LOCAL_HOSTS | ({host_name(u.netloc)} if u else set())
        self.student_limit, self.teacher_limit = student_limit, teacher_limit

    def _headers(self, path: str, have: set[bytes]) -> list[tuple[bytes, bytes]]:
        out = {
            b"content-security-policy": CSP.encode(),
            b"x-content-type-options": b"nosniff",
            b"x-frame-options": b"DENY",
            b"referrer-policy": b"same-origin",
            b"x-robots-tag": b"noindex",
            b"permissions-policy": b"camera=(), microphone=(), geolocation=(), browsing-topics=()",
            b"cross-origin-opener-policy": b"same-origin",
            b"cross-origin-resource-policy": b"same-origin",
        }
        if self.server:
            out[b"strict-transport-security"] = b"max-age=31536000"
        if path.startswith("/api/"):
            out[b"cache-control"] = b"no-store"
        elif path.startswith("/static/"):
            out[b"cache-control"] = b"no-cache"          # після оновлення — одразу нова версія
        return [(k, v) for k, v in out.items() if k not in have]

    async def _refuse(self, send, status: int, code: str, message: str):
        body = json.dumps({"error": {"code": code, "message": message}}, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"), (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        head: dict[str, str] = {}
        for k, v in scope["headers"]:
            head.setdefault(k.decode("latin-1").lower(), v.decode("latin-1"))

        started = False

        async def send_with_headers(msg):
            nonlocal started
            if msg["type"] == "http.response.start":
                started = True
                have = {k.lower() for k, _ in msg["headers"]}
                msg = {**msg, "headers": list(msg["headers"]) + self._headers(path, have)}
            await send(msg)

        async def run(recv):
            """Збій сервера: учневі — зрозуміла відмова, у журнал — лише місце в коді, без змісту запиту (8.1)."""
            try:
                return await self.app(scope, recv, send_with_headers)
            except Exception as e:
                where = "".join(traceback.format_tb(e.__traceback__)[-4:])
                print(f"збій {type(e).__name__} · {method} {scope.get('route_path', '')}\n{where}", file=sys.stderr, flush=True)
                if started:
                    raise
                return await self._refuse(send_with_headers, 500, "server", "Збій на сервері. Спробуйте ще раз.")

        host = head.get("host", "")
        if self.server and host_name(host) not in self.hosts:
            return await self._refuse(send_with_headers, 421, "forbidden", "Невідома адреса сайта")

        if method not in SAFE_METHODS and path.startswith("/api/"):
            origin, site = head.get("origin"), head.get("sec-fetch-site")
            if origin is not None:
                own = origin.lower() == self.origin if self.server and self.origin \
                    else origin.split("://", 1)[-1].lower() == host.lower()
                if not own:
                    return await self._refuse(send_with_headers, 403, "forbidden", "Запит з чужого сайта")
            elif site is not None and site not in ("same-origin", "none"):
                return await self._refuse(send_with_headers, 403, "forbidden", "Запит з чужого сайта")
            limit = self.student_limit if path.startswith("/api/s/") else self.teacher_limit
            body, ok = b"", True
            declared = head.get("content-length", "")
            if declared.isdigit() and int(declared) > limit:
                return await self._refuse(send_with_headers, 413, "validation", "Запит завеликий")
            try:
                async with asyncio.timeout(BODY_TIMEOUT):
                    while True:
                        msg = await receive()
                        if msg["type"] == "http.disconnect":
                            return None
                        body += msg.get("body", b"")
                        if len(body) > limit:
                            ok = False
                            break
                        if not msg.get("more_body"):
                            break
            except TimeoutError:
                return await self._refuse(send_with_headers, 408, "validation", "Запит надходив задовго")
            if not ok:
                return await self._refuse(send_with_headers, 413, "validation", "Запит завеликий")
            if body and not head.get("content-type", "").lower().startswith("application/json"):
                return await self._refuse(send_with_headers, 415, "validation", "Тіло запиту — JSON")
            sent = False

            async def replay():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()
            return await run(replay)

        return await run(receive)
