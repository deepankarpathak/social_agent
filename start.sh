#!/bin/bash
# Start everything: the local AI (Ollama), then the dashboard + scheduler. Safe to run twice.
cd "$(dirname "$0")" || exit 1
PORT=$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' config.toml)
URL="http://127.0.0.1:${PORT:-8787}"
up() { curl -s -m 3 -o /dev/null "$1"; }

if ! up http://127.0.0.1:11434/api/version; then
  echo "Starting Ollama ..."
  open -a Ollama || { echo "Ollama is not installed: https://ollama.com/download"; exit 1; }
  for _ in $(seq 30); do up http://127.0.0.1:11434/api/version && break; sleep 1; done
  up http://127.0.0.1:11434/api/version || { echo "Ollama did not start. Open the Ollama app and try again."; exit 1; }
fi
echo "Ollama is running."
if up "$URL"; then echo "Social Agent is already running at $URL"; exit 0; fi
exec ./run.sh
