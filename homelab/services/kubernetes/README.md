# Kubernetes (k3s) services

Most services on this server run as Docker Compose stacks (see
`../docker/`). Four workloads live in the single-node k3s cluster instead.
That split is historical, not principled: these were set up in k3s at
various points and work, so they stay (Riley, 2026-12-17: keep k3s, commit
the definitions). Nothing new should land here without a reason Docker
Compose can't cover.

Definitions extracted from the live cluster 2026-12-17 (server audit
Phase 5). Before that, authentik and homer had no definition in git at
all and monitoring's values file was a stub.

| Workload | Namespace | How it's defined | Exposure |
|---|---|---|---|
| authentik (SSO for Grafana etc.) | `authentik` | Helm chart `authentik` **2026.11.1** (appVersion 2026.11.1), release rev 3; `authentik/values.yaml` | NodePort 30900 (http) / 30443 (https) |
| monitoring (Prometheus, Grafana, Alertmanager, node-exporter, kube-state-metrics) | `monitoring` | Helm chart `kube-prometheus-stack` **92.3.1** (appVersion v0.94.1), release rev 8; `monitoring/values.yaml` + `grafana-nodeport.yaml` + dashboard JSON | Grafana NodePort 30300 |
| jellyfin | `jellyfin` | Raw manifests in `jellyfin/` (Deployment+Service, manual PV/PVC: config `/mnt/tank/config/jellyfin`, media `/mnt/tank/media` ro) | NodePort 30960 |
| homer | `default` | Raw manifests in `homer/` (Deployment+Service+Ingress, local-path PVC `homer-config` 1Gi mounted at `/www/assets`) | NodePort 31123 |

Notes:

- **Secrets are REDACTED in the values files** (authentik bootstrap
  password/token, authentik secret_key, postgres passwords, Grafana
  OAuth client secret). Supply real values at install/upgrade time via
  `--set` or a local uncommitted values file. Never commit them.
- Images: authentik `ghcr.io/goauthentik/server:2026.11.1`, postgres
  `17.11-bookworm` (Bitnami postgresql subchart 18.8.17); Grafana pinned
  via values to `13.4.0-distroless`; jellyfin `jellyfin/jellyfin:latest`
  and homer `b4bz/homer` (untagged) float.
- homer's Ingress asks for ingressClass `nginx`, which has no controller
  in this cluster (k3s ships traefik). It is inert; homer is reached via
  its NodePort. Kept verbatim from live state.
- Prometheus scrapes cAdvisor on the host (`192.168.1.2:8081`, Docker) —
  see `additionalScrapeConfigs` in `monitoring/values.yaml`.
- Grafana auth is Authentik OIDC (`auth.generic_oauth` in values);
  Grafana's local admin password is chart-generated, not in values.
- k3s itself (traefik, coredns, local-path-provisioner, metrics-server
  in `kube-system`) is k3s-managed; traefik is a k3s HelmChart, not
  defined here. Cluster install is via NixOS
  (`dotfiles/nixos/modules/kubernetes.nix`).

## Rebuild sketch

```sh
# authentik (fill in REDACTED values first, uncommitted)
helm repo add authentik https://charts.goauthentik.io
helm install authentik authentik/authentik -n authentik --create-namespace \
  --version 2026.11.1 -f authentik/values.yaml

# monitoring
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install monitoring prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace --version 92.3.1 -f monitoring/values.yaml
kubectl apply -f monitoring/grafana-nodeport.yaml

# jellyfin + homer (raw manifests; jellyfin PVs point at /mnt/tank paths)
kubectl apply -f jellyfin/
kubectl apply -f homer/
```

Caveat (2026-12-17): the server's Helm CLI is v4.3.2 and currently fails
against the cluster (`helm list -A`: "the server could not find the
requested resource"; kubectl v1.36.6+k3s1 works fine). Values above were
extracted by decoding the `sh.helm.release.v1.*` release secrets. A
rebuild/upgrade may need a Helm v3 binary until that's sorted.

State that is NOT in these definitions: authentik's postgres data
(local-path PVC), Grafana/Prometheus data, homer config assets
(local-path PVC), jellyfin config (`/mnt/tank/config/jellyfin`).
Back those up separately; the manifests alone don't recreate the data.

## Alerting (2026-12-17, audit Item 1)

Monitoring is at Helm rev 7. Alertmanager routes to ntfy topic
`server-alerts` (critical p5 / warning p4 / info p3, Watchdog dropped,
repeat 4h); k3s-embedded scheduler/controller-manager/proxy monitoring
is disabled (was 3 permanent false positives); the stale cadvisor
scrape job was dropped from the live values. Definitions:
`monitoring/values-alerting.yaml` (overlay on the live values) +
`monitoring/prometheusrule-server-alerts.yaml` (disk/backup/btrfs/
docker/cloudflared rules; host metrics via node-exporter textfile
collector fed by `homelab/scripts/server-alerts-exporter.sh`).

Helm on this host needs `KUBECONFIG=/etc/rancher/k3s/k3s.yaml` set
explicitly — without it helm v3 and v4 both fail with "the server
could not find the requested resource" while kubectl works. A pinned
helm v3.19.0 binary is at `~/bin/helm3` (checksum-verified download).
