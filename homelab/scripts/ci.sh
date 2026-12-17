#!/usr/bin/env bash
# ci.sh — CI-lite for the platform repo (audit item 4, 2026-12-17).
#
# Runs in two places:
#   * Gitea Actions (.gitea/workflows/ci.yml) on push / weekly / manual:
#       ci.sh            compose validation + shellcheck for this repo
#       ci.sh --trivy    + trivy config scan (report-only)
#   * Host systemd user timer (ci-lite.timer, daily) with --host:
#       ci.sh --host --notify-on-fail
#     adds ~/projects compose files, dotfiles flake check + eval of all
#     three hosts + build-only server closure, and on Sundays trivy
#     config + running-image scans (report-only).
#
# Dotfiles has no Gitea remote (GitHub push auth broken), so its CI is the
# host timer; a GitHub workflow is committed in dotfiles for when push works.
# Building the NixOS closure in a CI container would need the host nix store,
# so CI does flake check/eval and the host timer does the full build.
#
# Exit 0 = all gating checks passed. Trivy is report-only and never gates.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
HOST=0; TRIVY=0; NOTIFY=0; NO_BUILD=0; QUICK=0
for a in "$@"; do
  case "$a" in
    --host) HOST=1 ;;
    --trivy) TRIVY=1 ;;
    --notify-on-fail) NOTIFY=1 ;;
    --no-build) NO_BUILD=1 ;;
    --quick) QUICK=1 ;;
    *) echo "unknown arg: $a" >&2; exit 2 ;;
  esac
done
# Weekly trivy on the host timer (Sunday), report-only.
if [ "$HOST" = 1 ] && [ "$(date +%u)" = 7 ]; then TRIVY=1; fi

FAILURES=()
note_fail() { FAILURES+=("$1"); echo "FAIL: $1"; }
section() { echo; echo "== $1"; }
START=$(date +%s)

# --- compose validation -----------------------------------------------------
section "docker compose config validation"
if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  COMPOSE=()
  note_fail "no docker compose binary available"
fi

compose_files=()
while IFS= read -r f; do compose_files+=("$f"); done < <(
  find "$REPO_ROOT" \( -iname '*compose*.yml' -o -iname '*compose*.yaml' \) \
    -not -path '*/.git/*' -not -path '*/node_modules/*' | sort
)
if [ "$HOST" = 1 ]; then
  while IFS= read -r f; do compose_files+=("$f"); done < <(
    find "$HOME/projects" -maxdepth 3 \( -iname '*compose*.yml' -o -iname '*compose*.yaml' \) \
      -not -path '*/node_modules/*' 2>/dev/null | sort
  )
fi

export SERVICE_DIRECTORY="${SERVICE_DIRECTORY:-/mnt/tank/services}"
ok=0
for f in "${compose_files[@]}"; do
  dir="$(dirname "$f")"
  # CI checkouts lack the live .env files (gitignored secrets). Create an
  # empty placeholder only where a compose file references env_file and no
  # .env exists; on the host the real .env is present and untouched.
  if grep -q 'env_file' "$f" && [ ! -e "$dir/.env" ]; then
    : > "$dir/.env"
    echo "note: created empty placeholder .env for validation in $dir"
  fi
  if err="$("${COMPOSE[@]}" -f "$f" config -q 2>&1)"; then
    ok=$((ok+1))
  else
    note_fail "compose config: $f"
    echo "$err" | head -5
  fi
done
echo "compose: $ok/${#compose_files[@]} files valid"

# --- shellcheck -------------------------------------------------------------
section "shellcheck"
shell_files=()
while IFS= read -r f; do shell_files+=("$f"); done < <(
  find "$REPO_ROOT/homelab" "$REPO_ROOT/dashboard" -name '*.sh' \
    -not -path '*/node_modules/*' | sort
)
echo "shell files: ${#shell_files[@]}"
if command -v shellcheck >/dev/null 2>&1; then
  shellcheck -S warning "${shell_files[@]}" || note_fail "shellcheck (warning+)"
elif command -v docker >/dev/null 2>&1; then
  # No shellcheck on the NixOS host PATH; pinned image, repo mounted ro.
  rel=()
  for f in "${shell_files[@]}"; do rel+=("${f#"$REPO_ROOT"/}"); done
  docker run --rm -v "$REPO_ROOT:/mnt:ro" -w /mnt \
    koalaman/shellcheck:v0.10.0 -S warning "${rel[@]}" \
    || note_fail "shellcheck (warning+, container)"
else
  note_fail "shellcheck not available"
fi

