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

- Watch card (7th card, after Now Playing): latest Reel watch_state
  across Riley's accounts (`admin,rileyboughner` — he watches as admin)
  read from the read-only Reel DB mount, polled every 2s. Active
  playback (saved <10 min ago) shows an amber dot on the card dot and a
  banner (Watch here / Dismiss) without yanking the current card.
  **Send to dashboard** in Reel web opens a server-coordinated handoff:
  the dashboard auto-claims and auto-starts at position, heartbeats
  position back, and stops + acks when Reel web asks to move back.
  Streaming proxies through `/reel/*` (allowlisted stream/watch/handoff
  paths only) with `REEL_INTERNAL_SECRET` added server-side; the phone
  holds no credential. Direct play when Reel says so (mp4/h264/aac),
  otherwise HLS transcode via vendored hls.js 1.5.17 (Apache-2.0,
  `vendor/`) — Android WebView native HLS dies on Reel's growing
  playlists. Dashboard joins `reel_default` (reel-server + reel-web
  only) to reach `reel-reel-server-1:4533`; least exposure vs
  arr_net/docker_default. No subtitles or live TV on the desk player;
  transcode seeks outside the buffered window restart the transcode at
  the target. When an episode ends the desk player saves the final
  position (watched) and auto-advances to the next episode (next in
  season, then next season, resuming it if part-watched) via
  GET /api/next-episode; movies and finales show Finished.
