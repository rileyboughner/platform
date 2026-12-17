#!/run/current-system/sw/bin/bash
# heartbeat.sh — external dead-man's switch pings (Item 1, 2026-12-17).
# User timer, every 5 min. URLs come from
# ~/.config/server-alerts/heartbeat.env (mode 600, server only):
#   HEARTBEAT_URL=https://hc-ping.com/<uuid>          # box/tunnel alive
#   BACKUP_HEARTBEAT_URL=https://hc-ping.com/<uuid>   # backup fresh
# Absent/empty URL = no-op (logged). Nothing is signed up automatically;
# Riley creates the checks (e.g. healthchecks.io free tier) and pastes
# the ping URLs into that file. Suggested periods: heartbeat 10 min
# period / 5 min grace; backup 1 day period / 6h grace.
set -uo pipefail
export PATH="/run/current-system/sw/bin:$PATH"

ENV_FILE="${HEARTBEAT_ENV_FILE:-$HOME/.config/server-alerts/heartbeat.env}"
HEARTBEAT_URL=""
BACKUP_HEARTBEAT_URL=""
if [[ -r "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  . "$ENV_FILE"
fi

ping() { curl -fsS -m 15 --retry 2 "$1" >/dev/null; }

if [[ -n "$HEARTBEAT_URL" ]]; then
  ping "$HEARTBEAT_URL" || echo "heartbeat: HEARTBEAT_URL ping failed" >&2
else
  echo "heartbeat: HEARTBEAT_URL not set in $ENV_FILE, no-op"
fi

if [[ -n "$BACKUP_HEARTBEAT_URL" ]]; then
  # Only ping while the newest backup success is <26h old; when backups
  # go stale the pings stop and the external check alerts.
  newest=0
  for marker in /mnt/backup/.last-success "$HOME/.local/state/tank-backup/last-success"; do
    if [[ -f "$marker" ]]; then
      mtime="$(stat -c %Y "$marker" 2>/dev/null || echo 0)"
      (( mtime > newest )) && newest=$mtime
    fi
  done
  age=$(( $(date +%s) - newest ))
  if (( newest > 0 && age < 26 * 3600 )); then
    ping "$BACKUP_HEARTBEAT_URL" || echo "heartbeat: BACKUP_HEARTBEAT_URL ping failed" >&2
  else
    echo "heartbeat: backup marker stale (age ${age}s), not pinging BACKUP_HEARTBEAT_URL"
  fi
else
  echo "heartbeat: BACKUP_HEARTBEAT_URL not set in $ENV_FILE, no-op"
fi
