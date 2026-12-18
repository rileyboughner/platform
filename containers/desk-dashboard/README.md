# Dashboard (desk-dashboard)

**Dashboard** is the S22 desk screen (Riley, 2026-12-18); **Platform**
is the server-metrics web app (`dashboard/`,
dashboard.rileyboughner.dev) where fleet settings and users are
managed. The gear sheet here edits the same shared settings/users.

Echo Show-style desk dashboard for Riley's Galaxy S22 Ultra kiosk
(Fully Kiosk / WallPanel, landscape). Seamless glass over the dynamic dotfiles theme (shared tokens: 16px cards / 12px buttons / 999px pills, system font, #1ed760 accent, rgba(255,255,255,.06) glass / .08 border),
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

- Now Playing card: Weave music (`playback_state`) and long-form
  podcast/audiobook playback, whichever is actually playing (else
  freshest activity, so a just-paused podcast stays resumable on the
  card). Long-form state comes from `longform_presence` in the Weave
  DB (web player reports device/item/file/position/is_playing/speed
  on play/pause/seek + 10s heartbeat, `active=0` on close; weave
  `longform.rs`, migration 0029), falling back to inferring playing
  from advancing `book_progress` heartbeats for older clients.
  Podcast shows episode title + show, audiobook shows book + author
  (+ chapter/file), art is the remote cover or local cover proxied
  via `GET /api/weave/cover/<id>` (internal secret added server-side).
  Controls: music prev/play-pause/next as before; long-form
  back-15/play-pause/forward-30 sent as `lf_*` commands through
  Weave's internal command endpoint, routed to the presence device
  (music queue on that device ignores `lf_*`).
- Watch card (7th card, after Now Playing): latest Reel watch_state
  across Riley's accounts (`admin,rileyboughner` — he watches as admin)
  read from the read-only Reel DB mount, polled every 800ms (claim/banner/watch-card freshness; now-playing polls 1s with ETag 304s). Active
  playback (saved <10 min ago) shows an amber dot on the card dot and a
  banner (Watch here, 12s timer bar then auto-dismiss) without yanking the current card.
  **Send to dashboard** in Reel web opens a server-coordinated handoff:
  the dashboard auto-claims and auto-starts at position, heartbeats
  position back (3s, with the position save), and stops + acks the exact
  position when Reel web asks to move back (release -> returning).
  Dashboard-initiated **Watch here** likewise creates the handoff row
  (`POST /api/handoff` through the proxy) and claims it to `on_desk`
  before/without serial latency (parallel with stream-info), so Reel
  web polling sees playback on the desk; manual Stop leaves the row
  `on_desk` with the exact final heartbeat so Move back still acks
  instantly via the poll. Note Reel web only polls handoff while its
  overlay is up (after Send to dashboard); showing the overlay for
  dashboard-initiated playback needs an idle poll on the Reel web side.
  Streaming proxies through `/reel/*` (allowlisted stream/watch/handoff
  paths only) with `REEL_INTERNAL_SECRET` added server-side; the phone
  holds no credential. Direct play when Reel says so (mp4/h264/aac),
  otherwise HLS transcode via vendored hls.js 1.5.17 (Apache-2.0,
  `vendor/`) — Android WebView native HLS dies on Reel's growing
  playlists. Dashboard joins `reel_default` (reel-server + reel-web
  only) to reach `reel-reel-server-1:4533`; least exposure vs
  arr_net/docker_default. No subtitles or live TV on the desk player;
  transcode seeks outside the buffered window restart the transcode at
  the target. Desk player controls: big play/pause button in the
  control bar plus a center big-play overlay whenever paused; tapping
  the video shows controls if hidden, otherwise toggles play/pause;
  controls auto-hide after 4s while playing. Position saves are
  immediate on pause/stop/ended/visibility-hide/pagehide and every 3s
  while playing. When an episode ends the desk player saves the final
  position (watched) and auto-advances to the next episode (next in
  season, then next season, resuming it if part-watched) via
  GET /api/next-episode; next-episode row + stream info + poster are
  preloaded in the last 90s and the final save runs parallel to the
  lookup, leaving transcode session start as the transition cost.
  Movies and finales show Finished.

## Settings (universal fleet settings)

Gear button (top right) opens the settings sheet (same sheet as Platform): accent color
(presets + custom picker), glass intensity, corner radius, night mode,
idle return-to-clock. Changes apply live as CSS tokens and persist
server-side in `settings/settings.json` (rw bind mount, gitignored;
defaults are the shared design tokens).

- `GET /api/settings` -> `{app, settings, tokens}` where tokens are the
  derived CSS variables (`--accent`, `--accent-dim`, `--glass`,
  `--glass-border`, `--radius-card`, `--radius-btn`, `--radius-pill`).
- `POST /api/settings` with any subset; values validated/clamped.
- `/api/data` also carries `settings`, so the dashboard picks up changes
  within its 30s poll even if edited elsewhere.
- Fleet apps (Reel/Weave/Practice/Beast) consume this **server-side**:
  their public https pages cannot fetch this tailnet http origin from
  the browser (mixed content). Wiring each app's server to poll
  `http://100.124.77.118:8104/api/settings` is the follow-up; until then
  Platform and Dashboard are the live consumers.

## User management

Settings sheet Users section: create users, admin flag, per-app access
chips (Weave/Reel/Practice/Beast/Platform), delete. Weave is the
identity store (`user_app_access` table, migration 0025); admins
implicitly have every app, non-admins need a grant. Enforcement:
Weave login + session extractor, Reel login + session (live lookup),
Practice/Beast login via Weave `POST /api/auth/verify` (no session
minted). Dashboard/Platform proxy user CRUD to Weave `/api/internal/users`
with `PLATFORM_INTERNAL_SECRET` (both .env files, server-side only).
Dashboard itself remains tailnet-trusted on the kiosk (no login); the
platform access flag gates the Platform web app account. Existing
Practice cookies (30d) and Beast public reads are unchanged; Beast
writes now use Weave username+password, shared password retired.
Backfill Dec 18 2026: admins all apps, kaleb weave+reel.
