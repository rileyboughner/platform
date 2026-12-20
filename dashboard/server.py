#!/usr/bin/env python3
"""Platform backend: fleet home + server-metrics web app + settings/users.

Login uses the same fleet credentials as every other app (Weave
identity store, verified via /api/auth/verify). Admins land on the
server dashboard (metrics/settings/users); non-admins land on a home
page linking only the custom apps they have access to, and every
metrics/settings/users/action endpoint rejects them server-side.
(Riley, 2026-12-20.)

Naming (Riley, 2026-12-18): Platform is this server-metrics website
(dashboard.rileyboughner.dev, :8099; container/dir/hostname keep the
old "dashboard" name so nothing breaks). Dashboard is the S22 desk
screen (containers/desk-dashboard, :8104). Both share the universal
settings file and the Weave-backed user store; Platform is where
Riley manages them. Reads secrets server-side, never echoes them."""

import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor as _ThreadPoolExecutor
import time
import urllib.error
import urllib.parse
import urllib.request
from http import cookies as http_cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("PORT", "8099"))
STATIC_DIR = Path(__file__).parent / "static"

SEERR_URL = os.environ.get("SEERR_URL", "http://seerr:5055")
SEERR_SETTINGS_PATH = os.environ.get(
    "SEERR_SETTINGS_PATH", "/mnt/tank/services/jellyseer/settings.json"
)


# Direct Prometheus base URL if set; otherwise queries go through the
# Kubernetes API service proxy (Prometheus is ClusterIP-only, never LAN-exposed).
PROMETHEUS_URL_OVERRIDE = os.environ.get("PROMETHEUS_URL", "").strip()
PROMETHEUS_SERVICE = os.environ.get(
    "PROMETHEUS_SERVICE",
    "monitoring-kube-prometheus-prometheus:9090",
)
PROMETHEUS_NAMESPACE = os.environ.get("PROMETHEUS_NAMESPACE", "monitoring")
DOCKER_SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
HOST_UPTIME_PATH = os.environ.get("HOST_UPTIME_PATH", "/host/proc-uptime")
DISK_PATH = os.environ.get("DISK_PATH", "/mnt/tank/services/jellyseer/settings.json")

CLOUDFLARED_CONFIG_PATH = os.environ.get(
    "CLOUDFLARED_CONFIG_PATH", "/mnt/tank/services/cloudflared/config.yml"
)

KUBECONFIG = os.environ.get("KUBECONFIG", "/kube/k3s.yaml")
K8S_API_SERVER = os.environ.get("K8S_API_SERVER", "https://192.168.1.2:6443")


# Fleet settings/users (shared with the S22 Dashboard): universal
# settings live in the same settings.json the desk dashboard mounts;
# user management proxies to Weave's internal API with a shared
# secret that lives only in .env (same value as desk-dashboard's).
WEAVE_URL = os.environ.get("WEAVE_URL", "http://docker-weave-server-1:4533").rstrip("/")
PLATFORM_SECRET = os.environ.get("PLATFORM_INTERNAL_SECRET", "")
SETTINGS_FILE = os.environ.get("SETTINGS_FILE", "/app/settings/settings.json")

# Friendly display names for services whose container/pod name does not say
# what the service does. Keys are the real container/pod names; values are
# what the Services list shows (and sorts/filters on). Add entries here as
# more cryptic names need explaining; anything not listed shows as-is.
DISPLAY_NAMES = {
    "epg": "EPG (TV Guide for Jellyfin)",
    "wud": "What's Up Docker (update checker)",
    "ntfy": "ntfy (notifications)",
    "radicale": "Radicale (CalDAV/CardDAV)",
    "mc-ondemand": "Minecraft on-demand proxy",
    "reel-reel-server-1": "Reel server",
    "reel-reel-web-1": "Reel web",
    "docker-weave-server-1": "Weave server",
    "docker-weave-web-1": "Weave web",
    "dashboard": "Platform (server metrics)",
    "desk-dashboard": "Dashboard (S22 desk screen)",
}


def display_name(name):
    return DISPLAY_NAMES.get(name, name)


# ------------------------------------------------------------------ groups --

# Services grouped by purpose for the Services card. Keys are real
# container/pod names (or, for Kubernetes, the Deployment/StatefulSet-ish
# prefix the pod name starts with); anything not listed falls into "Other".
# Regroup by editing this dict -- nothing else needs to change.
GROUP_ORDER = [
    "Media", "Downloads", "Photos", "Files & Sync", "Home", "Apps",
    "Network & Auth", "Monitoring", "System", "Other",
]

GROUPS = {
    "Media": [
        "jellyfin", "sonarr", "radarr", "lidarr", "prowlarr", "readarr",
        "audiobookshelf", "movie-wheel", "seerr", "epg",
        "reel-reel-server-1", "reel-reel-web-1", "reel-server", "reel-web",
    ],
    "Downloads": ["qbittorrent", "gluetun"],
    "Photos": [
        "immich_server", "immich_machine_learning", "immich_postgres", "immich_redis",
    ],
    "Files & Sync": ["nextcloud", "nextcloud-db", "nextcloud-redis", "syncthing", "radicale"],
    "Home": ["homeassistant", "frigate"],
    "Apps": [
        "beast", "class", "dashboard", "desk-dashboard", "goals", "gitea", "minecraft", "mc-ondemand", "practice",
        "docker-weave-web-1", "docker-weave-server-1",
        "weave-web", "weave-server", "platform", "dashboard", "beast", "practice",
    ],
    "Network & Auth": [
        "cloudflared", "authentik-server", "authentik-worker",
        "authentik-postgresql-0",
    ],
    "Monitoring": [
        "monitoring-grafana", "alertmanager", "monitoring-kube-prometheus-operator",
        "monitoring-kube-state-metrics", "monitoring-prometheus-node-exporter", "prometheus", "ntfy", "wud",
    ],
    "System": [
        "coredns", "traefik", "svclb-traefik", "local-path-provisioner",
        "metrics-server", "helm-install-traefik-crd", "helm-install-traefik",
    ],
}

_IDENTIFIER_TO_GROUP = {}
for _group, _names in GROUPS.items():
    for _n in _names:
        _IDENTIFIER_TO_GROUP[_n] = _group
# Longest identifier first so a pod name like "helm-install-traefik-crd-abc"
# matches "helm-install-traefik-crd" rather than the shorter "helm-install-traefik".
_IDENTIFIERS_BY_LENGTH = sorted(_IDENTIFIER_TO_GROUP, key=len, reverse=True)


