# «Раунд»: образ застосунку. Збирається на сервері з теки /srv/raund/app.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# Звичайний користувач без входу: застосунок не працює від root.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin raund
WORKDIR /srv/raund/app
COPY requirements.lock ./
RUN pip install -r requirements.lock
COPY raund ./raund
COPY static ./static
COPY topics ./topics

# Перед кожним розміщенням: ті самі тести, що й на комп'ютері, але на Python сервера.
#   raundctl test   (docker build --target test)
FROM base AS test
COPY requirements-dev.txt requirements.txt ./
COPY tests ./tests
RUN pip install -r requirements-dev.txt && python -m pytest -q -p no:cacheprovider

FROM base AS app
USER raund
ENV RAUND_ENV=server RAUND_DATA=/data
EXPOSE 8770
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u, sys; sys.exit(0 if u.urlopen('http://127.0.0.1:8770/healthz', timeout=4).status == 200 else 1)"]
# Один процес (частина 2, розділ 2). Адресу учня повідомляє Caddy з внутрішньої мережі; журналу запитів немає (8.1).
CMD ["uvicorn", "raund.main:app", "--host", "0.0.0.0", "--port", "8770", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "172.31.77.2", \
     "--no-access-log", "--no-server-header", "--no-date-header", \
     "--timeout-graceful-shutdown", "3", "--timeout-keep-alive", "75", \
     "--limit-concurrency", "400", "--h11-max-incomplete-event-size", "16384"]
