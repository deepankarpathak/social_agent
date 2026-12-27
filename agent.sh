#!/bin/bash
# Run any agent command, e.g. ./agent.sh doctor | trends | generate | test-video
cd "$(dirname "$0")" && exec .venv/bin/python -m agent "$@"
