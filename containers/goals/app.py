#!/usr/bin/env python3
"""Goals tracker, fleet app. Python stdlib only.

Serves a single-page frontend plus a JSON API. Login is verified
against Weave's /api/auth/verify (per-app access for "goals"); we then
issue our own HMAC-signed session cookie. State is per-user in
$GOALS_DATA: rileyboughner keeps state.json, everyone else (including
admin, a separate account -- no aliasing, Riley 2026-12-18) gets
state-<username>.json (admin -> state-admin.json, empty/default). Platform accent/glass/radius
come from the shared settings.json, read per request.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie

DATA_DIR = os.environ.get("GOALS_DATA", "/data")
PORT = int(os.environ.get("GOALS_PORT", "8101"))
BIND = os.environ.get("GOALS_BIND", "127.0.0.1")
WEAVE_URL = os.environ.get("GOALS_WEAVE_URL", "http://127.0.0.1:4545").rstrip("/")
PLATFORM_SETTINGS_FILE = os.environ.get(
    "GOALS_PLATFORM_SETTINGS", "/app/platform-settings/settings.json")
PLATFORM_SETTINGS_DEFAULTS = {
    "accent": "#e6e6e6", "glass": 0.13, "radius": 4,
    "night_mode": True, "auto_return_mins": 3,
}
PRIMARY_USER = "rileyboughner"  # only this account uses state.json
SECRET_PATH = os.path.join(DATA_DIR, "session_secret")
LOCK = threading.Lock()
SESSION_DAYS = 30

NT_BOOKS = [
    ("Matthew", 28, "2027-01"), ("Mark", 16, "2027-02"), ("Luke", 24, "2027-03"),
    ("John", 21, "2027-04"), ("Acts", 28, "2027-05"), ("Romans", 16, "2027-06"),
    ("1 Corinthians", 16, "2027-07"), ("2 Corinthians", 13, "2027-08"),
    ("Galatians", 6, "2027-09"), ("Ephesians", 6, "2027-10"),
    ("Philippians", 4, "2027-11"), ("Colossians", 4, "2027-12"),
    ("1 Thessalonians", 5, "2028-01"), ("2 Thessalonians", 3, "2028-02"),
    ("1 Timothy", 6, "2028-03"), ("2 Timothy", 4, "2028-04"),
    ("Titus", 3, "2028-05"), ("Philemon", 1, "2028-05"),
    ("Hebrews", 13, "2028-06"), ("James", 5, "2028-07"),
    ("1 Peter", 5, "2028-08"), ("2 Peter", 3, "2028-09"), ("Jude", 1, "2028-09"),
    ("1 John", 5, "2028-10"), ("2 John", 1, "2028-11"), ("3 John", 1, "2028-11"),
    ("Revelation", 22, "2028-12"),
]


def platform_settings():
    out = dict(PLATFORM_SETTINGS_DEFAULTS)
    try:
        with open(PLATFORM_SETTINGS_FILE) as f:
            raw = json.load(f)
    except Exception:
        return out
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



def _on_accent(accent):
    r, g, b = (int(accent[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lin = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    lum = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    return "#000" if lum > 0.179 else "#fff"

def platform_settings_payload():
    st = platform_settings()
    return {"app": "platform", "settings": st, "tokens": {
        "--accent": st["accent"],
        "--accent-dim": f"color-mix(in srgb, {st['accent']} 16%, transparent)",
        "--on-accent": _on_accent(st["accent"]),
        "--accent-ink": _on_accent(st["accent"]),
        "--glass": f"rgba(255,255,255,{st['glass']})",
        "--glass-hover": f"rgba(255,255,255,{round(st['glass'] + 0.04, 3)})",
        "--glass-strong": f"rgba(255,255,255,{round(st['glass'] + 0.04, 3)})",
        "--border": "rgba(255,255,255,.08)",
        "--glass-border": "rgba(255,255,255,.08)",
        "--radius-card": f"{st['radius']}px",
        "--radius-btn": f"{st['radius']}px",
        "--radius": f"{st['radius']}px",
        "--radius-sm": f"{st['radius']}px",
        "--radius-pill": "999px",
    }}


def favicon_bytes():
    accent = platform_settings()["accent"]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            f'<rect width="64" height="64" rx="14" fill="#18181a"/>'
            f'<circle cx="32" cy="32" r="17" fill="none" stroke="{accent}" stroke-width="6"/>'
            f'<circle cx="32" cy="32" r="6" fill="{accent}"/></svg>').encode()


def manifest_bytes():
    accent = platform_settings()["accent"]
    return json.dumps({
        "id": "/", "name": "Goals", "short_name": "Goals",
        "start_url": "/", "scope": "/", "display": "standalone",
        "theme_color": "#121212", "background_color": "#121212",
        "icons": [{"src": "/favicon.ico?v=" + accent[1:], "sizes": "any",
                   "type": "image/svg+xml", "purpose": "any"}],
    }).encode()


def ms(*texts):
    return [{"text": t, "done": False} for t in texts]


def seed_state():
    return {
        "goals": [
            {
                "id": "job",
                "title": "Platform / DevSecOps job before graduation",
                "deadline": "May 2027",
                "status": "Search prep starts over winter break; December applications are the priority.",
                "milestones": ms(
                    "Resume tailored to platform/DevSecOps",
                    "Target company list built",
                    "December applications sent (P&G, Amazon, JPMorganChase, defense)",
                    "Co-op manager outreach",
                    "UC career fair Feb 9-11, 2027",
                    "First interview",
                    "Offer signed",
                ),
                "notes": [],
            },
            {
                "id": "fitness",
                "title": "10-mile run, backflip, and splits",
                "deadline": "Spring 2027",
                "status": "Longest run under 3 miles; Beast 10K challenge runs through late December.",
                "milestones": ms(
                    "4-mile long run",
                    "6-mile long run",
                    "8-mile long run",
                    "10-mile run",
                    "Front splits",
                    "Trampoline backflip",
                    "Floor backflip",
                ),
                "notes": [],
            },
            {
                "id": "nt",
                "title": "Read through the New Testament in 2 years",
                "deadline": "December 2028",
                "status": "Starts January 2027 with Matthew.",
                "milestones": [],
                "notes": [],
            },
            {
                "id": "break",
                "title": "Winter break projects",
                "deadline": "January 2027",
                "status": "Two builds planned for winter break.",
                "milestones": ms(
                    "Instrument practice tracker app built",
                    "AI job-applier agent built",
                ),
                "notes": [],
            },
            {
                "id": "reel",
                "title": "Reel (Jellyfin clone)",
                "deadline": "",
                "status": "Live at reel.rileyboughner.dev; phone playback retest still owed.",
                "milestones": ms(
                    "Phone playback verified",
                    "Gitea repo created and pushed",
                    "Reel becomes daily driver over Jellyfin",
                ),
                "notes": [],
            },
        ],
        "nt": {
            "books": [
                {"name": n, "chapters": c, "month": m, "done": False}
                for (n, c, m) in NT_BOOKS
            ]
        },
        "runs": [],
        "pipeline": {"applications": 0, "screens": 0, "interviews": 0, "offers": 0},
        "applications": [],
    }


def state_path(user):
    u = str(user or "").strip().lower()
    if u == PRIMARY_USER:
        return os.path.join(DATA_DIR, "state.json")
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", u)
    return os.path.join(DATA_DIR, f"state-{safe}.json")


def load_state(user):
    path = state_path(user)
    if not os.path.exists(path):
        st = seed_state() if str(user or '').strip().lower() == PRIMARY_USER else {
            "goals": [],
            "nt": {"books": [
                {"name": n, "chapters": c, "month": m, "done": False}
                for (n, c, m) in NT_BOOKS]},
            "runs": [],
            "pipeline": {"applications": 0, "screens": 0, "interviews": 0, "offers": 0},
            "applications": [],
        }
        save_state(user, st)
        return st
    with open(path) as f:
        return json.load(f)


def save_state(user, st):
    path = state_path(user)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, path)


def session_secret():
    try:
        with open(SECRET_PATH) as f:
            s = f.read().strip()
        if s:
            return s
    except OSError:
        pass
    s = secrets.token_hex(32)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(SECRET_PATH, "w") as f:
        f.write(s)
    os.chmod(SECRET_PATH, 0o600)
    return s


def make_session(user):
    u = base64.urlsafe_b64encode(user.encode()).decode().rstrip("=")
    payload = f"{u}.{int(time.time()) + SESSION_DAYS * 86400}"
    sig = hmac.new(session_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + sig


def check_session(value):
    if not value or value.count(".") != 2:
        return None
    u, exp, sig = value.split(".")
    good = hmac.new(session_secret().encode(), f"{u}.{exp}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good):
        return None
    try:
        if int(exp) < time.time():
            return None
        return base64.urlsafe_b64decode(u + "=" * (-len(u) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return None


def weave_verify(username, password):
    """Identity dict if Weave grants Goals access, else None.
    Raises RuntimeError if Weave can't be reached."""
    req = urllib.request.Request(
        WEAVE_URL + "/api/auth/verify",
        data=json.dumps({"username": username, "password": password, "app": "goals"}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            body = json.loads(r.read() or b"{}")
            if not isinstance(body, dict):
                return None
            apps = body.get("apps")
            if isinstance(apps, list) and "goals" not in apps and not body.get("is_admin"):
                return None
            return {"username": body.get("username") or username,
                    "is_admin": bool(body.get("is_admin"))}
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403, 404, 422):
            return None
        raise RuntimeError("login service error")
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        raise RuntimeError("login service unreachable")

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#121212">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Goals">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/favicon.ico" type="image/svg+xml">
<title>Goals</title>
<style>
:root{color-scheme:dark;--bg:#121212;--surface:#18181a;--glass:rgba(255,255,255,.13);--glass-hover:rgba(255,255,255,.17);--border:rgba(255,255,255,.08);--border-strong:rgba(255,255,255,.16);--text:#fff;--muted:#a7a7a7;--accent:#e6e6e6;--accent-dim:color-mix(in srgb,#e6e6e6 16%,transparent);--on-accent:#000;--accent-ink:#000;--warn:#ffb454;--radius-card:4px;--radius-btn:4px;--radius-pill:999px}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Ubuntu,sans-serif;font-size:15px;line-height:1.45}
header.topbar{position:fixed;top:0;left:0;right:0;z-index:30;height:calc(56px + env(safe-area-inset-top));padding:env(safe-area-inset-top) 1.5rem 0;background:rgba(24,24,26,.88);backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);border-bottom:1px solid var(--border);display:flex;align-items:center;gap:1.5rem}
.brand{color:var(--text);text-decoration:none;font-size:1.15rem;font-weight:600;flex:none}
.topbar nav{display:flex;align-items:center;gap:1.25rem}
.topbar nav a{position:relative;color:var(--muted);text-decoration:none;font-size:.95rem;font-weight:500;padding:.375rem .25rem;border-radius:var(--radius-btn)}
.topbar nav a:hover{color:var(--text);background:var(--glass-hover)}
.topbar nav a::after{content:"";position:absolute;left:.25rem;right:.25rem;bottom:-.375rem;height:2px;border-radius:var(--radius-pill);background:transparent}
.topbar nav a:hover::after{background:var(--border-strong)}
.topbar nav a.on{color:var(--text)}
.topbar nav a.on::after{background:var(--accent)}
.profile{margin-left:auto;position:relative;flex:none}
.profile>button{width:40px;height:40px;border-radius:var(--radius-btn);background:var(--glass);border:2px solid var(--border-strong);color:var(--text);font-size:15px;font-weight:700;cursor:pointer;padding:0;min-height:0}
.profile>button:hover{background:var(--glass-hover)}
.pmenu{position:absolute;right:0;top:calc(100% + 8px);min-width:180px;background:linear-gradient(var(--glass),var(--glass)),var(--surface);backdrop-filter:blur(16px) saturate(140%);border:1px solid var(--border);border-radius:var(--radius-card);padding:8px;box-shadow:0 16px 40px rgba(0,0,0,.5)}
.pmenu .who{padding:8px 10px;color:var(--muted);font-size:13px;border-bottom:1px solid var(--border);margin-bottom:6px}
.pmenu button{width:100%;text-align:left;background:none;border:0;color:var(--text);padding:10px;border-radius:var(--radius-btn);font-size:14px;cursor:pointer;min-height:44px}
.pmenu button:hover{background:var(--glass-hover)}
main{max-width:760px;margin:0 auto;padding:calc(56px + env(safe-area-inset-top) + 24px) 16px 24px}
section{margin-bottom:28px;scroll-margin-top:calc(56px + env(safe-area-inset-top) + 16px)}
h2{font-size:1.5rem;font-weight:700;margin:0 0 12px}
.card{background:var(--glass);backdrop-filter:blur(16px) saturate(140%);border:1px solid var(--border);border-radius:var(--radius-card);padding:16px;margin-bottom:12px}
.gtitle{font-size:17px;font-weight:600;margin:0}
.deadline{color:var(--warn);font-size:13px;font-weight:600}
.status{color:var(--muted);font-size:14px;margin:6px 0 10px}
.bar{height:10px;background:var(--glass);border-radius:var(--radius-pill);overflow:hidden;margin:8px 0 4px}
.bar>div{height:100%;background:var(--accent);border-radius:var(--radius-pill);transition:width .3s}
.pct{font-size:13px;color:var(--muted)}
.ms{list-style:none;margin:10px 0 0;padding:0}
.ms li{display:flex;align-items:center;gap:10px;padding:9px 4px;border-top:1px solid var(--border);cursor:pointer;min-height:44px}
.box{width:22px;height:22px;border:2px solid var(--border-strong);border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700;color:var(--accent-ink);transition:background .15s,border-color .15s}
.ms li:hover .box,.book:hover .box{background:var(--accent-dim);border-color:var(--accent)}
.ms li.done .box,.book.done .box{background:var(--accent);border-color:var(--accent)}
.ms li.done .mt{color:var(--muted);text-decoration:line-through}
.addrow{display:flex;gap:8px;margin-top:10px}
input[type=text],input[type=password],input[type=number],input[type=date]{background:var(--glass);backdrop-filter:blur(16px) saturate(140%);border:1px solid var(--border);color:var(--text);border-radius:var(--radius-btn);padding:.5rem .75rem;font-size:.9rem;min-height:44px;flex:1;min-width:0;font-family:inherit}
input:focus{outline:2px solid var(--accent);outline-offset:-1px}
button{background:var(--accent);color:var(--accent-ink);border:0;border-radius:var(--radius-btn);padding:.5rem .75rem;font-size:.9rem;font-weight:600;cursor:pointer;min-height:44px;font-family:inherit}
button:hover{filter:brightness(1.08)}
button.ghost{background:var(--glass);color:var(--text);border:1px solid var(--border)}
button.ghost:hover{background:var(--glass-hover);filter:none}
button:active{transform:scale(.98)}
.note{border-top:1px solid var(--border);padding:8px 4px;font-size:14px}
.note .d{color:var(--muted);font-size:12px}
.month{margin-bottom:14px}
.month h3{font-size:14px;color:var(--muted);margin:0 0 6px;text-transform:uppercase;letter-spacing:.05em}
.month.current h3{color:var(--accent)}
.month.current .card{border-color:var(--accent)}
.book{display:flex;align-items:center;gap:10px;padding:9px 4px;border-top:1px solid var(--border);cursor:pointer;min-height:44px}
.book:first-child{border-top:0}
.book.done .bn{color:var(--muted);text-decoration:line-through}
.ch{margin-left:auto;color:var(--muted);font-size:13px}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.stat{background:var(--glass);backdrop-filter:blur(16px) saturate(140%);border:1px solid var(--border);border-radius:var(--radius-card);padding:12px 16px;flex:1;min-width:100px;text-align:center}
.stat .v{font-size:24px;font-weight:700}
.stat .l{font-size:12px;color:var(--muted)}
.runrow{display:flex;align-items:center;gap:10px;padding:9px 4px;border-top:1px solid var(--border)}
.runrow .mi{font-weight:700}
.runrow .dt{color:var(--muted);font-size:13px}
.runrow .del{margin-left:auto;background:none;border:0;color:var(--muted);font-size:18px;padding:6px 10px;min-height:0}
.pipe{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.pcell{background:var(--glass);backdrop-filter:blur(16px) saturate(140%);border:1px solid var(--border);border-radius:var(--radius-card);padding:14px;text-align:center}
.pcell .v{font-size:30px;font-weight:700}
.pcell .l{color:var(--muted);font-size:13px;margin-bottom:8px}
.pcell .btns{display:flex;gap:8px;justify-content:center}
.pcell .btns button{width:48px;height:44px;padding:0;font-size:20px}
.auth{min-height:100vh;min-height:100dvh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1.5rem;padding:1rem;background:radial-gradient(ellipse 80% 50% at 50% -10%,color-mix(in srgb,var(--accent) 8%,transparent),transparent)}
.auth .card{width:100%;max-width:340px;padding:1.75rem 1.5rem;margin:0;text-align:center;box-shadow:0 8px 24px rgba(0,0,0,.45)}
.auth h1{font-size:1.75rem;font-weight:700;letter-spacing:-.02em;margin:0}
.auth p{color:var(--muted);font-size:.8rem;margin:12px 0 0}
.auth input{width:100%;margin-bottom:10px;flex:none;font-size:16px;min-height:44px;padding:.65rem .8rem}
.auth button{width:100%;font-size:15px;padding:.65rem .8rem}
.auth button:hover{filter:brightness(1.08)}
.err{color:#ff5c5c;font-size:.85rem;min-height:20px}
.form3{display:flex;gap:8px;flex-wrap:wrap}
.form3 input[type=date]{flex:1.2}
.form3 input[type=number]{flex:.8}
.form3 input[type=text]{flex:2}
.small{font-size:13px;color:var(--muted)}
.editlink{color:var(--accent);font-size:13px;cursor:pointer;background:none;border:0;padding:4px 0;min-height:0}
footer{text-align:center;color:var(--muted);font-size:13px;padding:20px}
body{overscroll-behavior-y:contain}
main{touch-action:pan-y}
.bottomnav{display:none}
@media(max-width:640px){
  header.topbar{padding-left:12px;padding-right:12px;gap:1rem}
  .topbar nav{display:none}
  main{padding-bottom:calc(76px + env(safe-area-inset-bottom))}
  .bottomnav{display:grid;grid-template-columns:repeat(4,1fr);position:fixed;left:0;right:0;bottom:0;z-index:30;height:calc(62px + env(safe-area-inset-bottom));background:rgba(24,24,26,.88);backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);border-top:1px solid var(--border);padding:4px 8px calc(4px + env(safe-area-inset-bottom))}
  .bottomnav a{display:flex;flex-direction:column;align-items:center;gap:2px;min-height:54px;justify-content:center;color:var(--muted);text-decoration:none;font-size:.66rem;font-weight:600;border-radius:var(--radius-btn);padding:4px 2px}
  .bottomnav a svg{width:22px;height:22px}
  .bottomnav a.on{color:var(--accent);background:var(--accent-dim)}
  .bottomnav a:active{transform:scale(.96)}
}
/* Warp shell: wordmark/who are duplicate chrome there; keep actions,
   leave room for Warp's overlay Close button at top right. */
html.warp .brand,html.warp .pmenu .who,html.warp .auth h1{display:none}
html.warp header.topbar{padding-right:60px}
</style>
<script>if(/ Warp\//.test(navigator.userAgent)||new URLSearchParams(location.search).has("warp"))document.documentElement.classList.add("warp")</script>
</head>
<body>
<div id="root"></div>
<script>
let S=null,ME=null;
let _psetAccent='';
async function pollPlatformSettings(){
  try{
    const r=await fetch('/api/platform-settings');if(!r.ok)return;
    const d=await r.json(),st=d.settings||{},t=d.tokens||{};
    const root=document.documentElement.style;
    for(const k in t)root.setProperty(k,t[k]);
    if(st.accent&&st.accent!==_psetAccent){
      _psetAccent=st.accent;const v='?v='+st.accent.slice(1);
      const f=document.querySelector('link[rel="icon"]');if(f)f.href='/favicon.ico'+v;
      const m=document.querySelector('link[rel="manifest"]');if(m)m.href='/manifest.webmanifest'+v;
    }
  }catch(e){}
}
pollPlatformSettings();setInterval(pollPlatformSettings,5000);
const $=s=>document.querySelector(s);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(path,body){
  const r=await fetch(path,{method:body?"POST":"GET",headers:{"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});
  const d=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(d.error||("HTTP "+r.status));
  return d;
}
async function mutate(path,body){S=await api(path,body);render();}
function goalProgress(g){
  if(g.id==="nt"){const b=S.nt.books;const done=b.filter(x=>x.done).length;return{done,total:b.length,pct:Math.round(done/b.length*100)};}
  const total=g.milestones.length;const done=g.milestones.filter(m=>m.done).length;
  return{done,total,pct:total?Math.round(done/total*100):0};
}

const NAV=[["goals","Goals",'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/>'],
["bible","Bible",'<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V4H6.5A2.5 2.5 0 0 0 4 6.5v13z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>'],
["running","Running",'<path d="M13 4l3 3-2 4 3 4"/><circle cx="14" cy="3" r="1.6"/><path d="M11 11l-3 2-1 5M11 11l-2 4-4 2"/>'],
["job","Job",'<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>']];
function navLinks(){return NAV.map(([id,label])=>`<a href="#${id}" data-nav="${id}">${label}</a>`).join("")}
function bottomLinks(){return NAV.map(([id,label,icon])=>`<a href="#${id}" data-nav="${id}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${icon}</svg>${label}</a>`).join("")}
function syncNav(){
  const y=scrollY+120;let cur="goals";
  for(const [id] of NAV){const el=document.getElementById(id);if(el&&el.offsetTop<=y)cur=id;}
  document.querySelectorAll("[data-nav]").forEach(a=>a.classList.toggle("on",a.dataset.nav===cur));
}
addEventListener("scroll",syncNav,{passive:true});
function render(){
  const nt=S.nt.books, ntDone=nt.filter(b=>b.done);
  const chRead=ntDone.reduce((a,b)=>a+b.chapters,0), chTotal=nt.reduce((a,b)=>a+b.chapters,0);
  const runs=[...S.runs].sort((a,b)=>b.date.localeCompare(a.date));
  const longest=runs.reduce((a,r)=>Math.max(a,r.miles),0);
  const totalMi=runs.reduce((a,r)=>a+r.miles,0);
  const today=new Date().toISOString().slice(0,10);
  const curMonth=today.slice(0,7);
  const months={};
  nt.forEach((b,i)=>{(months[b.month]=months[b.month]||[]).push({...b,i});});
  const monthName=m=>new Date(m+"-02T12:00:00").toLocaleDateString(undefined,{month:"long",year:"numeric"});
  const pipeLabels={applications:"Applications sent",screens:"Screens",interviews:"Interviews",offers:"Offers"};
  $("#root").innerHTML=`
  <header class="topbar"><a class="brand" href="#goals">Goals</a><nav>${navLinks()}</nav>
  <div class="profile"><button data-act="profile" title="${esc(ME||"")}">${esc((ME||"?").slice(0,1).toUpperCase())}</button>
  <div class="pmenu" id="pmenu" hidden><div class="who">${esc(ME||"")}</div><button data-act="logout">Log out</button></div></div></header>
  <nav class="bottomnav">${bottomLinks()}</nav>
  <main>
  <section id="goals"><h2>Goals overview</h2>
  ${S.goals.map(g=>{const p=goalProgress(g);return`
    <div class="card">
      <div style="display:flex;justify-content:space-between;gap:10px;align-items:baseline">
        <p class="gtitle">${esc(g.title)}</p>${g.deadline?`<span class="deadline">${esc(g.deadline)}</span>`:""}
      </div>
      <p class="status">${esc(g.status)} <button class="editlink" data-act="editstatus" data-g="${g.id}">edit</button></p>
      <div class="bar"><div style="width:${p.pct}%"></div></div>
      <div class="pct">${g.id==="nt"?`${p.done} of ${p.total} books`:`${p.done} of ${p.total} milestones`} · ${p.pct}%</div>
      ${g.milestones.length?`<ul class="ms">${g.milestones.map((m,i)=>`
        <li class="${m.done?"done":""}" data-act="ms" data-g="${g.id}" data-i="${i}"><span class="box">${m.done?"✓":""}</span><span class="mt">${esc(m.text)}</span></li>`).join("")}</ul>`:""}
      <div class="addrow"><input type="text" placeholder="Add a milestone" id="ms-${g.id}"><button data-act="addms" data-g="${g.id}">Add</button></div>
      ${g.notes.length?g.notes.slice(-5).reverse().map(n=>`<div class="note"><span class="d">${esc(n.date)}</span> ${esc(n.text)}</div>`).join(""):""}
      <div class="addrow"><input type="text" placeholder="Add a progress note" id="note-${g.id}"><button class="ghost" data-act="addnote" data-g="${g.id}">Note</button></div>
    </div>`;}).join("")}
  </section>
  <section id="bible"><h2>New Testament tracker</h2>
    <div class="stats">
      <div class="stat"><div class="v">${ntDone.length}/27</div><div class="l">books done</div></div>
      <div class="stat"><div class="v">${chRead}</div><div class="l">chapters read (of ${chTotal})</div></div>
      <div class="stat"><div class="v">${Math.round(chRead/chTotal*100)}%</div><div class="l">of the NT</div></div>
    </div>
    <div class="bar blue"><div style="width:${chRead/chTotal*100}%"></div></div>
    ${Object.keys(months).sort().map(m=>`
    <div class="month ${m===curMonth?"current":""}"><h3>${monthName(m)}${m===curMonth?" · this month":""}</h3>
      <div class="card" style="padding:6px 16px">${months[m].map(b=>`
        <div class="book ${b.done?"done":""}" data-act="book" data-i="${b.i}"><span class="box">${b.done?"✓":""}</span><span class="bn">${esc(b.name)}</span><span class="ch">${b.chapters} ch</span></div>`).join("")}
      </div></div>`).join("")}
  </section>
  <section id="running"><h2>Running log</h2>
    <div class="stats">
      <div class="stat"><div class="v">${longest?longest.toFixed(1):"0"}</div><div class="l">longest run (mi)</div></div>
      <div class="stat"><div class="v">${totalMi.toFixed(1)}</div><div class="l">total miles</div></div>
      <div class="stat"><div class="v">${runs.length}</div><div class="l">runs logged</div></div>
    </div>
    <div class="bar"><div style="width:${Math.min(longest/10*100,100)}%"></div></div>
    <div class="pct">Progress to 10 miles: ${longest?longest.toFixed(1):0} / 10 mi</div>
    <div class="card">
      <div class="form3">
        <input type="date" id="run-date" value="${today}">
        <input type="number" id="run-miles" placeholder="Miles" step="0.1" min="0">
        <input type="text" id="run-note" placeholder="Note (optional)">
        <button data-act="addrun">Log run</button>
      </div>
      ${runs.length?runs.slice(0,15).map(r=>`
      <div class="runrow"><span class="mi">${r.miles.toFixed(1)} mi</span><span class="dt">${esc(r.date)}</span><span>${esc(r.note||"")}</span>
      <button class="del" data-act="delrun" data-i="${S.runs.indexOf(r)}" title="Delete">×</button></div>`).join(""):`<p class="small">No runs logged yet.</p>`}
    </div>
  </section>
  <section id="job"><h2>Job pipeline</h2>
    <div class="pipe">${Object.keys(pipeLabels).map(k=>`
      <div class="pcell"><div class="v">${S.pipeline[k]}</div><div class="l">${pipeLabels[k]}</div>
      <div class="btns"><button class="ghost" data-act="pipe" data-k="${k}" data-d="-1">−</button><button data-act="pipe" data-k="${k}" data-d="1">+</button></div></div>`).join("")}
    </div>
    <div id="applist">${(S.applications||[]).map((a,i)=>`
      <div class="runrow"><span class="mi">${esc(a.company)}</span><span>${esc(a.role)}</span><span class="dt">${esc(a.date||"")}</span><span>${esc(a.status||"")}</span>
      <button class="ghost" data-act="appstatus" data-i="${i}">Status</button>
      <button class="del" data-act="delapp" data-i="${i}" title="Delete">×</button></div>`).join("")||`<p class="small">No applications tracked yet.</p>`}</div>
    <div class="form3">
      <input type="text" id="app-company" placeholder="Company">
      <input type="text" id="app-role" placeholder="Role">
      <input type="text" id="app-status" placeholder="Status">
      <button data-act="addapp">Add application</button>
    </div>
  </section>
  <footer>goals.rileyboughner.dev</footer>
  </main>`;
  syncNav();
}
document.addEventListener("click",async e=>{
  const el=e.target.closest("[data-act]");if(!el)return;
  const a=el.dataset.act;
  try{
    if(a==="ms")await mutate("/api/milestone/toggle",{goal_id:el.dataset.g,index:+el.dataset.i});
    else if(a==="book")await mutate("/api/nt/toggle",{index:+el.dataset.i});
    else if(a==="addms"){const v=$("#ms-"+el.dataset.g).value.trim();if(v)await mutate("/api/milestone/add",{goal_id:el.dataset.g,text:v});}
    else if(a==="addnote"){const v=$("#note-"+el.dataset.g).value.trim();if(v)await mutate("/api/note/add",{goal_id:el.dataset.g,text:v});}
    else if(a==="editstatus"){const g=S.goals.find(x=>x.id===el.dataset.g);const v=prompt("Status line:",g.status);if(v!==null&&v.trim())await mutate("/api/goal/status",{goal_id:g.id,status:v.trim()});}
    else if(a==="addrun"){const miles=parseFloat($("#run-miles").value);if(!(miles>0))return alert("Enter a distance.");await mutate("/api/run/add",{date:$("#run-date").value,miles,note:$("#run-note").value.trim()});}
    else if(a==="delrun"){if(confirm("Delete this run?"))await mutate("/api/run/delete",{index:+el.dataset.i});}
    else if(a==="pipe")await mutate("/api/pipeline",{key:el.dataset.k,delta:+el.dataset.d});
    else if(a==="addapp"){const c=$("#app-company").value.trim();if(!c)return alert("Company required.");await mutate("/api/application/add",{company:c,role:$("#app-role").value.trim(),status:$("#app-status").value.trim()});}
    else if(a==="delapp"){if(confirm("Delete this application?"))await mutate("/api/application/delete",{index:+el.dataset.i});}
    else if(a==="appstatus"){const a2=S.applications[+el.dataset.i];const v=prompt("Status:",a2.status||"");if(v!==null)await mutate("/api/application/status",{index:+el.dataset.i,status:v.trim()});}
    else if(a==="profile"){const m=$("#pmenu");if(m)m.hidden=!m.hidden;}
    else if(a==="logout"){await api("/api/logout",{});location.reload();}
  }catch(err){alert(err.message);}
});
document.addEventListener("keydown",e=>{
  if(e.key==="Enter"&&e.target.matches("input[type=text]")){
    const row=e.target.closest(".addrow");if(row)row.querySelector("button").click();
  }
});
function authScreen(){
  $("#root").innerHTML=`<div class="auth"><h1>Goals</h1><div class="card">
    <input type="text" id="un" placeholder="Username" autocomplete="username" autocapitalize="none" autofocus>
    <input type="password" id="pw" placeholder="Password" autocomplete="current-password">
    <div class="err" id="err"></div>
    <button id="go">Log in</button>
    <p>Sign in with your fleet account.</p>
  </div></div>`;
  const go=async()=>{
    try{
      const d=await api("/api/login",{username:$("#un").value.trim(),password:$("#pw").value});
      ME=d.username;S=await api("/api/state");render();
    }catch(err){$("#err").textContent=err.message;}
  };
  $("#go").onclick=go;
  $("#pw").addEventListener("keydown",e=>{if(e.key==="Enter")go();});
}
/* Mobile gestures, touch only (mouse/desktop unchanged): swipe between
   views, swipe actions on list rows, pull-to-refresh at the top.
   Vertical scrolling wins unless the gesture locks horizontal; inputs,
   standalone buttons/links, modals, charts and horizontal scrollers
   are never claimed. Config: {enabled(), enabledFor(target),
   rowFor(target), rowAction(row,dir), navAction(dir),
   pull:{allowed(),run()}, mainEl(), ignore, accent, accentInk,
   setRowX(row,x), releaseRow(row)} — dir is 1 (right) or -1 (left);
   rowAction/navAction return {label, danger?, run()} or null. */
function fleetGestures(CFG) {
  "use strict";
  var REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
  var pill = document.createElement("div");
  pill.setAttribute("aria-hidden", "true");
  pill.style.cssText =
    "position:fixed;left:50%;z-index:9999;pointer-events:none;opacity:0;" +
    "transform:translate(-50%,8px) scale(.94);padding:9px 16px;border-radius:999px;" +
    "background:rgba(20,20,22,.92);color:#fff;border:1px solid rgba(255,255,255,.22);" +
    "font:600 14px system-ui,-apple-system,sans-serif;box-shadow:0 10px 30px rgba(0,0,0,.45);" +
    "white-space:nowrap;max-width:92vw;overflow:hidden;text-overflow:ellipsis;" +
    (REDUCED ? "" : "transition:opacity .15s,transform .15s,background .15s,color .15s;");
  document.body.appendChild(pill);
  function buzz(ms) { try { if (navigator.vibrate) navigator.vibrate(ms); } catch (e) {} }
  function showPill(text, armed, danger, top) {
    pill.textContent = text;
    pill.style.top = top ? "calc(14px + env(safe-area-inset-top))" : "auto";
    pill.style.bottom = top ? "auto" : "calc(84px + env(safe-area-inset-bottom))";
    pill.style.opacity = "1";
    pill.style.transform = "translate(-50%,0) scale(" + (armed ? 1.05 : 1) + ")";
    pill.style.background = armed
      ? (danger ? "#b3261e" : (CFG.accent || "var(--accent,#1ed760)"))
      : "rgba(20,20,22,.92)";
    pill.style.color = armed && !danger ? (CFG.accentInk || "var(--accent-ink,#000)") : "#fff";
  }
  function hidePill() {
    pill.style.opacity = "0";
    pill.style.transform = "translate(-50%,8px) scale(.94)";
  }
  function setT(el, x, y) {
    if (!el) return;
    el.style.transition = "none";
    el.style.transform = (x || y) ? "translate(" + x + "px," + y + "px)" : "";
  }
  function releaseT(el) {
    if (!el) return;
    if (REDUCED) { el.style.transform = ""; el.style.transition = ""; return; }
    el.style.transition = "transform .22s cubic-bezier(.2,.8,.25,1)";
    el.style.transform = "";
    setTimeout(function () { el.style.transition = ""; }, 240);
  }
  function rowX(row, x) { if (CFG.setRowX) CFG.setRowX(row, x); else setT(row, x, 0); }
  function rowRelease(row) { if (CFG.releaseRow) CFG.releaseRow(row); else releaseT(row); }

  var G = null, suppressClickUntil = 0;
  document.addEventListener("click", function (e) {
    if (Date.now() < suppressClickUntil) { e.preventDefault(); e.stopPropagation(); }
  }, true);

  function inHScroller(t) {
    for (var el = t; el && el !== document.body; el = el.parentElement) {
      if (el.scrollWidth > el.clientWidth + 4) {
        var ox = getComputedStyle(el).overflowX;
        if (ox === "auto" || ox === "scroll") return true;
      }
    }
    return false;
  }
  function resolve(dir) {
    if (!G) return null;
    if (dir === 0) {
      return CFG.pull && CFG.pull.allowed()
        ? { kind: "pull", label: "Release to refresh", run: CFG.pull.run } : null;
    }
    if (G.row && CFG.rowAction) {
      var a = CFG.rowAction(G.row, dir);
      if (a) return { kind: "row", label: a.label, danger: !!a.danger, run: a.run };
    }
    if (CFG.navAction) {
      var n = CFG.navAction(dir);
      if (n) return { kind: "nav", label: n.label, run: n.run };
    }
    return null;
  }
  function cleanup(execute) {
    var g = G; G = null;
    hidePill();
    if (!g) return;
    if (g.row) rowRelease(g.row);
    releaseT(g.main);
    if (g.moved) suppressClickUntil = Date.now() + 400;
    if (execute && g.action) { buzz(15); g.action.run(); }
  }
  document.addEventListener("touchstart", function (e) {
    if (G || e.touches.length !== 1) { if (e.touches.length > 1) cleanup(false); return; }
    var t = e.target;
    if (!t || !t.closest) return;
    if (CFG.enabled && !CFG.enabled()) return;
    if (CFG.enabledFor && !CFG.enabledFor(t)) return;
    if (t.closest("input,select,textarea,[contenteditable='true'],[data-no-gesture],svg,canvas")) return;
    if (CFG.ignore && t.closest(CFG.ignore)) return;
    if (inHScroller(t)) return;
    var row = CFG.rowFor ? CFG.rowFor(t) : null;
    var ctl = t.closest("button,a,[role='button']");
    if (ctl && !(row && (ctl === row || row.contains(ctl)))) return;
    var p = e.touches[0];
    G = { x0: p.clientX, y0: p.clientY, t0: Date.now(), row: row,
          main: CFG.mainEl ? CFG.mainEl() : null,
          axis: null, action: null, armed: false, moved: false, dx: 0, dy: 0 };
  }, { passive: true });

  document.addEventListener("touchmove", function (e) {
    if (!G || e.touches.length !== 1) return;
    var p = e.touches[0], dx = p.clientX - G.x0, dy = p.clientY - G.y0;
    G.dx = dx; G.dy = dy;
    if (!G.axis) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 12) return;
      if (Math.abs(dx) > Math.abs(dy) * 1.35) G.axis = "h";
      else if (dy > 0 && Math.abs(dy) > Math.abs(dx) * 1.35 &&
               window.scrollY <= 0 && CFG.pull && CFG.pull.allowed()) G.axis = "pull";
      else { G.axis = "v"; return; } /* vertical scroll: never claim */
    }
    if (G.axis === "v") return;
    e.preventDefault();
    G.moved = true;
    if (G.axis === "pull") {
      G.action = resolve(0);
      var damped = Math.min(dy * 0.55, 110);
      setT(G.main, 0, damped);
      var wasArmed = G.armed;
      G.armed = dy >= 76 && !!G.action;
      if (G.armed && !wasArmed) buzz(8);
      showPill((G.armed ? "↓ " : "↓ Pull to refresh"), G.armed, false, true);
      if (G.armed) pill.textContent = "↓ Release to refresh";
      return;
    }
    var dir = dx > 0 ? 1 : -1;
    G.action = resolve(dir);
    var cap = G.action && G.action.kind === "row" ? 110 : 56;
    var follow = Math.max(-cap, Math.min(cap, G.action && G.action.kind === "row" ? dx : dx * 0.35));
    if (G.row && G.action && G.action.kind === "row") { rowX(G.row, follow); setT(G.main, 0, 0); }
    else { if (G.row) rowX(G.row, 0); setT(G.main, follow, 0); }
    var thr = G.action && G.action.kind === "row" ? 64 : 72;
    var armed = !!G.action && Math.abs(dx) >= thr;
    if (armed && !G.armed) buzz(8);
    G.armed = armed;
    if (G.action) showPill((dir > 0 ? "→ " : "← ") + G.action.label, armed, G.action.danger, false);
    else hidePill();
  }, { passive: false });

  function end(e) {
    if (!G) return;
    if (G.axis === "h" || G.axis === "pull") {
      var dist = G.axis === "pull" ? G.dy : Math.abs(G.dx);
      var vel = dist / Math.max(1, Date.now() - G.t0);
      var flick = G.axis === "h" && dist >= 38 && vel > 0.55;
      cleanup(!!G.action && (G.armed || flick));
    } else cleanup(false);
  }
  document.addEventListener("touchend", end, { passive: true });
  document.addEventListener("touchcancel", function () { cleanup(false); }, { passive: true });
}
/* Goals gestures: swipe between sections, swipe right on a milestone or
   book to check it off, swipe left on a run/application to delete it
   (the existing confirm dialog still gates the delete), pull to refresh. */
fleetGestures({
  enabled:()=>!!S&&!document.querySelector("#pmenu:not([hidden])"),
  ignore:"header.topbar,.bottomnav",
  mainEl:()=>document.querySelector("main"),
  rowFor:t=>t.closest(".ms li,.book,.runrow"),
  rowAction:(row,dir)=>{
    if(row.matches(".ms li,.book")){
      if(dir<0)return null; /* left = next section */
      return{label:row.classList.contains("done")?"Mark not done":"Done",run:()=>row.click()};
    }
    if(dir>0)return null; /* right = previous section */
    const del=row.querySelector(".del");
    return del?{label:"Delete",danger:true,run:()=>del.click()}:null;
  },
  navAction:dir=>{
    const y=scrollY+120;let cur=0;
    NAV.forEach(([id],i)=>{const el=document.getElementById(id);if(el&&el.offsetTop<=y)cur=i;});
    const next=cur-dir; /* swipe left advances, swipe right goes back */
    if(next<0||next>=NAV.length)return null;
    const[id,label]=NAV[next];
    return{label,run:()=>{
      document.getElementById(id).scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});
      history.replaceState(null,"","#"+id);
    }};
  },
  pull:{allowed:()=>!!S,run:async()=>{try{S=await api("/api/state");render();}catch(e){}}}
});
(async()=>{
  const st=await api("/api/status");
  if(!st.authed)authScreen();
  else{ME=st.username;S=await api("/api/state");render();}
})();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "GoalsTracker/1.0"

    def log_message(self, fmt, *args):
        pass

    # ---------- helpers ----------
    def send_json(self, obj, status=200, cookie=None):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode())
        except Exception:
            return {}

    def session_cookie(self, user):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return (
            f"goals_session={make_session(user)}; Path=/; HttpOnly; SameSite=Lax; "
            f"Max-Age={SESSION_DAYS * 86400}{secure}"
        )

    def authed_user(self):
        c = SimpleCookie(self.headers.get("Cookie") or "")
        morsel = c.get("goals_session")
        return check_session(morsel.value) if morsel else None

    def send_bytes(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def find_goal(self, st, goal_id):
        for g in st["goals"]:
            if g["id"] == goal_id:
                return g
        return None

    # ---------- routes ----------
    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self.send_bytes(PAGE.encode(), "text/html; charset=utf-8")
        elif path == "/api/platform-settings":
            self.send_json(platform_settings_payload())
        elif path == "/favicon.ico":
            self.send_bytes(favicon_bytes(), "image/svg+xml")
        elif path == "/manifest.webmanifest":
            self.send_bytes(manifest_bytes(), "application/manifest+json")
        elif path == "/api/status":
            user = self.authed_user()
            self.send_json({"authed": bool(user), "username": user})
        elif path == "/api/health":
            self.send_json({"ok": True})
        elif path == "/api/state":
            user = self.authed_user()
            if not user:
                return self.send_json({"error": "unauthorized"}, 401)
            with LOCK:
                self.send_json(load_state(user))
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        data = self.read_json()
        path = self.path
        if path == "/api/login":
            username = str(data.get("username") or "").strip()
            pw = str(data.get("password") or "")
            if not username or not pw:
                return self.send_json({"error": "Enter your username and password."}, 400)
            try:
                ident = weave_verify(username, pw)
            except RuntimeError:
                return self.send_json(
                    {"error": "Can't reach Weave to verify your login. Try again shortly."}, 503)
            if not ident:
                return self.send_json(
                    {"error": "Wrong username/password, or no Goals access. "
                              "Ask an admin to grant Goals in Platform settings."}, 401)
            user = ident["username"]
            with LOCK:
                load_state(user)
            return self.send_json({"ok": True, "username": user},
                                  cookie=self.session_cookie(user))
        if path == "/api/logout":
            return self.send_json(
                {"ok": True},
                cookie="goals_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
        user = self.authed_user()
        if not user:
            return self.send_json({"error": "unauthorized"}, 401)
        with LOCK:
            st = load_state(user)
            err = self.apply(st, path, data)
            if err:
                return self.send_json({"error": err}, 400)
            save_state(user, st)
            return self.send_json(st)

    def apply(self, st, path, data):
        """Mutate state in place. Return error string or None."""
        if path == "/api/milestone/toggle":
            g = self.find_goal(st, data.get("goal_id"))
            i = data.get("index")
            if not g or not isinstance(i, int) or not (0 <= i < len(g["milestones"])):
                return "bad milestone"
            g["milestones"][i]["done"] = not g["milestones"][i]["done"]
        elif path == "/api/milestone/add":
            g = self.find_goal(st, data.get("goal_id"))
            text = str(data.get("text") or "").strip()
            if not g or not text:
                return "bad milestone"
            g["milestones"].append({"text": text[:300], "done": False})
        elif path == "/api/note/add":
            g = self.find_goal(st, data.get("goal_id"))
            text = str(data.get("text") or "").strip()
            if not g or not text:
                return "bad note"
            g["notes"].append({"date": date.today().isoformat(), "text": text[:1000]})
        elif path == "/api/goal/status":
            g = self.find_goal(st, data.get("goal_id"))
            text = str(data.get("status") or "").strip()
            if not g or not text:
                return "bad status"
            g["status"] = text[:300]
        elif path == "/api/nt/toggle":
            i = data.get("index")
            books = st["nt"]["books"]
            if not isinstance(i, int) or not (0 <= i < len(books)):
                return "bad book"
            books[i]["done"] = not books[i]["done"]
        elif path == "/api/run/add":
            try:
                miles = float(data.get("miles"))
            except (TypeError, ValueError):
                return "bad distance"
            d = str(data.get("date") or date.today().isoformat())
            if miles <= 0 or miles > 200 or len(d) != 10:
                return "bad run"
            st["runs"].append(
                {"date": d, "miles": round(miles, 2),
                 "note": str(data.get("note") or "")[:200]}
            )
        elif path == "/api/run/delete":
            i = data.get("index")
            if not isinstance(i, int) or not (0 <= i < len(st["runs"])):
                return "bad run"
            st["runs"].pop(i)
        elif path == "/api/pipeline":
            key = data.get("key")
            if key not in st["pipeline"]:
                return "bad pipeline key"
            try:
                delta = int(data.get("delta"))
            except (TypeError, ValueError):
                return "bad delta"
            st["pipeline"][key] = max(0, st["pipeline"][key] + delta)
        elif path == "/api/application/add":
            company = str(data.get("company") or "").strip()[:100]
            if not company:
                return "bad company"
            st.setdefault("applications", []).append({
                "company": company,
                "role": str(data.get("role") or "")[:150],
                "status": str(data.get("status") or "")[:150],
                "date": str(data.get("date") or date.today().isoformat())[:10],
            })
        elif path == "/api/application/delete":
            i = data.get("index")
            apps = st.setdefault("applications", [])
            if not isinstance(i, int) or not (0 <= i < len(apps)):
                return "bad application"
            apps.pop(i)
        elif path == "/api/application/status":
            i = data.get("index")
            apps = st.setdefault("applications", [])
            if not isinstance(i, int) or not (0 <= i < len(apps)):
                return "bad application"
            apps[i]["status"] = str(data.get("status") or "")[:150]
        else:
            return "unknown route"
        return None


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    session_secret()
    with LOCK:
        load_state("rileyboughner")
    srv = ThreadingHTTPServer((BIND, PORT), Handler)
    print(f"goals tracker listening on :{PORT}, data in {DATA_DIR}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
