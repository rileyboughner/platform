#!/run/current-system/sw/bin/bash
# tank-backup.sh — nightly backup of /mnt/tank service state to /mnt/backup.
#
# Phase 1 expansion, 2026-12-17 (server audit). Scope:
#   pictures (immich library, minus regenerable thumbs/encoded-video),
#   files, gitea, nextcloud (pg_dump + data/config/custom_apps),
#   authentik (pg_dump via kubectl), homeassistant, jellyfin config
#   (/mnt/tank/config/jellyfin), arr configs, radicale, ntfy, syncthing,
#   audiobookshelf, dashboard, goals/jobs/practice/class, minecraft,
#   weave/reel/beast (named Docker volumes AND /mnt/tank/services/<name>
#   bind mounts, whichever exist — stays correct after the bind-mount move).
# Media library and VMs are intentionally NOT backed up.
#
# Deletions/replacements propagate via rsync --delete --backup
# --backup-dir=/mnt/backup/.snapshots/<date>/<area>, pruned after 7 days.
#
# Execution modes:
#   * Non-root (systemd user timer, 03:30): admin cannot write /mnt/backup,
#     so dumps are staged as admin, then this script re-execs itself as root
#     inside a throwaway container (docker group) with /mnt/tank ro,
#     /mnt/backup rw, docker volumes ro, /nix ro for the rsync binary.
#     Once the NixOS system service points at this script (Riley's rebuild),
#     the user-timer run detects that and exits as a no-op.
#   * Root (NixOS system service, 03:00, after rebuild): dumps + rsync
#     directly on the host. Needs rsync/docker/kubectl/gzip/flock on PATH
#     (set in ~/.dotfiles/nixos/modules/tank-backup.nix).
set -uo pipefail

export PATH="/run/current-system/sw/bin:$PATH"
RSYNC="${RSYNC:-rsync}"
DEST="/mnt/backup"
SNAP_DATE="${TANK_BACKUP_DATE:-$(date +%F)}"
SNAP="$DEST/.snapshots/$SNAP_DATE"
FAILURES=()

log() { echo "[tank-backup $(date '+%F %T')] $*"; }
fail() { log "FAIL: $*"; FAILURES+=("$*"); }

# Alerting glue (Item 1, 2026-12-17): success markers feed the
# backup-staleness alert (server-alerts-exporter.sh reads the newest of
# /mnt/backup/.last-success and ~/.local/state/tank-backup/last-success);
# failures page via ntfy. Backup scope unchanged.
notify_failure() {
  /home/admin/.platform/homelab/scripts/ntfy-notify.sh 5 \
    "tank-backup FAILED" \
    "tank-backup failed on server: $1. Check: systemctl status tank-backup.service" \
    rotating_light || true
}

# ---------------------------------------------------------------- dumps ----
# Stage consistent pg_dumps. On failure the staging file is removed so the
# previous backup dump stays untouched (dumps rsync has no --delete).
dump_nextcloud() {
  local out="$STAGING/nextcloud.sql.gz"
  # Nextcloud taken down Dec 18, 2026 (not removed): skip, don't fail/page.
  if [[ "$(docker inspect -f '{{.State.Running}}' nextcloud-db 2>/dev/null)" != "true" ]]; then
    log "skip nextcloud pg_dump: nextcloud-db not running"; return
  fi
  if docker exec nextcloud-db pg_dump -U nextcloud nextcloud 2>/dev/null \
       | gzip -c > "$out.tmp" && gzip -t "$out.tmp" 2>/dev/null; then
    mv "$out.tmp" "$out"; log "dump nextcloud ok ($(du -h "$out" | cut -f1))"
  else
    rm -f "$out.tmp" "$out"; fail "nextcloud pg_dump"
  fi
}

dump_authentik() {
  local out="$STAGING/authentik.sql.gz"
  # Authentik taken down Dec 18, 2026 (scaled 0/0): skip, don't fail/page.
  if [[ "$(kubectl -n authentik get pod authentik-postgresql-0 -o jsonpath='{.status.phase}' 2>/dev/null)" != "Running" ]]; then
    log "skip authentik pg_dump: authentik-postgresql-0 not running"; return
  fi
  # Password stays inside the pod (read from its secret file, never printed).
  if kubectl -n authentik exec authentik-postgresql-0 -- \
       sh -c 'PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")" pg_dump -U authentik authentik' \
       2>/dev/null | gzip -c > "$out.tmp" && gzip -t "$out.tmp" 2>/dev/null; then
    mv "$out.tmp" "$out"; log "dump authentik ok ($(du -h "$out" | cut -f1))"
  else
    rm -f "$out.tmp" "$out"; fail "authentik pg_dump"
  fi
}

