import json, os, hashlib, secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import date
DATA=os.environ.get("JOBS_DATA","/data"); PORT=int(os.environ.get("JOBS_PORT","8103"))
STATE=os.path.join(DATA,"state.json"); AUTH=os.path.join(DATA,"auth.json")
SEED=[
 {"company":"Amazon","role":"SDE Early Career 2027","location":"Chicago/Nashville/Austin","pay":"","date":"2026-12-12","status":"Submitted, under consideration","next":"Wait for screen"},
 {"company":"Atlassian","role":"Security Engineer 2027 Graduate","location":"Seattle hybrid","pay":"$110K-174K by zone","date":"2026-12-13","status":"Submitted","next":"Wait for screen"},
 {"company":"NXP","role":"HPC/Linux DevOps Engineer","location":"Austin","pay":"","date":"2026-12-13","status":"Submitted, under review","next":"Wait for screen"},
 {"company":"ByteDance","role":"Data Infrastructure SRE Graduate 2027","location":"San Jose","pay":"$128K-317K","date":"","status":"In progress, account not created","next":"Zoho hookup, then account code"},
 {"company":"AVEVA","role":"Cloud Operations & Infrastructure Graduate","location":"Lake Forest, CA","pay":"$79K-132K","date":"","status":"Target, preparing","next":"Clear Workday challenge via Hermes VNC"},
 {"company":"LPL Financial","role":"New Grad 2027 Platform Engineer","location":"Fort Mill/Charlotte or Austin","pay":"$31-52/hr","date":"","status":"Target","next":"Prepare application"},
 {"company":"Canonical","role":"Graduate Software Engineer, Open Source and Linux","location":"Global remote","pay":"Undisclosed","date":"","status":"Target, needs own-words writing","next":"Riley writes responses"},
]
def load():
    if not os.path.exists(STATE):
        st={"applications":SEED}; save(st); return st
    return json.load(open(STATE))
def save(st):
    tmp=STATE+".tmp"; json.dump(st,open(tmp,"w"),indent=1); os.replace(tmp,STATE)
def auth():
    return json.load(open(AUTH)) if os.path.exists(AUTH) else None
