# CI lite + drift detection (audit item 4, 2026-12-17)

Two layers, deliberately small (<10 min, report-mostly):

## 1. Gitea Actions (platform repo, push-triggered)

- Runner: `homelab/services/docker/gitea-runner/` — pinned
  `gitea/act_runner:0.6.1`, 512m limit, no published ports, on the
  `gitea_default` network, label `linux/amd64` → `node:22-bookworm-slim`
  job containers. Actions was already enabled per-repo in Gitea; there was
  simply no runner registered.
- **Security tradeoff:** the runner mounts `docker.sock` rw (standard
  act_runner), so a workflow can control host Docker. Acceptable only
  because push access to this Gitea is Riley-only. Do not enable Actions
  for repos others can push to.
- Workflow `.gitea/workflows/ci.yml`: on push to main, weekly (Mon), and
  manual dispatch. Jobs: compose-config validation for every compose file
  in the repo + shellcheck (`homelab/scripts/ci.sh`), and a trivy config
  scan (report-only, never gates).
- Runner credentials live in `${SERVICE_DIRECTORY}/gitea-runner/.runner`
  (tank). **Backup scope note:** that dir is not in the backup set yet —
  Riley's item 2; losing it just means re-registering the runner.

## 2. Host timers (what CI containers cannot do)

Dotfiles is not on Gitea (GitHub origin, push auth broken), and building a
NixOS closure needs the host nix store — doing that from a CI container
would be a hack. So host-side systemd user timers cover it:

| Timer | When | Runs |
|---|---|---|
| `ci-lite.timer` | daily 05:45 | `ci.sh --host --notify-on-fail`: platform + `~/projects` compose validation, shellcheck, `nix flake check --no-build`, eval of server/laptop/desktop toplevels, build-only server closure (no switch). Sundays add trivy config + running-image scans (report-only). |
| `drift-check.timer` | daily 06:30 | `drift-check.sh`: containers vs compose definitions, unpinned images, systemd units vs allowlist, git ahead/behind, imperative nix profile installs, orphan networks, recent Gitea Actions failures. |

Install (units are symlinked from the repo, same pattern as tank-backup):

```sh
ln -sf ~/.platform/homelab/systemd-user/ci-lite.{service,timer} ~/.config/systemd/user/
ln -sf ~/.platform/homelab/systemd-user/drift-check.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ci-lite.timer drift-check.timer
```

A GitHub Actions workflow is also committed in dotfiles
(`.github/workflows/ci.yml`, flake check + eval) for when its push auth is
fixed; until then the host timer is dotfiles' CI.

## Notifications

Failures/drift publish to the ntfy `server-alerts` topic (item 1) via
`homelab/scripts/notify-ntfy.sh`, which reads the token from
`~/.config/server-alerts/ntfy-scripts.token` (or `$NTFY_TOKEN_FILE`) at runtime and
never prints it. If item 1's token file does not exist yet, publishing is
skipped with a log line — timers do not fail on the missing dependency.
Drift notifies only when the finding set *changes* vs the previous run
(state in `~/.local/state/drift-check/`), so known drift does not nag
daily; the full report is always logged there.

## Manual runs

```sh
~/.platform/homelab/scripts/ci.sh                 # repo checks only
~/.platform/homelab/scripts/ci.sh --host          # + projects, flake, build
~/.platform/homelab/scripts/ci.sh --host --trivy  # + trivy report
~/.platform/homelab/scripts/drift-check.sh
```
