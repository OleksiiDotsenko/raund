#!/bin/bash
# «Урок»: цей Mac стає сервером «Раунду» на час онлайн-уроку (Zoom, Meet тощо).
# Запуск — двічі клацнути Урок.command у корені репозиторію. Інструкція — «Урок з MacBook.md» там само.
#
#   1. перевіряє Python, Tailscale й обліковий запис учителя; уперше допомагає все налаштувати;
#   2. запускає «Раунд» у режимі сервера лише всередині цього Mac (127.0.0.1);
#   3. через Tailscale Funnel відкриває учням адресу https://raund.<ваша мережа>.ts.net;
#   4. не дає Mac заснути, поки вікно відкрите;
#   5. після Control-C чи закриття вікна закриває доступ з інтернету й робить копію бази.
#
# Лише для перевірок, не для уроку: RAUND_PORT, RAUND_DATA, TAILSCALE (шлях до команди tailscale),
# RAUND_TS_NAME, RAUND_NO_BROWSER=1 (не відкривати браузер), RAUND_SKIP_PUBLIC_CHECK=1 (не перевіряти ззовні).
set -uo pipefail

cd "$(dirname "$0")" || exit 1
APP_DIR="$PWD"
PORT="${RAUND_PORT:-8770}"
DATA="${RAUND_DATA:-$APP_DIR/data}"
NAME="${RAUND_TS_NAME:-raund}"
PY="$APP_DIR/.venv/bin/python"
TS=""; DNS=""; STATE=""; SRV_PID=""; CAF_PID=""; FUNNEL_ON=0; CLEANED=0

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  ✓ %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }
die()  { printf '\n  ✗ %s\n\n' "$*"; exit 1; }
browse() { [ "${RAUND_NO_BROWSER:-}" = 1 ] || open "$1"; }

cleanup() {
  [ "$CLEANED" = 1 ] && return
  CLEANED=1
  trap '' INT TERM HUP
  echo
  if [ "$FUNNEL_ON" = 1 ]; then
    if "$TS" funnel --https=443 off >/dev/null 2>&1 || "$TS" funnel reset >/dev/null 2>&1; then
      ok "доступ з інтернету закрито"
    else
      warn "доступ закрити не вдалося — у Терміналі: tailscale funnel reset"
    fi
  fi
  if [ -n "$SRV_PID" ]; then
    kill -TERM "$SRV_PID" 2>/dev/null
    for _ in $(seq 1 60); do kill -0 "$SRV_PID" 2>/dev/null || break; sleep 0.1; done
    kill -KILL "$SRV_PID" 2>/dev/null
    wait "$SRV_PID" 2>/dev/null
    if out="$(RAUND_DATA="$DATA" "$PY" -m raund.cli backup 2>&1)"; then ok "${out}"; else warn "копію не зроблено: ${out}"; fi
    ok "«Раунд» зупинено"
  fi
  [ -n "$CAF_PID" ] && kill "$CAF_PID" 2>/dev/null
  echo "  Вікно можна закрити."
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# стан Tailscale одним рядком: «Running ім'я.мережа.ts.net»
ts_info() {
  "$TS" status --json 2>/dev/null | "$PY" -c '
import json, sys
try:
    s = json.load(sys.stdin)
except Exception:
    print("Unknown -")
    raise SystemExit
print(s.get("BackendState") or "Unknown", ((s.get("Self") or {}).get("DNSName") or "-").rstrip(".") or "-")'
}
read_ts() { read -r STATE DNS < <(ts_info); [ "$DNS" = "-" ] && DNS=""; }

teachers() {
  RAUND_DATA="$DATA" "$PY" - <<'EOF' 2>/dev/null || echo 0
import os, pathlib, sqlite3
p = pathlib.Path(os.environ["RAUND_DATA"]) / "raund.db"
n = 0
if p.exists():
    try:
        n = sqlite3.connect(f"file:{p}?mode=ro", uri=True).execute("SELECT COUNT(*) FROM teacher WHERE disabled=0").fetchone()[0]
    except sqlite3.Error:
        n = 0
print(n)
EOF
}

# ── 1. Програма ───────────────────────────────────────────────
say "1. Програма"
if [ ! -x "$PY" ]; then
  command -v python3 >/dev/null || die "Немає Python 3. Встановіть Python 3.12 з python.org і запустіть «Урок» ще раз."
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "Потрібен Python 3.11 або новіший (є $(python3 -V 2>&1))."
  python3 -m venv "$APP_DIR/.venv" || die "Не вдалося створити середовище Python."
fi
if ! "$PY" -c 'import fastapi, uvicorn, argon2, segno' 2>/dev/null; then
  warn "встановлюю бібліотеки (потрібен інтернет, близько хвилини)"
  "$PY" -m pip install -q -r "$APP_DIR/requirements.lock" || die "Не вдалося встановити бібліотеки."
fi
ok "«Раунд» $("$PY" -c 'import raund; print(raund.__version__)'), Python $("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
pmset -g batt 2>/dev/null | head -1 | grep -q 'AC Power' || warn "Mac працює від батареї — під'єднайте зарядку на час уроку"

# ── 2. Tailscale ──────────────────────────────────────────────
say "2. Tailscale"
if [ -n "${TAILSCALE:-}" ]; then TS="$TAILSCALE"
elif command -v tailscale >/dev/null 2>&1; then TS="$(command -v tailscale)"
elif [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
fi
if [ -z "$TS" ] || [ ! -x "$TS" ]; then
  echo "  Tailscale ще не встановлено. Один раз, близько 10 хвилин:"
  echo "    1) завантажте Tailscale для macOS з офіційного сайту: https://tailscale.com/download/mac"
  echo "    2) встановіть, відкрийте й увійдіть своїм обліковим записом;"
  echo "    3) запустіть «Урок» ще раз."
  browse "https://tailscale.com/download/mac"
  exit 1
fi
export TAILSCALE_BE_CLI=1
read_ts
case "$STATE" in
  Running) ;;
  NeedsLogin|NeedsMachineAuth) die "Tailscale чекає входу: натисніть його значок у рядку меню вгорі й увійдіть." ;;
  Stopped) die "Tailscale вимкнено: натисніть його значок у рядку меню вгорі й увімкніть." ;;
  *) die "Tailscale не відповідає (стан: $STATE). Відкрийте застосунок Tailscale й запустіть «Урок» ще раз." ;;
