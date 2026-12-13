#!/bin/bash
# Install or update Inspoh Lite as a login item (LaunchAgent) on this Mac.
#
#   lite/install.sh            copy the app, (re)start it at http://127.0.0.1:3434
#   lite/install.sh uninstall  stop it and remove the LaunchAgent (your library is kept)
#
# The app is copied to ~/Library/Application Support/Inspoh Lite/app so launchd
# never needs access to ~/Documents. Your library (inspoh.db and media/) lives
# next to it and is never touched by this script.
set -euo pipefail

LABEL="app.inspoh.lite"
HERE="$(cd "$(dirname "$0")" && pwd)"
DATA="$HOME/Library/Application Support/Inspoh Lite"
APP="$DATA/app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PYTHON="${INSPOH_PYTHON:-/usr/bin/python3}"
DOMAIN="gui/$(id -u)"

if [ "${1:-}" = "uninstall" ]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Inspoh Lite stopped and removed from login items. Library kept in: $DATA"
  exit 0
fi

"$PYTHON" -c 'import sqlite3; sqlite3.connect(":memory:").execute("create virtual table t using fts5(a)")' \
  || { echo "This Python lacks SQLite FTS5. Set INSPOH_PYTHON to another python3."; exit 1; }

umask 077
mkdir -p "$APP/static" "$DATA/media/thumbs" "$DATA/media/clips" "$HOME/Library/LaunchAgents"
for f in server.py store.py xsync.py media.py capture.py capture_worker.mjs mcp_server.py; do
  cp "$HERE/$f" "$APP/$f"
done
cp "$HERE"/static/* "$APP/static/"
chmod 700 "$DATA" "$APP"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$APP/server.py</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PYTHONDONTWRITEBYTECODE</key><string>1</string>
  </dict>
  <key>WorkingDirectory</key><string>$APP</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$DATA/server.log</string>
  <key>StandardErrorPath</key><string>$DATA/server.log</string>
  <key>Umask</key><integer>63</integer>
</dict>
</plist>
PLIST

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
# bootout returns before launchd has fully unloaded the job; retry briefly.
for attempt in 1 2 3 4 5 6; do
  launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null && break
  [ "$attempt" = 6 ] && launchctl bootstrap "$DOMAIN" "$PLIST"
  sleep 1
done
for _ in $(seq 1 20); do
  if curl --noproxy '*' -fsS http://127.0.0.1:3434/api/status >/dev/null 2>&1; then
    echo "Inspoh Lite is running: http://127.0.0.1:3434"
    exit 0
  fi
  sleep 0.5
done
echo "Inspoh Lite did not answer yet. Check: $DATA/server.log (is something else using port 3434?)"
exit 1
