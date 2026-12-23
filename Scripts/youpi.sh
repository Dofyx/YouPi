#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export YOUPI_DATABASE_PATH="${YOUPI_DATABASE_PATH:-${HOME}/.local/share/youpi/youpi.sqlite3}"
export YOUPI_START_MONITOR=1
exec python3 "$SCRIPT_DIR/../webflask/youpi.py"
