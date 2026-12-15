#!/bin/bash
# Sets up AutoRobot to run from source on macOS or Linux: a Python environment and Electron.
# Both go into your user folder, not into this one, because a synced folder (iCloud Drive) would upload thousands of files.
# Running it again is safe. It only does what is missing or out of date.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
venv="$HOME/.venvs/autorobot"
python="$venv/bin/python"
if [ "$(uname)" = Darwin ]; then shell="$HOME/Library/Application Support/autorobot-dev"; else shell="${XDG_DATA_HOME:-$HOME/.local/share}/autorobot-dev"; fi

if [ ! -x "$python" ]; then
  echo "Creating the Python environment $venv"
  if command -v python3.12 >/dev/null; then
    python3.12 -m venv "$venv"
  elif command -v uv >/dev/null; then       # uv brings its own Python 3.12 when the computer has none
    uv venv --quiet --python 3.12 --seed "$venv"
  else
    echo "Python 3.12 was not found. Install it from https://www.python.org, or with: brew install python@3.12" >&2
    exit 1
  fi
fi
echo "Installing the Python packages"
(cd "$root" && "$python" -m pip install --disable-pip-version-check --require-hashes -q -r requirements-dev.lock)      # the lock file for the tests names the other one

if ! command -v npm >/dev/null; then
  echo "Node.js was not found, so the desktop window is not set up. Without it you can use AutoRobot in a browser:"
  echo "  \"$python\" -m autorobot serve"
  exit 0
fi
lock="$root/app/package-lock.json"
done="$shell/done.txt"
hash="$(shasum -a 256 "$lock" | cut -d' ' -f1)"
if [ ! -f "$done" ] || [ "$(cat "$done")" != "$hash" ]; then
  echo "Installing Electron to $shell"
  mkdir -p "$shell"
  cp "$lock" "$root/app/package.json" "$shell/"
  (cd "$shell" && npm ci --no-fund --no-audit --loglevel error && node node_modules/electron/install.js)
  echo "$hash" > "$done"
fi
if [ "$(uname)" = Darwin ]; then echo "Done. Open AutoRobot.command to start."; else echo "Done. Start with: \"$shell/node_modules/.bin/electron\" \"$root/app\""; fi
