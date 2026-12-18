#!/usr/bin/env python3
"""Desk dashboard for Riley's S22 Ultra kiosk.

Tailnet-only (compose binds 100.124.77.118:8104). That binding is the auth
boundary: anyone who can reach this port can view the page and use the
light/heater toggles. No credentials are ever sent to the client; all data
sources are fetched server-side. Sections whose source is unreachable or
unconfigured report available=false with a reason -- never invented data.
"""
import base64
import http.client
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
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
            if s["entity_id"].startswith("light."):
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
        media = []
        for s in states:
            if s["entity_id"].startswith("media_player."):
                a = s["attributes"]
                media.append({
                    "entity_id": s["entity_id"],
                    "name": a.get("friendly_name", s["entity_id"]),
                    "state": s["state"],
                    "title": a.get("media_title"),
                    "artist": a.get("media_artist"),
                    "app": a.get("app_name")})
        return {"available": True, "lights": lights, "climate": climate,
                "heater_switch": ({"entity_id": "switch.heater_plug",
                                   "state": heater["state"]} if heater else None),
                "people": people, "occupancy": occupancy, "media": media}
    return cached("home", 15, fetch)


TOGGLE_RE = re.compile(r"^(light\.[a-z0-9_]+|switch\.heater_plug)$")


def ha_toggle(entity_id):
    if not TOGGLE_RE.match(entity_id or ""):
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
def _dav(method, url, body):
    req = urllib.request.Request(url, data=body.encode(), method=method)
    token = base64.b64encode(f"{NC_USER}:{NC_PASS}".encode()).decode()
    req.add_header("Authorization", f"Basic {token}")
    req.add_header("Content-Type", "application/xml")
    req.add_header("Depth", "1")
    req.add_header("User-Agent", "desk-dashboard/1.0")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read().decode("utf-8", "replace")


