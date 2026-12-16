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
<title>Job applications</title><style>
body{font-family:system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:24px}
h1{font-size:22px}table{border-collapse:collapse;width:100%;font-size:14px}
td,th{border-bottom:1px solid #333;padding:8px;text-align:left;vertical-align:top}
input,button{background:#222;color:#eee;border:1px solid #444;border-radius:6px;padding:6px 8px}
button{cursor:pointer}.row{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}
.small{color:#999;font-size:12px}</style></head><body>
<h1>Job applications</h1><div id=app></div>
<script>
let S=null;
async function api(p,b){const r=await fetch(p,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}
function esc(s){return String(s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
async function load(){try{S=await api("/api/state");render()}catch(e){auth(e.message)}}
function auth(mode){document.querySelector("#app").innerHTML=`<p>${mode==="setup"?"First visit: create the password.":"Enter password."}</p>
<input type=password id=pw> <button onclick=login("${mode}")>${mode==="setup"?"Create":"Log in"}</button>`}
async function login(mode){try{await api(mode==="setup"?"/api/setup":"/api/login",{password:document.querySelector("#pw").value});load()}catch(e){alert(e.message)}}
function render(){const a=S.applications;
document.querySelector("#app").innerHTML=`<table><tr><th>Company</th><th>Role</th><th>Location</th><th>Pay</th><th>Applied</th><th>Status</th><th>Next step</th><th></th></tr>
${a.map((x,i)=>`<tr><td><b>${esc(x.company)}</b></td><td>${esc(x.role)}</td><td>${esc(x.location)}</td><td>${esc(x.pay)}</td><td>${esc(x.date)}</td><td>${esc(x.status)}</td><td>${esc(x.next)}</td>
<td><button onclick=edit(${i})>Edit</button> <button onclick=del(${i})>×</button></td></tr>`).join("")}</table>
<div class=row><input id=c placeholder=Company><input id=r placeholder=Role><input id=l placeholder=Location><input id=p placeholder=Pay><input id=s placeholder=Status><input id=n placeholder="Next step"><button onclick=add()>Add</button></div>
<p class=small>${a.filter(x=>x.date).length} submitted · ${a.length} tracked · jobs.rileyboughner.dev</p>`}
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
