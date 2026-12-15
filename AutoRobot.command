#!/bin/bash
# Starts AutoRobot from source on macOS. scripts/setup.sh installs what it needs.
root="$(cd "$(dirname "$0")" && pwd)"
exe="$HOME/Library/Application Support/autorobot-dev/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"
if [ ! -x "$exe" ]; then
  echo "Run this once first:"
  echo "  bash \"$root/scripts/setup.sh\""
  exit 1
fi
nohup "$exe" "$root/app" >/dev/null 2>&1 &
