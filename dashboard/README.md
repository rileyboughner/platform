# Platform (dashboard/)

**Platform** is the server-metrics web app (Riley, 2026-12-18):
server/container status plus fleet settings and user management.
**Dashboard** is the S22 desk screen (`containers/desk-dashboard`,
:8104). This app's dir/container/hostname keep the old `dashboard`
name (`dashboard.rileyboughner.dev`, :8099) so nothing breaks;
branding is Platform. Gear button (top right) opens the settings
sheet: accent color, glass, corner radius, night mode, return-to-
clock (the last two drive the S22 Dashboard), and Users — create
users, admin flag, per-app access (Weave/Reel/Practice/Beast/
Platform), delete. Settings persist in the shared
`containers/desk-dashboard/settings/settings.json` (rw bind mount)
and apply live here and on the Dashboard; users proxy server-side
to Weave's internal API (`PLATFORM_INTERNAL_SECRET` in `.env`, same
value as desk-dashboard's). `GET/POST /api/settings`,
`GET/POST /api/users`, `PATCH/DELETE /api/users/<id>` — all behind
the same login session as the rest of Platform.

Login uses the same fleet credentials as every other custom app
(Weave identity store, verified via /api/auth/verify; Riley,
2026-12-20). Admins land on this dashboard; non-admins land on a
home page linking only the apps their account has access to, and
/api/all, /api/settings, /api/users, docker/k8s actions, and
the dashboard static assets all reject non-admins server-side
(403). Identity/admin flag/app chips re-read from Weave at most
once a minute, so access changes apply without re-login. The old
shared dashboard password login is gone; existing sessions were
invalidated by the restart.

Services card groups every Docker container and
Kubernetes pod by purpose, with per-group storage totals and
CPU/Memory/Storage numbers as plain text, plus Start/Stop controls.
The Server card's CPU/RAM/disk tiles fill proportionally to their
percentage with the values inlaid over the fill. Also shows
Seerr request status (pending/processing only — available requests are
filtered out) and server/container status.

The links section is filterable (text search) and reorderable
(drag tiles to reorder; the order is persisted in the browser's
localStorage, not server-side).

Styled using the CSS custom properties generated in
`../theme/build/css/variables.css` — no separate theme implementation
(the Dockerfile pulls it straight from the theme build output).

Stack: a single Python stdlib HTTP server (`server.py`) serving the
static frontend and a `/api/all` endpoint that fans out to Seerr, Home
Assistant, Prometheus (host CPU/RAM, via the k8s API service proxy),
the Docker socket (container state + per-container stats), and kubectl. No frameworks, no
build step.

## Auth

Every route except `GET /login` and `POST /login` requires a session
cookie. Log in with the single shared password from `DASHBOARD_PASSWORD`
(set in `.env`, never committed); sessions last 30 days but are held in
memory, so restarting the container invalidates them. `POST /logout`
clears the cookie.

## API

- `GET /api/all` — the full dashboard payload (seerr, server, docker,
  kubernetes, group_order, group_storage, storage_ready).
- `POST /api/docker/<name>/start` / `/stop` — start or stop a Docker
  container via the Docker socket. Platform's own container
  refuses `/stop`.
- `POST /api/k8s/<namespace>/<deployment|statefulset>/<name>/start` / `/stop`
  — scale the owning Deployment/StatefulSet to 0 (stop) or back to its
  prior replica count (start). Pods with no scalable owner (bare pods,
  completed Jobs) have no toggle.

## Storage

Per-service storage is `du`-based disk usage of each service's bind
mounts under `/mnt/tank` (Docker) or PVC host paths under
`/var/lib/rancher/k3s/storage` (Kubernetes local-path volumes). It's
recomputed in a background thread at most every 10 minutes and served
from cache so `/api/all` stays fast; a service shows a dash until its
storage is resolvable. Group totals dedupe shared host paths.

## Secrets

- The Seerr API key is read server-side from
  `/mnt/tank/services/jellyseer/settings.json` (`.main.apiKey`,
  mounted read-only). Never logged.
- Home Assistant requires a long-lived access token supplied via
  `HA_TOKEN` in `.env` (gitignored, see `.env.example`). If it's
  empty, the Home section shows an honest empty state instead of
  guessing or reusing another token.
- `DASHBOARD_PASSWORD` (also in `.env`) is the single shared login
  password. Never logged, never committed.

## Run

```
cp .env.example .env   # fill in HA_TOKEN when ready
./up.sh
curl http://localhost:8099/
```

`up.sh` runs `docker compose up -d --build`. Host CPU/RAM come from
Prometheus node-exporter metrics queried through the Kubernetes API
service proxy (Prometheus is ClusterIP-only, never LAN-exposed);
per-container CPU/RAM come from the Docker stats API over the
read-only socket mount. Set `PROMETHEUS_URL` to bypass the proxy
with a direct Prometheus base URL.

## Known follow-ups

- Authentik gating hasn't been wired up yet for this host/dashboard
  combination (matches how the other services are currently exposed
  — see the root README for the plan).
- Home Assistant section stays empty until `HA_TOKEN` is set.
