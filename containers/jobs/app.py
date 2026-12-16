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
.stat{background:#121212;border:1px solid #232323;border-radius:12px;padding:14px 20px}
.stat .v{font-size:24px;font-weight:650}.stat .l{color:#8a8a8a;font-size:11px;text-transform:uppercase;letter-spacing:.08em}</style></head><body>
<h1>Job applications</h1><div class=sub>Platform / DevSecOps · graduating May 2027</div><div id=app></div>
<script>
let S=null,F='all',Q='',SK='date',SD=-1;
async function api(p,b){const r=await fetch(p,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}
function esc(s){return String(s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
async function load(){try{S=await api("/api/state");render()}catch(e){auth(e.message)}}
function auth(mode){document.querySelector("#app").innerHTML=`<p>${mode==="setup"?"First visit: create the password.":"Enter password."}</p>
<input type=password id=pw> <button onclick=login("${mode}")>${mode==="setup"?"Create":"Log in"}</button>`}
async function login(mode){try{await api(mode==="setup"?"/api/setup":"/api/login",{password:document.querySelector("#pw").value});load()}catch(e){alert(e.message)}}
function render(){let a=S.applications.map((x,i)=>({...x,_i:i}));
if(F!=="all")a=a.filter(x=>cls2(x)===F);
if(Q)a=a.filter(x=>JSON.stringify(x).toLowerCase().includes(Q));
a.sort((x,y)=>String(x[SK]||"").localeCompare(String(y[SK]||""))*SD);
const all=S.applications;
const cls2=x=>x.date?"submitted":/progress/i.test(x.status)?"progress":"target";
document.querySelector("#app").innerHTML=`<div class=stats>
<div class=stat><div class=v>${all.filter(x=>x.date).length}</div><div class=l>Submitted</div></div>
<div class=stat><div class=v>${all.length}</div><div class=l>Tracked</div></div>
<div class=stat><div class=v>${all.filter(x=>!x.date).length}</div><div class=l>In queue</div></div></div>
<div class=row>
${["all","submitted","progress","target"].map(f=>`<button onclick="F='${f}';render()" style="${''}">${f}</button>`).join("")}
<input placeholder="Search…" oninput="Q=this.value.toLowerCase();renderTableOnly()" id=q>
</div>
<table><tr>${[["company","Company"],["role","Role"],["location","Location"],["pay","Pay"],["date","Applied"],["status","Status"],["next","Next step"]].map(([k,l])=>`<th onclick="sortBy('${k}')" style="cursor:pointer">${l} ${SK===k?(SD>0?"↑":"↓"):""}</th>`).join("")}<th></th></tr>
${a.map((x,i)=>`<tr><td class=co>${esc(x.company)}</td><td>${esc(x.role)}</td><td class=muted>${esc(x.location)}</td><td class=muted>${esc(x.pay)}</td><td class=muted>${esc(x.date)||"—"}</td><td><span class="pill ${cls2(x)}">${esc(x.status)}</span></td><td>${esc(x.next)}</td>
<td><button onclick=edit(${x._i})>Edit</button> <button onclick=del(${x._i})>×</button></td></tr>`).join("")}</table>
<div class=row><input id=c placeholder=Company><input id=r placeholder=Role><input id=l placeholder=Location><input id=p placeholder=Pay><input id=s placeholder=Status><input id=n placeholder="Next step"><button onclick=add()>Add</button></div>
<p class=small>${all.filter(x=>x.date).length} submitted · ${a.length} tracked · jobs.rileyboughner.dev</p>`}
function sortBy(k){if(SK===k)SD*=-1;else{SK=k;SD=1}render()}
function renderTableOnly(){const q=document.querySelector('#q');const v=q?q.value:'';render();const nq=document.querySelector('#q');if(nq){nq.value=v;nq.focus();nq.setSelectionRange(v.length,v.length)}}
async function add(){const g=id=>document.querySelector("#"+id).value.trim();if(!g("c"))return alert("Company required");
S=await api("/api/add",{company:g("c"),role:g("r"),location:g("l"),pay:g("p"),status:g("s"),next:g("n")});render()}
async function del(i){if(confirm("Delete?")){S=await api("/api/delete",{index:i});render()}}
async function edit(i){const x=S.applications[i];const status=prompt("Status:",x.status);if(status===null)return;
const next=prompt("Next step:",x.next);if(next===null)return;const dt=prompt("Applied date (YYYY-MM-DD, blank if not):",x.date);if(dt===null)return;
S=await api("/api/update",{index:i,status,next,date:dt});render()}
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
        a=auth(); cookie=self.headers.get("Cookie") or ""
        tok=cookie.split("session=")[-1].split(";")[0] if "session=" in cookie else ""
        if self.path=="/api/setup":
            if a: return self.sendj({"error":"already set up"},400)
            pw=str(data.get("password") or "")
            if len(pw)<4: return self.sendj({"error":"too short"},400)
            salt=secrets.token_hex(8); json.dump({"salt":salt,"hash":h(pw,salt)},open(AUTH,"w"))
            t=secrets.token_hex(16); SESSIONS.add(t)
            return self.sendj({"ok":True},cookie=f"session={t}; Path=/; HttpOnly; Max-Age=2592000")
        if self.path=="/api/login":
            if not a: return self.sendj({"error":"setup"},401)
            if h(str(data.get("password") or ""),a["salt"])!=a["hash"]: return self.sendj({"error":"wrong password"},401)
            t=secrets.token_hex(16); SESSIONS.add(t)
            return self.sendj({"ok":True},cookie=f"session={t}; Path=/; HttpOnly; Max-Age=2592000")
        if not a: return self.sendj({"error":"setup"},401)
        if tok not in SESSIONS: return self.sendj({"error":"login"},401)
        st=load()
        if self.path=="/api/state": pass
        elif self.path=="/api/add":
            st["applications"].append({k:str(data.get(k) or "")[:200] for k in
                ("company","role","location","pay","status","next")} | {"date":""})
            save(st)
        elif self.path=="/api/delete":
            i=data.get("index")
            if isinstance(i,int) and 0<=i<len(st["applications"]): st["applications"].pop(i); save(st)
        elif self.path=="/api/update":
            i=data.get("index")
            if isinstance(i,int) and 0<=i<len(st["applications"]):
                for k in ("status","next","date"):
                    if k in data: st["applications"][i][k]=str(data[k])[:200]
                save(st)
        else: return self.sendj({"error":"unknown"},404)
        return self.sendj(st)
os.makedirs(DATA,exist_ok=True); load()
ThreadingHTTPServer(("0.0.0.0",PORT),H).serve_forever()