make_dumps() {
  mkdir -p "$STAGING"; chmod 700 "$STAGING" 2>/dev/null || true
  dump_nextcloud
  dump_authentik
}

# ------------------------------------------------------------- rsyncing ----
# sync_area <name> <src> <dest> [exclude ...]
sync_area() {
  local name="$1" src="$2" dest="$3"; shift 3
  if [[ ! -d "$src" ]]; then fail "$name: source $src missing"; return; fi
  mkdir -p "$dest" "$SNAP/$name"
  local excl=() e
  for e in "$@"; do excl+=("--exclude=$e"); done
  log "sync $name: $src -> $dest"
  "$RSYNC" -a --delete --delete-excluded --backup --backup-dir="$SNAP/$name" \
    --human-readable --stats "${excl[@]}" "$src/" "$dest/"
  local rc=$?
  # 24 = some source files vanished mid-copy (live DBs); not a failure.
  if [[ $rc -ne 0 && $rc -ne 24 ]]; then fail "$name rsync rc=$rc"; fi
  log "sync $name done, dest $(du -sh "$dest" 2>/dev/null | cut -f1)"
}

# Optional area: only if the source exists (weave/reel/beast in both homes).
sync_optional() {
  local name="$1" src="$2" dest="$3"; shift 3
  if [[ -d "$src" ]]; then sync_area "$name" "$src" "$dest" "$@";
  else log "skip $name: $src does not exist"; fi
}

run_syncs() {
  # Previously covered areas (now with --delete + snapshot safety).
  sync_area pictures /mnt/tank/services/immich/library "$DEST/pictures" \
    'thumbs/' 'encoded-video/'
  sync_area files /mnt/tank/files "$DEST/files"
  sync_area gitea /mnt/tank/services/gitea "$DEST/gitea"

  # Database dumps staged by make_dumps (no --delete: a failed dump must
  # never delete the last good one; replaced dumps land in the snapshot).
  mkdir -p "$DEST/dumps" "$SNAP/dumps"
  local dumps=("$STAGING"/*.sql.gz)
  if [[ -e "${dumps[0]}" ]]; then
    log "sync dumps: $STAGING -> $DEST/dumps"
    "$RSYNC" -a --backup --backup-dir="$SNAP/dumps" \
      --human-readable --stats "${dumps[@]}" "$DEST/dumps/" \
      || fail "dumps rsync rc=$?"
  else
    log "skip dumps: none staged (services down); last good dumps kept"
  fi

  # Nextcloud: data + config + custom apps (DB via pg_dump, app code and
  # raw db dir intentionally excluded).
  sync_area services/nextcloud/data /mnt/tank/services/nextcloud/data \
    "$DEST/services/nextcloud/data" 'appdata_*/preview/'
  sync_area services/nextcloud/config /mnt/tank/services/nextcloud/nextcloud/config \
    "$DEST/services/nextcloud/config"
  sync_optional services/nextcloud/custom_apps \
    /mnt/tank/services/nextcloud/nextcloud/custom_apps \
    "$DEST/services/nextcloud/custom_apps"

  sync_area services/homeassistant /mnt/tank/services/homeassistant \
    "$DEST/services/homeassistant" 'config/.cache/' 'config/deps/' \
    '*.log' '*.log.1'

  # Jellyfin runs in k3s; live config is the hostPath PV, not
  # /mnt/tank/services/jellyfin (stale pre-k8s copy, not backed up).
  sync_area config/jellyfin /mnt/tank/config/jellyfin "$DEST/config/jellyfin" \
    'metadata/' 'log/' 'transcodes/' 'cache/'

  # Arr / media-stack configs (artwork + logs are regenerable).
  local svc
  for svc in radarr sonarr lidarr prowlarr readarr qbittorrent jellyseer; do
    sync_area "services/$svc" "/mnt/tank/services/$svc" "$DEST/services/$svc" \
      'logs/' 'logs.db' 'logs.db-*' 'MediaCover/' 'cache.db' '*.log'
  done

  for svc in radicale ntfy syncthing audiobookshelf dashboard \
             goals jobs practice class; do
    sync_area "services/$svc" "/mnt/tank/services/$svc" "$DEST/services/$svc" \
      '*.log'
  done

  sync_area services/minecraft /mnt/tank/services/minecraft \
    "$DEST/services/minecraft" 'data/logs/' 'data/cache/'

  # weave/reel/beast: cover named volumes now and bind mounts after the
  # planned move to /mnt/tank/services/<name>; both are synced if present.
  local app vol
  for app in weave reel beast; do
    case "$app" in
      weave) vol="docker_weave-config" ;;
      reel)  vol="reel_reel-config" ;;
      beast) vol="docker_beast-data" ;;
    esac
    sync_optional "volumes/$app" "/var/lib/docker/volumes/$vol/_data" \
      "$DEST/volumes/$app" 'cache/'
    sync_optional "services/$app" "/mnt/tank/services/$app" \
      "$DEST/services/$app" 'cache/'
  done
}