def h(pw,salt): return hashlib.sha256((salt+pw).encode()).hexdigest()
SESSIONS=set()
PAGE="""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Job applications</title><style>body{font-family:ui-sans-serif,system-ui,sans-serif;background:#0a0a0a;color:#e8e8e8;margin:0;padding:40px 24px;max-width:1200px;margin-inline:auto}
h1{font-size:26px;font-weight:650;letter-spacing:-.02em;margin:0 0 4px}
.sub{color:#8a8a8a;font-size:13px;margin-bottom:24px}
table{border-collapse:collapse;width:100%;font-size:14px;background:#121212;border:1px solid #232323;border-radius:12px;overflow:hidden}
th{text-align:left;color:#8a8a8a;font-size:11px;text-transform:uppercase;letter-spacing:.08em;padding:12px 14px;border-bottom:1px solid #232323;background:#161616}
td{padding:13px 14px;border-bottom:1px solid #1c1c1c;vertical-align:top}
tr:last-child td{border-bottom:none}tbody tr:hover{background:#171717}
.co{font-weight:650}.muted{color:#9a9a9a}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;border:1px solid #333;background:#1a1a1a;white-space:nowrap}
.pill.submitted{border-color:#2e5e3a;color:#7fd79a;background:#12241a}
.pill.target{border-color:#5e532e;color:#e3c878;background:#241f12}
.pill.progress{border-color:#2e4a5e;color:#7fb8d7;background:#121e24}
input,button{background:#161616;color:#e8e8e8;border:1px solid #2c2c2c;border-radius:8px;padding:8px 10px;font-size:13px}
input:focus{outline:none;border-color:#555}
button{cursor:pointer}button:hover{background:#1f1f1f}
.row{display:flex;gap:8px;flex-wrap:wrap;margin:20px 0}
.small{color:#777;font-size:12px;margin-top:16px}
.stats{display:flex;gap:12px;margin-bottom:24px;flex-wrap:wrap}
.goal{background:#121212;border:1px solid #232323;border-radius:12px;padding:18px 20px;margin-bottom:24px}
.goal .big{font-size:40px;font-weight:700;letter-spacing:-.02em}
.goal .big span{color:#1ed760}
.bar{height:10px;background:#1c1c1c;border-radius:999px;overflow:hidden;margin:12px 0 8px}
.bar i{display:block;height:100%;background:#1ed760;border-radius:999px;transition:width .6s}
.stat{background:#121212;border:1px solid #232323;border-radius:12px;padding:14px 20px}
.stat .v{font-size:24px;font-weight:650}.stat .l{color:#8a8a8a;font-size:11px;text-transform:uppercase;letter-spacing:.08em}</style></head><body>
<h1>Job applications</h1><div class=sub>Platform / DevSecOps · graduating May 2027</div><div id=app></div>
<script>
let S=null,F='all',Q='',SK='date',SD=-1;
async function api(p,b){const r=await fetch(p,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}
function esc(s){return String(s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
async function load(){S=await api("/api/state");render()}
const cls2=x=>x.date?"submitted":/progress/i.test(x.status)?"progress":"target";
function render(){let a=S.applications.map((x,i)=>({...x,_i:i}));
if(F!=="all")a=a.filter(x=>cls2(x)===F);
if(Q)a=a.filter(x=>JSON.stringify(x).toLowerCase().includes(Q));
a.sort((x,y)=>String(x[SK]||"").localeCompare(String(y[SK]||""))*SD);
const all=S.applications;
const GOAL=2500,sub=all.filter(x=>x.date).length,left=Math.max(0,GOAL-sub),pct=(sub/GOAL*100);
document.querySelector("#app").innerHTML=`<div class=goal><div class=l style="color:#8a8a8a;font-size:11px;text-transform:uppercase;letter-spacing:.08em">Countdown to 2,500 applications</div>
<div class=big><span>${left.toLocaleString()}</span> to go</div>
<div class=bar><i style="width:${Math.max(pct,0.4)}%"></i></div>
<div class=muted style="font-size:13px">${sub.toLocaleString()} of 2,500 submitted · ${pct.toFixed(1)}%</div></div><div class=stats>
<div class=stat><div class=v>${all.filter(x=>x.date).length}</div><div class=l>Submitted</div></div>
<div class=stat><div class=v>${all.length}</div><div class=l>Tracked</div></div>
<div class=stat><div class=v>${all.filter(x=>!x.date).length}</div><div class=l>In queue</div></div></div>
<div class=row>
${["all","submitted","progress","target"].map(f=>`<button onclick="F='${f}';render()" style="${''}">${f}</button>`).join("")}
<input placeholder="Search…" oninput="Q=this.value.toLowerCase();renderTableOnly()" id=q>
</div>
<table><tr>${[["company","Company"],["role","Role"],["location","Location"],["pay","Pay"],["date","Applied"],["status","Status"],["next","Next step"]].map(([k,l])=>`<th onclick="sortBy('${k}')" style="cursor:pointer">${l} ${SK===k?(SD>0?"↑":"↓"):""}</th>`).join("")}</tr>
${a.map((x,i)=>`<tr><td class=co>${esc(x.company)}</td><td>${esc(x.role)}</td><td class=muted>${esc(x.location)}</td><td class=muted>${esc(x.pay)}</td><td class=muted>${esc(x.date)||"—"}</td><td><span class="pill ${cls2(x)}">${esc(x.status)}</span></td><td>${esc(x.next)}</td></tr>`).join("")}</table>
<p class=small>${all.filter(x=>x.date).length} submitted · ${a.length} tracked · jobs.rileyboughner.dev</p>`}
function sortBy(k){if(SK===k)SD*=-1;else{SK=k;SD=1}render()}
function renderTableOnly(){const q=document.querySelector('#q');const v=q?q.value:'';render();const nq=document.querySelector('#q');if(nq){nq.value=v;nq.focus();nq.setSelectionRange(v.length,v.length)}}
load();
</script></body></html>"""
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def sendj(self,obj,code=200,cookie=None):
        b=json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type","application/json")
        if cookie: self.send_header("Set-Cookie",cookie)
        self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        b=PAGE.encode(); self.send_response(200); self.send_header("Content-Type","text/html")
        self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        n=int(self.headers.get("Content-Length") or 0); data=json.loads(self.rfile.read(n) or b"{}")
        st=load()
        if self.path=="/api/state": pass
        else: return self.sendj({"error":"unknown"},404)
        return self.sendj(st)
os.makedirs(DATA,exist_ok=True); load()
ThreadingHTTPServer(("0.0.0.0",PORT),H).serve_forever()
