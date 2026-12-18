#!/usr/bin/env python3
"""Dashboard -- S22 desk screen + fleet settings for Riley's kiosk.

Naming (Riley, 2026-12-18): Dashboard is this S22 side screen
(desk-dashboard, :8104); Platform is the server-metrics web app
(dashboard/, dashboard.rileyboughner.dev) where fleet settings and
users are managed. The gear sheet here edits the same shared
settings/users for convenience.
Universal fleet settings (accent, glass, radius, night mode,
auto-return) live in SETTINGS_FILE and are served at /api/settings
for the other fleet apps (Reel/Weave/Practice/Beast) to consume
server-side -- browsers on the public https apps cannot fetch this
tailnet http origin (mixed content), so fleet wiring is server-side.

Tailnet-only (compose binds 100.124.77.118:8104). That binding is the auth
boundary: anyone who can reach this port can view the page and use the
light/heater toggles. No credentials are ever sent to the client; all data
sources are fetched server-side. Sections whose source is unreachable or
unconfigured report available=false with a reason -- never invented data.
"""
import base64
import hashlib
import calendar as _calendar
import http.client
import json
import os
import re
import socket
import struct
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

PORT = int(os.environ.get("DESK_PORT", "8104"))
HA_URL = os.environ.get("HA_URL", "http://homeassistant:8123").rstrip("/")
HA_TOKEN = os.environ.get("HA_TOKEN", "").strip()
KUBECONFIG = os.environ.get("KUBECONFIG", "/kube/k3s.yaml")
K8S_API_SERVER = os.environ.get("K8S_API_SERVER", "https://192.168.1.2:6443")
PROMETHEUS_SERVICE = os.environ.get(
    "PROMETHEUS_SERVICE", "monitoring-kube-prometheus-prometheus:9090")
PROMETHEUS_NAMESPACE = os.environ.get("PROMETHEUS_NAMESPACE", "monitoring")
JOBS_STATE = os.environ.get("JOBS_STATE", "/data/jobs/state.json")
DOCKER_SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
NC_URL = os.environ.get("NEXTCLOUD_URL", "http://nextcloud").rstrip("/")
WEAVE_DB = os.environ.get("WEAVE_DB", "/data/weave/weave.db")
WEAVE_USER = os.environ.get("WEAVE_USER", "rileyboughner")
WEAVE_URL = os.environ.get("WEAVE_URL", "http://docker-weave-server-1:4533").rstrip("/")
WEAVE_SECRET = os.environ.get("WEAVE_INTERNAL_SECRET", "")
# Reel handoff: desk-dashboard joins reel_default (only reel-server +
# reel-web live there -- least exposure vs arr_net/docker_default) and
# proxies stream/watch calls server-side with the shared secret, so the
# S22 never holds a credential. Secret in .env (600), same value as
# Reel's docker/.env REEL_INTERNAL_SECRET.
REEL_URL = os.environ.get("REEL_URL", "http://reel-reel-server-1:4533").rstrip("/")
REEL_SECRET = os.environ.get("REEL_INTERNAL_SECRET", "").strip()
HLS_JS = os.environ.get("HLS_JS_PATH", "/app/vendor/hls.min.js")
REEL_DB = os.environ.get("REEL_DB", "/data/reel/reel.db")
# Riley has two Reel/Weave accounts and watches as "admin" (verified
# live 2026-12-18) while other state sits under "rileyboughner".
# Selection must be latest activity across both, or a stale row under
# the internal-secret user wins over what he is actually watching.
REEL_USERS = tuple(u.strip() for u in os.environ.get(
    "REEL_USERS", "admin,rileyboughner").split(",") if u.strip())
THEME_HUB = os.environ.get("THEME_HUB_URL", "http://100.124.77.118:8765").rstrip("/")
# Host firewall blocks container->host hub access, so a host user timer
# (desk-dashboard-theme-sync) mirrors hub /state into this file every 30s.
# Compose mounts the desk-dashboard dir at /app/theme (theme-sync timer
# writes theme-state.json there); the old /app/theme-state.json default
# missed it and fell back to the firewalled hub with a 5s timeout on
# every 20s cache expiry, making /api/data take ~5s.
THEME_FILE = os.environ.get("THEME_FILE", "/app/theme/theme-state.json")
# Universal fleet settings, persisted in a rw bind mount (compose:
# ./settings:/app/settings). Tailnet binding is the auth boundary,
# same as the HA toggles.
SETTINGS_FILE = os.environ.get("SETTINGS_FILE", "/app/settings/settings.json")
# User management proxies to Weave's internal user API; the
# secret lives only in this container's .env + Weave's .env.
PLATFORM_SECRET = os.environ.get("PLATFORM_INTERNAL_SECRET", "").strip()
NC_USER = os.environ.get("NEXTCLOUD_USER", "").strip()
NC_PASS = os.environ.get("NEXTCLOUD_APP_PASSWORD", "").strip()
LOCAL_TZ = ZoneInfo(os.environ.get("TZ", "America/New_York"))
WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast?latitude=39.1031&longitude=-84.5120"
    "&current=temperature_2m,weather_code,apparent_temperature,relative_humidity_2m,wind_speed_10m"
    "&daily=temperature_2m_max,temperature_2m_min,weather_code"
    "&temperature_unit=fahrenheit&wind_speed_unit=mph"
    "&timezone=America%2FNew_York&forecast_days=2")

_cache = {}
_cache_lock = threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = fn()
    with _cache_lock:
        _cache[key] = (now, value)
    return value


def http_json(url, headers=None, timeout=8, data=None, method=None):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "desk-dashboard/1.0")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def unavailable(reason):
    return {"available": False, "reason": reason}


# ------------------------------------------------------------------- weather
WMO = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
       45: "Fog", 48: "Fog", 51: "Light drizzle", 53: "Drizzle", 55: "Drizzle",
       56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain",
       63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
       71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
       80: "Light showers", 81: "Showers", 82: "Heavy showers",
       85: "Snow showers", 86: "Snow showers", 95: "Thunderstorm",
       96: "Thunderstorm, hail", 99: "Thunderstorm, hail"}


def get_weather():
    def fetch():
        try:
            d = http_json(WEATHER_URL, timeout=10)
            cur, daily = d["current"], d["daily"]
            return {"available": True, "place": "Cincinnati, OH",
                    "temp_f": round(cur["temperature_2m"]),
                    "feels_f": round(cur["apparent_temperature"]),
                    "condition": WMO.get(cur["weather_code"], "Unknown"),
                    "humidity": cur.get("relative_humidity_2m"),
                    "wind_mph": round(cur.get("wind_speed_10m") or 0),
                    "hi_f": round(daily["temperature_2m_max"][0]),
                    "lo_f": round(daily["temperature_2m_min"][0]),
                    "tomorrow_hi_f": round(daily["temperature_2m_max"][1]),
                    "tomorrow_lo_f": round(daily["temperature_2m_min"][1]),
                    "tomorrow": WMO.get(daily["weather_code"][1], "Unknown")}
        except Exception as e:
            return unavailable(f"Open-Meteo unreachable ({type(e).__name__})")
    return cached("weather", 900, fetch)


# --------------------------------------------------------------- home assist
def ha_get(path, timeout=6):
    return http_json(HA_URL + path,
                     {"Authorization": f"Bearer {HA_TOKEN}"}, timeout=timeout)


BEDROOM_LIGHTS = ("light.bedroom_main_light_1", "light.desk_light")


def get_home():
    def fetch():
        if not HA_TOKEN:
            return unavailable("Home Assistant token not configured")
        try:
            states = ha_get("/api/states")
        except urllib.error.HTTPError as e:
            return unavailable(f"Home Assistant returned HTTP {e.code}")
        except Exception as e:
            return unavailable(f"Home Assistant unreachable ({type(e).__name__})")
        by_id = {s["entity_id"]: s for s in states}
        lights = []
        for s in states:
            if s["entity_id"] in BEDROOM_LIGHTS:
                lights.append({
                    "entity_id": s["entity_id"],
                    "name": s["attributes"].get("friendly_name", s["entity_id"]),
                    "state": s["state"]})
        lights.sort(key=lambda x: (x["state"] == "unavailable", x["name"]))
        climate = None
        for s in states:
            if s["entity_id"].startswith("climate."):
                a = s["attributes"]
                climate = {"entity_id": s["entity_id"], "state": s["state"],
                           "name": a.get("friendly_name", s["entity_id"]),
                           "current_f": a.get("current_temperature"),
                           "target_f": a.get("temperature"),
                           "action": a.get("hvac_action")}
                break
        heater = by_id.get("switch.heater_plug")
        people = [{"name": s["attributes"].get("friendly_name", s["entity_id"]),
                   "state": s["state"]}
                  for s in states if s["entity_id"].startswith("person.")]
        occupancy = None
        for s in states:
            if s["entity_id"].endswith("_occupancy"):
                occupancy = s["state"]
                break
        return {"available": True, "lights": lights, "climate": climate,
                "heater_switch": ({"entity_id": "switch.heater_plug",
                                   "state": heater["state"]} if heater else None),
                "people": people, "occupancy": occupancy}
    return cached("home", 15, fetch)


# Bedroom-only controls (Riley, 2026-12-17): bedroom main + desk light
# (both in his bedroom) and the heater plug. Nothing else is toggleable.
TOGGLE_ALLOWLIST = frozenset(BEDROOM_LIGHTS + ("switch.heater_plug",))


def ha_toggle(entity_id):
    if entity_id not in TOGGLE_ALLOWLIST:
        return 400, {"error": "entity not toggleable from this dashboard"}
    if not HA_TOKEN:
        return 503, {"error": "Home Assistant token not configured"}
    domain = entity_id.split(".")[0]
    try:
        http_json(f"{HA_URL}/api/services/{domain}/toggle",
                  {"Authorization": f"Bearer {HA_TOKEN}",
                   "Content-Type": "application/json"},
                  timeout=8, data=json.dumps({"entity_id": entity_id}).encode(),
                  method="POST")
    except urllib.error.HTTPError as e:
        return 502, {"error": f"Home Assistant returned HTTP {e.code}"}
    except Exception as e:
        return 502, {"error": f"Home Assistant unreachable ({type(e).__name__})"}
    with _cache_lock:
        _cache.pop("home", None)
    return 200, {"ok": True, "entity_id": entity_id}


# -------------------------------------------------------------------- server
# Host stats from Prometheus node-exporter metrics via the k8s API service
# proxy (same method as dashboard/ commit 3bf79ba; Prometheus is ClusterIP-only
# and the host firewall blocks container->host node-exporter scrapes).
# Stdlib-only: client certs are parsed out of the mounted kubeconfig.
_ssl_ctx = None
_ssl_lock = threading.Lock()


def _k8s_ssl_context():
    global _ssl_ctx
    with _ssl_lock:
        if _ssl_ctx is not None:
            return _ssl_ctx
        text = open(KUBECONFIG).read()
        fields = {}
        for key in ("certificate-authority-data", "client-certificate-data",
                    "client-key-data"):
            m = re.search(rf"{key}:\s*(\S+)", text)
            if not m:
                raise RuntimeError(f"kubeconfig missing {key}")
            path = f"/tmp/{key}.pem"
            with open(path, "wb") as f:
                f.write(base64.b64decode(m.group(1)))
            os.chmod(path, 0o600)
            fields[key] = path
        ctx = ssl.create_default_context(cafile=fields["certificate-authority-data"])
        ctx.load_cert_chain(fields["client-certificate-data"],
                            fields["client-key-data"])
        _ssl_ctx = ctx
        return ctx


def _prom_query(promql, timeout=8):
    path = (f"/api/v1/namespaces/{PROMETHEUS_NAMESPACE}/services/"
            f"{PROMETHEUS_SERVICE}/proxy/api/v1/query?"
            + urllib.parse.urlencode({"query": promql}))
    req = urllib.request.Request(K8S_API_SERVER + path)
    req.add_header("User-Agent", "desk-dashboard/1.0")
    with urllib.request.urlopen(req, timeout=timeout,
                                context=_k8s_ssl_context()) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    results = (data.get("data") or {}).get("result") or []
    return float(results[0]["value"][1]) if results else None


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path, timeout=5):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _container_count():
    def fetch():
        try:
            conn = _UnixHTTP(DOCKER_SOCKET)
            conn.request("GET", "/containers/json?all=1")
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8", "replace"))
            running = sum(1 for c in data if c.get("State") == "running")
            return {"running": running, "total": len(data)}
        except Exception:
            return None
    return cached("containers", 30, fetch)


def get_server():
    def fetch():
        queries = {
            "cpu": '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))',
            "mem_total": "node_memory_MemTotal_bytes",
            "mem_avail": "node_memory_MemAvailable_bytes",
            "load1": "node_load1",
            "tank_size": 'max(node_filesystem_size_bytes{mountpoint="/mnt/tank"})',
            "tank_avail": 'max(node_filesystem_avail_bytes{mountpoint="/mnt/tank"})',
            "backup_ts": "max(tank_backup_last_success_timestamp_seconds)",
        }
        try:
            with ThreadPoolExecutor(max_workers=len(queries)) as pool:
                futs = {k: pool.submit(_prom_query, q) for k, q in queries.items()}
                v = {k: f.result() for k, f in futs.items()}
        except Exception as e:
            return unavailable(f"Prometheus unreachable ({type(e).__name__})")
        total, avail = v["mem_total"], v["mem_avail"]
        size, favail = v["tank_size"], v["tank_avail"]
        return {"available": True,
                "cpu_percent": round(v["cpu"], 1) if v["cpu"] is not None else None,
                "load1": round(v["load1"], 2) if v["load1"] is not None else None,
                "mem_used_gb": round((total - avail) / 1e9, 1) if total and avail else None,
                "mem_total_gb": round(total / 1e9, 1) if total else None,
                "mem_percent": round(100 * (total - avail) / total) if total and avail else None,
                "tank_used_percent": round(100 * (size - favail) / size) if size and favail else None,
                "tank_free_tb": round(favail / 1e12, 2) if favail else None,
                "backup_age_hours": round((time.time() - v["backup_ts"]) / 3600, 1)
                if v["backup_ts"] else None,
                "containers": _container_count()}
    return cached("server", 15, fetch)


# ---------------------------------------------------------------------- jobs
def get_jobs():
    try:
        with open(JOBS_STATE) as f:
            apps = json.load(f).get("applications", [])
    except Exception as e:
        return unavailable(f"job tracker state unreadable ({type(e).__name__})")
    statuses = {}
    for a in apps:
        statuses[a.get("status", "Unknown")] = statuses.get(a.get("status", "Unknown"), 0) + 1
    submitted = [a for a in apps if a.get("date")]
    recent = sorted(submitted, key=lambda a: a.get("date", ""), reverse=True)[:3]
    return {"available": True, "submitted": len(submitted), "tracked": len(apps),
            "statuses": statuses,
            "recent": [{"company": a.get("company"), "role": a.get("role"),
                        "date": a.get("date"), "status": a.get("status")}
                       for a in recent]}


# ------------------------------------------------------------------ calendar
def _dav_raw(method, url, body=None, content_type="application/xml", headers=None):
    data = body.encode() if isinstance(body, str) else body
    req = urllib.request.Request(url, data=data, method=method)
    token = base64.b64encode(f"{NC_USER}:{NC_PASS}".encode()).decode()
    req.add_header("Authorization", f"Basic {token}")
    if data is not None:
        req.add_header("Content-Type", content_type)
    req.add_header("Depth", "1")
    req.add_header("User-Agent", "desk-dashboard/1.0")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.headers, resp.read().decode("utf-8", "replace")


def _dav(method, url, body):
    return _dav_raw(method, url, body)[2]


def _parse_ics(text, cal_name):
    text = text.replace("&#13;", "").replace("&#10;", "\n")
    text = re.sub(r"\r?\n[ \t]", "", text)  # unfold
    events = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        props = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            props[key.strip().upper()] = value.strip()
        start_key = next((k for k in props if k.startswith("DTSTART")), None)
        raw_start = props.get(start_key) if start_key else None
        if not raw_start:
            continue
        title = props.get("SUMMARY", "(untitled)").replace("\\,", ",").replace("\\n", " ")
        all_day = bool(re.fullmatch(r"\d{8}", raw_start))
        try:
            if all_day:
                start = datetime.strptime(raw_start, "%Y%m%d").replace(tzinfo=LOCAL_TZ)
            elif raw_start.endswith("Z") or "TZID=UTC" in (start_key or ""):
                start = datetime.strptime(raw_start.rstrip("Z"), "%Y%m%dT%H%M%S").replace(
                    tzinfo=timezone.utc).astimezone(LOCAL_TZ)
            else:
                start = datetime.strptime(raw_start[:15], "%Y%m%dT%H%M%S").replace(
                    tzinfo=LOCAL_TZ)
        except ValueError:
            continue
        events.append({"title": title, "calendar": cal_name,
                       "start": start.isoformat(), "all_day": all_day,
                       "_sort": start.timestamp()})
    return events