def group_for(raw_name, allow_prefix=False):
    group = _IDENTIFIER_TO_GROUP.get(raw_name)
    if group:
        return group
    if allow_prefix:
        for ident in _IDENTIFIERS_BY_LENGTH:
            if raw_name.startswith(ident):
                return _IDENTIFIER_TO_GROUP[ident]
    return "Other"


# ---------------------------------------------------------------- helpers --

def _http_json(url, timeout=5, method="GET", headers=None, body=None):
    req = urllib.request.Request(url, method=method, headers=headers or {}, data=body)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=5):
        super().__init__("localhost", timeout=timeout)
        self._unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._unix_path)


def _docker_socket_json(path, timeout=5):
    conn = _UnixHTTPConnection(DOCKER_SOCKET, timeout=timeout)
    conn.request("GET", path)
    resp = conn.getresponse()
    data = json.loads(resp.read())
    conn.close()
    return data


def _docker_socket_post(path, timeout=10):
    conn = _UnixHTTPConnection(DOCKER_SOCKET, timeout=timeout)
    conn.request("POST", path, body=b"", headers={"Content-Length": "0"})
    resp = conn.getresponse()
    resp.read()
    status = resp.status
    conn.close()
    return status


def _docker_inspect(name, timeout=5):
    return _docker_socket_json(f"/containers/{name}/json", timeout=timeout)


# --------------------------------------------------------------- Seerr ----

def _seerr_title(api_key, media_type, tmdb_id):
    path = "movie" if media_type == "movie" else "tv"
    field = "title" if media_type == "movie" else "name"
    try:
        data = _http_json(
            f"{SEERR_URL}/api/v1/{path}/{tmdb_id}",
            timeout=3,
            headers={"X-Api-Key": api_key},
        )
        return data.get(field) or f"{media_type} #{tmdb_id}"
    except Exception:
        return f"{media_type} #{tmdb_id}"


def _seerr_status_label(request_status, media_status):
    if request_status == 1:
        return "Pending approval"
    if request_status == 3:
        return "Declined"
    return {1: "Unknown", 2: "Pending", 3: "Processing", 4: "Partially available", 5: "Available"}.get(
        media_status, "Unknown"
    )


def get_seerr():
    try:
        with open(SEERR_SETTINGS_PATH) as f:
            settings = json.load(f)
        api_key = (settings.get("main") or {}).get("apiKey")
    except Exception:
        return {"error": "Could not read the Seerr settings file."}

    if not api_key:
        return {"error": "No Seerr API key configured."}

    try:
        data = _http_json(
            f"{SEERR_URL}/api/v1/request?take=25&sort=added",
            headers={"X-Api-Key": api_key},
        )
    except Exception:
        return {"error": f"Seerr at {SEERR_URL} is not reachable."}

    items = []
    for r in data.get("results", []):
        media = r.get("media") or {}
        media_type = r.get("type")
        status = _seerr_status_label(r.get("status"), media.get("status"))
        if status == "Available":
            continue
        tmdb_id = media.get("tmdbId")
        title = _seerr_title(api_key, media_type, tmdb_id) if tmdb_id else "Unknown title"
        items.append({
            "title": title,
            "type": media_type,
            "status": status,
        })
        if len(items) >= 8:
            break
    return {"items": items}


# ------------------------------------------------------------ Server status

def _cloudflared_port_map():
    """Public hostname per host port, from the cloudflared ingress config.
    Only http/https services are linkable; tcp entries (e.g. Minecraft)
    and the catch-all 404 are skipped. First hostname wins on a shared port."""
    port_map = {}
    try:
        with open(CLOUDFLARED_CONFIG_PATH) as f:
            lines = f.readlines()
    except Exception:
        return port_map
    hostname = None
    for raw_line in lines:
        line = raw_line.strip()
        if line.startswith("- hostname:"):
            hostname = line.split(":", 1)[1].strip()
        elif line.startswith("service:") and hostname:
            service = line.split(":", 1)[1].strip()
            if service.startswith("http://") or service.startswith("https://"):
                try:
                    port = int(service.rsplit(":", 1)[1])
                except ValueError:
                    port = None
                if port and port not in port_map:
                    port_map[port] = hostname
            hostname = None
    return port_map


def _prometheus_query(promql, timeout=8):
    """One instant PromQL query, returns the float value or None.

    Prometheus has no NodePort (unauthenticated, so it stays off the LAN);
    reach it through the k8s API service proxy with the kubeconfig the
    dashboard already mounts. PROMETHEUS_URL overrides with a direct base."""
    if PROMETHEUS_URL_OVERRIDE:
        url = (f"{PROMETHEUS_URL_OVERRIDE}/api/v1/query?"
               + urllib.parse.urlencode({"query": promql}))
        data = _http_json(url, timeout=timeout)
    else:
        raw_path = (
            f"/api/v1/namespaces/{PROMETHEUS_NAMESPACE}/services/"
            f"{PROMETHEUS_SERVICE}/proxy/api/v1/query?"
            + urllib.parse.urlencode({"query": promql})
        )
        out = subprocess.run(
            ["kubectl", "--kubeconfig", KUBECONFIG, "--server", K8S_API_SERVER,
             "get", "--raw", raw_path],
            capture_output=True, text=True, timeout=timeout,
        )
        if out.returncode != 0:
            raise RuntimeError(out.stderr.strip()[:200])
        data = json.loads(out.stdout)
    results = (data.get("data") or {}).get("result") or []
    if not results:
        return None
    return float(results[0]["value"][1])


_host_cache = {"at": 0.0, "value": None}
_host_cache_lock = threading.Lock()


def _host_stats():
    """Host CPU/RAM from Prometheus node-exporter metrics, cached 15s so
    dashboard polling does not hammer the API proxy."""
    now = time.time()
    with _host_cache_lock:
        if _host_cache["value"] is not None and now - _host_cache["at"] < 15:
            return _host_cache["value"]
    queries = {
        "cpu_percent": '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))',
        "memory_total_bytes": "node_memory_MemTotal_bytes",
        "memory_available_bytes": "node_memory_MemAvailable_bytes",
        "num_cores": 'count(node_cpu_seconds_total{mode="idle"})',
    }
    values = {}
    with _ThreadPoolExecutor(max_workers=4) as pool:
        futures = {k: pool.submit(_prometheus_query, q) for k, q in queries.items()}
        for k, fut in futures.items():
            values[k] = fut.result()
    total = values["memory_total_bytes"]
    available = values["memory_available_bytes"]
    host = {
        "cpu_percent": round(values["cpu_percent"], 1) if values["cpu_percent"] is not None else None,
        "memory_used_bytes": int(total - available) if total and available is not None else None,
        "memory_total_bytes": int(total) if total else None,
        "num_cores": int(values["num_cores"]) if values["num_cores"] else None,
    }
    with _host_cache_lock:
        _host_cache["at"] = now
        _host_cache["value"] = host
    return host


