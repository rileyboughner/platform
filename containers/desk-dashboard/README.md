# desk-dashboard

Echo Show-style desk dashboard for Riley's Galaxy S22 Ultra kiosk
(Fully Kiosk / WallPanel, landscape). Ink-navy/cyan/violet prototype design,
pixel-shift every minute, dim red night mode 20:00–05:00 (AMOLED burn-in).

- URL: `http://100.124.77.118:8104/` — **tailnet only**. The port binding is
  the auth boundary: anyone who can reach it can view the page and use the
  light/heater toggles (`POST /api/ha/toggle`, allowlisted to `light.*` and
  `switch.heater_plug`). No cloudflared route; do not add one without auth.
- `GET /api/data` aggregates, server-side only (phone holds no credentials):
  - Weather: Open-Meteo, Cincinnati OH, cached 15 min, no key.
  - Home / now playing: Home Assistant (`http://homeassistant:8123` on
    proxy_net) — lights, bedroom thermostat/heater plug, presence, occupancy,
    media players. Token in the server-only `.env` (gitignored).
  - Server: Prometheus node-exporter metrics via the k8s API service proxy
    (same method as dashboard/, commit 3bf79ba; direct node-exporter scrape
    from a container is blocked by the host firewall) — CPU%, RAM, load,
    /mnt/tank usage, `tank_backup_last_success_timestamp_seconds` age;
    container count via the read-only Docker socket (GET only).
  - Job hunt: `/mnt/tank/services/jobs/state.json`, read-only mount.
  - Calendar: Nextcloud CalDAV (`http://nextcloud`, Events/Classes/Faith/
    Health, next 5 in 14 days). **Not wired yet**: no Nextcloud app password
    exists on the server (the agenix `nextcloud-caldav` secret is
    workstation-only), so the card shows "Unavailable" honestly. To wire it,
    create a Nextcloud app password and add to this folder's `.env` on the
    server, then `docker compose up -d`:
    `NEXTCLOUD_USER=...` and `NEXTCLOUD_APP_PASSWORD=...`
- Unavailable sources render as "Unavailable" with a reason — no fake data.
- Client refreshes `/api/data` every 30 s; clock is client-side.

Run: `docker compose up -d` in this folder (needs `.env` with `HA_TOKEN=`).
