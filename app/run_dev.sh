#!/bin/bash
# Окрема копія для перевірки розробником: своя база data-dev/, порт 8771. Робочі дані (data/) не чіпає.
cd "$(dirname "$0")"
RAUND_DATA="$PWD/data-dev" RAUND_PORT="${RAUND_PORT:-8771}" exec ./run_local.sh
