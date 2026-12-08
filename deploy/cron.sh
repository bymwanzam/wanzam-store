#!/bin/bash
# Runs a Wanzam management command from cPanel Cron Jobs, with the app's Python and settings.
# Usage: bash ~/wanzam/deploy/cron.sh check_payments
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY_VERSION="${PY_VERSION:-3.12}"
PYTHON="$HOME/virtualenv/$(basename "$APP_DIR")/$PY_VERSION/bin/python"
mkdir -p "$APP_DIR/logs"
cd "$APP_DIR" && "$PYTHON" manage.py "$@" >> "$APP_DIR/logs/cron.log" 2>&1