def get_server():
    result = {}

    try:
        result["host"] = _host_stats()
    except Exception:
        result["host_error"] = "Prometheus is not reachable."

    try:
        du = shutil.disk_usage(DISK_PATH)
        result["disk"] = {"total": du.total, "used": du.used, "free": du.free}
    except Exception:
        result["disk_error"] = "/mnt/tank is not reachable."

    try:
        with open(HOST_UPTIME_PATH) as f:
            result["uptime_seconds"] = float(f.read().split()[0])
    except Exception:
        result["uptime_error"] = "Host uptime is not available."

    return result


# ----------------------------------------------------------------- Docker

MAX_SANE_MEMORY_LIMIT = 2 ** 62  # above this, cgroups mean "no limit", not a real cap


def _docker_container_stats(name, timeout=5):
    """CPU/RAM for one container from the Docker stats API (stream=false
    returns a precpu sample, so CPU% needs no second call)."""
    st = _docker_socket_json(f"/containers/{name}/stats?stream=false", timeout=timeout)
    cpu = st.get("cpu_stats") or {}
    pre = st.get("precpu_stats") or {}
    cpu_delta = ((cpu.get("cpu_usage") or {}).get("total_usage") or 0) - \
        ((pre.get("cpu_usage") or {}).get("total_usage") or 0)
    system_delta = (cpu.get("system_cpu_usage") or 0) - (pre.get("system_cpu_usage") or 0)
    online = cpu.get("online_cpus") or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or []) or 1
    cpu_pct = None
    if cpu_delta > 0 and system_delta > 0:
        cpu_pct = round((cpu_delta / system_delta) * online * 100, 1)
    mem = st.get("memory_stats") or {}
    usage = mem.get("usage")
    cache = (mem.get("stats") or {}).get("inactive_file") or 0
    return {
        "cpu_percent": cpu_pct,
        "memory_bytes": int(usage - cache) if usage is not None else None,
        "memory_limit_bytes": mem.get("limit"),
    }


# Fleet apps migrated to k3s 2026-12-18 (k8s/fleet/): their stopped
# Docker containers are rollback only -- hide them so the Services list
# shows the k8s pods, and start/stop cannot resurrect a port conflict.
MIGRATED_TO_K8S = {
    "beast", "dashboard", "desk-dashboard", "practice",
    "docker-weave-server-1", "docker-weave-web-1",
    "reel-reel-server-1", "reel-reel-web-1",
}


def get_docker():
    """Containers via the Docker socket, enriched with Docker stats API
    CPU/RAM and a public URL when a published port has a cloudflared hostname."""
    port_map = _cloudflared_port_map()
    containers = {}
    try:
        raw = _docker_socket_json("/containers/json?all=1")
        for c in raw:
            name = (c.get("Names") or ["?"])[0].lstrip("/")
            if name in MIGRATED_TO_K8S:
                continue
            public_ports = sorted({
                p.get("PublicPort")
                for p in c.get("Ports") or []
                if p.get("PublicPort")
            })
            url = None
            for port in public_ports:
                if port in port_map:
                    url = f"https://{port_map[port]}"
                    break
            containers[name] = {
                "name": display_name(name),
                "raw_name": name,
                "group": group_for(name),
                "image": c.get("Image"),
                "state": c.get("State"),
                "status": c.get("Status"),
                "url": url,
                "protected": name == "dashboard",
                "storage_bytes": _service_storage_bytes(("docker", name)),
            }
    except Exception:
        return {"error": "Docker socket is not reachable; container state unavailable."}

    result = {}
    running = [n for n, c in containers.items() if c.get("state") == "running"]
    try:
        host_mem_total = None
        try:
            host_mem_total = _host_stats().get("memory_total_bytes")
        except Exception:
            pass
        stats = {}
        with _ThreadPoolExecutor(max_workers=8) as pool:
            futures = {name: pool.submit(_docker_container_stats, name) for name in running}
            for name, fut in futures.items():
                try:
                    stats[name] = fut.result()
                except Exception:
                    pass
        if running and not stats:
            raise RuntimeError("no container stats returned")
        for name, st in stats.items():
            containers[name]["cpu_percent"] = st["cpu_percent"]
            containers[name]["memory_bytes"] = st["memory_bytes"]
            # cgroups report "no limit" as a huge sentinel (e.g. uint64 max),
            # not as 0/absent -- anything past a sane ceiling means unset.
            limit = st["memory_limit_bytes"]
            if not limit or limit <= 0 or limit > MAX_SANE_MEMORY_LIMIT:
                limit = host_mem_total
            containers[name]["memory_limit_bytes"] = limit
    except Exception:
        result["stats_error"] = "Container stats unavailable; CPU/RAM unavailable."

    result["containers"] = sorted(containers.values(), key=lambda c: c["name"])
    return result


# ------------------------------------------------------------- Kubernetes

def _kubectl(args, timeout=15):
    return subprocess.run(
        ["kubectl", "--kubeconfig", KUBECONFIG, "--server", K8S_API_SERVER, *args],
        capture_output=True, text=True, timeout=timeout,
    )


def _k8s_owner_map():
    """(namespace, replicaset-name) -> owning Deployment name."""
    mapping = {}
    try:
        out = _kubectl(["get", "rs", "-A", "-o", "json"])
        if out.returncode != 0:
            return mapping
        data = json.loads(out.stdout)
    except Exception:
        return mapping
    for rs in data.get("items", []):
        meta = rs.get("metadata", {})
        ns = meta.get("namespace")
        rs_name = meta.get("name")
        for ref in meta.get("ownerReferences") or []:
            if ref.get("kind") == "Deployment":
                mapping[(ns, rs_name)] = ref.get("name")
                break
    return mapping


def _pod_owner(meta, rs_map):
    ns = meta.get("namespace")
    for ref in meta.get("ownerReferences") or []:
        kind = ref.get("kind")
        if kind == "StatefulSet":
            return {"kind": "statefulset", "name": ref.get("name"), "namespace": ns}
        if kind == "ReplicaSet":
            dep = rs_map.get((ns, ref.get("name")))
            if dep:
                return {"kind": "deployment", "name": dep, "namespace": ns}
    return None


