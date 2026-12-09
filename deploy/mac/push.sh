#!/bin/bash
# Передати код «Раунду» з цього Mac на сервер (лише код і набір розміщення; база й журнали не зачіпаються).
#   ./push.sh [ім'я сервера в ~/.ssh/config, типово raund]
set -euo pipefail
HOST="${1:-raund}"
HERE="$(cd "$(dirname "$0")/../.." && pwd)"      # корінь репозиторію
TMP=/tmp/raund-push
ssh "$HOST" "mkdir -p $TMP"
rsync -az --delete --exclude '__pycache__' --exclude '.pytest_cache' --exclude '.coverage' --exclude '.venv' \
  --exclude 'data' --exclude 'data-dev' --exclude 'run_*.sh' "$HERE/app/" "$HOST:$TMP/app/"
rsync -az --delete --exclude 'mac' "$HERE/deploy/" "$HOST:$TMP/deploy/"
ssh -t "$HOST" "sudo install -d -m 755 /srv/raund && sudo rsync -a --delete $TMP/app/ /srv/raund/app/ && sudo rsync -a --delete $TMP/deploy/ /srv/raund/deploy/ && sudo chown -R root:root /srv/raund/app /srv/raund/deploy && echo 'Код на місці: /srv/raund'"
