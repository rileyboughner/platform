#!/usr/bin/env bash
# drift-check.sh — daily drift detection (audit item 4, 2026-12-17).
#
# Compares live state against repo definitions:
#   * containers without a compose label, or whose compose file is gone
#   * running container image repo not present in its compose definition,
#     or digest-pinned in compose but running a different digest
#   * unpinned image references in compose definitions (platform + projects)
#   * systemd user services running outside the allowlist, failed units
#     (system + user), imperative unit files in /etc/systemd/system
#   * git ahead/behind for platform, dotfiles, weave, reel; non-repo projects
#   * imperative nix profile installs, orphan docker networks
#
# Findings matching drift-allowlist.txt (substring|reason) are logged as
# allowlisted, not reported. ntfy (server-alerts) is notified only when the
# set of findings CHANGES vs the previous run, so known drift does not nag
# daily. Full report always logged to ~/.local/state/drift-check/.
# Exit 0 if the check ran (drift or not); 1 only on script error.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ALLOWLIST="$SCRIPT_DIR/drift-allowlist.txt"
STATE_DIR="$HOME/.local/state/drift-check"
mkdir -p "$STATE_DIR"
LOG="$STATE_DIR/drift-$(date +%F).log"
FINDINGS_FILE="$(mktemp)"
trap 'rm -f "$FINDINGS_FILE"' EXIT

finding() { echo "$1" >> "$FINDINGS_FILE"; }

# --- containers vs compose ----------------------------------------------------
while IFS='|' read -r name image project config_files; do
  [ -n "$name" ] || continue
  if [ -z "$project" ]; then
    # Ephemeral CI tool containers (docker run --rm) are not services.
    case "$image" in
      aquasec/trivy:*|koalaman/shellcheck:*) continue ;;
    esac
    case "$name" in
      GITEA-ACTIONS-*) continue ;; # act_runner job container
    esac
    finding "container '$name' ($image) has no compose label (not compose-defined)"
    continue
  fi
  # config_files may be comma-separated; check the first.
  cfg="${config_files%%,*}"
  if [ -n "$cfg" ] && [ ! -f "$cfg" ]; then
    finding "container '$name': compose file missing on disk: $cfg"
    continue
  fi
  # Running image repo (strip tag/digest) must appear in its compose file.
  repo="${image%%@*}"; repo="${repo%:*}"
  # Docker Hub shorthand: strip docker.io/ and library/ prefixes for matching.
  short="${repo#docker.io/}"; short="${short#library/}"
  if [ -n "$cfg" ] && ! grep -qF "$short" "$cfg"; then
    finding "container '$name' running image '$image' not found in $cfg"
    continue
  fi
  # Digest pin check: if compose pins this repo by digest, the running
  # image must carry that digest in RepoDigests (local builds exempt).
  if [ -n "$cfg" ]; then
    pin="$(grep -E "image:.*${short}(@|:)" "$cfg" | grep -oE 'sha256:[0-9a-f]{64}' | head -1)"
    if [ -n "$pin" ]; then
      digests="$(docker image inspect "$image" --format '{{join .RepoDigests " "}}' 2>/dev/null)"
      case "$digests" in
        *"$pin"*) : ;;
        "") : ;; # local image, no repo digests
        *) finding "container '$name' digest drift: compose pins $pin, running digests: $digests" ;;
      esac
    fi
  fi
done < <(docker ps -a --format '{{.Names}}|{{.Image}}|{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.project.config_files"}}')

# --- unpinned images in definitions -------------------------------------------
while IFS= read -r line; do
  # line: file:image-ref
  file="${line%%:*}"; ref="${line#*:}"
  ref="${ref%% *}"  # strip trailing comment
  case "$ref" in
    *@sha256:*) : ;;  # digest pinned
    *:*)
      tag="${ref##*:}"
      case "$tag" in
        latest|stable|master|main|edge|nightly|preview*|release)
          finding "unpinned image '$ref' in $file (floating tag)" ;;
        [0-9]|[0-9][0-9])
          finding "loosely pinned image '$ref' in $file (major-only tag)" ;;
        *-alpine|*-slim)
          # e.g. python:3-alpine floats within a major; x.y.z-alpine is fine.
          case "$tag" in
            [0-9]*.[0-9]*.[0-9]*-*) : ;;
            *) finding "loosely pinned image '$ref' in $file (floating minor)" ;;
          esac ;;
      esac ;;
    *)
      finding "unpinned image '$ref' in $file (no tag)" ;;
  esac
done < <(
  for root in "$HOME/.platform" "$HOME/projects"; do
    find "$root" -maxdepth 6 \( -iname '*compose*.yml' -o -iname '*compose*.yaml' \) \
      -not -path '*/.git/*' -not -path '*/node_modules/*' 2>/dev/null
  done | sort -u | while IFS= read -r f; do
    grep -HE '^[[:space:]]*image:[[:space:]]*' "$f" \
      | sed -E 's/^([^:]+):[[:space:]]*image:[[:space:]]*/\1:/'
  done
)

# --- systemd --------------------------------------------------------------------
while IFS= read -r unit; do
  [ -n "$unit" ] || continue
  finding "user service running outside allowlist: $unit"
done < <(systemctl --user list-units --type=service --state=running --no-legend --no-pager \
           | awk '{print $1}')

for scope in "" "--user"; do
  while IFS= read -r unit; do
    [ -n "$unit" ] || continue
    finding "failed unit (${scope:-system}): $unit"
  done < <(systemctl $scope list-units --failed --no-legend --no-pager 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i ~ /\.(service|timer|target|socket|mount)$/) {print $i; break}}')