def get_calendar():
    def fetch():
        if not NC_USER or not NC_PASS:
            return unavailable(
                "Nextcloud credentials not configured on the server "
                "(set NEXTCLOUD_USER / NEXTCLOUD_APP_PASSWORD in the service .env)")
        try:
            listing = _dav("PROPFIND", f"{NC_URL}/remote.php/dav/calendars/{NC_USER}/",
                           '<?xml version="1.0"?>'
                           '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                           "<d:prop><d:displayname/><d:resourcetype/></d:prop></d:propfind>")
            cals = []
            for block in re.findall(r"<d:response>(.*?)</d:response>", listing, re.S):
                href = re.search(r"<d:href>([^<]+)</d:href>", block)
                name = re.search(r"<d:displayname>([^<]*)</d:displayname>", block)
                if href and name and ":calendar" in block:
                    cals.append((href.group(1), name.group(1)))
            wanted = {"events", "classes", "faith", "health"}
            cals = [c for c in cals if c[1].strip().lower() in wanted] or cals
            now = datetime.now(timezone.utc)
            fmt = "%Y%m%dT%H%M%SZ"
            start, end = now.strftime(fmt), (now + timedelta(days=14)).strftime(fmt)
            body = ('<?xml version="1.0"?>'
                    '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                    f'<d:prop><c:calendar-data><c:expand start="{start}" end="{end}"/>'
                    "</c:calendar-data></d:prop>"
                    '<c:filter><c:comp-filter name="VCALENDAR">'
                    '<c:comp-filter name="VEVENT">'
                    f'<c:time-range start="{start}" end="{end}"/>'
                    "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>")
            events = []
            for href, name in cals:
                url = href if href.startswith("http") else NC_URL + href
                resp = _dav("REPORT", url, body)
                for ics in re.findall(r"BEGIN:VCALENDAR.*?END:VCALENDAR", resp, re.S):
                    events.extend(_parse_ics(ics, name))
            cutoff = time.time() - 3600
            events = sorted((e for e in events if e["_sort"] >= cutoff),
                            key=lambda e: e["_sort"])[:5]
            for e in events:
                e.pop("_sort", None)
            return {"available": True, "events": events}
        except urllib.error.HTTPError as e:
            return unavailable(f"Nextcloud CalDAV returned HTTP {e.code}")
        except Exception as e:
            return unavailable(f"Nextcloud CalDAV unreachable ({type(e).__name__})")
    return cached("calendar", 300, fetch)




TASK_CAL = "Tasks"


def _task_resources(completed=None):
    """VTODO resources in Riley's Tasks list: uid -> {href, etag, props}.

    completed=None: all; True/False filters on COMPLETED presence.
    Only ever queries the single Tasks calendar.
    """
    if completed is True:
        comp = '<c:prop-filter name="COMPLETED"/>'
    elif completed is False:
        comp = '<c:prop-filter name="COMPLETED"><c:is-not-defined/></c:prop-filter>'
    else:
        comp = ''
    body = ('<?xml version="1.0"?>'
            '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            "<d:prop><d:getetag/><c:calendar-data/></d:prop>"
            '<c:filter><c:comp-filter name="VCALENDAR">'
            '<c:comp-filter name="VTODO">'
            + comp +
            "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>")
    resp = _dav("REPORT",
                f"{NC_URL}/remote.php/dav/calendars/{NC_USER}/{TASK_CAL}/", body)
    resp = resp.replace("&#13;", "")
    out = {}
    for block in re.findall(r"<d:response>(.*?)</d:response>", resp, re.S):
        href_m = re.search(r"<d:href>([^<]+)</d:href>", block)
        etag_m = re.search(r"<d:getetag>([^<]*)</d:getetag>", block)
        todo_m = re.search(r"BEGIN:VTODO(.*?)END:VTODO", block, re.S)
        if not href_m or not todo_m:
            continue
        props = {}
        for line in re.sub(r"\r?\n[ \t]", "", todo_m.group(1)).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                props[k.strip().upper()] = v.strip()
        uid = props.get("UID")
        if uid:
            out[uid] = {"href": href_m.group(1),
                        "etag": (etag_m.group(1).strip() if etag_m else None),
                        "props": props}
    return out


def get_tasks():
    """Open Nextcloud Tasks (VTODO) via CalDAV, same app password."""
    def fetch():
        if not NC_USER or not NC_PASS:
            return unavailable("Nextcloud credentials not configured")
        tasks = []
        try:
            for uid, res in _task_resources(completed=False).items():
                props = res["props"]
                if props.get("STATUS", "").upper() == "COMPLETED":
                    continue
                due = None
                raw = next((v for k, v in props.items() if k.startswith("DUE")), None)
                if raw:
                    try:
                        if re.fullmatch(r"\d{8}", raw):
                            due = datetime.strptime(raw, "%Y%m%d").replace(tzinfo=LOCAL_TZ)
                        elif raw.endswith("Z"):
                            due = datetime.strptime(raw.rstrip("Z"), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)
                        else:
                            due = datetime.strptime(raw[:15], "%Y%m%dT%H%M%S").replace(tzinfo=LOCAL_TZ)
                    except ValueError:
                        due = None
                tasks.append({"uid": uid,
                              "title": props.get("SUMMARY", "(untitled)").replace("\\,", ","),
                              "due": due.isoformat() if due else None,
                              "priority": props.get("PRIORITY"),
                              "recurring": "RRULE" in props,
                              "_sort": due.timestamp() if due else 9e18})
        except urllib.error.HTTPError as e:
            return unavailable(f"Nextcloud CalDAV returned HTTP {e.code}")
        except Exception as e:
            return unavailable(f"Nextcloud CalDAV unreachable ({type(e).__name__})")
        tasks.sort(key=lambda t: t["_sort"])
        for t in tasks:
            t.pop("_sort", None)
        return {"available": True, "tasks": tasks[:12], "total": len(tasks)}
    return cached("tasks", 120, fetch)


# ------------------------------------------------------- recurring tasks
# Nextcloud Tasks (0.18+) completes a recurring task by advancing the
# master VTODO's DUE (anchored on DUE, else DTSTART) to the next
# occurrence; STATUS:COMPLETED on the master would end the series.
# We do the same. Overdue tasks advance to the first occurrence after
# today, so they are not reborn still overdue. COUNT is decremented by
# the occurrences passed over; UNTIL / final COUNT occurrence completes
# the task for real. Undo restores the exact pre-completion ICS from an
# in-memory snapshot (toast window is seconds; restart loses it, then
# reopen falls back to the plain status flip).
_undo_snapshots = {}
_WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _parse_rrule(raw):
    rule = {}
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            rule[k.strip().upper()] = v.strip().upper()
    return rule


def _parse_ical_dt(raw):
    """(datetime, is_date). Naive local for floating/TZID, aware for Z."""
    raw = raw.strip()
    if re.fullmatch(r"\d{8}", raw):
        return datetime.strptime(raw, "%Y%m%d"), True
    if raw.endswith("Z"):
        return (datetime.strptime(raw[:-1], "%Y%m%dT%H%M%S")
                .replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)
                .replace(tzinfo=None)), False
    return datetime.strptime(raw[:15], "%Y%m%dT%H%M%S"), False


def _fmt_ical_dt(dt, is_date, was_utc):
    if is_date:
        return dt.strftime("%Y%m%d")
    if was_utc:
        return dt.replace(tzinfo=LOCAL_TZ).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return dt.strftime("%Y%m%dT%H%M%S")


