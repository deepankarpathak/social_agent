#!/bin/bash
# One-time setup. Needs no Homebrew, Xcode or admin password.
set -euo pipefail
cd "$(dirname "$0")"
export UV_INSTALL_DIR="$PWD/.tools" UV_PYTHON_INSTALL_DIR="$PWD/.tools/python" UV_CACHE_DIR="$PWD/.tools/cache"
UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
  if [ ! -x .tools/uv ]; then
    echo "Installing uv (free Python manager) into .tools/ ..."
    curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
  fi
  UV="$PWD/.tools/uv"
fi
# (re)create the environment if missing, or broken because the folder was moved
if ! .venv/bin/python -c 'import sys' 2>/dev/null; then
  rm -rf .venv
  "$UV" venv --managed-python --python 3.12 .venv
fi
"$UV" pip install --python .venv/bin/python -r requirements.txt
if [ ! -f .env ]; then cp .env.example .env; chmod 600 .env; fi

MODEL=$(.venv/bin/python -c 'import tomllib;print(tomllib.load(open("config.toml","rb"))["llm"]["model"])')
OLLAMA="$(command -v ollama || true)"
[ -z "$OLLAMA" ] && [ -x /Applications/Ollama.app/Contents/Resources/ollama ] && OLLAMA=/Applications/Ollama.app/Contents/Resources/ollama
if [ -n "$OLLAMA" ]; then
  echo "Downloading the local AI model $MODEL (several GB, one time) ..."
  "$OLLAMA" pull "$MODEL" || echo "Open the Ollama app, then run ./setup.sh again."
else
  echo "Ollama not found. Install it from https://ollama.com/download, open it, then run ./setup.sh again."
fi
.venv/bin/python -m agent doctor
