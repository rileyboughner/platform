# Fleet on k3s (Weave, Reel, Platform, Dashboard, Beast, Practice, Loom, Goals, Photos, Mail, Recipes)

Migrated from Docker Compose 2026-12-18. Nextcloud stays on Docker.

## Shape

- Namespace `fleet`, one Deployment per app (Weave/Reel have server+web).
- **hostNetwork + loopback binds**: single-node k3s; apps must reach
  remaining Docker services bound to 127.0.0.1 (Seerr :5055, ntfy :8083,
  Nextcloud :8080, HA :8123) and keep the exact localhost ports
  cloudflared routes to (weave :5173, reel :5174, platform :8099,
  beast :4700, practice :8102,
  loom :8105, goals :8101, photos :8106, mail :8107, recipes :8108). Dashboard (S22) binds the tailnet IP
  100.124.77.118:8104, as compose did. Nothing new is LAN-exposed.
- Data: hostPath binds to the same tank paths compose used
  (`/mnt/tank/services/<app>`, media ro). No PVC copy, no data move.
- Secrets: `sync-secrets.sh` builds k8s Secrets from the Docker
  containers' env (sourced from server-only `.env` files); Dashboard's
  syncs straight from `containers/desk-dashboard/.env`. Never commit
  secret values. Dashboard's calendar/tasks cards read Loom CalDAV on
  loopback :8105 with a Loom app password from that `.env`.
- Images: local builds imported into containerd with
  `import-images.sh` (`imagePullPolicy: Never`). Rebuild flow per app:
  `docker build -t <app>:<newtag> ...`, import, bump tag in manifest,
  `kubectl apply -f k8s/fleet/<app>.yaml`.
  Python apps (Practice/Dashboard/Goals/Loom/Photos/Mail/Recipes) mount `app.py` from hostPath, so code
  edits need only `kubectl -n fleet rollout restart deploy/<app>`.
  Platform mounts `dashboard/server.py` the same way.

## Rollback (per app)

```sh
kubectl -n fleet scale deploy/<app> --replicas=0
# then start the old Docker container again, e.g.
docker start practice            # or compose up -d in its dir
```

Compose files and stopped containers are kept for this. Ports/data are
identical either way, so rollback is safe at any point. Don't run both
at once (same loopback port + same DB files).

## Cutover order used

Practice, Beast, Platform, Dashboard, Weave, Reel — verify localhost +
public hostname after each. Alerting: fleet names removed from
`~/.config/server-alerts/expected-containers.txt`; k8s pod health is
visible in Platform's Kubernetes section.
