#!/bin/bash
set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/hohieuu/ai-usage-bar/bb650034eb2044c3504d87a47a36e8f8386ea91a"
PLUGIN="hrs-attendance.1m.py"
LOCAL="$(dirname "${BASH_SOURCE[0]:-}")/../bin/$PLUGIN"

[[ "$OSTYPE" == darwin* ]] || { echo "macOS only." >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required." >&2; exit 1; }

if [ -f "$LOCAL" ]; then
  SOURCE="$LOCAL"
else
  SOURCE="$(mktemp -d)/$PLUGIN"
  curl -fsSL --retry 5 --retry-delay 2 --retry-all-errors "$REPO_RAW/bin/$PLUGIN" -o "$SOURCE"
fi

python3 "$SOURCE" --install
