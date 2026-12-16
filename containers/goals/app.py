#!/usr/bin/env python3
"""Riley's personal goals tracker. Python stdlib only.

Serves a single-page frontend plus a JSON API. State lives in
$GOALS_DATA/state.json (bind-mounted). First-run password setup;
salted pbkdf2 hash in $GOALS_DATA/auth.json; HMAC-signed cookie sessions.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie

DATA_DIR = os.environ.get("GOALS_DATA", "/data")
PORT = int(os.environ.get("GOALS_PORT", "8101"))
STATE_PATH = os.path.join(DATA_DIR, "state.json")
AUTH_PATH = os.path.join(DATA_DIR, "auth.json")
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


def load_state():
    if not os.path.exists(STATE_PATH):
        st = seed_state()
        save_state(st)
        return st
    with open(STATE_PATH) as f:
        return json.load(f)


def save_state(st):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, STATE_PATH)


def load_auth():
    if not os.path.exists(AUTH_PATH):
        return None
    with open(AUTH_PATH) as f:
        return json.load(f)


def hash_password(password, salt_hex):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt_hex), 200_000
    ).hex()


def make_session(auth):
    exp = str(int(time.time()) + SESSION_DAYS * 86400)
    sig = hmac.new(auth["secret"].encode(), exp.encode(), hashlib.sha256).hexdigest()
    return exp + "." + sig


def check_session(auth, value):
    if not auth or not value or "." not in value:
        return False
    exp, sig = value.rsplit(".", 1)
    try:
        if int(exp) < time.time():
            return False
    except ValueError:
        return False
    good = hmac.new(auth["secret"].encode(), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good)


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Goals</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--card2:#1e222c;--text:#e8eaf0;--muted:#9aa3b2;--accent:#3ecf8e;--accent2:#5aa9ff;--warn:#ffb454;--border:#262b36}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:16px;line-height:1.45}
header{position:sticky;top:0;background:rgba(15,17,21,.95);backdrop-filter:blur(6px);border-bottom:1px solid var(--border);z-index:10}
.hwrap{max-width:760px;margin:0 auto;padding:10px 16px;display:flex;align-items:center;gap:14px}
.hwrap h1{font-size:19px;margin:0;flex:1}
nav a{color:var(--muted);text-decoration:none;font-size:14px;margin-left:12px}
nav a:hover{color:var(--text)}
main{max-width:760px;margin:0 auto;padding:16px}
section{margin-bottom:28px}
h2{font-size:17px;margin:0 0 12px;color:var(--text)}
.card{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:16px;margin-bottom:12px}
.gtitle{font-size:17px;font-weight:600;margin:0}
.deadline{color:var(--warn);font-size:13px;font-weight:600}
.status{color:var(--muted);font-size:14px;margin:6px 0 10px}
.bar{height:10px;background:var(--card2);border-radius:6px;overflow:hidden;margin:8px 0 4px}
.bar>div{height:100%;background:var(--accent);border-radius:6px;transition:width .3s}
.bar.blue>div{background:var(--accent2)}
.pct{font-size:13px;color:var(--muted)}
.ms{list-style:none;margin:10px 0 0;padding:0}
.ms li{display:flex;align-items:center;gap:10px;padding:9px 4px;border-top:1px solid var(--border);cursor:pointer;min-height:44px}
.ms li .box{width:22px;height:22px;border:2px solid var(--muted);border-radius:6px;flex:none;display:flex;align-items:center;justify-content:center;font-size:15px;color:#0f1115}
.ms li.done .box{background:var(--accent);border-color:var(--accent)}
.ms li.done .mt{color:var(--muted);text-decoration:line-through}
.addrow{display:flex;gap:8px;margin-top:10px}
input[type=text],input[type=password],input[type=number],input[type=date]{background:var(--card2);border:1px solid var(--border);color:var(--text);border-radius:10px;padding:11px 12px;font-size:16px;flex:1;min-width:0}
button{background:var(--accent);color:#0b0e13;border:0;border-radius:10px;padding:11px 16px;font-size:15px;font-weight:600;cursor:pointer;min-height:44px}
button.ghost{background:var(--card2);color:var(--text);border:1px solid var(--border)}
button:active{opacity:.8}
.note{border-top:1px solid var(--border);padding:8px 4px;font-size:14px}
.note .d{color:var(--muted);font-size:12px}
.month{margin-bottom:14px}
.month h3{font-size:14px;color:var(--muted);margin:0 0 6px;text-transform:uppercase;letter-spacing:.05em}
.month.current h3{color:var(--accent)}
.month.current .card{border-color:var(--accent)}
.book{display:flex;align-items:center;gap:10px;padding:9px 4px;border-top:1px solid var(--border);cursor:pointer;min-height:44px}
.book:first-child{border-top:0}
.book .box{width:22px;height:22px;border:2px solid var(--muted);border-radius:6px;flex:none;display:flex;align-items:center;justify-content:center;font-size:15px;color:#0f1115}
.book.done .box{background:var(--accent2);border-color:var(--accent2)}
.book.done .bn{color:var(--muted);text-decoration:line-through}
.ch{margin-left:auto;color:var(--muted);font-size:13px}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.stat{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:12px 16px;flex:1;min-width:100px;text-align:center}
.stat .v{font-size:24px;font-weight:700}
.stat .l{font-size:12px;color:var(--muted)}
.runrow{display:flex;align-items:center;gap:10px;padding:9px 4px;border-top:1px solid var(--border)}
.runrow .mi{font-weight:700}
.runrow .dt{color:var(--muted);font-size:13px}
.runrow .del{margin-left:auto;background:none;border:0;color:var(--muted);font-size:18px;padding:6px 10px;min-height:0}
.pipe{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.pcell{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:14px;text-align:center}
.pcell .v{font-size:30px;font-weight:700}
.pcell .l{color:var(--muted);font-size:13px;margin-bottom:8px}
.pcell .btns{display:flex;gap:8px;justify-content:center}
.pcell .btns button{width:48px;height:44px;padding:0;font-size:20px}
.auth{max-width:400px;margin:12vh auto 0;padding:0 16px}
.auth .card{padding:24px}
.auth h1{font-size:22px;margin:0 0 8px}
.auth p{color:var(--muted);font-size:14px}
.err{color:#ff7a7a;font-size:14px;min-height:20px}
.form3{display:flex;gap:8px;flex-wrap:wrap}
.form3 input[type=date]{flex:1.2}
.form3 input[type=number]{flex:.8}
.form3 input[type=text]{flex:2}
.small{font-size:13px;color:var(--muted)}
.editlink{color:var(--accent2);font-size:13px;cursor:pointer;background:none;border:0;padding:4px 0;min-height:0}
footer{text-align:center;color:var(--muted);font-size:13px;padding:20px}
footer button{background:none;border:0;color:var(--muted);text-decoration:underline;min-height:0;padding:4px}
</style>
</head>
<body>
<div id="root"></div>
<script>
let S=null;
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
  <header><div class="hwrap"><h1>🎯 Goals</h1><nav><a href="#goals">Goals</a><a href="#bible">Bible</a><a href="#running">Running</a><a href="#job">Job</a></nav></div></header>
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
  <footer>goals.rileyboughner.dev · <button data-act="logout">Log out</button></footer>
  </main>`;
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
    else if(a==="logout"){await api("/api/logout",{});location.reload();}
  }catch(err){alert(err.message);}
});
document.addEventListener("keydown",e=>{
  if(e.key==="Enter"&&e.target.matches("input[type=text]")){
    const row=e.target.closest(".addrow");if(row)row.querySelector("button").click();
  }
});
function authScreen(mode){
  $("#root").innerHTML=`<div class="auth"><div class="card">
    <h1>🎯 Goals tracker</h1>
    <p>${mode==="setup"?"First visit: create the password for this tracker.":"Enter your password to continue."}</p>
    <div class="err" id="err"></div>
    <input type="password" id="pw" placeholder="Password" autocomplete="${mode==="setup"?"new-password":"current-password"}" style="width:100%;margin-bottom:10px">
    ${mode==="setup"?`<input type="password" id="pw2" placeholder="Confirm password" autocomplete="new-password" style="width:100%;margin-bottom:10px">`:""}
    <button id="go" style="width:100%">${mode==="setup"?"Create password":"Log in"}</button>
  </div></div>`;
  const go=async()=>{
    const pw=$("#pw").value;
    try{
      if(mode==="setup"){
        if(pw.length<8)throw new Error("Use at least 8 characters.");
        if(pw!==$("#pw2").value)throw new Error("Passwords do not match.");
        await api("/api/setup",{password:pw});
      }else await api("/api/login",{password:pw});
      S=await api("/api/state");render();
    }catch(err){$("#err").textContent=err.message;}
  };
  $("#go").onclick=go;
  document.addEventListener("keydown",e=>{if(e.key==="Enter"&&$("#pw"))go();});
}
(async()=>{
  const st=await api("/api/status");
  if(!st.setup)authScreen("setup");
  else if(!st.authed)authScreen("login");
  else{S=await api("/api/state");render();}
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

    def session_cookie(self, auth):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return (
            f"session={make_session(auth)}; Path=/; HttpOnly; SameSite=Lax; "
            f"Max-Age={SESSION_DAYS * 86400}{secure}"
        )

    def authed(self):
        auth = load_auth()
        if not auth:
            return False
        c = SimpleCookie(self.headers.get("Cookie") or "")
        morsel = c.get("session")
        return bool(morsel and check_session(auth, morsel.value))

    def find_goal(self, st, goal_id):
        for g in st["goals"]:
            if g["id"] == goal_id:
                return g
        return None

    # ---------- routes ----------
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/status":
            self.send_json({"setup": load_auth() is not None, "authed": self.authed()})
        elif self.path == "/api/health":
            self.send_json({"ok": True})
        elif self.path == "/api/state":
            if not self.authed():
                return self.send_json({"error": "unauthorized"}, 401)
            with LOCK:
                self.send_json(load_state())
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        data = self.read_json()
        path = self.path
        if path == "/api/setup":
            if load_auth() is not None:
                return self.send_json({"error": "already set up"}, 400)
            pw = str(data.get("password") or "")
            if len(pw) < 8:
                return self.send_json({"error": "password too short"}, 400)
            salt = secrets.token_hex(16)
            auth = {
                "salt": salt,
                "hash": hash_password(pw, salt),
                "secret": secrets.token_hex(32),
            }
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(AUTH_PATH, "w") as f:
                json.dump(auth, f)
            with LOCK:
                load_state()
            return self.send_json({"ok": True}, cookie=self.session_cookie(auth))
        if path == "/api/login":
            auth = load_auth()
            if not auth:
                return self.send_json({"error": "not set up"}, 400)
            pw = str(data.get("password") or "")
            if not hmac.compare_digest(hash_password(pw, auth["salt"]), auth["hash"]):
                return self.send_json({"error": "wrong password"}, 401)
            return self.send_json({"ok": True}, cookie=self.session_cookie(auth))
        if path == "/api/logout":
            return self.send_json(
                {"ok": True}, cookie="session=; Path=/; HttpOnly; Max-Age=0"
            )
        if not self.authed():
            return self.send_json({"error": "unauthorized"}, 401)
        with LOCK:
            st = load_state()
            err = self.apply(st, path, data)
            if err:
                return self.send_json({"error": err}, 400)
            save_state(st)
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
    with LOCK:
        load_state()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"goals tracker listening on :{PORT}, data in {DATA_DIR}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
