#!/bin/bash
# Локальний запуск «Раунду» для перевірки до розміщення на сервері.
# Відкрити: http://127.0.0.1:8770/t/  (кабінет) — посилання для учнів з'явиться на пульті уроку.
# Щоб зайти з телефона в тій самій мережі Wi-Fi: RAUND_HOST=0.0.0.0 ./run_local.sh
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install -q -r requirements.txt
exec .venv/bin/python -m uvicorn raund.main:app --host "${RAUND_HOST:-127.0.0.1}" --port "${RAUND_PORT:-8770}" --workers 1 --no-access-log --timeout-graceful-shutdown 3
