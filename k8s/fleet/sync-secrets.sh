#!/run/current-system/sw/bin/bash
# Generate fleet k8s Secrets from the existing Docker containers' env
# (which came from the server-only .env files). Values are never printed
# or committed. Re-run after rotating a secret in .env + recreating the
# Docker container, or edit the Secret directly.
set -euo pipefail

sync() { # secret-name container
  local name="$1" container="$2" tmp
  tmp="$(mktemp)"
  trap 'rm -f "$tmp"' RETURN
  # Only secret-ish vars; plain config lives in the manifests.
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$container" \
    | grep -E '^[A-Z_]*(SECRET|TOKEN|PASSWORD|KEY)[A-Z_]*=' > "$tmp" || true
  kubectl -n fleet create secret generic "$name" \
    --from-env-file="$tmp" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "secret/$name synced from $container ($(wc -l < "$tmp") vars)"
}

kubectl apply -f "$(dirname "$0")/00-namespace.yaml" >/dev/null
sync weave-env     docker-weave-server-1
sync reel-env      reel-reel-server-1
sync platform-env  dashboard
sync dashboard-env desk-dashboard
