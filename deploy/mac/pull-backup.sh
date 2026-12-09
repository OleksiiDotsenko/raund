#!/bin/bash
# Забрати свіжу копію бази з сервера на цей Mac (ТЗ, частина 2, 10.4: копія поза сервером).
# Сервер нічого не знає про цей комп'ютер: забирає він сам, через ваш вхід SSH.
#   ./pull-backup.sh [ім'я сервера в ~/.ssh/config, типово raund] [куди класти]
# Зберігає 60 останніх копій. Імен учнів у копії немає — лише коди й результати.
set -euo pipefail
HOST="${1:-raund}"
DEST="${2:-$HOME/Raund-kopii}"
REMOTE=/srv/raund/data/backups
mkdir -p "$DEST"; chmod 700 "$DEST"
NAME=$(ssh -o BatchMode=yes "$HOST" "sudo -n ls -1 $REMOTE 2>/dev/null || ls -1 $REMOTE" | grep -E '^raund-[0-9]{8}-[0-9]{6}\.db$' | sort | tail -1)
[ -n "$NAME" ] || { echo "На сервері копій немає"; exit 1; }
if [ -s "$DEST/$NAME" ]; then echo "Найсвіжіша копія вже тут: $NAME"; exit 0; fi
ssh -o BatchMode=yes "$HOST" "sudo -n cat $REMOTE/$NAME 2>/dev/null || cat $REMOTE/$NAME" > "$DEST/.$NAME.part"
OK=$(sqlite3 "$DEST/.$NAME.part" 'PRAGMA integrity_check;' 2>/dev/null | head -1 || true)
[ "$OK" = "ok" ] || { rm -f "$DEST/.$NAME.part"; echo "Копія пошкоджена, не зберігаю"; exit 1; }
chmod 600 "$DEST/.$NAME.part"; mv "$DEST/.$NAME.part" "$DEST/$NAME"
ls -1 "$DEST"/raund-*.db | sort -r | tail -n +61 | while read -r f; do rm -f "$f"; done
echo "Збережено: $DEST/$NAME ($(du -h "$DEST/$NAME" | cut -f1))"
