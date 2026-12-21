# fleet-proxy

Single header-adding reverse proxy between cloudflared and every fleet
app, added 2026-12-20 for the idle-hunt missing-HSTS finding.

- Listens on 127.0.0.1:8110 (host network), routes by Host to each app's
  localhost port (map in `nginx.conf`).
- Adds `Strict-Transport-Security: max-age=31536000` (no
  includeSubDomains, no preload) to every response, including errors.
- cloudflared ingress (`/mnt/tank/services/cloudflared/config.yml`)
  points every HTTP hostname at `http://127.0.0.1:8110`.
  `minecraft.rileyboughner.dev` is raw TCP and bypasses this proxy.
  The apex `rileyboughner.dev` is a Cloudflare Worker and is not
  covered here; it would need the header in the Worker or at the
  Cloudflare edge.
- Adding a hostname: add it to the map in `nginx.conf`, point its
  tunnel rule at 8110, then `docker compose up -d` here (recreates on
  config change only if you also restart the container:
  `docker restart fleet-proxy`).
- Rollback: point tunnel rules back at the app ports (map above has
  them) and restart cloudflared.
