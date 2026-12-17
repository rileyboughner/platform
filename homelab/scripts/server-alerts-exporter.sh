#!/run/current-system/sw/bin/bash
# server-alerts-exporter.sh — host metrics for Prometheus via the
# node-exporter textfile collector (Item 1, 2026-12-17).
#
# Docker has no metrics exporter since cAdvisor was removed, and
# backup/btrfs/cloudflared state lives on the host, so this script
# (user timer, every 5 min) writes server_alerts.prom atomically into
# ~/.local/state/server-alerts/textfile/, which node-exporter mounts
# read-only (see homelab/services/kubernetes/monitoring/values-alerting.yaml).
# Alert rules: homelab/services/kubernetes/monitoring/prometheusrule-server-alerts.yaml
set -uo pipefail
export PATH="/run/current-system/sw/bin:$PATH"

TEXTFILE_DIR="${SERVER_ALERTS_TEXTFILE_DIR:-$HOME/.local/state/server-alerts/textfile}"
EXPECTED_FILE="${SERVER_ALERTS_EXPECTED:-$HOME/.config/server-alerts/expected-containers.txt}"
mkdir -p "$TEXTFILE_DIR"
OUT="$TEXTFILE_DIR/server_alerts.prom"
TMP="$OUT.tmp.$$"
trap 'rm -f "$TMP"' EXIT

{
  echo "# HELP docker_containers_running Running docker containers."
  echo "# TYPE docker_containers_running gauge"
  running="$(docker ps -q 2>/dev/null | wc -l)"
  echo "docker_containers_running ${running//[[:space:]]/}"

  echo "# HELP docker_containers_unhealthy Running containers reporting unhealthy."
  echo "# TYPE docker_containers_unhealthy gauge"
  unhealthy="$(docker ps --filter health=unhealthy -q 2>/dev/null | wc -l)"
  echo "docker_containers_unhealthy ${unhealthy//[[:space:]]/}"

  # Expected containers: explicit list, because minecraft/frigate are
  # intentionally stopped despite restart=unless-stopped. Edit
  # ~/.config/server-alerts/expected-containers.txt when services change.
  echo "# HELP docker_expected_container_up 1 if an expected container is running."
  echo "# TYPE docker_expected_container_up gauge"
  down=0
  if [[ -f "$EXPECTED_FILE" ]]; then
    running_names="$(docker ps --format '{{.Names}}' 2>/dev/null)"
    while IFS= read -r name; do
      [[ -z "$name" || "$name" == \#* ]] && continue
      if grep -qx "$name" <<<"$running_names"; then
        echo "docker_expected_container_up{name=\"$name\"} 1"
      else
        echo "docker_expected_container_up{name=\"$name\"} 0"
        down=$((down + 1))
      fi
    done < "$EXPECTED_FILE"
  fi
  echo "# HELP docker_expected_containers_down Expected containers not running."
  echo "# TYPE docker_expected_containers_down gauge"
  echo "docker_expected_containers_down $down"

  echo "# HELP cloudflared_container_up 1 if the cloudflared container is running."
  echo "# TYPE cloudflared_container_up gauge"
  if [[ "$(docker inspect -f '{{.State.Running}}' cloudflared 2>/dev/null)" == "true" ]]; then
    echo "cloudflared_container_up 1"
  else
    echo "cloudflared_container_up 0"
  fi

  # End-to-end tunnel check: public ntfy health via Cloudflare.
  echo "# HELP tunnel_public_health_up 1 if https://ntfy.rileyboughner.dev/v1/health is healthy."
  echo "# TYPE tunnel_public_health_up gauge"
  if curl -fsS -m 10 https://ntfy.rileyboughner.dev/v1/health 2>/dev/null | grep -q '"healthy":true'; then
    echo "tunnel_public_health_up 1"
  else
    echo "tunnel_public_health_up 0"
  fi

  # Backup freshness: newest success marker across the root system run
  # (/mnt/backup/.last-success, written by tank-backup.sh run_as_root)
  # and the user run (~/.local/state/tank-backup/last-success).
  echo "# HELP tank_backup_last_success_timestamp_seconds Unix time of last successful tank-backup."
  echo "# TYPE tank_backup_last_success_timestamp_seconds gauge"
  newest=0
  for marker in /mnt/backup/.last-success "$HOME/.local/state/tank-backup/last-success"; do
    if [[ -f "$marker" ]]; then
      mtime="$(stat -c %Y "$marker" 2>/dev/null || echo 0)"
      (( mtime > newest )) && newest=$mtime
    fi
  done
  if (( newest > 0 )); then
    echo "tank_backup_last_success_timestamp_seconds $newest"
  fi

  # btrfs device error counters (readable unprivileged) and last scrub.
  echo "# HELP btrfs_device_errors_total Sum of btrfs device error counters per mount."
  echo "# TYPE btrfs_device_errors_total gauge"
  echo "# HELP btrfs_scrub_last_finish_timestamp_seconds Unix time the last btrfs scrub finished (absent if never)."
  echo "# TYPE btrfs_scrub_last_finish_timestamp_seconds gauge"
  for mount in /mnt/tank /mnt/backup; do
    total="$(btrfs device stats "$mount" 2>/dev/null | awk '{s += $NF} END {print s + 0}')"
    echo "btrfs_device_errors_total{mountpoint=\"$mount\"} ${total:-0}"
    # Scrub status line looks like: "Scrub started:    Mon Dec  1 03:00:00 2025"
    # plus "Status:           finished" when complete. Only emit when finished.
    scrub="$(btrfs scrub status "$mount" 2>/dev/null)"
    if grep -qi 'status:.*finished' <<<"$scrub"; then
      started="$(grep -i 'scrub started:' <<<"$scrub" | sed 's/^[^:]*:[[:space:]]*//')"
      duration="$(grep -i '^Duration:' <<<"$scrub" | sed 's/^[^:]*:[[:space:]]*//')"
      start_epoch="$(date -d "$started" +%s 2>/dev/null || echo 0)"
      # Duration format HH:MM:SS
      dur_sec=0
      if [[ "$duration" =~ ^([0-9]+):([0-9]+):([0-9]+)$ ]]; then
        dur_sec=$((10#${BASH_REMATCH[1]} * 3600 + 10#${BASH_REMATCH[2]} * 60 + 10#${BASH_REMATCH[3]}))
      fi
      if (( start_epoch > 0 )); then
        echo "btrfs_scrub_last_finish_timestamp_seconds{mountpoint=\"$mount\"} $((start_epoch + dur_sec))"
      fi
    fi
  done

  echo "# HELP server_alerts_exporter_last_run_timestamp_seconds Unix time of last exporter run."
  echo "# TYPE server_alerts_exporter_last_run_timestamp_seconds gauge"
  echo "server_alerts_exporter_last_run_timestamp_seconds $(date +%s)"
} > "$TMP"

chmod 644 "$TMP"
mv "$TMP" "$OUT"
trap - EXIT