def _rrule_matches(day, anchor, rule):
    """Does date `day` match RRULE anchored at occurrence `anchor`?"""
    freq = rule.get("FREQ", "")
    interval = max(1, int(rule.get("INTERVAL", "1") or 1))
    if "BYMONTH" in rule:
        if day.month not in [int(x) for x in rule["BYMONTH"].split(",")]:
            return False
    if freq == "DAILY":
        if (day - anchor).days % interval:
            return False
    elif freq == "WEEKLY":
        weeks = ((day - timedelta(days=day.weekday()))
                 - (anchor - timedelta(days=anchor.weekday()))).days // 7
        if weeks % interval:
            return False
    elif freq == "MONTHLY":
        if ((day.year - anchor.year) * 12 + day.month - anchor.month) % interval:
            return False
    elif freq == "YEARLY":
        if (day.year - anchor.year) % interval:
            return False
    else:
        raise ValueError(f"unsupported RRULE FREQ={freq}")
    if "BYMONTHDAY" in rule:
        mdays = []
        last = _calendar.monthrange(day.year, day.month)[1]
        for x in rule["BYMONTHDAY"].split(","):
            n = int(x)
            mdays.append(last + 1 + n if n < 0 else n)
        if day.day not in mdays:
            return False
    if "BYDAY" in rule:
        ok = False
        for tok in rule["BYDAY"].split(","):
            m = re.fullmatch(r"([+-]?\d+)?([A-Z]{2})", tok)
            if not m or day.weekday() != _WEEKDAYS[m.group(2)]:
                continue
            if not m.group(1):
                ok = True
                break
            n = int(m.group(1))
            if freq in ("MONTHLY", "YEARLY"):
                nth = (day.day - 1) // 7 + 1
                last = _calendar.monthrange(day.year, day.month)[1]
                nth_from_end = -((last - day.day) // 7 + 1)
                if n in (nth, nth_from_end):
                    ok = True
                    break
            else:
                ok = True
                break
        if not ok:
            return False
    elif freq == "WEEKLY" and day.weekday() != anchor.weekday():
        return False
    elif freq == "MONTHLY" and "BYMONTHDAY" not in rule and day.day != anchor.day:
        return False
    elif freq == "YEARLY" and "BYMONTHDAY" not in rule and "BYDAY" not in rule:
        if (day.month, day.day) != (anchor.month, anchor.day):
            return False
    return True


def _next_occurrence(anchor, rule, exdates):
    """(next_dt or None if series ended, occurrences_passed).

    First occurrence after max(anchor, now); passed counts the current
    occurrence plus any skipped (overdue / EXDATE) ones before it.
    """
    if "BYSETPOS" in rule or "BYYEARDAY" in rule or "BYWEEKNO" in rule:
        raise ValueError("unsupported RRULE parts")
    now = datetime.now(LOCAL_TZ).replace(tzinfo=None)
    threshold = max(anchor, now)
    count = int(rule["COUNT"]) if "COUNT" in rule else None
    until = None
    if "UNTIL" in rule:
        until, until_is_date = _parse_ical_dt(rule["UNTIL"])
        if until_is_date:
            until = until.replace(hour=23, minute=59, second=59)
    passed = 0
    day = anchor.date()
    # count the current occurrence if it matches (it should by construction)
    for offset in range(0, 366 * 6):
        d = day + timedelta(days=offset)
        if not _rrule_matches(d, anchor.date(), rule):
            continue
        occ = datetime.combine(d, anchor.time())
        if occ <= anchor and offset:
            continue
        if occ in exdates or d in exdates:
            if occ > threshold:
                passed += 1
                continue
            passed += 1
            continue
        if occ > threshold:
            if until and occ > until:
                return None, passed
            if count is not None and passed >= count:
                return None, passed
            return occ, passed
        passed += 1
    raise ValueError("no next occurrence within 6 years")



def set_task_completed(uid, completed):
    """Mark one VTODO in Riley's Tasks list completed (or reopen for undo).

    Guard: uid must resolve to a resource inside his Tasks calendar;
    the href is taken from the CalDAV listing, never from the client.
    No other CalDAV writes exist in this service.
    """
    if not NC_USER or not NC_PASS:
        return 503, {"error": "Nextcloud credentials not configured"}
    if not uid or not isinstance(uid, str) or len(uid) > 200:
        return 400, {"error": "bad uid"}
    try:
        resources = _task_resources(completed=None if not completed else False)
        res = resources.get(uid)
        if not res:
            return 404, {"error": "task not found in Tasks list"}
        href = res["href"]
        prefix = f"/remote.php/dav/calendars/{NC_USER}/{TASK_CAL}/"
        if not href.startswith(prefix) or ".." in href or not href.endswith(".ics"):
            return 403, {"error": "task href outside Tasks list"}
        recurring = "RRULE" in res["props"]
        url = NC_URL + href
        if not completed:
            snap = _undo_snapshots.pop(uid, None)
            if snap and snap[0] == url and snap[2] > time.time():
                _dav_raw("PUT", url, snap[1],
                         "text/calendar; charset=utf-8", {})
                with _cache_lock:
                    _cache.pop("tasks", None)
                return 200, {"ok": True, "uid": uid, "completed": False,
                             "restored": True}
        _, headers, ics = _dav_raw("GET", url)
        etag = headers.get("ETag") or res["etag"]
        advance = None  # (delta, new_rrule_or_None, next_dt)
        if completed and recurring:
            props = res["props"]
            anchor_key = next((k for k in props if k.startswith("DUE")), None) \
                or next((k for k in props if k.startswith("DTSTART")), None)
            if not anchor_key:
                return 409, {"error": "recurring task has no due/start date"}
            anchor, _ = _parse_ical_dt(props[anchor_key])
            exdates = set()
            for k, v in props.items():
                if k.startswith("EXDATE"):
                    for piece in v.split(","):
                        try:
                            ex_dt, ex_is_date = _parse_ical_dt(piece)
                            exdates.add(ex_dt.date() if ex_is_date else ex_dt)
                        except ValueError:
                            pass
            rule = _parse_rrule(props["RRULE"])
            try:
                nxt, passed = _next_occurrence(anchor, rule, exdates)
            except ValueError as e:
                return 409, {"error": f"recurring task: {e}"}
            if nxt is not None:
                new_rule = None
                if "COUNT" in rule:
                    remaining = int(rule["COUNT"]) - passed
                    new_rule = ";".join(
                        f"{k}={remaining if k == 'COUNT' else v}"
                        for k, v in rule.items())
                advance = (nxt - anchor, new_rule, nxt)
        now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines = ics.replace("\r\n", "\n").split("\n")
        out, in_todo, seen = [], False, set()
        for line in lines:
            upper = line.upper()
            if upper.startswith("BEGIN:VTODO"):
                in_todo = True
            elif upper.startswith("END:VTODO"):
                if in_todo:
                    if advance:
                        for key, val in (("STATUS", "NEEDS-ACTION"),
                                         ("PERCENT-COMPLETE", "0")):
                            if key not in seen:
                                out.append(f"{key}:{val}")
                    elif completed:
                        for key, val in (("STATUS", "COMPLETED"),
                                         ("PERCENT-COMPLETE", "100"),
                                         ("COMPLETED", now)):
                            if key not in seen:
                                out.append(f"{key}:{val}")
                    else:
                        for key, val in (("STATUS", "NEEDS-ACTION"),
                                         ("PERCENT-COMPLETE", "0")):
                            if key not in seen:
                                out.append(f"{key}:{val}")
                    if "LAST-MODIFIED" not in seen:
                        out.append(f"LAST-MODIFIED:{now}")
                in_todo = False
            elif in_todo and ":" in line:
                key = line.split(":", 1)[0].split(";")[0].strip().upper()
                if advance and key in ("DUE", "DTSTART"):
                    head, raw = line.split(":", 1)
                    try:
                        dt, is_date = _parse_ical_dt(raw)
                        line = head + ":" + _fmt_ical_dt(
                            dt + advance[0], is_date, raw.strip().endswith("Z"))
                    except ValueError:
                        pass
                elif advance and key == "RRULE" and advance[1]:
                    line = "RRULE:" + advance[1]
                elif advance and key == "EXDATE":
                    head, raw = line.split(":", 1)
                    keep = []
                    for piece in raw.split(","):
                        try:
                            ex_dt, _ = _parse_ical_dt(piece)
                            if ex_dt >= advance[2]:
                                keep.append(piece)
                        except ValueError:
                            keep.append(piece)
                    if not keep:
                        continue
                    line = head + ":" + ",".join(keep)
                if key == "COMPLETED" and (not completed or advance):
                    continue  # drop completion stamp on reopen/advance
                if key in ("STATUS", "PERCENT-COMPLETE", "COMPLETED",
                           "LAST-MODIFIED", "SEQUENCE"):
                    if key in seen:
                        continue
                    seen.add(key)
                    if key == "STATUS":
                        line = "STATUS:" + ("COMPLETED" if completed and not advance else "NEEDS-ACTION")
                    elif key == "PERCENT-COMPLETE":
                        line = "PERCENT-COMPLETE:" + ("100" if completed and not advance else "0")
                    elif key == "COMPLETED":
                        line = f"COMPLETED:{now}"
                    elif key == "LAST-MODIFIED":
                        line = f"LAST-MODIFIED:{now}"
                    elif key == "SEQUENCE":
                        try:
                            line = f"SEQUENCE:{int(line.split(':', 1)[1]) + 1}"
                        except ValueError:
                            pass
            out.append(line)
        new_ics = "\r\n".join(out)
        if not new_ics.endswith("\r\n"):
            new_ics += "\r\n"
        put_headers = {"If-Match": etag} if etag else {}
        _dav_raw("PUT", url, new_ics, "text/calendar; charset=utf-8", put_headers)
        if completed:
            _undo_snapshots[uid] = (url, ics, time.time() + 3600)
    except urllib.error.HTTPError as e:
        return 502, {"error": f"Nextcloud CalDAV returned HTTP {e.code}"}
    except Exception as e:
        return 502, {"error": f"Nextcloud CalDAV unreachable ({type(e).__name__})"}
    with _cache_lock:
        _cache.pop("tasks", None)
    result = {"ok": True, "uid": uid, "completed": completed}
    if advance:
        result.update({"recurring": True,
                       "next_due": advance[2].date().isoformat()})
    elif completed and recurring:
        result.update({"recurring": True, "series_ended": True})
    return 200, result


# ------------------------------------------------------------------- weave
# Long-form presence inference fallback state: when Weave has no
# longform_presence row (older client), book_progress heartbeats every
# 10s while playing are the only signal, so remember the last row seen
# to tell an advancing position (playing) from a pause save (same spot).
_lf_seen = {}
_lf_lock = threading.Lock()


def _utc_age(updated):
    """Seconds since a Weave UTC 'YYYY-MM-DD HH:MM:SS' stamp, or None."""
    if not updated:
        return None
    try:
        upd = datetime.strptime(updated, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None
    return max(0.0, (datetime.now(timezone.utc) - upd).total_seconds())


def _longform_playing(con):
    """Latest podcast/audiobook session for WEAVE_USER, or None.

    Primary source is longform_presence (reported by the web player on
    play/pause/seek + 10s heartbeat while playing; active=0 on close).
    Fallback is the freshest book_progress row with playing inferred
    from position advancing between heartbeats. Cover art: remote URL
    directly, local cover via this dashboard's secret-adding proxy.
    """
    row = None
    try:
        row = con.execute(
            "SELECT p.item_id,p.file_id,p.position_secs,p.is_playing,"
            "p.active,p.speed,p.updated_at,i.kind,i.title,i.author,"
            "i.cover_path,i.cover_remote_url,f.title,f.duration_secs "
            "FROM longform_presence p JOIN users u ON u.id=p.user_id "
            "JOIN book_items i ON i.id=p.item_id "
            "LEFT JOIN book_files f ON f.id=p.file_id "
            "WHERE u.username=? AND p.active=1", (WEAVE_USER,)).fetchone()
    except sqlite3.Error:
        row = None  # presence table not migrated yet
    if row:
        (item_id, file_id, pos, is_playing, _active, speed, updated,
         kind, item_title, author, cover_path, cover_remote,
         file_title, file_dur) = row
        age = _utc_age(updated)
        # Heartbeat is 10s while playing; a row claiming playing but
        # silent >30s is a client that died mid-play. A paused session
        # left open >2h is not "now playing" either (the Weave command
        # router uses the same 2h bound for lf_* commands).
        if age is not None and age > 2 * 3600 and not is_playing:
            return None
        playing = bool(is_playing) and (age is None or age <= 30)
        if playing and pos is not None and age:
            pos = pos + age * (speed or 1.0)
            if file_dur:
                pos = min(pos, file_dur)
        return _longform_dict(kind, item_id, item_title, author,
                              file_title, cover_path, cover_remote,
                              playing, pos, file_dur, updated)
    try:
        row = con.execute(
            "SELECT bp.item_id,bp.file_id,bp.position_secs,bp.updated_at,"
            "i.kind,i.title,i.author,i.cover_path,i.cover_remote_url,"
            "f.title,f.duration_secs "
            "FROM book_progress bp JOIN users u ON u.id=bp.user_id "
            "JOIN book_items i ON i.id=bp.item_id "
            "LEFT JOIN book_files f ON f.id=bp.file_id "
            "WHERE u.username=? AND i.kind IN ('podcast','audiobook') "
            "AND bp.finished=0 "
            "ORDER BY bp.updated_at DESC LIMIT 1", (WEAVE_USER,)).fetchone()
    except sqlite3.Error:
        return None  # books tables not migrated yet
    if not row:
        return None
    (item_id, file_id, pos, updated, kind, item_title, author,
     cover_path, cover_remote, file_title, file_dur) = row
    age = _utc_age(updated)
    key = (item_id, file_id)
    with _lf_lock:
        prev = _lf_seen.get("row")
        if prev and prev[0] == key and prev[2] != updated:
            # New heartbeat: advancing position = playing; same/rewound
            # spot = pause or seek save.
            playing = pos is not None and prev[1] is not None and pos > prev[1] + 2
        elif prev and prev[0] == key:
            playing = prev[3]
        else:
            # First sight: assume a fresh row is a live heartbeat; the
            # age bound below flips it to paused if no next heartbeat
            # lands, and an advancing one confirms it.
            playing = age is not None and age <= 15
        _lf_seen["row"] = (key, pos, updated, playing)
    playing = playing and (age is None or age <= 25)
    if playing and pos is not None and age:
        pos = min(pos + age, file_dur) if file_dur else pos + age
    return _longform_dict(kind, item_id, item_title, author, file_title,
                          cover_path, cover_remote, playing, pos,
                          file_dur, updated)


def _longform_dict(kind, item_id, item_title, author, file_title,
                   cover_path, cover_remote, playing, pos, dur, updated):
    artwork = cover_remote or (
        f"/api/weave/cover/{item_id}" if cover_path else None)
    if kind == "podcast":
        # Episode title up front, show name under it.
        title, artist, album = file_title or item_title, item_title, author
    else:
        title, artist = item_title, author
        album = file_title if file_title and file_title != item_title else None
    return {"kind": kind, "title": title, "artist": artist, "album": album,
            "artwork_url": artwork, "is_playing": bool(playing),
            "position_secs": pos, "duration_secs": dur,
            "updated_at": updated}


def fetch_weave():
    """Now playing from Weave (read-only SQLite mount): music
    playback_state vs long-form podcast/audiobook presence/progress,
    whichever is actually playing, else whichever was touched last.

    Weave's /api/playback needs Riley's session token; reading the DB
    read-only avoids minting/storing credentials. Uncached: indexed
    row reads are sub-ms, and the now-playing card polls every 1s.
    Position is extrapolated from updated_at (UTC) while playing so the
    progress bar is current between Weave's own state writes.
    """
    try:
        con = sqlite3.connect(f"file:{WEAVE_DB}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute(
                "SELECT p.title,p.artist_name,p.album_name,p.artwork_url,"
                "p.is_playing,p.position_secs,p.duration_secs,p.updated_at "
                "FROM playback_state p JOIN users u ON u.id=p.user_id "
                "WHERE u.username=?", (WEAVE_USER,)).fetchone()
            longform = _longform_playing(con)
        finally:
            con.close()
    except Exception as e:
        return unavailable(f"Weave database unreachable ({type(e).__name__})")
    music = None
    if row:
        title, artist, album, artwork, is_playing, pos, dur, updated = row
        age = _utc_age(updated)
        # Music heartbeat is 5s while playing; is_playing with a stale
        # stamp is a device that closed without pausing.
        playing = bool(is_playing) and (age is None or age <= 30)
        if playing and pos is not None and age:
            pos = min(pos + age, dur) if dur else pos + age
        music = {"kind": "music", "title": title, "artist": artist,
                 "album": album, "artwork_url": artwork,
                 "is_playing": playing, "position_secs": pos,
                 "duration_secs": dur, "updated_at": updated}
    if music and longform:
        # Playing beats paused; otherwise freshest activity wins, so a
        # just-paused podcast stays on the card (resumable) until music
        # is touched again, and vice versa.
        if longform["is_playing"] != music["is_playing"]:
            chosen = longform if longform["is_playing"] else music
        else:
            chosen = (longform if (longform["updated_at"] or "")
                      >= (music["updated_at"] or "") else music)
    else:
        chosen = longform or music
    return {"available": True, "playing": chosen}

def get_weave():
    return cached("weave", 2, fetch_weave)


def now_playing_etag(data):
    """ETag over identity/state only (not extrapolated position), so an
    unchanged track 304s and the client ticks progress locally."""
    m = data.get("playing") or {}
    key = json.dumps([data.get("available"), m.get("kind"), m.get("title"),
                      m.get("artist"), m.get("album"), m.get("artwork_url"),
                      m.get("is_playing"), m.get("updated_at")], default=str)
    return '"' + hashlib.sha1(key.encode()).hexdigest() + '"'

def weave_command(command):
    # lf_* steer the long-form (podcast/audiobook) player; Weave routes
    # them to the presence device and the music queue ignores them.
    if command not in ("play", "pause", "next", "prev",
                       "lf_play", "lf_pause", "lf_back", "lf_forward"):
        return 400, {"error": "unknown command"}
    if not WEAVE_SECRET:
        return 503, {"error": "Weave control not configured"}
    try:
        http_json(f"{WEAVE_URL}/api/playback/command/internal",
                  {"x-internal-secret": WEAVE_SECRET,
                   "Content-Type": "application/json"},
                  timeout=8, data=json.dumps({"command": command}).encode(),
                  method="POST")
    except urllib.error.HTTPError as e:
        return 502, {"error": f"Weave returned HTTP {e.code}"}
    except Exception as e:
        return 502, {"error": f"Weave unreachable ({type(e).__name__})"}
    with _cache_lock:
        _cache.pop("weave", None)
    return 200, {"ok": True, "command": command}


# -------------------------------------------------------------------- reel
def reel_json(path, method=None, payload=None, timeout=8):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"x-internal-secret": REEL_SECRET}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(REEL_URL + path, data=data, method=method)
    req.add_header("User-Agent", "desk-dashboard/1.0")
    for k, v in headers.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
        return json.loads(body.decode("utf-8", "replace")) if body else None


def _age_secs(ts):
    """Seconds since a Reel UTC 'YYYY-MM-DD HH:MM:SS' timestamp, or None."""
    if not ts:
        return None
    try:
        dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds())


def _reel_user_ids():
    """Riley's Reel user ids (both aliases), cached 5 min: the watch
    poll runs every 800ms and the ids never change in practice."""
    def fetch():
        con = sqlite3.connect(f"file:{WEAVE_DB}?mode=ro", uri=True, timeout=5)
        try:
            marks = ",".join("?" * len(REEL_USERS))
            return [r[0] for r in con.execute(
                f"SELECT id FROM users WHERE username IN ({marks})", REEL_USERS)]
        finally:
            con.close()
    return cached("reel_user_ids", 300, fetch)


def _watching_from_db():
    """Latest watch_state across Riley's Reel accounts, read-only SQLite
    (same pattern as Weave now-playing). This is the selection source of
    truth: whichever account he is actually watching under, latest
    updated_at wins. Returns item dict or None; raises on DB errors."""
    user_ids = _reel_user_ids()
    if not user_ids:
        return None
    con = sqlite3.connect(f"file:{REEL_DB}?mode=ro", uri=True, timeout=5)
    try:
        marks = ",".join("?" * len(user_ids))
        row = con.execute(
            "SELECT media_type, media_id, position_secs, duration_secs, "
            "updated_at, desk_handoff_at FROM watch_state "
            f"WHERE user_id IN ({marks}) AND watched = 0 AND position_secs > 0 "
            "ORDER BY updated_at DESC LIMIT 1", user_ids).fetchone()
        if not row:
            return None
        media_type, media_id, position, duration, updated, handoff = row
        if media_type == "movie":
            m = con.execute(
                "SELECT title, poster_path FROM movies WHERE id = ?",
                (media_id,)).fetchone()
            if not m:
                return None
            title, subtitle, poster = m[0], None, m[1]
            poster_url = (f"https://image.tmdb.org/t/p/w342{poster}"
                          if poster else None)
        else:
            m = con.execute(
                "SELECT s.title, e.season_number, e.episode_number, e.title, "
                "e.still_path FROM episodes e JOIN shows s ON s.id = e.show_id "
                "WHERE e.id = ?", (media_id,)).fetchone()
            if not m:
                return None
            title = m[0]
            subtitle = f"S{m[1]:02d}E{m[2]:02d}" + (f" \u00b7 {m[3]}" if m[3] else "")
            poster_url = (f"https://image.tmdb.org/t/p/w300{m[4]}"
                          if m[4] else None)
    finally:
        con.close()
    return {"media_type": media_type, "id": media_id, "title": title,
            "subtitle": subtitle, "poster_url": poster_url,
            "position_secs": position, "duration_secs": duration,
            "updated_at": updated, "desk_handoff_at": handoff}


def get_watching():
    """Latest Reel item for Riley. active = position saved within 10 min
    (Reel web saves every 15s while playing); handoff_age_secs is set by
    the web player's explicit Send to desk button. Selection reads the
    Reel DB directly (latest across his accounts); the continue-watching
    API is the fallback if the DB mount is unavailable."""
    if not REEL_SECRET:
        return unavailable("Reel internal secret not configured")
    item = None
    try:
        item = _watching_from_db()
    except Exception:
        item = None
    if item is None:
        try:
            d = reel_json("/api/home/continue-watching", timeout=6)
        except urllib.error.HTTPError as e:
            return unavailable(f"Reel returned HTTP {e.code}")
        except Exception as e:
            return unavailable(f"Reel unreachable ({type(e).__name__})")
        items = (d or {}).get("items") or []
        if not items:
            return {"available": True, "item": None}
        item = dict(items[0])
    item["age_secs"] = _age_secs(item.get("updated_at"))
    item["handoff_age_secs"] = _age_secs(item.get("desk_handoff_at"))
    item["active"] = item["age_secs"] is not None and item["age_secs"] < 600
    return {"available": True, "item": item, "handoff": _handoff_from_db()}


def _handoff_from_db():
    """Latest playback_handoff row across Riley's accounts, or None.
    Table may not exist until Reel server migrates; then no handoff."""
    try:
        user_ids = _reel_user_ids()
        if not user_ids:
            return None
        con = sqlite3.connect(f"file:{REEL_DB}?mode=ro", uri=True, timeout=5)
        try:
            marks = ",".join("?" * len(user_ids))
            row = con.execute(
                "SELECT media_type, media_id, position_secs, duration_secs, "
                "state, device_name, updated_at, heartbeat_at "
                f"FROM playback_handoff WHERE user_id IN ({marks}) "
                "ORDER BY updated_at DESC LIMIT 1", user_ids).fetchone()
        finally:
            con.close()
    except Exception:
        return None
    if not row:
        return None
    return {"media_type": row[0], "media_id": row[1],
            "position_secs": row[2], "duration_secs": row[3],
            "state": row[4], "device_name": row[5],
            "updated_at": row[6], "heartbeat_at": row[7],
            "age_secs": _age_secs(row[6])}


def get_next_episode(episode_id):
    """Next episode after episode_id (next in season, then next season),
    read-only from the Reel DB, for desk-player auto-advance. Returns
    {"available": True, "item": {...}|None}; item carries a resume
    position if that episode was already part-watched."""
    if not episode_id:
        return {"available": True, "item": None}
    try:
        con = sqlite3.connect(f"file:{REEL_DB}?mode=ro", uri=True, timeout=5)
        try:
            cur = con.execute(
                "SELECT show_id, season_number, episode_number "
                "FROM episodes WHERE id = ?", (episode_id,)).fetchone()
            if not cur:
                return {"available": True, "item": None}
            show_id, season, episode = cur
            row = con.execute(
                "SELECT e.id, s.title, e.season_number, e.episode_number, "
                "e.title, e.still_path, e.duration_secs FROM episodes e "
                "JOIN shows s ON s.id = e.show_id WHERE e.show_id = ? "
                "AND (e.season_number > ? OR (e.season_number = ? "
                "AND e.episode_number > ?)) "
                "ORDER BY e.season_number, e.episode_number LIMIT 1",
                (show_id, season, season, episode)).fetchone()
            if not row:
                return {"available": True, "item": None}
            position = 0
            try:
                user_ids = _reel_user_ids()
                if user_ids:
                    marks = ",".join("?" * len(user_ids))
                    w = con.execute(
                        "SELECT position_secs, duration_secs FROM watch_state "
                        f"WHERE user_id IN ({marks}) AND media_type = 'episode' "
                        "AND media_id = ? AND watched = 0 AND position_secs > 0 "
                        "ORDER BY updated_at DESC LIMIT 1",
                        (*user_ids, row[0])).fetchone()
                    if w and (not w[1] or w[0] < 0.9 * w[1]):
                        position = w[0]
            except Exception:
                pass
        finally:
            con.close()
    except Exception as e:
        return unavailable(f"Reel DB unreachable ({type(e).__name__})")
    return {"available": True, "item": {
        "media_type": "episode", "id": row[0], "title": row[1],
        "subtitle": f"S{row[2]:02d}E{row[3]:02d}"
                    + (f" \u00b7 {row[4]}" if row[4] else ""),
        "poster_url": (f"https://image.tmdb.org/t/p/w300{row[5]}"
                       if row[5] else None),
        "position_secs": position, "duration_secs": row[6]}}


