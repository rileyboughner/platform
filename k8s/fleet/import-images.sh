#!/run/current-system/sw/bin/bash
set -euo pipefail
K3S="$(readlink -f "$(command -v k3s)")"
for img in "$@"; do
  echo "importing $img"
  docker save "$img" | docker run --rm -i --privileged \
    -v /run/k3s/containerd:/run/k3s/containerd \
    -v /nix/store:/nix/store:ro \
    -v "$K3S:/usr/local/bin/k3s:ro" \
    alpine:3.21 k3s ctr --address /run/k3s/containerd/containerd.sock \
      -n k8s.io images import - >/dev/null
done
echo done