def get_kubernetes():
    """Pods across all namespaces via kubectl (kubeconfig mounted read-only),
    with a public URL when a NodePort service selecting the pod has a
    cloudflared hostname, and scale-to-0/1 owner info for the toggle."""
    try:
        out = _kubectl(["get", "pods", "-A", "-o", "json"])
    except Exception:
        return {"error": "kubectl is not available in the dashboard container."}
    if out.returncode != 0:
        return {"error": "Kubernetes API is not reachable."}
    try:
        data = json.loads(out.stdout)
    except Exception:
        return {"error": "Could not parse kubectl output."}

    rs_map = _k8s_owner_map()

    # Public URL per pod, via NodePort services whose selector matches the
    # pod's labels and whose nodePort has a cloudflared hostname.
    pod_urls = {}
    try:
        port_map = _cloudflared_port_map()
        svc_out = _kubectl(["get", "svc", "-A", "-o", "json"])
        if svc_out.returncode == 0:
            svc_data = json.loads(svc_out.stdout)
            nodeport_services = []
            for svc in svc_data.get("items", []):
                spec = svc.get("spec", {})
                selector = spec.get("selector") or {}
                if not selector:
                    continue
                for port in spec.get("ports", []):
                    node_port = port.get("nodePort")
                    if node_port and node_port in port_map:
                        nodeport_services.append((selector, port_map[node_port]))
            for item in data.get("items", []):
                meta = item.get("metadata", {})
                labels = meta.get("labels") or {}
                for selector, hostname in nodeport_services:
                    if all(labels.get(k) == v for k, v in selector.items()):
                        pod_urls[f"{meta.get('namespace', '?')}/{meta.get('name', '?')}"] = (
                            f"https://{hostname}"
                        )
                        break
    except Exception:
        pass  # URLs are a bonus; pods still render without them.

    pods = []
    for item in data.get("items", []):
        meta = item.get("metadata", {})
        status = item.get("status", {})
        container_statuses = status.get("containerStatuses", [])
        total = len(container_statuses)
        ready = sum(1 for c in container_statuses if c.get("ready"))
        restarts = sum(c.get("restartCount", 0) for c in container_statuses)
        namespace = meta.get("namespace", "?")
        raw_name = meta.get("name", "?")
        pods.append({
            "namespace": namespace,
            "name": display_name(raw_name),
            "raw_name": raw_name,
            "group": group_for(raw_name, allow_prefix=True),
            "ready": f"{ready}/{total}" if total else "—",
            "status": status.get("phase", "?"),
            "restarts": restarts,
            "url": pod_urls.get(f"{namespace}/{raw_name}"),
            "owner": _pod_owner(meta, rs_map),
            "storage_bytes": _service_storage_bytes(("k8s", namespace, raw_name)),
        })

    # Scaling a Deployment/StatefulSet to 0 deletes its pod entirely, so a
    # workload we scaled down via the dashboard would otherwise vanish from
    # this list with no way to click Start again. Keep a placeholder row for
    # any owner we've scaled to 0 until a real pod for it reappears.
    represented_owners = {
        (p["owner"]["namespace"], p["owner"]["kind"], p["owner"]["name"])
        for p in pods if p["owner"]
    }
    with _replica_lock:
        stopped_snapshot = list(STOPPED_OWNERS.keys())
    for (namespace, kind, name) in stopped_snapshot:
        if (namespace, kind, name) in represented_owners:
            continue
        pods.append({
            "namespace": namespace,
            "name": display_name(name),
            "raw_name": name,
            "group": group_for(name, allow_prefix=True),
            "ready": "0/0",
            "status": "Scaled to 0",
            "restarts": 0,
            "url": None,
            "owner": {"kind": kind, "name": name, "namespace": namespace},
            "storage_bytes": _service_storage_bytes(("k8s", namespace, name)),
        })

    pods.sort(key=lambda p: (p["namespace"], p["name"]))
    return {"pods": pods}


def _k8s_get_replicas(namespace, kind, name):
    out = _kubectl(["get", kind, name, "-n", namespace, "-o", "jsonpath={.spec.replicas}"])
    if out.returncode != 0:
        raise RuntimeError(out.stderr)
    try:
        return int(out.stdout.strip())
    except ValueError:
        return 1


def _k8s_scale(namespace, kind, name, replicas):
    out = _kubectl(["scale", f"{kind}/{name}", "-n", namespace, f"--replicas={replicas}"])
    if out.returncode != 0:
        raise RuntimeError(out.stderr)


_replica_lock = threading.Lock()
ORIGINAL_REPLICAS = {}  # (namespace, kind, name) -> replica count before it was stopped
STOPPED_OWNERS = {}  # (namespace, kind, name) -> True while scaled to 0 by the dashboard


# --------------------------------------------------------------- Storage --

TANK_MOUNT = "/mnt/tank"
K3S_STORAGE_MOUNT = "/var/lib/rancher/k3s/storage"
STORAGE_REFRESH_SECONDS = 600
DU_TIMEOUT = 20

_storage_lock = threading.Lock()
_storage_state = {
    "service_paths": {},  # key -> [host paths]
    "path_bytes": {},     # host path -> bytes or None
    "ready": False,
}


def _du_bytes(path):
    try:
        out = subprocess.run(["du", "-sb", path], capture_output=True, text=True, timeout=DU_TIMEOUT)
        if out.returncode != 0:
            return None
        return int(out.stdout.split()[0])
    except Exception:
        return None


def _docker_mount_paths(raw_name):
    try:
        info = _docker_inspect(raw_name, timeout=5)
    except Exception:
        return []
    paths = set()
    for m in info.get("Mounts", []):
        src = m.get("Source")
        if src and src.startswith(TANK_MOUNT + "/"):
            paths.add(src)
    return sorted(paths)


