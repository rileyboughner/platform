#!/run/current-system/sw/bin/bash
# ntfy-notify.sh — publish one notification to the server-alerts topic.
# Usage: ntfy-notify.sh <priority 1-5> <title> <message> [tags]
# Token: ~/.config/server-alerts/ntfy.env (mode 600, server only;
# user `server-scripts`, write-only on server-alerts). Works as admin
# (user timer / manual) and as root (tank-backup system service).
set -uo pipefail
export PATH="/run/current-system/sw/bin:$PATH"

ENV_FILE="${NTFY_ENV_FILE:-/home/admin/.config/server-alerts/ntfy.env}"
if [[ ! -r "$ENV_FILE" ]]; then
  echo "ntfy-notify: $ENV_FILE not readable, skipping notification" >&2
  exit 0
fi
# shellcheck disable=SC1090
. "$ENV_FILE"

priority="${1:-3}"
title="${2:-server}"
message="${3:-}"
tags="${4:-}"

args=(-fsS -m 15
  -H "Authorization: Bearer $NTFY_TOKEN"
  -H "Title: $title"
  -H "Priority: $priority")
[[ -n "$tags" ]] && args+=(-H "Tags: $tags")
args+=(--data-binary "$message" "$NTFY_URL/$NTFY_TOPIC")

curl "${args[@]}" >/dev/null
