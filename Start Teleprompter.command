#!/bin/zsh
# Double-click: starts the local server (Whisper) and opens the teleprompter in Chrome.
# Closing this Terminal window (or Ctrl+C) stops the teleprompter.
cd "${0:A:h}"   # the script's real folder, even when started from an alias on the Desktop
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
PORT=8766
if lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1; then
  echo "The teleprompter is already running: opening http://127.0.0.1:$PORT/"
  open -a "Google Chrome" "http://127.0.0.1:$PORT/" 2>/dev/null || open "http://127.0.0.1:$PORT/"
  exit 0
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "uv is not installed. Install it with:"
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "then double-click this file again."
  read -k1 "?Press any key to close."
  exit 1
fi
echo "First launch: installs Python packages and downloads the Whisper model (~1.6 GB). Later launches take a few seconds."
# --no-dev: only what the teleprompter needs (not the test tools)
uv run --quiet --no-dev python server.py --port $PORT --open