def _compute_storage():
    service_paths = {}
    path_cache = {}

    try:
        raw = _docker_socket_json("/containers/json?all=1")
        names = [(c.get("Names") or ["?"])[0].lstrip("/") for c in raw]
    except Exception:
        names = []
    for name in names:
        paths = _docker_mount_paths(name)
        service_paths[("docker", name)] = paths
        for p in paths:
            path_cache.setdefault(p, None)

    try:
        pvc_out = _kubectl(["get", "pvc", "-A", "-o", "json"], timeout=20)
        pv_out = _kubectl(["get", "pv", "-o", "json"], timeout=20)
        pod_out = _kubectl(["get", "pods", "-A", "-o", "json"], timeout=20)
        pvc_data = json.loads(pvc_out.stdout)
        pv_data = json.loads(pv_out.stdout)
        pod_data = json.loads(pod_out.stdout)

        pv_hostpath = {}
        for pv in pv_data.get("items", []):
            pv_name = pv.get("metadata", {}).get("name")
            spec = pv.get("spec", {})
            hp = (spec.get("hostPath") or {}).get("path") or (spec.get("local") or {}).get("path")
            if pv_name and hp:
                pv_hostpath[pv_name] = hp

        pvc_to_hostpath = {}
        for pvc in pvc_data.get("items", []):
            ns = pvc.get("metadata", {}).get("namespace")
            name = pvc.get("metadata", {}).get("name")
            volname = pvc.get("spec", {}).get("volumeName")
            if ns and name and volname in pv_hostpath:
                pvc_to_hostpath[(ns, name)] = pv_hostpath[volname]

        for pod in pod_data.get("items", []):
            meta = pod.get("metadata", {})
            ns = meta.get("namespace")
            pod_name = meta.get("name")
            paths = set()
            for vol in pod.get("spec", {}).get("volumes", []) or []:
                claim = (vol.get("persistentVolumeClaim") or {}).get("claimName")
                if not claim:
                    continue
                hp = pvc_to_hostpath.get((ns, claim))
                if hp and hp.startswith(K3S_STORAGE_MOUNT):
                    paths.add(hp)
            service_paths[("k8s", ns, pod_name)] = sorted(paths)
            for p in paths:
                path_cache.setdefault(p, None)
    except Exception:
        pass

    for p in path_cache:
        path_cache[p] = _du_bytes(p)

    with _storage_lock:
        _storage_state["service_paths"] = service_paths
        _storage_state["path_bytes"] = path_cache
        _storage_state["ready"] = True


def _storage_loop():
    while True:
        try:
            _compute_storage()
        except Exception:
            pass
        time.sleep(STORAGE_REFRESH_SECONDS)


def _service_storage_bytes(key):
    with _storage_lock:
        paths = _storage_state["service_paths"].get(key)
        path_bytes = _storage_state["path_bytes"]
        if not paths:
            return None
        total = 0
        known = False
        for p in paths:
            b = path_bytes.get(p)
            if b is not None:
                total += b
                known = True
        return total if known else None


def _group_storage_totals(entries):
    """entries: iterable of (group, storage_key). Dedupes shared host paths
    within a group so a shared mount isn't counted twice."""
    with _storage_lock:
        path_bytes = dict(_storage_state["path_bytes"])
        service_paths = dict(_storage_state["service_paths"])
    totals = {}
    seen_paths = {}
    for group, key in entries:
        for p in service_paths.get(key, []):
            seen = seen_paths.setdefault(group, set())
            if p in seen:
                continue
            seen.add(p)
            b = path_bytes.get(p)
            if b is not None:
                totals[group] = totals.get(group, 0) + b
    return totals


def _storage_ready():
    with _storage_lock:
        return _storage_state["ready"]



# ------------------------------------------------------- platform settings
# Universal fleet settings (accent/glass/radius/night mode/auto-return),
# shared file with the S22 Dashboard; edited from the Platform sheet.
SETTINGS_DEFAULTS = {
    "accent": "#e6e6e6",
    "glass": 0.13,
    "radius": 4,
    "night_mode": True,
    "auto_return_mins": 3,
}
_settings_lock = threading.Lock()


def _clean_settings(raw):
    out = dict(SETTINGS_DEFAULTS)
    if not isinstance(raw, dict):
        return out
    accent = str(raw.get("accent", "")).strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", accent):
        out["accent"] = accent
    try:
        out["glass"] = min(0.16, max(0.0, float(raw.get("glass", out["glass"]))))
    except (TypeError, ValueError):
        pass
    try:
        out["radius"] = int(min(28, max(0, float(raw.get("radius", out["radius"])))))
    except (TypeError, ValueError):
        pass
    if isinstance(raw.get("night_mode"), bool):
        out["night_mode"] = raw["night_mode"]
    try:
        mins = int(raw.get("auto_return_mins", out["auto_return_mins"]))
        if mins in (0, 1, 3, 5, 10):
            out["auto_return_mins"] = mins
    except (TypeError, ValueError):
        pass
    return out


def get_settings():
    try:
        with open(SETTINGS_FILE) as f:
            return _clean_settings(json.load(f))
    except Exception:
        return dict(SETTINGS_DEFAULTS)


def save_settings(raw):
    settings = _clean_settings({**get_settings(), **(raw or {})})
    with _settings_lock:
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(settings, f, indent=2)
        # Shared with the S22 Dashboard (uid 1001); this container runs
        # as root, so keep the file writable by both.
        os.chmod(tmp, 0o666)
        os.replace(tmp, SETTINGS_FILE)
    return settings


def settings_payload():
    # Canonical fleet tokens (Dec 20 2026): glass-hover = glass+.04,
    # border fixed white .08, radius-card = radius-btn = radius,
    # on-accent by accent luminance. Defaults mirror current settings.
    st = get_settings()
    _n = int(st["accent"][1:], 16)
    _lum = (0.2126 * (_n >> 16) + 0.7152 * ((_n >> 8) & 255)
            + 0.0722 * (_n & 255)) / 255
    on_accent = "#111" if _lum > 0.55 else "#fff"
    return {"app": "platform", "settings": st, "tokens": {
        "--bg": "#121212", "--surface": "#18181a", "--muted": "#a7a7a7",
        "--accent": st["accent"],
        "--accent-hover": st["accent"],
        "--accent-dim": f"color-mix(in srgb, {st['accent']} 16%, transparent)",
        "--on-accent": on_accent,
        "--glass": f"rgba(255,255,255,{st['glass']})",
        "--glass-hover": f"rgba(255,255,255,{round(min(1.0, st['glass'] + 0.04), 3)})",
        "--glass-strong": f"rgba(255,255,255,{round(min(1.0, st['glass'] + 0.04), 3)})",
        "--border": "rgba(255,255,255,.08)",
        "--glass-border": "rgba(255,255,255,.08)",
        "--radius-card": f"{st['radius']}px",
        "--radius-btn": f"{st['radius']}px",
        "--radius-pill": "999px",
    }}


# --------------------------------------------------------- user management
# Weave is the identity store for the fleet. Platform manages users via
# Weave's internal API (x-internal-secret, server-side only): create,
# admin flag, per-app access (weave/reel/practice/beast/platform/loom/goals).
FLEET_APPS = ("weave", "reel", "practice", "beast", "platform", "loom", "goals", "photos", "mail", "recipes", "forge")


