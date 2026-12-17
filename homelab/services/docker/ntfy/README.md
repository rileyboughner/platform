# ntfy — self-hosted push notifications

Server notifications for Riley's phone. ntfy (binwiederhier/ntfy) running as a
container on the home server, behind Cloudflare Tunnel. Check-only for now:
the pipe works, nothing is wired up to send real alerts yet.

## Access

- URL: https://ntfy.rileyboughner.dev
- Local port: 8083 (container port 80)
- User: `rileyboughner` (admin role: read/write on all topics)
- Password: in `.env` next to the compose file (`NTFY_PASSWORD`, mode 0600).
  That file is gitignored and lives on the server only. Never paste the
  password into chat, logs, or a commit.
- Auth is enforced: unauthenticated publish/subscribe gets HTTP 403
  (`auth-default-access: deny-all` in server.yml).

## Topics

- `server` — general server notices (test messages live here)
- `alerts` — urgent alerts (suggested; nothing sends here yet)

Any topic name works; the admin user can publish/subscribe to all of them.

## Send a notification (from the server)

```sh
cd /home/admin/.platform/homelab/services/docker/ntfy
set -a; . ./.env; set +a
curl -u "rileyboughner:$NTFY_PASSWORD" \
  -H "Title: Backup failed" \
  -H "Priority: high" \
  -d "tank-backup did not finish - check the timer log" \
  https://ntfy.rileyboughner.dev/alerts
```

Priorities: `min`, `low`, `default`, `high`, `max`. Tags (emoji) via `-H "Tags: warning"`.

## Phone setup (Riley)

1. Install the **ntfy** app (Play Store or F-Droid).
2. Tap + to add a subscription.
3. URL: `https://ntfy.rileyboughner.dev/server`
4. It will ask for a username/password: username `rileyboughner`, password
   from the `.env` file above (on the server, or ask Muse to read it — the
   value is never printed in chat).
5. Optional: also subscribe to `https://ntfy.rileyboughner.dev/alerts` the
   same way once services start sending there.

## Files

- `docker-compose.yml` — the service (this folder is the source of truth)
- `server.yml` — ntfy config (copy lives at
  `/mnt/tank/services/ntfy/config/server.yml`, which is what the container
  mounts read-only; edit here, then copy it over and restart the container)
- `.env` — `NTFY_PASSWORD` only, mode 0600, gitignored, server only
- Data: `/mnt/tank/services/ntfy/data` (cache.db, auth.db, attachments)
- Cloudflared ingress: `ntfy.rileyboughner.dev` -> http://192.168.1.2:8083
  (in `/mnt/tank/services/cloudflared/config.yml`)

## Verification (2026-11-30)

- Unauthenticated publish -> 403 (local and via public URL).
- Authenticated publish -> 200 (local and via public URL).
- Authenticated GET returns both test messages on topic `server`.
- ntfy 2.38.3. Test messages expire after 12h (default cache duration).

## Suggested future alerts (not implemented)

- Container updates available (from the update checker)
- A service goes down / dashboard reports not-running
- tank-backup timer fails
- Minecraft server starts/stops, Gitea push, disk space warnings

Each one is just a curl POST like the example above from a script or timer.

## Update 2026-12-17 — notification loop closed (audit Item 1)

Topic `server-alerts` is now the live alert topic. Publishers (both
write-only on `server-alerts`, token auth, random discarded passwords):

- `alertmanager` — Alertmanager webhook (`?template=alertmanager`,
  priority 5 critical / 4 warning / 3 info). Token in k8s secret
  `ntfy-alertmanager-token` (monitoring ns) + server file
  `~/.config/server-alerts/ntfy-alertmanager.token` (600).
- `server-scripts` — host scripts via `homelab/scripts/ntfy-notify.sh`
  (tank-backup failure, OnFailure unit). Token in
  `~/.config/server-alerts/ntfy.env` (600).

Riley subscribes as existing admin user `rileyboughner` to
`https://ntfy.rileyboughner.dev/server-alerts` in the ntfy app
(password in `.env` next to the compose file). Server-side delivery is
verified; phone subscription is Riley's step.

Rules/exporter/heartbeat: `homelab/services/kubernetes/monitoring/
values-alerting.yaml` + `prometheusrule-server-alerts.yaml`,
`homelab/scripts/server-alerts-exporter.sh`, `homelab/scripts/heartbeat.sh`.