done

# Imperative system unit files: on NixOS everything in /etc/systemd/system
# is a symlink into the nix store; a regular file means hand-installed.
while IFS= read -r f; do
  [ -n "$f" ] || continue
  finding "imperative unit file (not nix-declared): $f"
done < <(find /etc/systemd/system -maxdepth 1 -type f 2>/dev/null)

# --- git state ------------------------------------------------------------------
git_state() { # path label remote branch
  local path="$1" label="$2" remote="$3" branch="$4"
  if [ ! -d "$path/.git" ]; then
    finding "$label: $path is not a git repository"
    return
  fi
  timeout 30 git -C "$path" fetch --quiet "$remote" 2>/dev/null \
    || finding "$label: git fetch $remote failed"
  local counts ahead behind
  counts="$(git -C "$path" rev-list --left-right --count "$branch...$remote/$branch" 2>/dev/null)"
  ahead="$(echo "$counts" | awk '{print $1}')"; behind="$(echo "$counts" | awk '{print $2}')"
  [ "${ahead:-0}" -gt 0 ] 2>/dev/null && finding "$label: $ahead commit(s) ahead of $remote/$branch (unpushed)"
  [ "${behind:-0}" -gt 0 ] 2>/dev/null && finding "$label: $behind commit(s) behind $remote/$branch"
  local dirty
  dirty="$(git -C "$path" status --porcelain | grep -vc '^??' || true)"
  [ "${dirty:-0}" -gt 0 ] 2>/dev/null && finding "$label: $dirty modified tracked file(s) uncommitted"
}
git_state "$HOME/.platform" "platform" origin main
git_state "$HOME/.platform" "platform(gitea)" gitea main
git_state "$HOME/.dotfiles" "dotfiles" origin master
git_state "$HOME/projects/weave" "weave" origin main
git_state "$HOME/projects/reel" "reel" origin main
for p in beast movie-wheel; do
  [ -d "$HOME/projects/$p/.git" ] || finding "project '$p' is not a git repository (compose definition only on this disk)"
done

# --- imperative nix profile installs ---------------------------------------------
while IFS= read -r line; do
  [ -n "$line" ] || continue
  finding "imperative nix profile install: $line"
done < <(nix profile list --json 2>/dev/null | jq -r '.elements | keys[]' 2>/dev/null)

# --- orphan docker networks -------------------------------------------------------
used_networks="$(docker ps -aq | xargs -r docker inspect \
  --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' 2>/dev/null | sort -u)"
while IFS= read -r net; do
  case "$net" in bridge|host|none) continue ;; esac
  if ! printf '%s\n' "$used_networks" | grep -qx "$net"; then
    finding "orphan docker network (no containers): $net"
  fi
done < <(docker network ls --format '{{.Name}}')

# --- Gitea Actions recent failures -------------------------------------------------
# action_run.status: 1=success, 2=failure (observed); count failures in last 24h.
fails="$(docker exec -u git gitea sqlite3 -readonly /data/gitea/gitea.db \
  "SELECT count(*) FROM action_run WHERE status=2 AND updated_unix > strftime('%s','now','-1 day');" 2>/dev/null)"
if [ -n "${fails:-}" ] && [ "$fails" -gt 0 ] 2>/dev/null; then
  finding "Gitea Actions: $fails failed run(s) in last 24h"
fi

# --- allowlist filter + report -----------------------------------------------------
sort -u "$FINDINGS_FILE" -o "$FINDINGS_FILE"
REPORT="$(mktemp)"; trap 'rm -f "$FINDINGS_FILE" "$REPORT"' EXIT
{
  echo "drift-check $(date '+%F %T %Z') on $(hostname)"
} > "$REPORT"

active=0; allowed=0
ACTIVE_FILE="$STATE_DIR/findings.current"
: > "$ACTIVE_FILE"
while IFS= read -r line; do
  [ -n "$line" ] || continue
  reason=""
  if [ -f "$ALLOWLIST" ]; then
    while IFS='|' read -r pat why; do
      case "$pat" in ''|'#'*) continue ;; esac
      case "$line" in *"$pat"*) reason="$why"; break ;; esac
    done < "$ALLOWLIST"
  fi
  if [ -n "$reason" ]; then
    allowed=$((allowed+1))
    echo "allowlisted: $line  [$reason]" >> "$REPORT"
  else
    active=$((active+1))
    echo "DRIFT: $line" >> "$REPORT"
    echo "$line" >> "$ACTIVE_FILE"
  fi
done < "$FINDINGS_FILE"
echo "summary: $active drift finding(s), $allowed allowlisted" >> "$REPORT"

cat "$REPORT" | tee -a "$LOG"
cp "$REPORT" "$STATE_DIR/latest.log"

# Notify only when the active finding set changed since last run.
PREV="$STATE_DIR/findings.prev"
touch "$PREV"
if ! cmp -s "$ACTIVE_FILE" "$PREV"; then
  if [ "$active" -gt 0 ]; then
    body="$(grep '^DRIFT:' "$REPORT" | head -20)"
    "$SCRIPT_DIR/notify-ntfy.sh" "Drift detected on server ($active)" "$body" default warning || true
  else
    "$SCRIPT_DIR/notify-ntfy.sh" "Drift resolved on server" "All previous drift findings are gone." default white_check_mark || true
  fi
  cp "$ACTIVE_FILE" "$PREV"
else
  echo "drift set unchanged since last run; no notification"
fi
exit 0