def weave_users(method, path="/api/internal/users", payload=None):
    if not PLATFORM_SECRET:
        return 503, {"error": "user management not configured"}
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{WEAVE_URL}{path}", data=data, method=method,
        headers={"Content-Type": "application/json",
                 "x-internal-secret": PLATFORM_SECRET,
                 "User-Agent": "platform/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = resp.read()
            return resp.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {"error": f"Weave returned {e.code}"}
    except Exception as e:
        return 502, {"error": f"Weave unreachable ({type(e).__name__})"}


# ------------------------------------------------------------------ auth --
# Fleet login: same username/password as every other custom app, checked
# against Weave (the identity store). Weave's verify returns 401 for bad
# credentials, 403 for valid credentials without the "platform" chip, and
# 200 with {username,is_admin,apps} otherwise. Platform is the fleet home,
# so any valid fleet user may sign in: admins get the dashboard, everyone
# else gets the app launcher. Identity (admin flag + app chips) is
# re-read from Weave's internal user list at most once a minute so access
# changes and deletions take effect without waiting for session expiry.

SESSION_COOKIE = "dashboard_session"
SESSION_MAX_AGE = 30 * 24 * 3600  # 30 days
IDENTITY_CACHE_SECS = 60

_sessions_lock = threading.Lock()
_sessions = {}  # token -> {username, is_admin, apps, expiry, checked}

APP_LINKS = (
    ("weave", "Weave", "Music, podcasts and audiobooks", "https://weave.rileyboughner.dev"),
    ("reel", "Reel", "Movies and shows", "https://reel.rileyboughner.dev"),
    ("loom", "Loom", "Calendar, tasks, files, mail, contacts", "https://loom.rileyboughner.dev"),
    ("loom", "Calendar", "Calendar app", "https://calendar.rileyboughner.dev"),
    ("loom", "Tasks", "Tasks app", "https://tasks.rileyboughner.dev"),
    ("photos", "Photos", "Photo library", "https://photos.rileyboughner.dev"),
    ("mail", "Inbox", "Mail app", "https://inbox.rileyboughner.dev"),
    ("recipes", "Recipes", "Recipes, meal plan, groceries", "https://recipes.rileyboughner.dev"),
    ("forge", "Forge", "Workouts, cardio, food", "https://forge.rileyboughner.dev"),
    ("goals", "Goals", "Bible, running, job goals", "https://goals.rileyboughner.dev"),
    ("practice", "Practice", "Music practice", "https://practice.rileyboughner.dev"),
    ("beast", "Beast", "Challenges", "https://beast.rileyboughner.dev"),
)


def _create_session(ident):
    token = secrets.token_urlsafe(32)
    with _sessions_lock:
        _sessions[token] = {
            "username": ident["username"],
            "is_admin": bool(ident["is_admin"]),
            "apps": list(ident["apps"]),
            "expiry": time.time() + SESSION_MAX_AGE,
            "checked": time.time(),
        }
    return token


def _invalidate_session(token):
    with _sessions_lock:
        _sessions.pop(token, None)


def _lookup_identity(username):
    """Current {username,is_admin,apps} from Weave, or None if the user
    no longer exists / Weave is unreachable."""
    code, obj = weave_users("GET")
    if code != 200:
        return None
    users = obj.get("users", obj) if isinstance(obj, dict) else obj
    for u in users or []:
        if str(u.get("username", "")).lower() == username.lower():
            return {"username": u["username"], "is_admin": bool(u.get("is_admin")),
                    "apps": list(u.get("apps") or [])}
    return None


def _get_session(token):
    if not token:
        return None
    with _sessions_lock:
        sess = _sessions.get(token)
        if sess is None:
            return None
        if sess["expiry"] < time.time():
            del _sessions[token]
            return None
        sess = dict(sess)
    if time.time() - sess["checked"] > IDENTITY_CACHE_SECS:
        ident = _lookup_identity(sess["username"])
        if ident is None:
            # User deleted (or Weave briefly down): only hard-fail on a
            # definitive lookup; weave_users errors also land here, so
            # keep the cached identity and retry next minute instead of
            # logging everyone out during a Weave restart. Deletion is
            # caught because a successful list without the user returns
            # None too -- distinguish by re-checking reachability.
            code, _ = weave_users("GET")
            if code == 200:
                _invalidate_session(token)
                return None
            ident = sess
        with _sessions_lock:
            cur = _sessions.get(token)
            if cur is None:
                return None
            cur.update({"username": ident["username"],
                        "is_admin": bool(ident["is_admin"]),
                        "apps": list(ident["apps"]),
                        "checked": time.time()})
            sess = dict(cur)
    return sess


def weave_verify(username, password):
    """Returns identity dict, None for bad credentials, or raises
    ValueError with a user-facing message when Weave is unreachable."""
    req = urllib.request.Request(
        f"{WEAVE_URL}/api/auth/verify",
        data=json.dumps({"username": username, "password": password,
                         "app": "platform"}).encode(),
        headers={"Content-Type": "application/json",
                 "User-Agent": "platform/1.0"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = json.loads(resp.read() or b"{}")
        return {"username": body.get("username") or username,
                "is_admin": bool(body.get("is_admin")),
                "apps": list(body.get("apps") or [])}
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return None
        if e.code == 403:
            # Valid fleet credentials, just no "platform" chip: that is
            # exactly the non-admin launcher case. Identity/apps come
            # from the internal user list.
            ident = _lookup_identity(username)
            if ident is None:
                raise ValueError("Could not load your account. Try again shortly.")
            return ident
        raise ValueError("Login service error. Try again shortly.")
    except ValueError:
        raise
    except Exception:
        raise ValueError("Can't reach the login service. Try again shortly.")


def _esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


_PAGE_CSS = """
  :root {
    --bg: #121212; --surface: GLASS;
    --border: GLASS_BORDER; --text: #fff; --muted: #a7a7a7;
    --accent: ACCENT; --error: #ff5c5c;
    --radius-card: RADIUS_CARD; --radius-btn: RADIUS_BTN;
    color-scheme: dark;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; background: var(--bg); color: var(--text);
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    -webkit-font-smoothing: antialiased;
  }
  .topbar {
    height: 56px; display: flex; align-items: center; gap: 16px;
    padding: 0 20px; border-bottom: 1px solid var(--border);
    background: var(--surface); backdrop-filter: blur(12px);
  }
  .topbar .wordmark { font-size: 18px; font-weight: 700; }
  .topbar .spacer { flex: 1; }
  .topbar .who { color: var(--muted); font-size: 14px; }
  .logout-btn {
    background: var(--surface); color: var(--text);
    border: 1px solid var(--border); border-radius: 999px;
    font-size: 14px; padding: 8px 16px; cursor: pointer; min-height: 40px;
  }
  main { max-width: 960px; margin: 0 auto; padding: 28px 20px 48px; }
  h1 { font-size: 28px; margin: 0 0 6px; }
  .sub { color: var(--muted); margin: 0 0 24px; font-size: 15px; }
  .apps {
    display: grid; gap: 14px;
    grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  }
  .app-card {
    display: block; text-decoration: none; color: var(--text);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--radius-card); padding: 20px;
    backdrop-filter: blur(16px) saturate(140%);
    -webkit-backdrop-filter: blur(16px) saturate(140%);
  }
  .app-card:hover, .app-card:focus { border-color: var(--accent); }
  .app-card .name { font-size: 19px; font-weight: 650; margin-bottom: 6px; }
  .app-card .desc { color: var(--muted); font-size: 14px; line-height: 1.45; }
  .empty { color: var(--muted); font-size: 15px; }
  .login-wrap {
    min-height: 100vh; min-height: 100dvh; display: flex;
    flex-direction: column; align-items: center; justify-content: center;
    gap: 1.5rem; padding: 1rem;
    background: radial-gradient(ellipse 80% 50% at 50% -10%,
      color-mix(in srgb, var(--accent) 8%, transparent), transparent);
  }
  .login-wordmark {
    margin: 0; font-size: 1.75rem; font-weight: 700; letter-spacing: -.02em;
  }
  form.login {
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--radius-card); padding: 1.75rem 1.5rem;
    width: 100%; max-width: 340px; text-align: center;
    display: flex; flex-direction: column; gap: .75rem;
    backdrop-filter: blur(16px) saturate(140%);
    -webkit-backdrop-filter: blur(16px) saturate(140%);
    box-shadow: 0 8px 24px rgba(0,0,0,.45);
  }
  form.login .sub { margin: 0; font-size: .8rem; }
  form.login input {
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--radius-btn); color: var(--text); font: inherit;
    font-size: 16px; padding: .65rem .8rem; min-height: 44px; width: 100%;
    outline: none;
  }
  form.login input:focus { border-color: var(--accent); }
  form.login button {
    background: var(--accent); color: #000; border: 1px solid var(--accent);
    border-radius: var(--radius-btn); font: inherit; font-size: 15px;
    font-weight: 600; padding: .65rem .8rem; cursor: pointer; min-height: 44px;
  }
  form.login button:hover { filter: brightness(1.08); }
  .error { color: var(--error); font-size: .85rem; margin: 0; }
  @media (max-width: 560px) {
    main { padding: 20px 14px 40px; }
    .apps { grid-template-columns: 1fr 1fr; gap: 10px; }
    .app-card { padding: 16px; }
    .topbar { padding: 0 14px; }
  }
"""


def _page(title, body):
    # Server-render the current Platform settings tokens (accent, glass,
    # radius) so this sign-in/launcher matches the fleet apps that poll
    # /api/platform-settings; values are validated by _clean_settings.
    tokens = settings_payload()["tokens"]
    css = (_PAGE_CSS
           .replace("GLASS_BORDER", tokens["--glass-border"])
           .replace("GLASS", tokens["--glass"])
           .replace("RADIUS_CARD", tokens["--radius-card"])
           .replace("RADIUS_BTN", tokens["--radius-btn"])
           .replace("ACCENT", tokens["--accent"]))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#121212">
<title>{_esc(title)}</title>
<style>{css}</style>
</head>
<body>
{body}
</body>
</html>"""


def _render_login(error=None):
    error_html = f'<p class="error">{_esc(error)}</p>' if error else ""
    return _page("Platform login", f"""
  <div class="login-wrap">
  <h1 class="login-wordmark">Platform</h1>
  <form class="login" method="POST" action="/login">
    <input type="text" name="username" placeholder="Username"
           autocomplete="username" autocapitalize="none" autofocus required>
    <input type="password" name="password" placeholder="Password"
           autocomplete="current-password" required>
    {error_html}
    <button type="submit">Log in</button>
    <p class="sub">Sign in with your fleet account.</p>
  </form>
  </div>""")


def _render_home(sess):
    apps = set(sess["apps"])
    cards = "".join(
        f'<a class="app-card" href="{url}"><div class="name">{name}</div>'
        f'<div class="desc">{desc}</div></a>'
        for key, name, desc, url in APP_LINKS if key in apps)
    if not cards:
        cards = ('<p class="empty">No apps yet. Ask Riley to grant your '
                 'account access.</p>')
    return _page("Platform", f"""
  <header class="topbar">
    <span class="wordmark">Platform</span>
    <span class="spacer"></span>
    <span class="who">{_esc(sess["username"])}</span>
    <form method="POST" action="/logout">
      <button class="logout-btn" type="submit">Log out</button>
    </form>
  </header>
  <main>
    <h1>Your apps</h1>
    <p class="sub">Everything your account can open, in one place.</p>
    <div class="apps">{cards}</div>
  </main>""")


# -------------------------------------------------------------- HTTP server

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}

DOCKER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
K8S_LABEL_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
DOCKER_ACTION_RE = re.compile(r"^/api/docker/([^/]+)/(start|stop)$")
K8S_ACTION_RE = re.compile(r"^/api/k8s/([^/]+)/(deployment|statefulset)/([^/]+)/(start|stop)$")


def build_payload():
    docker_data = get_docker()
    k8s_data = get_kubernetes()

    entries = []
    for c in docker_data.get("containers", []):
        entries.append((c["group"], ("docker", c["raw_name"])))
    for p in k8s_data.get("pods", []):
        entries.append((p["group"], ("k8s", p["namespace"], p["raw_name"])))

    return {
        "seerr": get_seerr(),
        "server": get_server(),
        "docker": docker_data,
        "kubernetes": k8s_data,
        "group_order": GROUP_ORDER,
        "group_storage": _group_storage_totals(entries),
        "storage_ready": _storage_ready(),
        "settings": settings_payload(),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # keep upstream secrets (and noise) out of stdout entirely

    def _send_json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type):
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html, status=200):
        body = html.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _get_cookie(self, name):
        header = self.headers.get("Cookie")
        if not header:
            return None
        jar = http_cookies.SimpleCookie()
        try:
            jar.load(header)
        except Exception:
            return None
        morsel = jar.get(name)
        return morsel.value if morsel else None

    def _session(self):
        return _get_session(self._get_cookie(SESSION_COOKIE))

    def _is_authenticated(self):
        return self._session() is not None

    def _require_admin(self):
        """Session if admin; sends 401/403 and returns None otherwise.
        Server-side gate for metrics/settings/users/actions."""
        sess = self._session()
        if sess is None:
            self._send_json({"error": "unauthorized"}, status=401)
            return None
        if not sess["is_admin"]:
            self._send_json({"error": "admin only"}, status=403)
            return None
        return sess

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}

    def _read_form_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b""
        return urllib.parse.parse_qs(raw.decode())

    def do_GET(self):
        path = self.path.split("?", 1)[0]

        if path == "/login":
            if self._session() is not None:
                self._redirect("/")
            else:
                self._send_html(_render_login())
            return

        sess = self._session()
        if sess is None:
            if path.startswith("/api/"):
                self._send_json({"error": "unauthorized"}, status=401)
            else:
                self._redirect("/login")
            return

        if path == "/api/me":
            self._send_json({"username": sess["username"],
                             "is_admin": sess["is_admin"],
                             "apps": sess["apps"]})
            return

        if path == "/" or path == "/index.html":
            if sess["is_admin"]:
                self._send_file(STATIC_DIR / "index.html", CONTENT_TYPES[".html"])
            else:
                self._send_html(_render_home(sess))
            return

        # Everything below is the admin dashboard: metrics, settings,
        # user management, and its static assets.
        if not sess["is_admin"]:
            self._send_json({"error": "admin only"}, status=403)
            return

        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() in target.parents and target.is_file():
                self._send_file(target, CONTENT_TYPES.get(target.suffix, "application/octet-stream"))
            else:
                self.send_response(404)
                self.end_headers()
            return

        if path == "/api/all":
            self._send_json(build_payload())
            return

        if path == "/api/settings":
            self._send_json(settings_payload())
            return

        if path == "/api/users":
            code, obj = weave_users("GET")
            self._send_json(obj, status=code)
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        path = self.path.split("?", 1)[0]

        if path == "/login":
            self._handle_login_post()
            return
        if path == "/logout":
            self._handle_logout_post()
            return

        if self._require_admin() is None:
            return

        if path == "/api/settings":
            try:
                saved = save_settings(self._read_json_body())
            except Exception as e:
                self._send_json(
                    {"error": f"settings not saved ({type(e).__name__})"}, status=500)
                return
            self._send_json({"app": "platform", "settings": saved})
            return

        if path == "/api/users":
            code, obj = weave_users("POST", payload=self._read_json_body())
            self._send_json(obj, status=code)
            return

        m = DOCKER_ACTION_RE.match(path)
        if m:
            self._handle_docker_action(m.group(1), m.group(2))
            return

        m = K8S_ACTION_RE.match(path)
        if m:
            self._handle_k8s_action(m.group(1), m.group(2), m.group(3), m.group(4))
            return

        self.send_response(404)
        self.end_headers()

    def _user_route(self, method):
        path = self.path.split("?", 1)[0]
        m = re.fullmatch(r"/api/users/([A-Za-z0-9-]+)", path)
        if not m:
            self.send_response(404)
            self.end_headers()
            return
        if self._require_admin() is None:
            return
        payload = self._read_json_body() if method == "PATCH" else None
        code, obj = weave_users(method, f"/api/internal/users/{m.group(1)}", payload)
        self._send_json(obj, status=code)

    def do_PATCH(self):
        self._user_route("PATCH")

    def do_DELETE(self):
        self._user_route("DELETE")

    def _handle_login_post(self):
        fields = self._read_form_body()
        username = (fields.get("username") or [""])[0].strip()
        password = (fields.get("password") or [""])[0]
        if not username or not password:
            self._send_html(
                _render_login(error="Username and password required."),
                status=401)
            return
        try:
            ident = weave_verify(username, password)
        except ValueError as e:
            self._send_html(_render_login(error=str(e)), status=503)
            return
        if ident is None:
            self._send_html(
                _render_login(error="Incorrect username or password."),
                status=401)
            return
        token = _create_session(ident)
        self.send_response(302)
        self.send_header("Location", "/")
        self.send_header(
            "Set-Cookie",
            f"{SESSION_COOKIE}={token}; Path=/; Max-Age={SESSION_MAX_AGE}; HttpOnly; Secure; SameSite=Lax",
        )
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_logout_post(self):
        token = self._get_cookie(SESSION_COOKIE)
        if token:
            _invalidate_session(token)
        self.send_response(302)
        self.send_header("Location", "/login")
        self.send_header(
            "Set-Cookie",
            f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax",
        )
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_docker_action(self, name, action):
        if not DOCKER_NAME_RE.match(name):
            self._send_json({"error": "invalid container name"}, status=400)
            return
        if name == "dashboard" and action == "stop":
            self._send_json({"error": "refusing to stop Platform itself"}, status=403)
            return
        try:
            status = _docker_socket_post(f"/containers/{name}/{action}")
        except Exception:
            self._send_json({"error": "docker socket request failed"}, status=502)
            return
        if status not in (204, 304):
            self._send_json({"error": f"docker returned HTTP {status}"}, status=502)
            return
        self._send_json({"ok": True})

    def _handle_k8s_action(self, namespace, kind, name, action):
        if not K8S_LABEL_RE.match(namespace) or not K8S_LABEL_RE.match(name):
            self._send_json({"error": "invalid namespace or name"}, status=400)
            return
        key = (namespace, kind, name)
        try:
            if action == "stop":
                with _replica_lock:
                    if key not in ORIGINAL_REPLICAS:
                        ORIGINAL_REPLICAS[key] = _k8s_get_replicas(namespace, kind, name)
                    STOPPED_OWNERS[key] = True
                _k8s_scale(namespace, kind, name, 0)
            else:
                with _replica_lock:
                    target = ORIGINAL_REPLICAS.get(key, 1)
                    STOPPED_OWNERS.pop(key, None)
                _k8s_scale(namespace, kind, name, target)
        except Exception:
            self._send_json({"error": "kubectl scale failed"}, status=502)
            return
        self._send_json({"ok": True})


def main():
    threading.Thread(target=_storage_loop, daemon=True).start()
    server = ThreadingHTTPServer((os.environ.get("BIND", "0.0.0.0"), PORT), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
