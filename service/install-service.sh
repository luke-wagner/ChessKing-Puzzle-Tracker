#!/usr/bin/env bash
# Installs the logging server as a systemd *user* service, so it starts when
# you log in and restarts if it stops. No root needed.
#
#   service/install-service.sh            install and start
#   service/install-service.sh --remove   stop and uninstall
set -euo pipefail

NAME=chessking-logger
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/$NAME.service"
PYTHON="$(command -v python3)"

if [[ "${1:-}" == "--remove" ]]; then
  systemctl --user disable --now "$NAME.service" 2>/dev/null || true
  rm -f "$UNIT"
  systemctl --user daemon-reload
  echo "Removed $NAME.service"
  exit 0
fi

mkdir -p "$UNIT_DIR"
cat > "$UNIT" <<EOF
[Unit]
Description=Chess King Learn puzzle logger (local server on 127.0.0.1:8765)
# The project lives on a network share that may mount after login: keep retrying.
StartLimitIntervalSec=0

[Service]
ExecStart=$PYTHON $REPO/server/ckserver.py
WorkingDirectory=$REPO/server
Restart=always
RestartSec=15

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now "$NAME.service"
echo "Installed $UNIT"
systemctl --user --no-pager status "$NAME.service" | head -5
