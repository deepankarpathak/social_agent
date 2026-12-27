#!/bin/bash
# ./autostart.sh install | remove   (start the agent at login, macOS)
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
PLIST="$HOME/Library/LaunchAgents/local.social-agent.plist"
case "${1:-}" in
install)
  case "$DIR" in *scratch-workspaces*|*"&"*|*"<"*) echo "Move this folder somewhere permanent (e.g. ~/social-agent) first."; exit 1;; esac
  mkdir -p "$HOME/Library/LaunchAgents" "$DIR/data"
  cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.social-agent</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/run.sh</string></array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$DIR/data/agent.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/agent.log</string>
</dict></plist>
PLIST
  launchctl unload "$PLIST" 2>/dev/null || true
  launchctl load "$PLIST" && echo "Installed. Log: $DIR/data/agent.log";;
remove)
  launchctl unload "$PLIST" 2>/dev/null || true; rm -f "$PLIST"; echo "Removed.";;
*) echo "usage: $0 install|remove"; exit 1;;
esac