# Only these Reel paths may pass through the dashboard proxy -- it must
# never become a general Reel API for whoever can reach the tailnet port.
_REEL_PROXY_OK = re.compile(
    r"^/api/(stream/(movie|episode)/[^/]+(/file|/transcode)?"
    r"|stream/transcode/[^/]+/[^/]+"
    r"|watch/(movie|episode)/[^/]+"
    # Bare /handoff = POST create (dashboard-initiated Watch here opens
    # the row, then claims it to on_desk so Reel web sees it playing
    # on the desk); claim/heartbeat/ack-return as before.
    r"|handoff(/(claim|heartbeat|ack-return))?)$")


# ------------------------------------------------------------------- theme
# Palettes mirror dotfiles/config/themes via platform ThemePalette.kt
# (background/foreground/muted/accent/red roles). Current theme name comes
# from the theme-sync hub; null/unknown falls back to graphite, same as
# the launcher. Dashboard polls via /api/data (30s), JS applies live.
THEMES = {
    "graphite": ("#0b0b0c", "#e6e6e6", "#3a3a3a", "#c9c9c9", "#5e5e5e"),
    "catppuccin-mocha": ("#1e1e2e", "#cdd6f4", "#585b70", "#89b4fa", "#f38ba8"),
    "dracula": ("#282a36", "#f8f8f2", "#6272a4", "#bd93f9", "#ff5555"),
    "everforest-dark": ("#2f383e", "#d3c6aa", "#404c51", "#7fbbb3", "#e67e80"),
    "gruvbox-dark": ("#282828", "#ebdbb2", "#7c6f64", "#458588", "#cc241d"),
    "kanagawa": ("#1f1f28", "#dcd7ba", "#727169", "#7e9cd8", "#c34043"),
    "nord": ("#2e3440", "#d8dee9", "#4c566a", "#81a1c1", "#bf616a"),
    "one-dark": ("#282c34", "#979eab", "#393e48", "#61afef", "#e06c75"),
    "rose-pine": ("#191724", "#e0def4", "#6e6a86", "#9ccfd8", "#eb6f92"),
    "solarized-dark": ("#001e26", "#708183", "#465a61", "#2075c7", "#d01b24"),
    "tokyo-night": ("#1a1b26", "#c0caf5", "#414868", "#7aa2f7", "#f7768e"),
}


def get_theme():
    def fetch():
        key = None
        try:
            with open(THEME_FILE) as f:
                key = json.load(f).get("theme")
        except Exception:
            try:
                key = http_json(f"{THEME_HUB}/state", timeout=2).get("theme")
            except Exception:
                pass
        if key not in THEMES:
            key = "graphite"
        bg, fg, muted, accent, red = THEMES[key]
        return {"key": key, "bg": bg, "fg": fg, "muted": muted,
                "accent": accent, "red": red}
    return cached("theme", 20, fetch)

# ------------------------------------------------------- platform settings
# Universal fleet settings, edited from the Platform/Dashboard sheet.
# Defaults are the shared design tokens (docs/design-system.md).
SETTINGS_DEFAULTS = {
    "accent": "#1ed760",
    "glass": 0.06,          # glass fill alpha; border is glass + 0.02
    "radius": 16,           # card radius px; button radius is radius - 4
    "night_mode": True,     # dim red 20:00-05:00
    "auto_return_mins": 3,  # idle return to clock card; 0 = off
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
        os.replace(tmp, SETTINGS_FILE)
    return settings


def settings_payload():
    """Settings plus derived CSS tokens, for fleet apps to consume."""
    st = get_settings()
    return {"app": "platform", "settings": st, "tokens": {
        "--accent": st["accent"],
        "--accent-dim": f"color-mix(in srgb, {st['accent']} 16%, transparent)",
        "--glass": f"rgba(255,255,255,{st['glass']})",
        "--glass-border": f"rgba(255,255,255,{round(st['glass'] + 0.02, 3)})",
        "--radius-card": f"{st['radius']}px",
        "--radius-btn": f"{max(0, st['radius'] - 4)}px",
        "--radius-pill": "999px",
    }}


def favicon_bytes():
    """SVG favicon tinted with the universal accent."""
    accent = get_settings()["accent"]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            f'<rect width="64" height="64" rx="14" fill="#0b0b0c"/>'
            f'<circle cx="32" cy="32" r="16" fill="none" stroke="{accent}" stroke-width="6"/>'
            f'<circle cx="32" cy="32" r="5" fill="{accent}"/></svg>').encode()


def manifest_bytes():
    accent = get_settings()["accent"]
    v = "?v=" + accent[1:]
    return json.dumps({
        "name": "Dashboard", "short_name": "Dashboard",
        "start_url": "/", "scope": "/", "display": "standalone",
        "theme_color": "#0b0b0c", "background_color": "#0b0b0c",
        "icons": [
            {"src": "/icons/icon-192.png" + v, "sizes": "192x192",
             "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon-512.png" + v, "sizes": "512x512",
             "type": "image/png", "purpose": "any"},
        ],
    }).encode()


_icon_cache = {}


def icon_png(size):
    """PNG app icon (accent ring + hub on dark), cached per accent."""
    accent = get_settings()["accent"]
    key = (accent, size)
    hit = _icon_cache.get(key)
    if hit is not None:
        return hit
    rgb = tuple(int(accent[i:i + 2], 16) for i in (1, 3, 5))
    bg = (0x0B, 0x0B, 0x0C)
    c = size / 2
    ring_r, ring_w, hub_r = 0.25 * size, 0.047 * size, 0.039 * size
    rows = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            d = ((x + 0.5 - c) ** 2 + (y + 0.5 - c) ** 2) ** 0.5
            cov = max(min(0.5 - (abs(d - ring_r) - ring_w), 1.0), 0.0)
            cov = max(cov, max(min(0.5 - (d - hub_r), 1.0), 0.0))
            row += bytes(int(round(bg[k] + (rgb[k] - bg[k]) * cov))
                         for k in range(3)) + b"\xff"
        rows.append(b"\x00" + bytes(row))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
           + chunk(b"IEND", b""))
    _icon_cache.clear()
    _icon_cache[key] = png
    return png


# --------------------------------------------------------- user management
# Weave is the identity store for the fleet. Platform/Dashboard manage users via
# Weave's internal API (x-internal-secret, server-side only): create,
# admin flag, per-app access (weave/reel/practice/beast/platform).
# Admins implicitly have every app; access rows gate non-admins.
FLEET_APPS = ("weave", "reel", "practice", "beast", "platform")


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


# ---------------------------------------------------------------------- page
PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="color-scheme" content="dark">
<title>Dashboard</title>
<meta name="apple-mobile-web-app-title" content="Dashboard">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/favicon.ico" type="image/svg+xml">
<link rel="icon" href="/icons/icon-192.png" type="image/png" sizes="192x192">
<link rel="apple-touch-icon" href="/icons/icon-192.png">
<style>
/* Shared design tokens: seamless glass over the dynamic dotfiles theme
   (JS sets --bg/--ink/--mut/--cyan/--violet/--teal/--red live from the
   theme hub; --cyan is the ambient theme accent only). Accent, glass,
   radii and font are fixed tokens, not theme-driven. */