def _parse_ics(text, cal_name):
    text = re.sub(r"\r?\n[ \t]", "", text)  # unfold
    events = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        props = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            props[key.strip().upper()] = value.strip()
        raw_start = next((v for k, v in props.items() if k.startswith("DTSTART")), None)
        if not raw_start:
            continue
        title = props.get("SUMMARY", "(untitled)").replace("\\,", ",").replace("\\n", " ")
        all_day = bool(re.fullmatch(r"\d{8}", raw_start))
        try:
            if all_day:
                start = datetime.strptime(raw_start, "%Y%m%d").replace(tzinfo=LOCAL_TZ)
            elif raw_start.endswith("Z"):
                start = datetime.strptime(raw_start, "%Y%m%dT%H%M%SZ").replace(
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


# ---------------------------------------------------------------------- page
PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Desk Dashboard</title>
<style>
:root{--bg:#070b14;--card:rgba(20,30,52,.72);--line:rgba(148,184,255,.18);--ink:#f5f8fc;--mut:#93a1b8;--cyan:#38bdf8;--violet:#a78bfa;--teal:#2dd4bf;--amber:#fbbf24;--red:#f87171}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(900px 500px at 15% 0%,rgba(56,189,248,.22),transparent 60%),radial-gradient(800px 500px at 90% 100%,rgba(167,139,250,.20),transparent 60%),var(--bg);color:var(--ink);font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif;min-height:100vh;padding:26px}
#shift{transition:transform 2s ease}
header{display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:20px;gap:16px}
#clock{font-size:clamp(64px,11vw,128px);font-weight:800;letter-spacing:-.04em;line-height:.95}
#date{color:var(--mut);font-size:clamp(18px,2.4vw,28px);margin-top:8px}
.badge{border:1px solid var(--line);border-radius:999px;padding:8px 14px;color:var(--cyan);font-weight:650;background:rgba(56,189,248,.08);white-space:nowrap}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:24px;padding:22px;backdrop-filter:blur(14px);min-height:170px}
.card h2{margin:0 0 14px;font-size:15px;letter-spacing:.14em;text-transform:uppercase}
.cyan h2{color:var(--cyan)}.violet h2{color:var(--violet)}.teal h2{color:var(--teal)}.amber h2{color:var(--amber)}
.big{font-size:42px;font-weight:750;letter-spacing:-.02em}.mut{color:var(--mut);line-height:1.5}
.row{display:flex;justify-content:space-between;align-items:center;gap:16px;padding:10px 0;border-top:1px solid rgba(148,184,255,.12);font-size:18px}
.row:first-of-type{border-top:0}
.pill{border-radius:999px;padding:5px 12px;background:rgba(45,212,191,.14);color:var(--teal);font-weight:650;white-space:nowrap}
.pill.off{background:rgba(148,163,184,.14);color:var(--mut)}
.pill.warn{background:rgba(251,191,36,.14);color:var(--amber)}
.span4{grid-column:span 4}.span8{grid-column:span 8}.span6{grid-column:span 6}
button.toggle{min-height:56px;min-width:96px;border-radius:16px;border:1px solid var(--line);background:rgba(56,189,248,.10);color:var(--ink);font-size:17px;font-weight:700;padding:10px 18px;cursor:pointer}
button.toggle.on{background:rgba(45,212,191,.22);color:var(--teal);border-color:rgba(45,212,191,.5)}
button.toggle:disabled{opacity:.35;cursor:default}
.bar{height:10px;border-radius:999px;background:rgba(148,184,255,.15);overflow:hidden;margin:6px 0 12px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--cyan),var(--violet))}
.unavail{color:var(--amber);font-size:19px;line-height:1.5}
footer{color:var(--mut);margin-top:18px;font-size:14px}
@media(max-width:900px){.span4,.span8,.span6{grid-column:span 12}body{padding:18px}}
body.night{filter:brightness(.5) sepia(.7) hue-rotate(-38deg) saturate(1.5)}
</style></head><body><div id="shift">
<header><div><div id="clock">--:--</div><div id="date"></div></div>
<div class="badge">S22 Ultra · desk mode</div></header>
<main class="grid" id="grid"><section class="card span12"><p class="mut">Loading live data…</p></section></main>
<footer id="foot">Tailnet only · refreshes every 30s · pixel-shift each minute · red night mode 8 PM–5 AM</footer>
</div>
<script>
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function tick(){const n=new Date();
document.getElementById('clock').textContent=n.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}).replace(/\s?[AP]M/i,'');
document.getElementById('date').textContent=n.toLocaleDateString([],{weekday:'long',month:'long',day:'numeric'});
const h=n.getHours();document.body.classList.toggle('night',h>=20||h<5);}
tick();setInterval(tick,1000);
let s=0;setInterval(()=>{s=(s+1)%4;const x=[0,2,0,-2][s],y=[0,0,2,0][s];
document.getElementById('shift').style.transform=`translate(${x}px,${y}px)`;},60000);
const unavail=d=>`<p class="unavail">Unavailable</p><p class="mut">${esc(d.reason||'')}</p>`;
const row=(a,b)=>`<div class="row"><span>${a}</span><span>${b}</span></div>`;
function weather(d){if(!d.available)return unavail(d);
return `<div class="big">${d.temp_f}°F</div><p class="mut">${esc(d.condition)} · feels ${d.feels_f}° · ${esc(d.place)}</p>`+
row('Today',`<span class="pill">${d.hi_f}° / ${d.lo_f}°</span>`)+
row('Tomorrow',`<span class="mut">${esc(d.tomorrow)} ${d.tomorrow_hi_f}° / ${d.tomorrow_lo_f}°</span>`)+
row('Humidity · wind',`<span class="mut">${d.humidity}% · ${d.wind_mph} mph</span>`);}
function calendar(d){if(!d.available)return unavail(d);
if(!d.events.length)return `<p class="mut">Nothing in the next 14 days.</p>`;
return d.events.map(e=>{const t=new Date(e.start);
const when=e.all_day?t.toLocaleDateString([],{weekday:'short',month:'short',day:'numeric'})+' · all day'
:t.toLocaleDateString([],{weekday:'short',month:'short',day:'numeric'})+' · '+t.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
return row(esc(e.title),`<span class="pill">${esc(when)}</span>`)+
`<div class="mut" style="font-size:14px;margin-top:-6px">${esc(e.calendar)}</div>`;}).join('');}
function toggleBtn(e){const dis=e.state==='unavailable'?'disabled':'';
return `<button class="toggle ${e.state==='on'?'on':''}" ${dis} onclick="toggle('${esc(e.entity_id)}')">${esc(e.state)}</button>`;}
function home(d){if(!d.available)return unavail(d);let h='';
if(d.climate){const c=d.climate;
h+=row(`Heater · ${esc(c.current_f??'—')}°F now`,`<span class="pill ${c.action==='heating'?'warn':'off'}">${esc(c.state)} → ${esc(c.target_f??'—')}° · ${esc(c.action||'')}</span>`);}
if(d.heater_switch)h+=row('Heater plug',toggleBtn(d.heater_switch));
const people=d.people.map(p=>`${esc(p.name)}: ${esc(p.state.replace('_',' '))}`).join(' · ');
h+=row('Presence',`<span class="mut">${people||'—'}${d.occupancy?` · living room ${esc(d.occupancy)}`:''}</span>`);
h+=d.lights.map(l=>row(esc(l.name),toggleBtn(l))).join('');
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
function media(d){if(!d.available)return unavail(d);
const playing=d.media.filter(m=>m.state==='playing'||m.state==='paused');
if(!playing.length)return `<div class="big" style="font-size:30px">Nothing playing</div><p class="mut">${d.media.map(m=>esc(m.name)+': '+esc(m.state)).join(' · ')||'No media players in Home Assistant.'}</p>`;
return playing.map(m=>`<div class="big" style="font-size:30px">${esc(m.title||m.app||m.name)}</div><p class="mut">${esc([m.artist,m.app,m.state].filter(Boolean).join(' · '))}</p>`).join('');}
function jobs(d){if(!d.available)return unavail(d);
let h=`<div class="big">${d.submitted} submitted</div><p class="mut">${d.tracked} tracked</p>`;
h+=Object.entries(d.statuses).map(([k,v])=>row(esc(k),`<span class="pill">${v}</span>`)).join('');
h+=d.recent.map(r=>row(esc(r.company),`<span class="mut">${esc(r.date)}</span>`)).join('');
return h;}
async function toggle(id){try{await fetch('/api/ha/toggle',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({entity_id:id})});}catch(e){}
setTimeout(load,600);}
async function load(){try{const d=await (await fetch('/api/data')).json();
document.getElementById('grid').innerHTML=
`<section class="card cyan span4"><h2>Weather</h2>${weather(d.weather)}</section>`+
`<section class="card violet span8"><h2>Up next · Nextcloud</h2>${calendar(d.calendar)}</section>`+
`<section class="card teal span6"><h2>Home</h2>${home(d.home)}</section>`+
`<section class="card amber span6"><h2>Server</h2>${server(d.server)}</section>`+
`<section class="card cyan span6"><h2>Now playing</h2>${media(d.home)}</section>`+
`<section class="card violet span6"><h2>Job hunt</h2>${jobs(d.jobs)}</section>`;
document.getElementById('foot').textContent='Updated '+new Date(d.generated_at).toLocaleTimeString([],{hour:'numeric',minute:'2-digit',second:'2-digit'})+' · tailnet only · pixel-shift each minute · red night mode 8 PM–5 AM';
}catch(e){document.getElementById('foot').textContent='Dashboard API unreachable — retrying…';}}
load();setInterval(load,30000);
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, content_type, code=200):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(PAGE, "text/html; charset=utf-8")
        if self.path == "/healthz":
            return self._send('{"ok":true}', "application/json")
        if self.path == "/api/data":
            with ThreadPoolExecutor(max_workers=5) as pool:
                futs = {k: pool.submit(fn) for k, fn in (
                    ("weather", get_weather), ("calendar", get_calendar),
                    ("home", get_home), ("server", get_server),
                    ("jobs", get_jobs))}
                data = {k: f.result() for k, f in futs.items()}
            data["generated_at"] = datetime.now(LOCAL_TZ).isoformat()
            return self._send(json.dumps(data), "application/json")
        return self._send('{"error":"not found"}', "application/json", 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            payload = {}
        if self.path == "/api/ha/toggle":
            code, obj = ha_toggle(payload.get("entity_id", ""))
            return self._send(json.dumps(obj), "application/json", code)
        return self._send('{"error":"not found"}', "application/json", 404)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
