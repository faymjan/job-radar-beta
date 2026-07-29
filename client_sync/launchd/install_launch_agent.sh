#!/bin/sh
# Install the client-only LaunchAgent with concrete local paths.
# This script never copies cookies or credentials and never enables a cloud
# browser.  SYNC_SECRET remains in the user's chmod-600 keystore.
set -eu

CLIENT_SYNC_ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
REPO_ROOT=$(CDPATH= cd -- "$CLIENT_SYNC_ROOT/.." && pwd)
TEMPLATE="$CLIENT_SYNC_ROOT/launchd/com.job-radar.client-sync.plist"
DEST_DIR="$HOME/Library/LaunchAgents"
DEST="$DEST_DIR/com.job-radar.client-sync.plist"
LOG_DIR="$HOME/Library/Logs/job-radar"

mkdir -p "$DEST_DIR" "$LOG_DIR"
chmod 700 "$DEST_DIR" "$LOG_DIR"

ROOT_ESC=$(printf '%s' "$REPO_ROOT" | sed 's/[&\\]/\\&/g')
HOME_ESC=$(printf '%s' "$HOME" | sed 's/[&\\]/\\&/g')
sed -e "s|__JOBRADAR_ROOT__|$ROOT_ESC|g" \
    -e "s|__JOBRADAR_HOME__|$HOME_ESC|g" \
    "$TEMPLATE" > "$DEST"
chmod 600 "$DEST"

if [ ! -f "${JOBRADAR_KEYSTORE:-$HOME/.config/job-radar/sync.env}" ]; then
  echo "[fatal] keystore missing; create ~/.config/job-radar/sync.env before loading" >&2
  exit 2
fi

launchctl bootout "gui/$(id -u)/com.job-radar.client-sync" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$DEST"
launchctl enable "gui/$(id -u)/com.job-radar.client-sync"
echo "installed and enabled $DEST (interval=86400s, capture=local client_sync)"
