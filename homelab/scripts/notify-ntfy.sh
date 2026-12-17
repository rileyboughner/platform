#!/usr/bin/env bash
# notify-ntfy.sh — publish to the local ntfy "server-alerts" topic (item 1 alerting).
# Usage: notify-ntfy.sh "Title" "Body" [priority] [tags]
#
# Token discovery (first hit wins), token is read from file, never printed:
#   $NTFY_TOKEN_FILE, ~/.config/server-alerts/ntfy-scripts.token (item 1),
#   ~/.config/server-alerts/ntfy-token, ~/.config/server-alerts/ntfy.token,
#   ~/.platform/dotfiles/config/server-alerts/token
# A token file may contain a bare ntfy token (tk_...) or user:password.
# If no token file exists yet (item 1 not landed), log and exit 0 so callers
# (CI / drift timers) do not fail on the missing dependency.
set -u

title="${1:-server}"
body="${2:-}"
priority="${3:-default}"
tags="${4:-}"
url="${NTFY_URL:-http://127.0.0.1:8083}/${NTFY_TOPIC:-server-alerts}"

token_file=""
for cand in "${NTFY_TOKEN_FILE:-}" \
  "$HOME/.config/server-alerts/ntfy-scripts.token" \
  "$HOME/.config/server-alerts/token" \
  "$HOME/.config/server-alerts/ntfy-token" \
  "$HOME/.config/server-alerts/ntfy.token" \
  "$HOME/.platform/dotfiles/config/server-alerts/token"; do
  if [ -n "$cand" ] && [ -r "$cand" ]; then token_file="$cand"; break; fi
done

if [ -z "$token_file" ]; then
  echo "notify-ntfy: no server-alerts token file found yet; skipping publish: $title" >&2
  exit 0
fi

token="$(tr -d '[:space:]' < "$token_file")"
if [ -z "$token" ]; then
  echo "notify-ntfy: token file $token_file is empty; skipping publish: $title" >&2
  exit 0
fi

args=(-fsS --max-time 10 -H "Title: $title" -H "Priority: $priority" --data-binary "$body")
[ -n "$tags" ] && args+=(-H "Tags: $tags")
case "$token" in
  tk_*) args+=(-H "Authorization: Bearer $token") ;;
  *:*)  args+=(-u "$token") ;;
  *)    args+=(-H "Authorization: Bearer $token") ;;
esac

if curl "${args[@]}" "$url" >/dev/null; then
  echo "notify-ntfy: published to ${NTFY_TOPIC:-server-alerts}: $title"
else
  echo "notify-ntfy: publish failed (ntfy unreachable or auth rejected): $title" >&2
  exit 1
fi