# --- dotfiles flake (host only) ---------------------------------------------
if [ "$HOST" = 1 ] && [ "$QUICK" = 0 ]; then
  section "dotfiles nix flake check + eval"
  FLAKE="$HOME/.dotfiles/nixos"
  if command -v nix >/dev/null 2>&1 && [ -f "$FLAKE/flake.nix" ]; then
    # --impure is required: nixos/configuration.nix imports
    # /etc/nixos/hardware-configuration.nix (absolute path), so pure flake
    # evaluation fails by design. This matches how the host is rebuilt.
    # No path: prefix: as a git flake the source is the dotfiles repo root,
    # which modules need (launcher-services.nix reads ../../scripts/...);
    # path: would copy only nixos/ and that read fails. Side benefit: CI
    # validates committed/tracked state, not untracked files.
    nix flake check --no-build --impure "$FLAKE" \
      || note_fail "nix flake check --no-build --impure"
    for host in server laptop desktop; do
      if drv="$(nix eval --impure --raw "$FLAKE#nixosConfigurations.$host.config.system.build.toplevel.drvPath" 2>/tmp/ci-eval-err)"; then
        echo "eval $host: $drv"
      else
        note_fail "nix eval $host toplevel"
        head -5 /tmp/ci-eval-err
      fi
    done
    if [ "$NO_BUILD" = 0 ]; then
      section "build server closure (build-only, no switch)"
      nix build --impure --no-link "$FLAKE#nixosConfigurations.server.config.system.build.toplevel" \
        || note_fail "nix build server toplevel"
    fi
  else
    note_fail "nix or dotfiles flake not found"
  fi
fi

# --- trivy (report-only) ------------------------------------------------------
if [ "$TRIVY" = 1 ]; then
  section "trivy config scan (report-only)"
  TRIVY_IMAGE="aquasec/trivy:0.77.0"
  trivy_json=""
  if command -v trivy >/dev/null 2>&1; then
    trivy_json="$(trivy config --severity CRITICAL,HIGH --exit-code 0 --format json --quiet "$REPO_ROOT" 2>/dev/null)"
  elif command -v docker >/dev/null 2>&1; then
    trivy_json="$(docker run --rm -v "$REPO_ROOT:/repo:ro" -v trivy-cache:/root/.cache/trivy \
      "$TRIVY_IMAGE" config --severity CRITICAL,HIGH --exit-code 0 --format json --quiet /repo 2>/dev/null)"
  fi
  if [ -n "$trivy_json" ] && command -v jq >/dev/null 2>&1; then
    printf '%s' "$trivy_json" | jq -r '
      [.Results[]?.Misconfigurations[]? | select(.Status=="FAIL")] as $f
      | "trivy config: CRITICAL=\([$f[] | select(.Severity=="CRITICAL")] | length) HIGH=\([$f[] | select(.Severity=="HIGH")] | length) (report-only)",
        ($f[] | "  \(.Severity) \(.ID) \(.Title)")' | head -40
  elif [ -n "$trivy_json" ]; then
    echo "trivy config scan completed (report-only; install jq for counts)"
  else
    echo "trivy unavailable or scan failed; skipped (report-only)"
  fi

  if [ "$HOST" = 1 ]; then
    section "trivy running-image scan (report-only, CRITICAL/HIGH, 4 parallel)"
    # Scan each unique running image from the local docker daemon.
    scan_one() {
      local img="$1" json c h
      json="$(docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
        -v "${TRIVY_CACHE:-trivy-cache}:/root/.cache/trivy" "$TRIVY_IMAGE" image \
        --scanners vuln --severity CRITICAL,HIGH --format json --quiet \
        --exit-code 0 "$img" 2>/dev/null)"
      if [ -z "$json" ]; then echo "$img -1 -1"; return; fi
      c="$(printf '%s' "$json" | jq '[.Results[]?.Vulnerabilities[]? | select(.Severity=="CRITICAL")] | length' 2>/dev/null)"
      h="$(printf '%s' "$json" | jq '[.Results[]?.Vulnerabilities[]? | select(.Severity=="HIGH")] | length' 2>/dev/null)"
      echo "$img ${c:-0} ${h:-0}"
    }
    # 4 workers, each with its own trivy cache volume: sharing one cache
    # volume makes parallel trivy runs fail on the cache lock.
    mapfile -t image_list < <(docker ps --format '{{.Image}}' | sort -u)
    results_file="$(mktemp)"
    for w in 0 1 2 3; do
      (
        export TRIVY_CACHE="trivy-cache-$w"
        for ((i=w; i<${#image_list[@]}; i+=4)); do
          scan_one "${image_list[$i]}" >> "$results_file"
        done
      ) &
    done
    wait
    results="$(sort "$results_file")"
    rm -f "$results_file"
    total_c=0; total_h=0; scanned=0
    while read -r img c h; do
      [ -n "$img" ] || continue
      if [ "$c" = "-1" ]; then echo "$img: scan failed/skipped"; continue; fi
      scanned=$((scanned+1)); total_c=$((total_c+c)); total_h=$((total_h+h))
      printf '%-60s CRITICAL=%s HIGH=%s\n' "$img" "$c" "$h"
    done <<EOF
$results
EOF
    echo "trivy images: scanned=$scanned total CRITICAL=$total_c HIGH=$total_h (report-only, not gating)"
  fi
fi

# --- summary ------------------------------------------------------------------
section "summary"
dur=$(( $(date +%s) - START ))
echo "duration: ${dur}s"
if [ "${#FAILURES[@]}" -eq 0 ]; then
  echo "CI PASS"
  exit 0
fi
echo "CI FAIL (${#FAILURES[@]}):"
printf ' - %s\n' "${FAILURES[@]}"
if [ "$NOTIFY" = 1 ]; then
  "$SCRIPT_DIR/notify-ntfy.sh" "CI failed on server" \
    "$(printf '%s\n' "${FAILURES[@]}")" high warning || true
fi
exit 1
