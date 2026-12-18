# platform

Unified platform monorepo: one design language and, eventually, one
launcher and one dashboard across laptop, desktop, server, phone,
tablet, and smart TV.

Repo: `rileyboughner/platform` (personal GitHub account — the
BonerLinux org is being retired).

## Layout

```
platform/
  theme/      # design tokens (Rosé Pine) + Style Dictionary build -> Nix, Android, CSS
  launcher/   # Android launcher (phone/tablet/Google TV) - not built yet
  dashboard/  # cross-device web dashboard - not built yet
  dotfiles/   # NixOS/home-manager machine-provisioning repo (merged with history, formerly BonerLinux/dotfiles) -> flake at dotfiles/nixos/flake.nix
  docs/       # architecture notes, device inventory, network/identity model
```

`dotfiles/` is the machine-provisioning repo for server/desktop/laptop
(NixOS/home-manager), merged into this repo with its full git history
now that the BonerLinux org is being retired. Its NixOS flake lives at
`dotfiles/nixos/flake.nix`.

## Goal

One design language — colors, typography, spacing — defined once and
applied across every device: the NixOS/home-manager machines
(server/desktop/laptop), the Android launcher (phone/tablet/Google
TV), and any web dashboard. Define it once, generate per-target
outputs, instead of hand-maintaining copies that drift apart.

## Phases

- **Phase 1 — foundation** (in progress): scaffold this repo, define
  the design tokens (`theme/`) and the Style Dictionary build that
  generates Nix/home-manager, Android, and CSS outputs from them.
- **Phase 2 — launcher + per-device rollout** (not started): build the
  Android launcher against the Phase 1 tokens — phone and tablet
  layouts first, Google TV once its default-launcher support is
  confirmed for the specific model. Close the laptop dotfiles-sync gap
  found during discovery.
- **Phase 3 — cross-device features** (not started): presence-driven
  automations, and dashboard/launcher widgets sharing the same
  Jellyfin/Seerr/Home Assistant data sources.

## Current status

Phase 1 scaffolding in progress. `theme/` has tokens and a working
Style Dictionary build with generated output committed under
`theme/build/`. The launcher and dashboard apps have not been built —
see their respective READMEs.

## Recorded decisions

- **Repo location:** `rileyboughner/platform`, not `BonerLinux/platform`
  — the BonerLinux org is being retired.
- **Palette:** Rosé Pine, frozen as the fixed cross-device design
  identity. pywal stays as separate, local, wallpaper-driven flair on
  Linux desktop/laptop only — unrelated to these tokens.
- **Network fabric:** the WireGuard tunnel ("clownweb") is the fabric
  for Riley's own devices (server/desktop/laptop/router). Tailscale is
  used only for Muse's access to the LAN — the two are not
  alternatives to each other, both exist for different purposes.
- **Domain:** all services live on `rileyboughner.dev`.
  `virtualpicklenetwork.com` is not being renewed and is not a live
  domain for this platform.

See `docs/architecture.md` for the fuller picture (device inventory,
identity/SSO scope, network model).

## Dec 18, 2026 changes

- Boner launcher v0.25.1: shortcut pinning support
  (ACTION_CONFIRM_PIN_SHORTCUT + legacy INSTALL_SHORTCUT) so Chrome
  shows PWA Install while Boner is HOME; pinned shortcuts merge into
  app list. Encrypted prefs that fail to decrypt (restored data under
  old Keystore key) are wiped and recreated instead of crash-looping.
  New stable signing keystore ~/.launcher-keystore/launcher-2026.jks,
  credentials in ~/.gradle/gradle.properties (600).
- Pixel ADB auto-connect: pixel-adb-reconnect systemd user timer
  (2 min) scans Pixel tailnet IP ports like the S22 timer; pairing
  persists, flip wireless debugging once after reboot/toggle.
  Wireless debugging toggle itself requires Wi-Fi (Android rule);
  connection then works over Tailscale/mobile data.
- Naming (Riley, Dec 18 2026): **Platform** = server-metrics web app
  (dashboard/, dashboard.rileyboughner.dev:8099) with gear settings
  sheet (accent/glass/radius/night/auto-return) + user management
  (admin flag, per-app access); **Dashboard** = S22 desk screen
  (containers/desk-dashboard:8104), gear sheet mirrors the same
  shared settings.json + Weave user store.
- Desk dashboard UI: seamless cards (no background panel), glass
  transparent controls like Now Playing, no top-left labels, cleaner
  clock (day/date/time/forecast/next event, no highs/lows/wind),
  top+bottom list fade, ambient background fixed (stacked gradient
  banding + poster bleed), Now Playing/Watch backgrounds match other
  cards (no album/cover colors), handoff popup 12s timer bar
  auto-dismiss with no Dismiss button.