esac
[ -n "$DNS" ] || die "Tailscale не дав імені цьому Mac. Увімкніть MagicDNS: login.tailscale.com → DNS."
case "${DNS%%.*}" in
  "$NAME"|"$NAME"-[0-9]*) ;;
  *)
    echo "  Учні бачитимуть адресу https://$DNS — у ній назва цього Mac."
    read -r -p "  Enter — назвати Mac у Tailscale «${NAME}», 0 — лишити як є: " ans
    if [ "${ans:-}" != 0 ]; then
      old="$DNS"
      "$TS" set --hostname="$NAME" || die "Tailscale не змінив назву."
      for _ in $(seq 1 15); do sleep 1; read_ts; [ "$DNS" != "$old" ] && break; done
      [ "$DNS" != "$old" ] || warn "назва не змінилася — змініть її на login.tailscale.com → Machines"
    fi
    ;;
esac
ok "підключено, адреса для учнів: https://$DNS"

# ── 3. Обліковий запис ────────────────────────────────────────
say "3. Обліковий запис учителя"
if [ "$(teachers)" = 0 ]; then
  echo "  Облікового запису ще немає — створімо (один раз). Пароль — від 10 знаків, його знаєте лише ви."
  read -r -p "  Логін (латиницею, напр. vchytel): " login
  [ -n "${login:-}" ] || die "Логін порожній — обліковий запис не створено."
  RAUND_DATA="$DATA" "$PY" -m raund.cli create-owner "$login" || die "Обліковий запис не створено."
  [ "$(teachers)" != 0 ] || die "Обліковий запис не створено."
fi
ok "є"

# ── 4. Запуск ─────────────────────────────────────────────────
say "4. Запуск"
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  die "Порт $PORT уже зайнято — мабуть, «Раунд» уже працює в іншому вікні (Урок.command чи run_local.sh). Закрийте його й спробуйте ще раз."
fi
caffeinate -dims -w $$ &
CAF_PID=$!
RAUND_ENV=server RAUND_PUBLIC_URL="https://$DNS" RAUND_DATA="$DATA" RAUND_TZ=Europe/Kyiv \
  "$PY" -m uvicorn raund.main:app --host 127.0.0.1 --port "$PORT" --workers 1 \
  --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-access-log --no-server-header \
  --timeout-graceful-shutdown 3 --timeout-keep-alive 75 --limit-concurrency 400 &
SRV_PID=$!
up=0
for _ in $(seq 1 60); do
  kill -0 "$SRV_PID" 2>/dev/null || break
  if curl -fsS -m 2 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then up=1; break; fi
  sleep 0.5
done
[ "$up" = 1 ] || die "«Раунд» не запустився — повідомлення вище."
ok "«Раунд» працює на цьому Mac"

echo "  Відкриваю доступ з інтернету. Якщо Tailscale попросить дозволу на Funnel —"
echo "  відкрийте посилання нижче, дозвольте й поверніться в це вікно."
FUNNEL_ON=1
"$TS" funnel --bg --yes --https=443 "http://127.0.0.1:$PORT" \
  || die "Tailscale не відкрив доступ. Перевірте на login.tailscale.com, що Funnel і HTTPS дозволено, і запустіть «Урок» ще раз."
if "$TS" funnel status --json 2>/dev/null | "$PY" -c '
import json, sys
a = json.load(sys.stdin).get("AllowFunnel") or {}
raise SystemExit(0 if any(a.values()) else 1)' 2>/dev/null; then
  ok "доступ з інтернету відкрито"
else
  warn "Tailscale не підтвердив доступ з інтернету — гляньте: tailscale funnel status"
fi
if [ "${RAUND_SKIP_PUBLIC_CHECK:-}" != 1 ]; then
  ip=""
  for _ in $(seq 1 5); do
    ip="$(dig +short +time=2 +tries=1 @1.1.1.1 "$DNS" A 2>/dev/null | grep -E '^[0-9.]+$' | tail -1)"
    [ -n "$ip" ] && break
    sleep 2
  done
  if [ -n "$ip" ] && curl -fsS -m 25 --resolve "$DNS:443:$ip" "https://$DNS/healthz" >/dev/null 2>&1; then
    ok "адреса відповідає з інтернету — учні зможуть зайти"
  else
    warn "ззовні адреса ще не відповідає. Уперше Tailscale поширює її до 10 хвилин."
    warn "Перевірте з телефона через мобільний інтернет: https://$DNS"
  fi
fi

cat <<EOF

  ──────────────────────────────────────────────────────────────
   «Раунд» відкрито для учнів:  https://$DNS
   Кабінет учителя:             https://$DNS/t/
   Посилання й QR-код уроку — на пульті й на «Екрані для класу».
   Mac не засне, поки це вікно відкрите. Кришку не закривайте.
   Після уроку натисніть Control-C: доступ закриється, база збережеться.
  ──────────────────────────────────────────────────────────────
EOF
browse "https://$DNS/t/"
wait "$SRV_PID"
echo
warn "«Раунд» зупинився сам — повідомлення вище. Запустіть «Урок» ще раз."
exit 1