:root{color-scheme:dark;--bg:#0b0b0c;--ink:#e6e6e6;--mut:#3a3a3a;--cyan:#c9c9c9;--violet:#c9c9c9;--teal:#c9c9c9;--amber:#fbbf24;--red:#f87171;--accent:#1ed760;--accent-dim:rgba(30,215,96,.16);--glass:rgba(255,255,255,.06);--glass-border:rgba(255,255,255,.08);--card:var(--glass);--line:var(--glass-border);--muted-text:color-mix(in srgb, var(--ink) 62%, transparent);--radius-card:16px;--radius-btn:12px;--radius-pill:999px;--font:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
button{font-family:var(--font)}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);overflow:hidden}
#shift{height:100%;transition:transform 2s ease}
#deck{display:flex;height:100%;overflow-x:auto;overflow-y:hidden;scroll-snap-type:x mandatory;scrollbar-width:none;-webkit-overflow-scrolling:touch}
#deck::-webkit-scrollbar{display:none}
.slide{position:relative;overflow:hidden;isolation:isolate;flex:0 0 100vw;width:100vw;height:100%;scroll-snap-align:start;scroll-snap-stop:always;padding:2vh 4vw 6vh;display:flex;flex-direction:column;justify-content:center}
.slide::before{content:"";position:absolute;inset:0;z-index:-2;background:radial-gradient(90% 120% at 50% -20%,color-mix(in srgb,var(--cyan) 9%,transparent),transparent 62%),radial-gradient(80% 100% at 50% 118%,color-mix(in srgb,var(--cyan) 5%,transparent),transparent 60%)}
.slide::after{content:"";position:absolute;inset:0;z-index:-1;pointer-events:none;opacity:.05;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='2'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)' opacity='.55'/%3E%3C/svg%3E")}
.panel{background:transparent;border:0;border-radius:0;padding:0;flex:1;display:flex;flex-direction:column;justify-content:center;max-height:100%;overflow:hidden}
.home-wrap{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;min-height:0}
#date{color:var(--muted-text);font-size:clamp(17px,2vw,26px);font-weight:650;letter-spacing:.24em;text-transform:uppercase}
.clock-line{display:flex;align-items:baseline;justify-content:center;gap:1.6vw;margin:.5vh 0 3.2vh}
#clock{font-size:clamp(130px,36vh,300px);font-weight:250;letter-spacing:-.045em;line-height:.95;font-variant-numeric:tabular-nums;text-shadow:0 24px 70px rgba(0,0,0,.45)}
#ampm{color:var(--muted-text);font-size:clamp(20px,2.6vw,36px);font-weight:700;letter-spacing:.18em}
.wx{display:flex;align-items:center;justify-content:center;gap:1.9vw;flex-wrap:nowrap;background:var(--glass);border:1px solid var(--glass-border);border-radius:var(--radius-pill);padding:1.6vh 3vw;backdrop-filter:blur(24px) saturate(1.45);-webkit-backdrop-filter:blur(24px) saturate(1.45);box-shadow:0 24px 60px rgba(0,0,0,.32);max-width:94%}
.wx-temp{font-size:clamp(38px,5.4vh,64px);font-weight:700;letter-spacing:-.03em;line-height:1}
.wx-main{text-align:left}
.wx-cond{white-space:nowrap;font-size:clamp(17px,2vw,27px);font-weight:700;line-height:1.15}
.wx-sub{white-space:nowrap;color:var(--muted-text);font-size:clamp(14px,1.55vw,21px);line-height:1.3}
.wx-sep{width:1px;align-self:stretch;background:var(--glass-border)}
.next-ev{display:flex;align-items:baseline;justify-content:center;gap:1.4vw;margin-top:3vh;flex-wrap:wrap}
.next-ev-label{color:var(--muted-text);font-size:clamp(14px,1.5vw,20px);font-weight:700;letter-spacing:.22em;text-transform:uppercase}
.next-ev-title{font-size:clamp(22px,2.6vw,36px);font-weight:750;letter-spacing:-.01em}
.next-ev-when{color:var(--muted-text);font-size:clamp(17px,2vw,27px);font-weight:600}
.big{font-size:clamp(56px,7vw,104px);font-weight:780;letter-spacing:-.03em;line-height:1}
.mut{color:var(--muted-text);line-height:1.5;font-size:clamp(17px,1.9vw,26px)}
.row{display:flex;justify-content:space-between;align-items:center;gap:16px;padding:12px 0;border-top:1px solid var(--glass-border);font-size:clamp(19px,2.1vw,30px)}
.row:first-of-type{border-top:0}
.pill{border-radius:var(--radius-pill);padding:8px 16px;background:var(--accent-dim);color:var(--accent);font-weight:650;white-space:nowrap;font-size:.82em}
.pill.off{background:var(--glass);color:var(--muted-text)}
.pill.warn{background:rgba(251,191,36,.14);color:var(--amber)}
button.toggle{min-height:60px;min-width:150px;border-radius:var(--radius-btn);border:1px solid var(--glass-border);background:var(--glass);backdrop-filter:blur(14px);color:var(--ink);font-size:clamp(18px,2vw,26px);font-weight:700;padding:12px 24px;cursor:pointer}
button.toggle:active{transform:scale(.97)}
button.toggle.on{background:var(--accent-dim);color:var(--accent);border-color:var(--accent)}
button.toggle:disabled{opacity:.35;cursor:default}
.bar{height:14px;border-radius:var(--radius-pill);background:var(--glass-border);overflow:hidden;margin:8px 0 16px}
.bar i{display:block;height:100%;background:var(--accent);border-radius:var(--radius-pill)}
.unavail{color:var(--amber);font-size:clamp(22px,2.6vw,36px);line-height:1.4;font-weight:700}
#dots{position:fixed;left:0;right:0;bottom:1.6vh;display:flex;justify-content:center;gap:12px;z-index:5;pointer-events:none}
.dot{width:13px;height:13px;border-radius:var(--radius-pill);background:rgba(147,161,184,.35);transition:all .35s ease}
.dot.active{width:42px;background:var(--accent)}
#foot{position:fixed;left:5vw;bottom:2.6vh;color:var(--muted-text);font-size:14px;z-index:5}
.edge{position:fixed;top:0;bottom:0;width:4vw;z-index:4;background:transparent;border:0;padding:0}
#prev{left:0}#next{right:0}
.echo{position:relative;flex:1;display:flex;align-items:center;min-height:0}
.echo-in{position:relative;display:flex;gap:4vw;align-items:center;width:100%;padding:0}
.echo-art{flex:0 0 auto;width:min(84vh,45vw);height:min(84vh,45vw);object-fit:cover;transform:scale(1.36);clip-path:inset(13.5% round 16px);border-radius:var(--radius-card);box-shadow:0 30px 80px rgba(0,0,0,.6)}
.echo-meta{flex:1;min-width:0;display:flex;flex-direction:column;justify-content:center}
.echo-title{font-size:clamp(40px,4.4vw,72px);font-weight:800;letter-spacing:-.03em;line-height:1.08;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.echo-artist{color:var(--muted-text);font-size:clamp(22px,2.5vw,36px);margin:1.4vh 0 4vh;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.echo-bar{height:6px;margin:0 0 10px;background:var(--glass-border)}
.echo-bar i{background:var(--accent);border-radius:var(--radius-pill);transition:width .9s linear}
.echo-times{display:flex;justify-content:space-between;color:var(--muted-text);font-size:clamp(16px,1.7vw,22px);font-variant-numeric:tabular-nums}
.echo-btns{display:flex;gap:24px;align-items:center;justify-content:center;margin-top:4.5vh}
button.ctl{width:104px;height:104px;border-radius:var(--radius-pill);border:1px solid var(--glass-border);background:var(--glass);backdrop-filter:blur(10px);color:var(--ink);cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;transition:transform .12s ease,background .12s ease}
button.ctl svg{width:42px;height:42px;fill:currentColor}
button.ctl:active{transform:scale(.93);background:var(--accent-dim)}
button.ctl.main{width:148px;height:148px;background:var(--accent);color:#000;border:0;box-shadow:0 18px 44px rgba(0,0,0,.45)}
button.ctl.main svg{width:58px;height:58px}
body.night{filter:brightness(.5) sepia(.7) hue-rotate(-38deg) saturate(1.5)}
.dot.alert{background:var(--amber);box-shadow:0 0 0 5px rgba(251,191,36,.25)}
.watch-in{display:flex;gap:4vw;align-items:center;width:100%}
.watch-poster{flex:0 0 auto;height:min(72vh,44vw);aspect-ratio:2/3;object-fit:cover;border-radius:var(--radius-card);box-shadow:0 24px 60px rgba(0,0,0,.55)}
.watch-meta{flex:1;min-width:0}
.watch-title{font-size:clamp(40px,4.4vw,72px);font-weight:800;letter-spacing:-.03em;line-height:1.08;margin-top:1.4vh}
.watch-sub{color:var(--muted-text);font-size:clamp(20px,2.3vw,32px);margin:1vh 0 3vh}
button.watch-here{min-height:84px;border:0;border-radius:var(--radius-btn);background:var(--accent);color:#000;font-size:clamp(24px,2.6vw,36px);font-weight:800;padding:16px 32px;cursor:pointer;margin-top:3vh}
button.watch-here:active{transform:scale(.97)}
#handoff{overflow:hidden;position:fixed;top:3vh;left:50%;transform:translate(-50%,-160%);z-index:15;background:rgba(10,14,24,.94);border:1px solid var(--amber);border-radius:var(--radius-card);padding:16px 24px;display:flex;gap:24px;align-items:center;transition:transform .45s ease;max-width:92vw;box-shadow:0 24px 60px rgba(0,0,0,.5)}
#handoff.show{transform:translate(-50%,0)}
#handoff>div{min-width:0}
#handoff .h-title{font-size:26px;font-weight:750;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:50vw}
#handoff .h-sub{color:var(--muted-text);font-size:19px}
#handoff button{border:0;border-radius:var(--radius-btn);padding:12px 24px;font-size:23px;font-weight:800;cursor:pointer;white-space:nowrap}
#handoff .h-watch{background:var(--accent);color:#000}
#h-timer{position:absolute;left:0;bottom:0;height:5px;width:100%;background:var(--amber);border-radius:0 0 var(--radius-card) var(--radius-card)}
#player{position:fixed;inset:0;z-index:20;background:#000;display:none}
#player.open{display:block}
#player video{width:100%;height:100%;object-fit:contain;background:#000}
#p-status{position:absolute;top:4vh;left:0;right:0;text-align:center;color:#fff;font-size:28px;font-weight:700;text-shadow:0 2px 12px #000;pointer-events:none}
#p-controls{position:absolute;left:0;right:0;bottom:0;padding:2vh 4vw 3.5vh;background:linear-gradient(to top,rgba(0,0,0,.85),transparent);transition:opacity .3s ease}
#p-controls.hidden{opacity:0;pointer-events:none}
#p-title{color:#fff;font-size:30px;font-weight:800;margin-bottom:1vh;text-shadow:0 2px 10px #000;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#p-seek{width:100%;height:44px;accent-color:var(--accent);cursor:pointer}
#p-row{display:flex;align-items:center;gap:24px}
#p-time{color:#fff;font-size:24px;font-variant-numeric:tabular-nums;min-width:230px}
#p-row .spacer{flex:1}
button.pctl{min-width:104px;height:92px;border-radius:var(--radius-btn);border:1px solid var(--glass-border);background:var(--glass);backdrop-filter:blur(12px);color:#fff;font-size:26px;font-weight:800;cursor:pointer;padding:0 22px;display:flex;align-items:center;justify-content:center}
button.pctl svg{width:40px;height:40px;fill:currentColor}
button.pctl:active{transform:scale(.94);background:var(--accent-dim)}
button.pctl.main{background:var(--accent);color:#000;border:0;min-width:176px;height:104px;border-radius:var(--radius-btn)}
button.pctl.main svg{width:56px;height:56px}
#p-bigplay{position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);width:190px;height:190px;border-radius:var(--radius-pill);border:0;background:var(--accent);color:#000;cursor:pointer;display:none;align-items:center;justify-content:center;box-shadow:0 24px 70px rgba(0,0,0,.6);z-index:2}
#p-bigplay.show{display:flex}
#p-bigplay svg{width:84px;height:84px;fill:currentColor;margin-left:10px}
#p-bigplay:active{transform:translate(-50%,-50%) scale(.94)}
@media(max-aspect-ratio:1/1){#clock{font-size:24vw}}

.list{display:flex;flex-direction:column;gap:12px;overflow-y:auto;max-height:calc(100vh - 130px);touch-action:pan-x pan-y;overscroll-behavior-y:contain;padding-right:6px;scrollbar-width:thin;mask-image:linear-gradient(to bottom,transparent,#000 9%,#000 91%,transparent);-webkit-mask-image:linear-gradient(to bottom,transparent,#000 9%,#000 91%,transparent)}
.item{display:flex;align-items:center;gap:16px;background:var(--glass);border:1px solid var(--glass-border);border-radius:var(--radius-card);padding:12px 16px;backdrop-filter:blur(18px) saturate(1.35);-webkit-backdrop-filter:blur(18px) saturate(1.35)}
.datechip{flex:0 0 110px;text-align:center;border-right:1px solid var(--glass-border);padding-right:16px}
.datechip .dow{display:block;font-size:20px;letter-spacing:.18em;text-transform:uppercase;color:var(--muted-text);font-weight:700}
.datechip .dnum{display:block;font-size:40px;font-weight:800;line-height:1.05}
.item .main{flex:1;min-width:0}
.item .t{font-size:30px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.item .s{font-size:20px;color:var(--muted-text);margin-top:2px}
.item .when{flex:0 0 auto;font-size:26px;font-weight:700;color:var(--accent)}
.check{flex:0 0 52px;width:52px;height:52px;border-radius:var(--radius-pill);border:3px solid var(--muted-text);background:transparent;color:transparent;font-size:30px;font-weight:800;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;transition:all .25s ease}
.check:active{transform:scale(.9)}
.item{transition:opacity .45s ease,transform .45s ease,max-height .45s ease,padding .45s ease,margin .45s ease;max-height:200px}
.item.done{opacity:0;transform:translateX(60px)}
.item.done .check{background:var(--accent);border-color:var(--accent);color:#000}
.item.done .t{text-decoration:line-through}
.item.gone{max-height:0;padding-top:0;padding-bottom:0;margin-top:-12px;border-width:0;overflow:hidden}
#toast{position:fixed;left:50%;bottom:7vh;transform:translate(-50%,20px);z-index:9;background:rgba(10,14,24,.92);border:1px solid var(--glass-border);border-radius:var(--radius-pill);padding:16px 24px;font-size:24px;display:flex;gap:24px;align-items:center;opacity:0;pointer-events:none;transition:all .3s ease;max-width:88vw}
#toast.show{opacity:1;transform:translate(-50%,0);pointer-events:auto}
#toast button{background:transparent;border:0;color:var(--accent);font-size:24px;font-weight:800;cursor:pointer;padding:6px 10px}
.empty{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;text-align:center}
#deck{touch-action:pan-x pan-y}

/* S22 CSS viewport is ~823x384 landscape: fixed-px chrome must scale
   to height or controls overflow (player Stop cut off, banner covering
   clock, now-playing buttons over dots). */
@media(max-height:520px){
 .slide{padding:1.2vh 3.5vw 5vh}
  .panel{padding:0}
 #clock{font-size:clamp(96px,34vh,170px)}
 .clock-line{margin:.2vh 0 2.2vh}
 .wx{padding:1.1vh 2.4vw;gap:2vw}
 .wx-temp{font-size:40px}
 .big{font-size:clamp(44px,6vw,72px)}
 .row{padding:8px 0;font-size:clamp(16px,2vw,22px)}
 button.toggle{min-height:44px;min-width:120px;padding:8px 18px}
 .echo-art{width:min(76vh,40vw);height:min(76vh,40vw)}
 .echo-title{font-size:clamp(28px,3.8vw,44px);-webkit-line-clamp:2}
 .echo-artist{font-size:clamp(17px,2.2vw,24px);margin:.8vh 0 2vh}
 .echo-btns{gap:20px;margin-top:2vh}
 button.ctl{width:68px;height:68px}
 button.ctl svg{width:28px;height:28px}
 button.ctl.main{width:92px;height:92px}
 button.ctl.main svg{width:38px;height:38px}
 .watch-poster{height:min(64vh,40vw)}
 .watch-title{font-size:clamp(28px,3.8vw,44px)}
 .watch-sub{font-size:clamp(16px,2vw,22px);margin:.6vh 0 1.6vh}
 button.watch-here{min-height:56px;padding:12px 32px;margin-top:1.6vh;font-size:clamp(19px,2.4vw,26px)}
 #handoff{top:1.6vh;padding:8px 16px;gap:12px;border-radius:var(--radius-card);max-width:96vw}
 #handoff .h-title{font-size:19px;max-width:44vw}
 #handoff .h-sub{font-size:14px}
 #handoff button{padding:8px 16px;font-size:17px;border-radius:var(--radius-btn)}
 #p-controls{padding:1vh 3vw 2vh}
 #p-title{font-size:20px;margin-bottom:0}
 #p-seek{height:28px}
 #p-row{gap:12px}
 #p-time{font-size:17px;min-width:0}
 button.pctl{min-width:72px;height:56px;font-size:18px;padding:0 16px;border-radius:var(--radius-btn)}
 button.pctl svg{width:26px;height:26px}
 button.pctl.main{min-width:104px;height:64px;border-radius:var(--radius-btn)}
 button.pctl.main svg{width:34px;height:34px}
 #p-bigplay{width:min(30vh,124px);height:min(30vh,124px)}
 #p-bigplay svg{width:52px;height:52px}
 #p-status{font-size:20px;top:2.5vh}
 .list{gap:8px;max-height:calc(100vh - 92px)}
 .item{padding:8px 16px;gap:16px;border-radius:var(--radius-card)}
 .item .t{font-size:22px}.item .s{font-size:15px}.item .when{font-size:19px}
 .datechip{flex-basis:84px;padding-right:16px}
 .datechip .dnum{font-size:30px}.datechip .dow{font-size:15px}
 .check{flex-basis:42px;width:42px;height:42px}
 #toast{font-size:18px;padding:11px 22px}
 #toast button{font-size:18px}
}
/* If rotation lock is ever lost again, portrait must degrade cleanly
   instead of squeezing the landscape layout. */
@media(max-aspect-ratio:1/1){
 .slide{padding:2vh 5vw 6vh}
 #clock{font-size:24vw}
 .wx{border-radius:var(--radius-card)}
 .echo-in,.watch-in{flex-direction:column;gap:2vh;text-align:center}
 .echo-art{width:min(52vw,34vh);height:min(52vw,34vh)}
 .watch-poster{height:min(38vh,70vw)}
 .echo-meta,.watch-meta{align-items:center;width:100%}
 #handoff{flex-wrap:wrap;justify-content:center;text-align:center}
 #handoff .h-title{max-width:86vw;white-space:normal}
 #p-row{flex-wrap:wrap}
}
#gear{position:fixed;top:2vh;right:2.5vw;z-index:7;width:60px;height:60px;border-radius:var(--radius-pill);border:1px solid var(--glass-border);background:var(--glass);backdrop-filter:blur(18px) saturate(1.4);-webkit-backdrop-filter:blur(18px) saturate(1.4);color:var(--ink);cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0}
#gear svg{width:30px;height:30px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
#gear:active{transform:scale(.94)}
#settings{position:fixed;inset:0;z-index:16;display:none;align-items:center;justify-content:center;background:rgba(0,0,0,.45)}
#settings.open{display:flex}
.sheet{width:min(720px,92vw);max-height:92vh;overflow-y:auto;background:rgba(18,18,20,.88);border:1px solid var(--glass-border);border-radius:var(--radius-card);backdrop-filter:blur(28px) saturate(1.5);-webkit-backdrop-filter:blur(28px) saturate(1.5);padding:28px 32px;box-shadow:0 30px 80px rgba(0,0,0,.6)}
.sheet h1{font-size:32px;font-weight:800;letter-spacing:-.02em;margin:0}
.sheet .sub{color:var(--muted-text);font-size:17px;margin:4px 0 8px}
.srow{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:16px 0;border-top:1px solid var(--glass-border);font-size:21px;font-weight:650}
.srow .hint{display:block;color:var(--muted-text);font-size:15px;font-weight:500;margin-top:2px}
.swatches{display:flex;gap:12px;align-items:center}
.swatch{width:46px;height:46px;border-radius:var(--radius-pill);border:2px solid transparent;cursor:pointer;padding:0}
.swatch.sel{border-color:#fff;box-shadow:0 0 0 3px rgba(255,255,255,.35)}
#s-accent-custom{width:46px;height:46px;border:1px solid var(--glass-border);border-radius:var(--radius-pill);background:var(--glass);padding:4px;cursor:pointer}
.sheet input[type=range]{width:240px;height:40px;accent-color:var(--accent);cursor:pointer}
.seg{display:flex;gap:8px}
.seg button{min-height:48px;border-radius:var(--radius-btn);border:1px solid var(--glass-border);background:var(--glass);color:var(--ink);font-size:18px;font-weight:700;padding:8px 16px;cursor:pointer}
.seg button.sel{background:var(--accent);color:#000;border-color:var(--accent)}
.switch{width:76px;height:44px;border-radius:var(--radius-pill);border:1px solid var(--glass-border);background:var(--glass);cursor:pointer;position:relative;padding:0;flex:0 0 auto}
.switch i{position:absolute;top:4px;left:4px;width:34px;height:34px;border-radius:var(--radius-pill);background:var(--muted-text);transition:all .2s ease}
.switch.on{background:var(--accent-dim);border-color:var(--accent)}
.switch.on i{left:36px;background:var(--accent)}
#s-close{width:100%;min-height:60px;margin-top:20px;border:0;border-radius:var(--radius-btn);background:var(--accent);color:#000;font-size:22px;font-weight:800;cursor:pointer}
.urow{padding:14px 0;border-top:1px solid var(--glass-border)}
.urow .uhead{display:flex;align-items:center;gap:14px}
.urow .uname{font-size:22px;font-weight:750;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis}
.urow .adminlab{color:var(--muted-text);font-size:15px;font-weight:650}
.uchips{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.uchip{min-height:44px;border-radius:var(--radius-pill);border:1px solid var(--glass-border);background:var(--glass);color:var(--muted-text);font-size:16px;font-weight:700;padding:8px 16px;cursor:pointer;text-transform:capitalize}
.uchip.on{background:var(--accent-dim);color:var(--accent);border-color:var(--accent)}
.udel{border:1px solid var(--glass-border);background:transparent;color:var(--red);border-radius:var(--radius-btn);min-height:44px;padding:8px 14px;font-size:16px;font-weight:700;cursor:pointer}
.uform{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}
.uform input{flex:1;min-width:160px;min-height:52px;border-radius:var(--radius-btn);border:1px solid var(--glass-border);background:var(--glass);color:var(--ink);font-size:18px;padding:10px 14px;font-family:var(--font)}
#u-create{min-height:52px;border:0;border-radius:var(--radius-btn);background:var(--accent);color:#000;font-size:18px;font-weight:800;padding:10px 22px;cursor:pointer}
#u-msg{color:var(--amber);font-size:16px;min-height:20px;margin-top:8px}
@media(max-height:520px){#gear{width:48px;height:48px;top:1.4vh}#gear svg{width:24px;height:24px}.sheet{padding:16px 24px}.sheet h1{font-size:24px}.srow{padding:10px 0;font-size:18px}.swatch,#s-accent-custom{width:38px;height:38px}}
</style></head><body><div id="shift">
<main id="deck"></main>
<button class="edge" id="prev" aria-label="Previous card"></button>
<button class="edge" id="next" aria-label="Next card"></button>
<div id="dots"></div>
<button id="gear" onclick="openSettings()" aria-label="Dashboard settings"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg></button>
<div id="settings"><div class="sheet">
<h1>Dashboard</h1><p class="sub">Universal settings for your fleet of apps. Changes save on the server and apply here and in Platform right away; other apps read them from Platform.</p>
<div class="srow"><span>Accent color<span class="hint">Buttons, toggles, progress, active states</span></span><span class="swatches" id="s-swatches"></span></div>
<div class="srow"><span>Glass<span class="hint">How frosted the panels are</span></span><input type="range" id="s-glass" min="0" max="16" step="1"></div>
<div class="srow"><span>Corner radius<span class="hint">Cards and buttons</span></span><input type="range" id="s-radius" min="0" max="28" step="2"></div>
<div class="srow"><span>Night mode<span class="hint">Dim red 8 PM to 5 AM</span></span><button class="switch" id="s-night" onclick="setSetting('night_mode',!PSET.night_mode)" aria-label="Toggle night mode"><i></i></button></div>
<div class="srow"><span>Return to clock<span class="hint">Idle time before Dashboard goes home</span></span><span class="seg" id="s-return"></span></div>
<div class="srow"><span>Users<span class="hint">One account for the fleet. Admins get every app; toggles grant non-admins per app.</span></span></div>
<div id="u-list"><p class="sub">Loading users\u2026</p></div>
<div class="uform"><input id="u-name" placeholder="Username" autocomplete="off"><input id="u-pass" type="password" placeholder="Password" autocomplete="new-password"><button id="u-create" onclick="createUser()">Create user</button></div>
<div class="uchips" id="u-new-apps"></div>
<div id="u-msg"></div>
<button id="s-close" onclick="closeSettings()">Done</button>
</div></div>
<div id="toast"></div>
</div>
<div id="handoff"><div><div class="h-title" id="h-title"></div><div class="h-sub" id="h-sub"></div></div><button class="h-watch" onclick="handoffWatch()">Watch here</button><div id="h-timer"></div></div>
<div id="player"><video id="p-video" playsinline></video><div id="p-status"></div><button id="p-bigplay" onclick="togglePlay()" aria-label="Play"></button>
<div id="p-controls"><div id="p-title"></div><input type="range" id="p-seek" min="0" max="100" step="1" value="0">
<div id="p-row"><span id="p-time">0:00 / 0:00</span><span class="spacer"></span>
<button class="pctl" onclick="seekBy(-10)" aria-label="Back 10 seconds">-10s</button>
<button class="pctl main" id="p-play" onclick="togglePlay()" aria-label="Play or pause"></button>
<button class="pctl" onclick="seekBy(30)" aria-label="Forward 30 seconds">+30s</button>
<button class="pctl" onclick="stopWatch()" aria-label="Stop and return">Stop</button>
</div></div></div>
<script src="/vendor/hls.min.js"></script>
<script>
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const deck=document.getElementById('deck');
let idx=0,total=7,lastTouch=Date.now(),watchAlert=false;
const player={open:false,mediaType:null,id:null,title:'',duration:0,offset:0,mode:null,hls:null,saveTimer:null,tickTimer:null,ctlTimer:null,lastSaved:-1,retries:0,ready:false,nextPreload:null,handoffDeadline:0};
function go(i){idx=Math.max(0,Math.min(total-1,i));deck.scrollTo({left:idx*deck.clientWidth,behavior:'smooth'});paintDots();}
function paintDots(){document.querySelectorAll('.dot').forEach((d,i)=>{d.classList.toggle('active',i===idx);d.classList.toggle('alert',i===3&&watchAlert&&i!==idx);});}
deck.addEventListener('scroll',()=>{const i=Math.round(deck.scrollLeft/deck.clientWidth);if(i!==idx){idx=i;paintDots();}lastTouch=Date.now();},{passive:true});
document.getElementById('prev').onclick=()=>go(idx-1);
document.getElementById('next').onclick=()=>go(idx+1);
document.addEventListener('keydown',e=>{if(e.key==='ArrowRight')go(idx+1);if(e.key==='ArrowLeft')go(idx-1);});
setInterval(()=>{if(!player.open&&PSET.auto_return_mins>0&&Date.now()-lastTouch>PSET.auto_return_mins*60000&&idx!==0)go(0);},15000);
function tick(){const n=new Date();const c=document.getElementById('clock');if(!c)return;
c.textContent=n.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}).replace(/\s?[AP]M/i,'');
const ap=document.getElementById('ampm');if(ap)ap.textContent=n.getHours()>=12?'PM':'AM';
document.getElementById('date').textContent=n.toLocaleDateString([],{weekday:'long',month:'long',day:'numeric'});
const h=n.getHours();document.body.classList.toggle('night',PSET.night_mode&&(h>=20||h<5));}
setInterval(tick,1000);
let s=0;setInterval(()=>{s=(s+1)%4;const x=[0,2,0,-2][s],y=[0,0,2,0][s];
document.getElementById('shift').style.transform=`translate(${x}px,${y}px)`;},60000);
const unavail=d=>`<p class="unavail">Unavailable</p><p class="mut">${esc(d.reason||'')}</p>`;
const row=(a,b)=>`<div class="row"><span>${a}</span><span>${b}</span></div>`;
function weather(d){if(!d.available)return `<div class="wx"><span class="wx-sub">${esc(d.reason||'Weather unavailable')}</span></div>`;
return `<div class="wx"><div class="wx-temp">${d.temp_f}°</div><div class="wx-main"><div class="wx-cond">${esc(d.condition)}</div><div class="wx-sub">feels ${d.feels_f}° · ${esc(d.place)}</div></div><div class="wx-sep"></div><div class="wx-main"><div class="wx-cond">${esc(d.tomorrow)}</div><div class="wx-sub">tomorrow</div></div></div>`;}
function nextEvent(d){if(!d||!d.available||!d.events||!d.events.length)return '';
const e=d.events[0],st=new Date(e.start);
const when=e.all_day?st.toLocaleDateString([],{weekday:'short',month:'short',day:'numeric'}):st.toLocaleDateString([],{weekday:'short',month:'short',day:'numeric'})+' · '+st.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
return `<div class="next-ev"><span class="next-ev-label">Next</span><span class="next-ev-title">${esc(e.title)}</span><span class="next-ev-when">${when}</span></div>`;}
function calendar(d){if(!d.available)return unavail(d);
if(!d.events.length)return `<div class="empty"><div class="big">Nothing upcoming</div><p class="mut">No events in the next two weeks.</p></div>`;
return `<div class="list">`+d.events.slice(0,12).map(e=>{const s=new Date(e.start);
const dow=s.toLocaleDateString([],{weekday:'short'}),dnum=s.getDate();
const when=e.all_day?'All day':s.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
const mon=s.toLocaleDateString([],{month:'long'});
return `<div class="item"><div class="datechip"><span class="dow">${dow}</span><span class="dnum">${dnum}</span></div><div class="main"><div class="t">${esc(e.title)}</div><div class="s">${mon} \u00b7 ${esc(e.calendar)}</div></div><div class="when">${when}</div></div>`;}).join('')+`</div>`;}
function tasks(d){if(!d.available)return unavail(d);
if(!d.tasks.length)return `<div class="empty"><div class="big">All clear</div><p class="mut">No open tasks in Nextcloud Tasks.</p></div>`;
return `<div class="list">`+d.tasks.slice(0,12).map(t=>{const due=t.due?new Date(t.due):null;
const when=due?due.toLocaleDateString([],{weekday:'short',month:'short',day:'numeric'}):'No due date';
const over=due&&due<new Date();
return `<div class="item"><button class="check" data-uid="${esc(t.uid)}" data-title="${esc(t.title)}" onclick="completeTask(this)" aria-label="Complete task">\u2713</button><div class="main"><div class="t">${esc(t.title)}</div><div class="s">${over?'Overdue':'Due'}</div></div><div class="when">${esc(when)}</div></div>`;}).join('')+`</div>`;}
function toggleBtn(e){const dis=e.state==='unavailable'?'disabled':'';
return `<button class="toggle ${e.state==='on'?'on':''}" ${dis} onclick="toggle('${esc(e.entity_id)}')">${esc(e.state)}</button>`;}
function home(d){if(!d.available)return unavail(d);let h='';
if(d.climate){const c=d.climate;
h+=row(`Bedroom · ${esc(c.current_f??'—')}°F now`,`<span class="pill ${c.action==='heating'?'warn':'off'}">${esc(c.state)} → ${esc(c.target_f??'—')}° · ${esc(c.action||'')}</span>`);}
if(d.heater_switch)h+=row('Heater plug',toggleBtn(d.heater_switch));
h+=d.lights.map(l=>row(esc(l.name),toggleBtn(l))).join('');
const people=d.people.map(p=>`${esc(p.name)}: ${esc(p.state.replace('_',' '))}`).join(' · ');
h+=row('Presence',`<span class="mut">${people||'—'}</span>`);
return h;}
function server(d){if(!d.available)return unavail(d);let h='';
h+=row('CPU',`<span class="pill">${d.cpu_percent==null?'sampling…':d.cpu_percent+'%'} · load ${d.load1??'—'}</span>`);
if(d.cpu_percent!=null)h+=`<div class="bar"><i style="width:${Math.min(100,d.cpu_percent)}%"></i></div>`;
h+=row('RAM',`<span class="mut">${d.mem_used_gb} / ${d.mem_total_gb} GB (${d.mem_percent}%)</span>`);
h+=`<div class="bar"><i style="width:${d.mem_percent}%"></i></div>`;
if(d.containers)h+=row('Containers',`<span class="pill">${d.containers.running} running / ${d.containers.total}</span>`);
h+=row('Tank',`<span class="mut">${d.tank_used_percent}% used · ${d.tank_free_tb} TB free</span>`);
if(d.backup_age_hours!=null)h+=row('Last backup',`<span class="pill ${d.backup_age_hours>36?'warn':''}">${d.backup_age_hours}h ago</span>`);
return h;}
const ICO={play:'<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>',pause:'<svg viewBox="0 0 24 24"><path d="M6 5h4v14H6zM14 5h4v14h-4z"/></svg>',prev:'<svg viewBox="0 0 24 24"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>',next:'<svg viewBox="0 0 24 24"><path d="M16 6h2v12h-2zM6 18l8.5-6L6 6z"/></svg>'};
function media(d){if(!d.available)return unavail(d);
if(!d.playing)return `<div class="big">Nothing playing</div><p class="mut">Weave has no playback yet.</p>`;
const m=d.playing;const mm=s=>{if(s==null)return '';s=Math.max(0,Math.floor(s));const h=Math.floor(s/3600);return (h?h+':'+String(Math.floor(s%3600/60)).padStart(2,'0'):Math.floor(s/60))+':'+String(s%60).padStart(2,'0');};const lf=m.kind==='podcast'||m.kind==='audiobook';const kindLabel=m.kind==='podcast'?'Podcast':m.kind==='audiobook'?'Audiobook':'Weave';
const pct=m.duration_secs?Math.min(100,100*m.position_secs/m.duration_secs):0;
const art=m.artwork_url?esc(m.artwork_url):'';
let h='<div class="echo">';
h+='<div class="echo-in">';
if(art)h+=`<img class="echo-art" src="${art}" alt="">`;
h+=`<div class="echo-meta"><div class="echo-title">${esc(m.title)}</div><div class="echo-artist">${esc([m.artist,m.album].filter(Boolean).join(' \u00b7 '))}</div>`;
h+=`<div class="bar echo-bar"><i id="np-fill" style="width:${pct}%"></i></div><div class="echo-times"><span id="np-pos">${mm(m.position_secs)}</span><span>${m.is_playing?'Playing':'Paused'} \u00b7 ${kindLabel}</span><span>${mm(m.duration_secs)}</span></div>`;
h+=lf?`<div class="echo-btns"><button class="ctl" onclick="wcmd('lf_back')" aria-label="Back 15 seconds">${ICO.prev}</button><button class="ctl main" id="np-play" onclick="wcmd('${m.is_playing?'lf_pause':'lf_play'}')" aria-label="Play or pause">${m.is_playing?ICO.pause:ICO.play}</button><button class="ctl" onclick="wcmd('lf_forward')" aria-label="Forward 30 seconds">${ICO.next}</button></div>`:`<div class="echo-btns"><button class="ctl" onclick="wcmd('prev')" aria-label="Previous">${ICO.prev}</button><button class="ctl main" id="np-play" onclick="wcmd('${m.is_playing?'pause':'play'}')" aria-label="Play or pause">${m.is_playing?ICO.pause:ICO.play}</button><button class="ctl" onclick="wcmd('next')" aria-label="Next">${ICO.next}</button></div>`;
h+='</div></div></div>';
return h;}

// ------------------------------------------------------------- watch (Reel)
let watchData=null,watchSig='',watchBaseline=null,lastBannerMedia=null,handledHandoff='',handoffActive=false;
const fmtDur=v=>{if(v==null||!isFinite(v))return '';v=Math.max(0,Math.floor(v));const h=Math.floor(v/3600),m=Math.floor(v%3600/60),s=v%60;return (h?h+':'+String(m).padStart(2,'0'):m)+':'+String(s).padStart(2,'0');};
function watchCard(d){
if(!d)return `<div class="panel"><p class="mut">Checking Reel…</p></div>`;
if(!d.available)return `<div class="panel">${unavail(d)}</div>`;
if(!d.item)return `<div class="panel"><div class="big">Nothing to continue</div><p class="mut">Start something in Reel and it will show up here.</p></div>`;
const m=d.item,pct=m.duration_secs?Math.min(100,100*m.position_secs/m.duration_secs):0;
const status=(m.handoff_age_secs!=null&&m.handoff_age_secs<600)?'Sent to desk':m.active?'Playing in Reel now':'Continue watching';
let h='<div class="panel"><div class="watch-in">';
if(m.poster_url)h+=`<img class="watch-poster" src="${esc(m.poster_url)}" alt="">`;
h+=`<div class="watch-meta"><span class="pill ${m.active?'warn':''}">${status}</span>`;
h+=`<div class="watch-title">${esc(m.title)}</div>`;
if(m.subtitle)h+=`<div class="watch-sub">${esc(m.subtitle)}</div>`;
h+=`<div class="bar echo-bar"><i style="width:${pct}%"></i></div>`;
h+=`<div class="echo-times"><span>${fmtDur(m.position_secs)}</span><span>${m.duration_secs?fmtDur(m.duration_secs):''}</span></div>`;
h+=`<button class="watch-here" onclick="startWatch()">Watch here</button>`;
h+='</div></div></div>';return h;}
function renderWatch(){const sec=document.getElementById('watch-slide');if(!sec)return;
sec.innerHTML=watchCard(watchData);}
const HANDOFF_POPUP_MS=12000;
let handoffTimer=null,handoffShownKey='';
function showHandoff(m,why){document.getElementById('h-title').textContent=m.title+(m.subtitle?' \u00b7 '+m.subtitle:'');
document.getElementById('h-sub').textContent=why+' \u00b7 at '+fmtDur(m.position_secs);
document.getElementById('handoff').classList.add('show');
// Timer bar drains over HANDOFF_POPUP_MS, then the popup dismisses
// itself (marked seen, same as the old Dismiss button). pollWatch
// re-calls showHandoff every 800ms while it is up, so only a new
// popup (different media/reason/handoff) restarts the timer.
const key=m.id+'|'+why+'|'+(m.desk_handoff_at||'');
if(key!==handoffShownKey){handoffShownKey=key;
const bar=document.getElementById('h-timer');
bar.style.transition='none';bar.style.width='100%';void bar.offsetWidth;
bar.style.transition='width '+HANDOFF_POPUP_MS+'ms linear';bar.style.width='0%';
clearTimeout(handoffTimer);
handoffTimer=setTimeout(()=>{markHandoffSeen(watchData&&watchData.item);hideHandoff();},HANDOFF_POPUP_MS);}}
function hideHandoff(){document.getElementById('handoff').classList.remove('show');
clearTimeout(handoffTimer);handoffTimer=null;handoffShownKey='';}
function markHandoffSeen(m){if(m&&m.desk_handoff_at)try{localStorage.setItem('deskHandoffSeen',m.desk_handoff_at);}catch(e){}
if(m)lastBannerMedia=m.id;}
function handoffWatch(){markHandoffSeen(watchData&&watchData.item);hideHandoff();go(3);startWatch();}
async function handoffPost(path,body){try{const r=await fetch('/reel'+path,{method:'POST',
headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
return {ok:r.ok,data:await r.json().catch(()=>null)};}catch(e){return {ok:false,data:null};}}
let handoffCreating=false,handoffSuppressed=false;
// Dashboard-initiated playback (Watch here / banner / auto-advance with
// no row) must still open the server handoff row and claim it to
// on_desk, or Reel web never sees playback move to the desk (no
// overlay, no Move back) and the heartbeat 409s. Laptop-initiated
// handoffs arrive already claimed (handoffActive) and skip this.
async function ensureDeskHandoff(m){if(handoffActive||handoffCreating||handoffSuppressed||!m)return;
handoffCreating=true;
try{const start=await handoffPost('/api/handoff',{media_type:m.media_type,media_id:m.id,
position_secs:Math.max(0,Math.floor(m.position_secs||0)),
duration_secs:m.duration_secs?Math.floor(m.duration_secs):null,device_name:'desk-dashboard'});
if(start.ok){const claim=await handoffPost('/api/handoff/claim',
{device_name:'desk-dashboard',position_secs:Math.max(0,Math.floor(m.position_secs||0))});
if(claim.ok)handoffActive=true;}}
finally{handoffCreating=false;}}
let pollWatchBusy=false;
async function pollWatch(){if(pollWatchBusy)return;pollWatchBusy=true;try{const d=await (await fetch('/api/watching')).json();watchData=d;
const ho=d&&d.handoff;
if(ho&&ho.state==='pending_desk'&&!handoffCreating&&ho.age_secs!=null&&ho.age_secs<60){
const key=ho.media_id+'|'+ho.updated_at;
if(key!==handledHandoff){handledHandoff=key;hideHandoff();go(3);
await handoffPost('/api/handoff/claim',{device_name:'desk-dashboard',position_secs:ho.position_secs});
handoffActive=true;
if(player.open&&player.id===ho.media_id){seekToAbs(ho.position_secs);tryPlay();}else startWatch({media_type:ho.media_type,id:ho.media_id,
title:(d.item&&d.item.id===ho.media_id)?d.item.title:'Reel',
subtitle:(d.item&&d.item.id===ho.media_id)?d.item.subtitle:null,
poster_url:(d.item&&d.item.id===ho.media_id)?d.item.poster_url:null,
position_secs:ho.position_secs,duration_secs:ho.duration_secs});}}
if(ho&&ho.state==='returning'&&!returningHandled){
returningHandled=true;handoffSuppressed=true;
if(player.open&&player.id===ho.media_id){const pos=Math.floor(absPos());handoffActive=false;pVideo().pause();
await handoffPost('/api/handoff/ack-return',{device_name:'desk-dashboard',position_secs:pos,media_type:player.mediaType,media_id:player.id,duration_secs:player.duration?Math.floor(player.duration):null});
await stopWatch();}
else if(!player.open){await handoffPost('/api/handoff/ack-return',{device_name:'desk-dashboard',position_secs:ho.position_secs});}}
if(!ho||ho.state==='pending_desk')returningHandled=false;
if(!ho)handoffActive=false;
const m=d&&d.available?d.item:null;
const sig=m?[m.id,Math.floor(m.position_secs/5),m.active,m.desk_handoff_at].join('|'):(d&&d.available?'none':'unavail');
if(sig!==watchSig){watchSig=sig;if(!player.open)renderWatch();}
watchAlert=!!(m&&m.active&&!(player.open&&player.id===m.id));paintDots();
if(watchBaseline===null)watchBaseline=m?m.id:'';
if(m&&!player.open&&idx!==3){
let seen='';try{seen=localStorage.getItem('deskHandoffSeen')||'';}catch(e){}
if(m.desk_handoff_at&&m.handoff_age_secs!=null&&m.handoff_age_secs<600&&m.desk_handoff_at!==seen){
showHandoff(m,'Sent to desk');}
else if(m.active&&m.age_secs<120&&m.id!==watchBaseline&&m.id!==lastBannerMedia){
lastBannerMedia=m.id;showHandoff(m,'Playing in Reel');}}
}catch(e){}finally{pollWatchBusy=false;}}
// ---------------------------------------------------------- desk player
const pVideo=()=>document.getElementById('p-video');
function pStatus(t){document.getElementById('p-status').textContent=t||'';}
function absPos(){const v=pVideo();return player.mode==='direct'?v.currentTime:player.offset+v.currentTime;}
function pokeControls(){const c=document.getElementById('p-controls');c.classList.remove('hidden');
clearTimeout(player.ctlTimer);player.ctlTimer=setTimeout(()=>{const v=pVideo();if(!v.paused&&v.readyState>2)c.classList.add('hidden');},4000);}
function paintPlay(){const paused=pVideo().paused;
document.getElementById('p-play').innerHTML=paused?ICO.play:ICO.pause;
const big=document.getElementById('p-bigplay');big.innerHTML=ICO.play;
big.classList.toggle('show',player.open&&paused&&!player.advancing);}
function tryPlay(){const v=pVideo();v.play().catch(()=>{
// Async stream prep outlives the tap's user activation, so unmuted
// autoplay is often blocked: start muted (always allowed), then unmute.
v.muted=true;v.play().then(()=>setTimeout(()=>{v.muted=false;},400))
.catch(()=>{pStatus('Tap play');pokeControls();});});}
function playerTick(){if(!player.open)return;const pos=absPos(),dur=player.duration;
if(player.mediaType==='episode'&&dur>0&&dur-pos<90&&pos>0)preloadNext();
document.getElementById('p-time').textContent=fmtDur(pos)+' / '+fmtDur(dur);
const seek=document.getElementById('p-seek');if(dur>0&&document.activeElement!==seek){seek.max=Math.floor(dur);seek.value=Math.floor(pos);}
paintPlay();}
// Preload next-episode row + stream info in the last 90s so the
// ended -> next transition skips both round trips (transcode session
// start is the remaining cost; pre-starting ffmpeg would race the
// current session, so that stays at transition time).
async function preloadNext(){if(player.nextPreload&&player.nextPreload.forId===player.id)return;
const forId=player.id;player.nextPreload={forId,item:null,info:null};
try{const d=await (await fetch('/api/next-episode?id='+encodeURIComponent(forId))).json();
if(!player.open||player.id!==forId||!d||!d.item)return;
player.nextPreload.item=d.item;
if(d.item.poster_url){const img=new Image();img.src=d.item.poster_url;}
const r=await fetch(`/reel/api/stream/${d.item.media_type}/${d.item.id}`);
if(r.ok&&player.open&&player.id===forId)player.nextPreload.info=await r.json();
}catch(e){}}
async function saveWatch(force){if(!player.open||!player.id)return;const pos=Math.floor(absPos());
if(!isFinite(pos)||pos<0)return;
if(!handoffActive&&Date.now()<player.handoffDeadline)
ensureDeskHandoff({media_type:player.mediaType,id:player.id,position_secs:pos,duration_secs:player.duration||null});
if(!force&&pos===player.lastSaved){if(handoffActive)handoffPost('/api/handoff/heartbeat',
{device_name:'desk-dashboard',position_secs:pos,media_type:player.mediaType,media_id:player.id,duration_secs:player.duration?Math.floor(player.duration):null});return;}
player.lastSaved=pos;
try{await fetch(`/reel/api/watch/${player.mediaType}/${player.id}`,{method:'POST',keepalive:true,
headers:{'Content-Type':'application/json'},
body:JSON.stringify({position_secs:pos,duration_secs:player.duration?Math.floor(player.duration):null})});
if(handoffActive)handoffPost('/api/handoff/heartbeat',{device_name:'desk-dashboard',position_secs:pos,media_type:player.mediaType,media_id:player.id,duration_secs:player.duration?Math.floor(player.duration):null});
}catch(e){}}
function teardownSource(){player.ready=false;const v=pVideo();
if(player.hls){try{player.hls.destroy();}catch(e){}player.hls=null;}
v.removeAttribute('src');try{v.load();}catch(e){}}
async function startTranscodeAt(absStart){const v=pVideo();player.mode='hls';player.offset=absStart;player.retries=0;
pStatus('Preparing stream…');teardownSource();
let info;try{const r=await fetch(`/reel/api/stream/${player.mediaType}/${player.id}/transcode`,
{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({start_secs:absStart})});
if(!r.ok)throw new Error('HTTP '+r.status);info=await r.json();}
catch(e){pStatus('Could not start stream ('+e.message+')');return;}
if(info.start_secs!=null)player.offset=info.start_secs;
const url='/reel'+info.playlist_url;
// Native HLS on Android Chrome/WebView dies on Reel's growing transcode
// playlists (see Reel useHlsSource.ts) -- hls.js/MSE whenever available,
// native only as the no-MSE fallback.
if(window.Hls&&Hls.isSupported()){const hls=new Hls({manifestLoadingTimeOut:60000,fragLoadingTimeOut:60000,maxBufferLength:30});
player.hls=hls;
hls.on(Hls.Events.MANIFEST_PARSED,()=>{pStatus('');tryPlay();});
hls.on(Hls.Events.ERROR,(_e,data)=>{if(!data.fatal)return;
if(data.type===Hls.ErrorTypes.NETWORK_ERROR&&player.retries<4){player.retries++;setTimeout(()=>hls.startLoad(),1000*player.retries);}
else if(data.type===Hls.ErrorTypes.MEDIA_ERROR&&player.retries<4){player.retries++;hls.recoverMediaError();}
else pStatus('Playback failed ('+data.details+')');});
hls.loadSource(url);hls.attachMedia(v);}
else if(v.canPlayType('application/vnd.apple.mpegurl')){v.src=url;pStatus('');tryPlay();}
else pStatus('HLS not supported in this WebView');}
async function startWatch(override,preloadedInfo){const m=override||(watchData&&watchData.item);if(!m)return;
hideHandoff();player.open=true;player.advancing=false;player.mediaType=m.media_type;player.id=m.id;
player.title=m.title+(m.subtitle?' \u00b7 '+m.subtitle:'');player.duration=m.duration_secs||0;
player.lastSaved=-1;player.ready=false;player.nextPreload=null;
player.handoffDeadline=Date.now()+30000;handoffSuppressed=false;
document.getElementById('player').classList.add('open');
document.getElementById('p-title').textContent=player.title;pStatus('Loading…');pokeControls();
if(m.poster_url)pVideo().poster=m.poster_url;else pVideo().removeAttribute('poster');
clearInterval(player.saveTimer);clearInterval(player.tickTimer);
player.saveTimer=setInterval(()=>{if(!pVideo().paused)saveWatch(false);},3000);
player.tickTimer=setInterval(playerTick,500);
let info=preloadedInfo||null;
// Handoff-row creation runs beside the stream-info fetch, not before
// it, so Watch here pays no extra serial latency for the overlay.
const ensureP=ensureDeskHandoff(m);
if(!info){try{const r=await fetch(`/reel/api/stream/${m.media_type}/${m.id}`);
if(r.ok)info=await r.json();}catch(e){}}
await ensureP;paintPlay();
if(handoffActive)handoffPost('/api/handoff/heartbeat',{device_name:'desk-dashboard',
position_secs:Math.max(0,Math.floor(m.position_secs||0)),media_type:m.media_type,media_id:m.id,
duration_secs:m.duration_secs?Math.floor(m.duration_secs):null});
if(info&&info.duration_secs)player.duration=info.duration_secs;
const start=Math.max(0,m.position_secs||0);
if(info&&info.direct_play){player.mode='direct';player.offset=0;teardownSource();const v=pVideo();
v.src=`/reel/api/stream/${m.media_type}/${m.id}/file`;
v.addEventListener('loadedmetadata',function once(){v.removeEventListener('loadedmetadata',once);
if(start>5&&(!player.duration||start<player.duration-10))v.currentTime=start;pStatus('');tryPlay();});}
else await startTranscodeAt(start);
playerTick();}
function togglePlay(){const v=pVideo();pokeControls();
if(v.paused){v.play().catch(()=>{});}else{v.pause();saveWatch(true);}setTimeout(paintPlay,60);}
function seekToAbs(target){if(!player.open)return;target=Math.max(0,player.duration?Math.min(target,player.duration-2):target);
pokeControls();const v=pVideo();
if(player.mode==='direct'){v.currentTime=target;saveWatch(true);return;}
const rel=target-player.offset;let bufferedEnd=0;
try{if(v.buffered.length)bufferedEnd=v.buffered.end(v.buffered.length-1);}catch(e){}
if(rel>=0&&rel<=bufferedEnd+1){v.currentTime=rel;saveWatch(true);}
else{saveWatch(true);startTranscodeAt(target);}}
function seekBy(d){seekToAbs(absPos()+d);}
// Episode ended: save final position (Reel marks >90% watched), then
// auto-advance to the next episode (next in season, then next season)
// and keep playing. Movies and series finales just show Finished.
async function onEnded(){if(!player.open||player.advancing)return;player.advancing=true;paintPlay();
const saveP=saveWatch(true);
if(player.mediaType==='episode'){pStatus('Up next\u2026');pokeControls();
const pre=(player.nextPreload&&player.nextPreload.forId===player.id)?player.nextPreload:null;
try{const d=pre&&pre.item?{item:pre.item}
:await (await fetch('/api/next-episode?id='+encodeURIComponent(player.id))).json();
await saveP;
if(player.open&&d&&d.item){await startWatch(d.item,pre?pre.info:null);return;}}catch(e){}}
await saveP;
player.advancing=false;pStatus('Finished');pokeControls();paintPlay();}
async function stopWatch(){if(!player.open)return;handoffSuppressed=true;await saveWatch(true);
player.ready=false;const v=pVideo();v.pause();teardownSource();
clearInterval(player.saveTimer);clearInterval(player.tickTimer);
player.open=false;document.getElementById('player').classList.remove('open');paintPlay();
watchSig='';pollWatch();load();}
document.addEventListener('DOMContentLoaded',()=>{
const v=pVideo();
v.addEventListener('click',()=>{const hidden=document.getElementById('p-controls').classList.contains('hidden');
pokeControls();if(!hidden)togglePlay();});
v.addEventListener('pause',()=>{paintPlay();pokeControls();
if(player.open&&player.ready)saveWatch(true);});
v.addEventListener('playing',()=>{player.ready=true;paintPlay();});
v.addEventListener('play',()=>{paintPlay();pokeControls();});
paintPlay();
v.addEventListener('ended',()=>{onEnded();});
v.addEventListener('error',()=>{if(player.open&&player.mode==='direct')pStatus('Playback error');});
const seek=document.getElementById('p-seek');
seek.addEventListener('change',()=>seekToAbs(parseFloat(seek.value)));
document.getElementById('player').addEventListener('touchstart',pokeControls,{passive:true});
});
document.addEventListener('visibilitychange',()=>{if(document.hidden)saveWatch(true);});
window.addEventListener('pagehide',()=>{saveWatch(true);});

let returningHandled=false;
let npSig='',npPos=0,npDur=0,npPlaying=false,npAt=0,npEtag='',npKind='music';
const mmss=v=>{if(v==null)return '';v=Math.max(0,Math.floor(v));const h=Math.floor(v/3600);return (h?h+':'+String(Math.floor(v%3600/60)).padStart(2,'0'):Math.floor(v/60))+':'+String(v%60).padStart(2,'0');};
function npTick(){const f=document.getElementById('np-fill'),p=document.getElementById('np-pos');if(!f||!p)return;
let pos=npPos+(npPlaying?(Date.now()-npAt)/1000:0);if(npDur)pos=Math.min(pos,npDur);
f.style.width=(npDur?100*pos/npDur:0)+'%';p.textContent=mmss(pos);}
function npRender(d){const sec=document.getElementById('np-slide');if(!sec||!d)return;
const sig=d.available&&d.playing?[d.playing.kind,d.playing.title,d.playing.artist,d.playing.album,d.playing.artwork_url,d.playing.is_playing].join('|'):(d.available?'none':'unavail');
if(d.playing){npPos=d.playing.position_secs||0;npDur=d.playing.duration_secs||0;npPlaying=!!d.playing.is_playing;npAt=Date.now();npKind=d.playing.kind||'music';}
if(sig!==npSig){npSig=sig;sec.innerHTML=media(d);}
npTick();}
let pollNPBusy=false;
async function pollNP(){if(pollNPBusy)return;pollNPBusy=true;try{const r=await fetch('/api/now-playing',{headers:npEtag?{'If-None-Match':npEtag}:{}});
if(r.status===304){npTick();return;}npEtag=r.headers.get('ETag')||npEtag;npRender(await r.json());}catch(e){}finally{pollNPBusy=false;}}
async function wcmd(c){const lf=npKind==='podcast'||npKind==='audiobook';
if(c==='lf_back'||c==='lf_forward'){npPos=Math.max(0,npPos+(npPlaying?(Date.now()-npAt)/1000:0)+(c==='lf_back'?-15:30));npAt=Date.now();npTick();}
if(c==='play'||c==='pause'||c==='lf_play'||c==='lf_pause'){npPos=npPos+(npPlaying?(Date.now()-npAt)/1000:0);npAt=Date.now();npPlaying=(c==='play'||c==='lf_play');
const b=document.getElementById('np-play');if(b){b.innerHTML=npPlaying?ICO.pause:ICO.play;b.setAttribute('onclick',`wcmd('${lf?(npPlaying?'lf_pause':'lf_play'):(npPlaying?'pause':'play')}')`);}}
try{await fetch('/api/weave/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({command:c})});}catch(e){}
setTimeout(pollNP,350);setTimeout(pollNP,1200);}
async function toggle(id){try{await fetch('/api/ha/toggle',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({entity_id:id})});}catch(e){}
setTimeout(load,600);}
let toastTimer=null;
function showToast(html){const t=document.getElementById('toast');t.innerHTML=html;t.classList.add('show');
clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.classList.remove('show'),6000);}
async function completeTask(btn){const uid=btn.dataset.uid,title=btn.dataset.title;const item=btn.closest('.item');
if(!uid||item.classList.contains('done'))return;btn.disabled=true;item.classList.add('done');
setTimeout(()=>item.classList.add('gone'),480);
window._lastDoneUid=uid;showToast(`<span>Completed \u201c${esc(title)}\u201d</span><button onclick="undoTask(window._lastDoneUid)">Undo</button>`);
try{const r=await fetch('/api/tasks/complete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({uid})});
const d=await r.json().catch(()=>({}));
if(!r.ok)throw new Error(d.error||('HTTP '+r.status));
if(d.next_due){const nd=new Date(d.next_due+'T12:00:00');
showToast(`<span>Done \u201c${esc(title)}\u201d \u00b7 next ${nd.toLocaleDateString([],{weekday:'short',month:'short',day:'numeric'})}</span><button onclick="undoTask(window._lastDoneUid)">Undo</button>`);}}
catch(err){item.classList.remove('done','gone');btn.disabled=false;
showToast(`<span>Could not complete: ${esc(err.message)}</span>`);}}
async function undoTask(uid){document.getElementById('toast').classList.remove('show');
try{await fetch('/api/tasks/reopen',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({uid})});}catch(e){}
load();}
const slide=(cls,kicker,inner)=>`<section class="slide ${cls}"><div class="panel">${inner}</div></section>`;
/* Universal fleet settings: server-persisted, applied live as CSS
   tokens. /api/data carries them every 30s; the sheet POSTs changes. */
let PSET={accent:'#1ed760',glass:.06,radius:16,night_mode:true,auto_return_mins:3};
const ACCENTS=['#1ed760','#38bdf8','#a78bfa','#fbbf24','#f472b6','#60a5fa','#e6e6e6'];
function applySettings(st){if(!st)return;PSET={...PSET,...st};const r=document.documentElement.style;
r.setProperty('--accent',PSET.accent);
r.setProperty('--accent-dim',`color-mix(in srgb, ${PSET.accent} 16%, transparent)`);
r.setProperty('--glass',`rgba(255,255,255,${PSET.glass})`);
r.setProperty('--glass-border',`rgba(255,255,255,${(PSET.glass+.02).toFixed(3)})`);
r.setProperty('--radius-card',PSET.radius+'px');
r.setProperty('--radius-btn',Math.max(0,PSET.radius-4)+'px');
if(PSET.accent!==applySettings._accent){applySettings._accent=PSET.accent;const v='?v='+PSET.accent.slice(1);
const f=document.querySelector('link[rel="icon"][type="image/svg+xml"]');if(f)f.href='/favicon.ico'+v;
const m=document.querySelector('link[rel="manifest"]');if(m)m.href='/manifest.webmanifest'+v;
const p=document.querySelector('link[rel="icon"][type="image/png"]');if(p)p.href='/icons/icon-192.png'+v;}
tick();paintSettings();}
function paintSettings(){const sw=document.getElementById('s-swatches');if(!sw)return;
sw.innerHTML=ACCENTS.map(c=>`<button class="swatch${c===PSET.accent?' sel':''}" style="background:${c}" onclick="setSetting('accent','${c}')" aria-label="Accent ${c}"></button>`).join('')
+`<input type="color" id="s-accent-custom" value="${PSET.accent}" onchange="setSetting('accent',this.value)" aria-label="Custom accent color">`;
document.getElementById('s-glass').value=Math.round(PSET.glass*100);
document.getElementById('s-radius').value=PSET.radius;
document.getElementById('s-night').classList.toggle('on',!!PSET.night_mode);
document.getElementById('s-return').innerHTML=[0,1,3,5,10].map(m=>`<button class="${m===PSET.auto_return_mins?'sel':''}" onclick="setSetting('auto_return_mins',${m})">${m===0?'Off':m+'m'}</button>`).join('');}
let saveTimer=null;
function setSetting(k,v){applySettings({[k]:v});lastTouch=Date.now();
clearTimeout(saveTimer);saveTimer=setTimeout(async()=>{try{const r=await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(PSET)});
if(r.ok)applySettings((await r.json()).settings);}catch(e){}},250);}
document.getElementById('s-glass').addEventListener('input',e=>setSetting('glass',e.target.value/100));
document.getElementById('s-radius').addEventListener('input',e=>setSetting('radius',+e.target.value));
function openSettings(){paintSettings();loadUsers();document.getElementById('settings').classList.add('open');lastTouch=Date.now();}
function closeSettings(){document.getElementById('settings').classList.remove('open');lastTouch=Date.now();}
document.getElementById('settings').addEventListener('click',e=>{if(e.target.id==='settings')closeSettings();});
/* User management: proxies to Weave internal API server-side. */
const FLEET=['weave','reel','practice','beast','platform'];
let USERS=[],newApps=new Set(['weave']),newAdmin=false;
function uMsg(m){document.getElementById('u-msg').textContent=m||'';}
async function loadUsers(){try{const r=await fetch('/api/users');const d=await r.json();
if(!r.ok)throw new Error(d.error||('HTTP '+r.status));USERS=d.users||d;paintUsers();}
catch(e){document.getElementById('u-list').innerHTML='<p class="sub">Users unavailable: '+esc(e.message)+'</p>';}}
function paintUsers(){document.getElementById('u-list').innerHTML=USERS.map(u=>`
<div class="urow"><div class="uhead"><span class="uname">${esc(u.username)}</span>
<span class="adminlab">Admin</span><button class="switch${u.is_admin?' on':''}" onclick="patchUser('${u.id}',{is_admin:${u.is_admin?'false':'true'}})" aria-label="Toggle admin for ${esc(u.username)}"><i></i></button>
<button class="udel" onclick="deleteUser('${u.id}','${esc(u.username)}')">Delete</button></div>
<div class="uchips">${FLEET.map(a=>`<button class="uchip${(u.apps||[]).includes(a)?' on':''}" onclick="toggleApp('${u.id}','${a}')">${a}</button>`).join('')}</div></div>`).join('')
paintNewApps();}
function paintNewApps(){document.getElementById('u-new-apps').innerHTML=
`<button class="uchip${newAdmin?' on':''}" onclick="newAdmin=!newAdmin;paintNewApps()">admin</button>`
+FLEET.map(a=>`<button class="uchip${newApps.has(a)?' on':''}" onclick="newApps.has('${a}')?newApps.delete('${a}'):newApps.add('${a}');paintNewApps()">${a}</button>`).join('');}
async function patchUser(id,body){uMsg('');try{const r=await fetch('/api/users/'+id,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||('HTTP '+r.status));await loadUsers();}
catch(e){uMsg(e.message);}}
function toggleApp(id,app){const u=USERS.find(x=>x.id===id);if(!u)return;
const apps=new Set(u.apps||[]);apps.has(app)?apps.delete(app):apps.add(app);
patchUser(id,{apps:[...apps]});}
async function createUser(){const username=document.getElementById('u-name').value.trim();
const password=document.getElementById('u-pass').value;
if(!username||!password){uMsg('Username and password required');return;}
uMsg('');try{const r=await fetch('/api/users',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({username,password,is_admin:newAdmin,apps:[...newApps]})});
const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||('HTTP '+r.status));
document.getElementById('u-name').value='';document.getElementById('u-pass').value='';
newApps=new Set(['weave']);newAdmin=false;await loadUsers();uMsg('Created '+username);}
catch(e){uMsg(e.message);}}
async function deleteUser(id,name){if(!confirm('Delete user '+name+'? This removes their fleet account.'))return;
uMsg('');try{const r=await fetch('/api/users/'+id,{method:'DELETE'});
const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||('HTTP '+r.status));await loadUsers();}
catch(e){uMsg(e.message);}}
async function load(){if(player.open)return;try{const d=await (await fetch('/api/data')).json();
const keep=idx;const tops=[...deck.querySelectorAll('.list')].map(l=>l.scrollTop);
if(d.theme){const r=document.documentElement.style,t=d.theme;
r.setProperty('--bg',t.bg);r.setProperty('--ink',t.fg);r.setProperty('--mut',t.muted);
r.setProperty('--cyan',t.accent);r.setProperty('--violet',t.accent);r.setProperty('--teal',t.accent);
r.setProperty('--red',t.red);/* accent/glass/radius come from universal settings */}
if(d.settings)applySettings(d.settings.settings||d.settings);
deck.innerHTML=
`<section class="slide cyan"><div class="home-wrap"><div id="date"></div><div class="clock-line"><div id="clock">--:--</div><div id="ampm"></div></div>${weather(d.weather)}${nextEvent(d.calendar)}</div></section>`+
slide('teal','Bedroom',home(d.home))+
`<section class="slide cyan" id="np-slide">${media(d.weave)}</section>`+
`<section class="slide violet" id="watch-slide">${watchCard(watchData)}</section>`+
slide('violet','Up next \u00b7 Nextcloud',calendar(d.calendar))+
slide('amber','Tasks',tasks(d.tasks))+
slide('violet','Server',server(d.server));
total=deck.children.length;
document.getElementById('dots').innerHTML=Array.from({length:total},()=>'<span class="dot"></span>').join('');
tick();npSig='';npRender(d.weave);deck.querySelectorAll('.list').forEach((l,i)=>{if(tops[i])l.scrollTop=tops[i];});deck.scrollLeft=keep*deck.clientWidth;idx=keep;paintDots();const hh=parseInt(location.hash.slice(1));if(!isNaN(hh)&&hh>=0&&hh<total){idx=hh;deck.scrollLeft=idx*deck.clientWidth;paintDots();}

}catch(e){deck.innerHTML='<section class="slide"><div class="big">Error</div><p class="mut">'+esc(e.message)+'</p></section>';}}

// native nested scrolling: browser direction-locks list (pan-y) vs deck (pan-x)
load();pollWatch();pollNP();setInterval(load,30000);setInterval(pollNP,1000);setInterval(npTick,500);setInterval(pollWatch,800);
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, content_type, code=200, headers=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if b:
            self.wfile.write(b)


    def _reel_proxy(self, method, body=None):
        """Stream an allowlisted Reel path through, adding the internal
        secret server-side. Range/If-Range pass through for direct-play
        seeking; HLS segment names in the playlist are bare, so they
        resolve relative to /reel/... and come back through here."""
        parsed = urllib.parse.urlsplit(self.path)
        reel_path = parsed.path[len("/reel"):]
        if not REEL_SECRET:
            return self._send('{"error":"reel not configured"}',
                              "application/json", 503)
        if not _REEL_PROXY_OK.match(reel_path):
            return self._send('{"error":"not found"}', "application/json", 404)
        target = urllib.parse.urlsplit(REEL_URL)
        headers = {"x-internal-secret": REEL_SECRET,
                   "User-Agent": "desk-dashboard/1.0"}
        for name in ("Range", "If-Range", "Accept"):
            if self.headers.get(name):
                headers[name] = self.headers[name]
        if body is not None:
            headers["Content-Type"] = self.headers.get(
                "Content-Type", "application/json")
            headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection(
            target.hostname, target.port or 80, timeout=60)
        try:
            path = reel_path + (("?" + parsed.query) if parsed.query else "")
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status)
            for name in ("Content-Type", "Content-Length", "Content-Range",
                         "Accept-Ranges"):
                value = resp.getheader(name)
                if value:
                    self.send_header(name, value)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if method != "HEAD":
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # kiosk seeked/stopped mid-stream; nothing to report
        except Exception as e:
            try:
                return self._send(
                    json.dumps({"error": f"Reel unreachable ({type(e).__name__})"}),
                    "application/json", 502)
            except Exception:
                pass
        finally:
            conn.close()

    def _weave_cover(self, item_id):
        """Proxy long-form cover art from Weave with the internal secret
        added server-side (local covers need auth the S22 must not hold;
        remote covers are linked directly and never come through here)."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", item_id or ""):
            return self._send('{"error":"bad id"}', "application/json", 400)
        if not WEAVE_SECRET:
            return self._send('{"error":"Weave control not configured"}',
                              "application/json", 503)
        req = urllib.request.Request(
            f"{WEAVE_URL}/api/books/cover/internal/{item_id}")
        req.add_header("User-Agent", "desk-dashboard/1.0")
        req.add_header("x-internal-secret", WEAVE_SECRET)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                body = resp.read()
                ctype = resp.headers.get_content_type() or "image/jpeg"
        except urllib.error.HTTPError as e:
            return self._send(json.dumps({"error": f"Weave cover HTTP {e.code}"}),
                              "application/json", 502)
        except Exception as e:
            return self._send(
                json.dumps({"error": f"Weave unreachable ({type(e).__name__})"}),
                "application/json", 502)
        return self._send(body, ctype)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(PAGE, "text/html; charset=utf-8")
        if self.path.startswith("/api/weave/cover/"):
            return self._weave_cover(self.path.rsplit("/", 1)[-1])
        if self.path.split("?")[0] == "/api/now-playing":
            data = fetch_weave()
            etag = now_playing_etag(data)
            if self.headers.get("If-None-Match") == etag:
                return self._send(b"", "application/json", 304, {"ETag": etag})
            return self._send(json.dumps(data), "application/json",
                              headers={"ETag": etag})
        if self.path.split("?")[0] == "/api/watching":
            return self._send(json.dumps(get_watching()), "application/json")
        if self.path.split("?")[0] == "/api/next-episode":
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            return self._send(json.dumps(
                get_next_episode((qs.get("id") or [""])[0])),
                "application/json")
        if self.path.split("?")[0] == "/favicon.ico":
            return self._send(favicon_bytes(), "image/svg+xml",
                              headers={"Cache-Control": "no-cache"})
        if self.path.split("?")[0] == "/manifest.webmanifest":
            return self._send(manifest_bytes(), "application/manifest+json",
                              headers={"Cache-Control": "no-cache"})
        if self.path.split("?")[0] in ("/icons/icon-192.png", "/icons/icon-512.png"):
            size = 512 if "512" in self.path else 192
            return self._send(icon_png(size), "image/png",
                              headers={"Cache-Control": "no-cache"})
        if self.path == "/vendor/hls.min.js":
            try:
                with open(HLS_JS, "rb") as f:
                    return self._send(f.read(), "application/javascript")
            except OSError:
                return self._send('{"error":"hls.js not vendored"}',
                                  "application/json", 404)
        if self.path.startswith("/reel/"):
            return self._reel_proxy("GET")
        if self.path == "/api/users":
            code, obj = weave_users("GET")
            return self._send(json.dumps(obj), "application/json", code)
        if self.path == "/api/settings":
            return self._send(json.dumps(settings_payload()),
                              "application/json",
                              headers={"Access-Control-Allow-Origin": "*"})
        if self.path == "/healthz":
            return self._send('{"ok":true}', "application/json")
        if self.path == "/api/data":
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = {k: pool.submit(fn) for k, fn in (
                    ("weather", get_weather), ("calendar", get_calendar),
                    ("home", get_home), ("server", get_server),
                    ("jobs", get_jobs), ("weave", get_weave), ("theme", get_theme), ("tasks", get_tasks))}
                data = {k: f.result() for k, f in futs.items()}
            data["settings"] = settings_payload()
            data["generated_at"] = datetime.now(LOCAL_TZ).isoformat()
            return self._send(json.dumps(data), "application/json")
        return self._send('{"error":"not found"}', "application/json", 404)

    def _user_id_path(self):
        m = re.fullmatch(r"/api/users/([A-Za-z0-9-]+)", self.path)
        return m.group(1) if m else None

    def do_PATCH(self):
        uid = self._user_id_path()
        if not uid:
            return self._send('{"error":"not found"}', "application/json", 404)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            payload = {}
        code, obj = weave_users("PATCH", f"/api/internal/users/{uid}", payload)
        return self._send(json.dumps(obj), "application/json", code)

    def do_DELETE(self):
        uid = self._user_id_path()
        if not uid:
            return self._send('{"error":"not found"}', "application/json", 404)
        code, obj = weave_users("DELETE", f"/api/internal/users/{uid}")
        return self._send(json.dumps(obj), "application/json", code)

    def do_HEAD(self):
        if self.path.startswith("/reel/"):
            return self._reel_proxy("HEAD")
        return self._send(b"", "application/json", 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if self.path.startswith("/reel/"):
            return self._reel_proxy("POST", self.rfile.read(length) if length else b"")
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            payload = {}
        if self.path == "/api/weave/command":
            code, obj = weave_command(payload.get("command", ""))
            return self._send(json.dumps(obj), "application/json", code)
        if self.path == "/api/tasks/complete":
            code, obj = set_task_completed(payload.get("uid", ""), True)
            return self._send(json.dumps(obj), "application/json", code)
        if self.path == "/api/tasks/reopen":
            code, obj = set_task_completed(payload.get("uid", ""), False)
            return self._send(json.dumps(obj), "application/json", code)
        if self.path == "/api/users":
            code, obj = weave_users("POST", payload=payload)
            return self._send(json.dumps(obj), "application/json", code)
        if self.path == "/api/settings":
            try:
                return self._send(json.dumps(
                    {"app": "platform", "settings": save_settings(payload)}),
                    "application/json")
            except OSError as e:
                return self._send(json.dumps(
                    {"error": f"settings not saved ({type(e).__name__})"}),
                    "application/json", 500)
        if self.path == "/api/ha/toggle":
            code, obj = ha_toggle(payload.get("entity_id", ""))
            return self._send(json.dumps(obj), "application/json", code)
        return self._send('{"error":"not found"}', "application/json", 404)


if __name__ == "__main__":
    ThreadingHTTPServer((os.environ.get("BIND", "0.0.0.0"), PORT), Handler).serve_forever()
