#!/run/current-system/sw/bin/bash
# pixel-adb-reconnect.sh — keep ADB connected to Riley's Pixel 10 Pro.
# User timer, every 2 min (pixel-adb-reconnect.timer). Same pattern as
# s22-adb-reconnect.sh.
#
# Why: Android wireless debugging picks a new random port every time the
# toggle flips, and turns itself off on reboot. Pairing (admin@server,
# 2026-12-18) persists, so reconnecting only needs the current port.
#
# Discovery order:
#   1. Already connected (adb devices) -> save port, done.
#   2. Last known port (~/.local/state/pixel-adb/port).
#   3. TCP scan of the phone's tailnet IP, ports 30000-60999, trying
#      `adb connect` on each open port (adb here has no mDNS, and mDNS
#      would not cross Tailscale anyway).
#
# Limitation: after a phone reboot (or toggling wireless debugging off)
# debugging is OFF until Riley flips the toggle once; this script then
# logs and exits 0, and reconnects on its own once the toggle is back on.
set -uo pipefail
export PATH="/run/current-system/sw/bin:$HOME/.nix-profile/bin:$PATH"

IP="${PIXEL_IP:-100.73.82.64}"
STATE_DIR="$HOME/.local/state/pixel-adb"
PORT_FILE="$STATE_DIR/port"
mkdir -p "$STATE_DIR"

exec 9>"$STATE_DIR/lock"
flock -n 9 || exit 0

log() { echo "$(date '+%F %T') pixel-adb: $*"; }

ADB=""
if [[ -x "$HOME/.nix-profile/bin/adb" ]]; then
  ADB="$HOME/.nix-profile/bin/adb"
elif command -v adb >/dev/null 2>&1; then
  ADB="$(command -v adb)"
else
  log "adb not found (nix profile install nixpkgs#android-tools)"
  exit 0
fi

connected_port() {
  "$ADB" devices 2>/dev/null | awk -v ip="$IP" '
    $2 == "device" && index($1, ip ":") == 1 {
      split($1, a, ":"); print a[2]; exit
    }'
}

save_port() { echo "$1" >"$PORT_FILE"; }

try_connect() {
  local port="$1"
  timeout 10 "$ADB" connect "$IP:$port" >/dev/null 2>&1 || true
  [[ "$(connected_port)" == "$port" ]]
}

port="$(connected_port)"
if [[ -n "$port" ]]; then
  save_port "$port"
  exit 0
fi

# Drop stale offline entry so adb connect to a new port is clean.
"$ADB" disconnect "$IP" >/dev/null 2>&1 || true

last=""
[[ -r "$PORT_FILE" ]] && last="$(cat "$PORT_FILE")"
if [[ -n "$last" ]] && try_connect "$last"; then
  log "reconnected on last known port $last"
  save_port "$last"
  exit 0
fi

log "not connected (last port ${last:-none}); scanning $IP:30000-60999"
open_ports="$(
  seq 30000 60999 | xargs -P 400 -I{} \
    /run/current-system/sw/bin/bash -c \
    'timeout 1 bash -c "exec 3<>/dev/tcp/'"$IP"'/{}" 2>/dev/null && echo {}' \
    2>/dev/null | sort -n
)"
for port in $open_ports; do
  [[ "$port" == "$last" ]] && continue
  if try_connect "$port"; then
    log "reconnected on scanned port $port"
    save_port "$port"
    exit 0
  fi
done

log "phone not reachable on any scanned port; wireless debugging is probably off - flip the toggle on the phone once"
exit 0
