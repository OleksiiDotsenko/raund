#!/bin/sh
# Огляд сервера перед розміщенням «Раунду». Лише читає: нічого не встановлює, не змінює й нікуди не надсилає.
# Адрес, паролів і вмісту файлів не друкує. Запуск на сервері:  sh check-server.sh [ім'я.домену]
say() { printf '%-26s %s\n' "$1" "$2"; }
have() { command -v "$1" >/dev/null 2>&1; }

echo "== Огляд сервера для «Раунду» =="
say "Система" "$( . /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || uname -sr )"
say "Ядро, архітектура" "$(uname -r) $(uname -m)"
say "Віртуалізація" "$(have systemd-detect-virt && systemd-detect-virt 2>/dev/null || echo невідомо)"
say "Ядер процесора" "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo '?')"
if [ -r /proc/meminfo ]; then
  say "Пам'ять, МБ" "$(awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}/SwapTotal/{s=$2}END{printf "усього %d, вільно %d, swap %d", t/1024, a/1024, s/1024}' /proc/meminfo)"
fi
say "Диск для /srv" "$(df -Ph /srv 2>/dev/null | awk 'NR==2{print "вільно " $4 " із " $2 " (" $5 " зайнято)"}')"
say "Працює без перерви" "$(uptime -p 2>/dev/null || uptime)"
say "Часовий пояс" "$(have timedatectl && timedatectl show -p Timezone --value 2>/dev/null || date +%Z)"
say "Час звірено (NTP)" "$(have timedatectl && timedatectl show -p NTPSynchronized --value 2>/dev/null || echo невідомо)"
say "systemd" "$(have systemctl && systemctl --version | head -1 || echo немає)"
say "Docker" "$(have docker && docker --version 2>/dev/null || echo немає)"
say "Docker Compose" "$(have docker && docker compose version --short 2>/dev/null || echo немає)"
say "Python" "$(for p in python3.13 python3.12 python3.11 python3; do have $p && $p --version 2>&1 && break; done)"
say "Caddy" "$(have caddy && caddy version 2>/dev/null | cut -d' ' -f1 || echo немає)"
say "nginx" "$(have nginx && nginx -v 2>&1 | sed 's/.*: //' || echo немає)"
say "Apache" "$( (have apache2 || have httpd) && echo є || echo немає)"
say "rsync" "$(have rsync && echo є || echo немає)"
for port in 80 443 8770; do
  if have ss; then
    who=$(ss -ltnpH "sport = :$port" 2>/dev/null | sed -n 's/.*users:(("\([^"]*\)".*/\1/p' | sort -u | tr '\n' ' ')
    n=$(ss -ltnH "sport = :$port" 2>/dev/null | wc -l)
    [ "$n" -gt 0 ] && say "Порт $port" "зайнято ${who:-(чим — видно лише з sudo)}" || say "Порт $port" "вільний"
  fi
done
say "Брандмауер" "$( (have ufw && ufw status 2>/dev/null | head -1) || (have firewall-cmd && firewall-cmd --state 2>/dev/null) || echo 'не видно (запустіть із sudo)')"
say "Автооновлення" "$( [ -f /etc/apt/apt.conf.d/20auto-upgrades ] && grep -q 'Unattended-Upgrade \"1\"' /etc/apt/apt.conf.d/20auto-upgrades && echo увімкнено || echo 'не видно')"
if have docker; then say "Контейнерів працює" "$(docker ps -q 2>/dev/null | wc -l | tr -d ' ')"; fi
if [ -n "$1" ]; then
  r=$( (getent ahosts "$1" 2>/dev/null || true) | awk '{print $1}' | sort -u)
  mine=$( (hostname -I 2>/dev/null || true) | tr ' ' '\n')
  if [ -z "$r" ]; then say "Домен $1" "не знайдено в DNS"
  else
    ok=ні; for a in $r; do echo "$mine" | grep -qx "$a" && ok=так; done
    say "Домен $1" "у DNS є; веде на адресу цього сервера: $ok (за NAT може бути «ні», хоч усе гаразд)"
  fi
fi
echo "== Кінець. Цей текст можна надіслати повністю: адрес і паролів у ньому немає =="
