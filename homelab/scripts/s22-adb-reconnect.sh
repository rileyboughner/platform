#!/run/current-system/sw/bin/bash
# s22-adb-reconnect.sh — keep ADB connected to the S22 Ultra desk dashboard.
# User timer, every 2 min (s22-adb-reconnect.timer).
#
# Why: Android wireless debugging picks a new random port every time the
# toggle flips, and turns itself off on reboot. Pairing (admin@server)
# persists, so reconnecting only needs the current port.
#
# Discovery order:
#   1. Already connected (adb devices) -> save port, done.
#   2. Last known port (~/.local/state/s22-adb/port).
#   3. TCP scan of the phone's tailnet IP, ports 30000-60999, trying
#      `adb connect` on each open port. This build of adb has no mDNS
#      support ("adb mdns is not supported"), and mDNS would not cross
#      Tailscale anyway, so scanning the one known IP is the fallback.
#
# Limitation: after a phone reboot wireless debugging is OFF until Riley
# flips the toggle once (no root, US SM-S908U). This script then logs and
# exits 0; it reconnects on its own once the toggle is back on.
set -uo pipefail
export PATH="/run/current-system/sw/bin:$HOME/.nix-profile/bin:$PATH"

IP="${S22_IP:-100.67.223.106}"
STATE_DIR="$HOME/.local/state/s22-adb"
PORT_FILE="$STATE_DIR/port"
mkdir -p "$STATE_DIR"

# One run at a time (scan can take ~30s worst case).
exec 9>"$STATE_DIR/lock"
flock -n 9 || exit 0

log() { echo "$(date '+%F %T') s22-adb: $*"; }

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

apply_settings() {
  # Self-heal the settings that keep the dashboard reachable/awake.
  "$ADB" -s "$IP:$1" shell settings put global adb_wifi_enabled 1 >/dev/null 2>&1 || true
  "$ADB" -s "$IP:$1" shell settings put global stay_on_while_plugged_in 15 >/dev/null 2>&1 || true
  # Fully Kiosk resets rotation to auto/portrait on every start, which
  # squeezes the landscape dashboard into portrait (Riley, 2026-12-18:
  # "UI got messed up"). Re-lock landscape every timer run.
  "$ADB" -s "$IP:$1" shell settings put system accelerometer_rotation 0 >/dev/null 2>&1 || true
  "$ADB" -s "$IP:$1" shell settings put system user_rotation 1 >/dev/null 2>&1 || true
}

try_connect() {
  local port="$1"
  timeout 10 "$ADB" connect "$IP:$port" >/dev/null 2>&1 || true
  [[ "$(connected_port)" == "$port" ]]
}

# 1. Already connected?
port="$(connected_port)"
if [[ -n "$port" ]]; then
  save_port "$port"
  apply_settings "$port"
  exit 0
fi

# 2. Last known port.
last=""
[[ -r "$PORT_FILE" ]] && last="$(cat "$PORT_FILE")"
if [[ -n "$last" ]] && try_connect "$last"; then
  log "reconnected on last known port $last"
  apply_settings "$last"
  save_port "$last"
  exit 0
fi

# 3. Scan for the new wireless-debugging port.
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
    apply_settings "$port"
    save_port "$port"
    exit 0
  fi
done

log "phone not reachable on any scanned port; wireless debugging is probably off (reboot?) - flip the toggle on the phone once"
exit 0