prune_snapshots() {
  local cutoff d name
  cutoff="$(date -d "$SNAP_DATE -7 days" +%F)"
  for d in "$DEST/.snapshots"/*/; do
    [[ -d "$d" ]] || continue
    name="$(basename "$d")"
    if [[ "$name" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && "$name" < "$cutoff" ]]; then
      log "prune snapshot $name (older than 7 days)"
      rm -rf "$d"
    fi
  done
}

# Root-side work: lock on the backup drive so a system-service run and a
# user-timer container run can never overlap.
run_as_root() {
  mkdir -p "$DEST/.snapshots"
  exec 8>"$DEST/.tank-backup.lock"
  if ! flock -n 8; then
    log "another tank-backup run holds the lock; exiting"
    exit 0
  fi
  run_syncs
  prune_snapshots
  if [[ ${#FAILURES[@]} -gt 0 ]]; then
    log "completed with failures: ${FAILURES[*]}"
    exit 1
  fi
  touch "$DEST/.last-success" 2>/dev/null || true
  log "completed OK; /mnt/backup now $(du -sh "$DEST" 2>/dev/null | cut -f1) total"
}

# ----------------------------------------------------------------- main ----
if [[ "${TANK_BACKUP_INNER:-}" == "1" ]]; then
  # Inside the throwaway root container; dumps already staged at /staging.
  STAGING="/staging"
  run_as_root
  exit $?
fi

if [[ $EUID -eq 0 ]]; then
  # Host root (NixOS system service after Riley's rebuild).
  export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
  STAGING="$(mktemp -d /var/tmp/tank-backup.XXXXXX)"
  trap 'rm -rf "$STAGING"' EXIT
  make_dumps
  run_as_root
  rc=$?
  if [[ $rc -ne 0 ]]; then notify_failure "root run rc=$rc"; fi
  exit $rc
fi

# Non-root (user timer / manual run).
# After Riley rebuilds NixOS with the updated module, the 03:00 system
# service runs this same script as root; make the 03:30 user run a no-op.
if [[ -z "${TANK_BACKUP_FORCE:-}" ]] \
   && grep -qs "homelab/scripts/tank-backup.sh" /etc/systemd/system/tank-backup.service; then
  log "system tank-backup.service already runs this script; user run is a no-op"
  exit 0
fi

STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/tank-backup"
mkdir -p "$STATE_DIR"
exec 9>"$STATE_DIR/lock"
if ! flock -n 9; then
  log "another tank-backup run is in progress; exiting"
  exit 0
fi

STAGING="$STATE_DIR/staging"
make_dumps

# Re-exec as root in a throwaway container: /mnt/backup is root-owned and
# admin has no sudo, but is in the docker group. Host nix binaries are
# mounted ro so the container needs no rsync of its own.
SCRIPT_PATH="$(readlink -f "$0")"
BASH_BIN="$(readlink -f "$(command -v bash)")"
RSYNC_BIN="$(readlink -f "$(command -v rsync)")"
INNER_PATH=""
for c in bash rsync find flock date grep; do
  INNER_PATH="$INNER_PATH:$(dirname "$(readlink -f "$(command -v "$c")")")"
done
INNER_PATH="${INNER_PATH#:}"

log "starting root container for rsync phase"
docker run --rm --name "tank-backup-inner-$$" \
  -e TANK_BACKUP_INNER=1 \
  -e TANK_BACKUP_DATE="$SNAP_DATE" \
  -e RSYNC="$RSYNC_BIN" \
  -e PATH="$INNER_PATH" \
  -v /mnt/tank:/mnt/tank:ro \
  -v /mnt/backup:/mnt/backup \
  -v /var/lib/docker/volumes:/var/lib/docker/volumes:ro \
  -v "$STAGING":/staging:ro \
  -v "$SCRIPT_PATH":/tank-backup.sh:ro \
  -v /nix:/nix:ro \
  -v /etc/localtime:/etc/localtime:ro \
  --entrypoint "$BASH_BIN" \
  "${TANK_BACKUP_IMAGE:-python:3-alpine}" /tank-backup.sh
rc=$?
if [[ $rc -ne 0 ]]; then fail "container rsync phase rc=$rc"; fi
if [[ ${#FAILURES[@]} -gt 0 ]]; then
  log "completed with failures: ${FAILURES[*]}"
  notify_failure "${FAILURES[*]}"
  exit 1
fi
touch "$STATE_DIR/last-success" 2>/dev/null || true
log "completed OK"
