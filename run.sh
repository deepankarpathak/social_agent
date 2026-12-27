#!/bin/bash
# Start the dashboard and scheduler; keeps the Mac from idle-sleeping while running.
cd "$(dirname "$0")" || exit 1
[ -x .venv/bin/python ] || { echo "Run ./setup.sh first"; exit 1; }
if command -v caffeinate >/dev/null; then exec caffeinate -i .venv/bin/python -m agent serve; fi
exec .venv/bin/python -m agent serve
