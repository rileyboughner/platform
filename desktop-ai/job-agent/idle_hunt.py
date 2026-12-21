#!/usr/bin/env python3
"""Idle bug/security/policy hunting for Riley's desktop server mode.

The job agent calls run_until() only after an empty discovery cycle.
Every task is deadline-bounded and read-only: no auto-fixes, no login
attempts, no destructive probes, and no secret values in findings or
reports.  Jobs preempt by construction -- the caller gives this module
a deadline before the next job-discovery cycle and every subprocess /
network operation is capped by the time remaining.
"""
import ast
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_REPOS = [
    "loom", "mail", "photos", "recipes", "forge", "reel", "weave",
    "practice", "beast", "weave-tui", "movie-wheel", "class", "platform",
]
DEFAULT_HOSTS = [
    "loom.rileyboughner.dev", "calendar.rileyboughner.dev",
    "tasks.rileyboughner.dev", "inbox.rileyboughner.dev",
    "photos.rileyboughner.dev", "recipes.rileyboughner.dev",
    "forge.rileyboughner.dev", "goals.rileyboughner.dev",
    "reel.rileyboughner.dev", "weave.rileyboughner.dev",
    "practice.rileyboughner.dev", "beast.rileyboughner.dev",
    "dashboard.rileyboughner.dev", "git.rileyboughner.dev",
    "home.rileyboughner.dev", "jobs.rileyboughner.dev",
    "rileyboughner.dev", "www.rileyboughner.dev",
]
TASK_ORDER = ["static", "logs", "cve", "exposure", "policy"]
TASK_COOLDOWNS = {
    "static": 24 * 3600,
    "logs": 6 * 3600,
    "cve": 24 * 3600,
    "exposure": 6 * 3600,
    "policy": 24 * 3600,
}
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
SKIP_DIRS = {
    ".git", "node_modules", "dist", "build", ".next", ".venv", "venv",
    "__pycache__", ".gradle", ".kotlin", "target", "coverage", ".cache",
}
BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip",
    ".gz", ".tar", ".xz", ".bz2", ".7z", ".mp3", ".mp4", ".mkv", ".mov",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".so", ".dll", ".exe",
    ".class", ".jar", ".apk", ".db", ".sqlite", ".sqlite3", ".pyc",
}
SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("generic-bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{24,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("assigned-secret", re.compile(
        r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|private[_-]?key)"
        r"\s*[:=]\s*['\"][^'\"\s]{12,}['\"]")),
    ("url-credential", re.compile(r"https?://[^\s/@:]+:[^\s/@]{8,}@")),
]
REDACTIONS = [
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+"), r"\1[redacted]"),
    (re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|private[_-]?key)"
                r"(\s*[:=]\s*)['\"]?[^'\"\s,;]{8,}"), r"\1\2[redacted]"),
    (re.compile(r"https?://[^\s/@:]+:[^\s/@]+@"), "https://[redacted]@"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[redacted-token]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[redacted-token]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[redacted-jwt]"),
    (re.compile(r"\b[A-Za-z0-9+/=_-]{40,}\b"), "[redacted-long-value]"),
]


def redact(text, limit=240):
    out = str(text or "")
    for pat, repl in REDACTIONS:
        out = pat.sub(repl, out)
    out = re.sub(r"\s+", " ", out).strip()
    return out[:limit]


def finding(task, severity, title, location="", evidence="", recommendation=""):
    key_src = "|".join([task, title, location, evidence[:120]])
    return {
        "key": hashlib.sha256(key_src.encode()).hexdigest()[:20],
        "task": task,
        "severity": severity if severity in SEVERITY_RANK else "info",
        "title": title,
        "location": location,
        "evidence": redact(evidence),
        "recommendation": recommendation,
    }


class IdleHunter:
    def __init__(self, base, cfg, log, status, ssh_cmd, flag):
        self.base = Path(base)
        self.cfg = cfg
        self.hcfg = cfg.get("idle_hunt", {}) or {}
        self.log = log
        self.status = status
        self.ssh_cmd = ssh_cmd
        self.flag = Path(flag)
        self.root = self.base / "idle-hunt"
        self.repos_dir = self.root / "repos"
        self.reports_dir = self.root / "reports"
        self.state_path = self.root / "state.json"
        self.findings_path = self.root / "findings.jsonl"
        self.repos = self.hcfg.get("repos") or DEFAULT_REPOS
        self.hosts = self.hcfg.get("hosts") or DEFAULT_HOSTS
        self.deadline = 0.0
        self.run_findings = []
        self.run_tasks = []
        self.run_notes = []
        self.suppressed = 0
        self.triage = ""
        self.started = None

    # ---------- state / reporting ----------
    def load_state(self):
        try:
            return json.loads(self.state_path.read_text())
        except Exception:
            return {"next_repo": 0, "last_completed": {}, "finding_keys": [], "runs": []}

    def save_state(self, state):
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        tmp.replace(self.state_path)

    def remaining(self):
        return max(0.0, self.deadline - time.time())

    def alive(self, reserve=3):
        return self.flag.exists() and self.remaining() > reserve

    def add_findings(self, state, new_findings):
        known = set(state.get("finding_keys", []))
        added = []
        for item in new_findings:
            if item["key"] in known:
                self.suppressed += 1
                continue
            known.add(item["key"])
            added.append(item)
            self.run_findings.append(item)
        state["finding_keys"] = sorted(known)[-5000:]
        if added:
            self.root.mkdir(parents=True, exist_ok=True)
            with open(self.findings_path, "a") as fh:
                for item in added:
                    fh.write(json.dumps({**item, "seen_at": datetime.now().isoformat(timespec="seconds")}) + "\n")
        return added

    def write_report(self, state, final=False):
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        stamp = self.started.strftime("%Y-%m-%d-%H%M%S")
        path = self.reports_dir / f"idle-hunt-{stamp}.md"
        counts = Counter(f["severity"] for f in self.run_findings)
        lines = [
            "# Idle bug / security / policy hunt",
            "",
            f"- Started: {self.started.isoformat(timespec='seconds')}",
            f"- Status: {'complete for this idle window' if final else 'in progress (incremental report)'}",
            "- Tasks run: " + (", ".join(
                f"{name} x{count}" if count > 1 else name
                for name, count in Counter(self.run_tasks).items()) or "none yet"),
            f"- New findings: {len(self.run_findings)} "
            f"(critical {counts.get('critical', 0)}, high {counts.get('high', 0)}, "
            f"medium {counts.get('medium', 0)}, low {counts.get('low', 0)}, info {counts.get('info', 0)}); "
            f"previously seen suppressed: {self.suppressed}",
            "- Scope: Riley's own fleet/server/desktop only. Read-only, report-only, nothing auto-fixed.",
            "- Secret handling: locations/types only; matched values are never written to this report.",
            "",
        ]
        if self.run_notes:
            lines += ["## Run notes", ""]
            lines += [f"- {redact(note, 500)}" for note in self.run_notes]
            lines.append("")
        if self.triage:
            lines += ["## qwen3:8b triage", "", redact(self.triage, 4000), ""]
        lines += ["## Findings", ""]
        if not self.run_findings:
            lines.append("No new findings in the completed portion of this batch.")
        else:
            ordered = sorted(self.run_findings,
                               key=lambda f: (SEVERITY_RANK[f["severity"]], f["task"], f["location"]))
            for item in ordered:
                lines.append(f"### [{item['severity'].upper()}] {item['title']}")
                lines.append(f"- Task: {item['task']}")
                if item["location"]:
                    lines.append(f"- Location: `{item['location']}`")
                if item["evidence"]:
                    lines.append(f"- Evidence (redacted): {item['evidence']}")
                if item["recommendation"]:
                    lines.append(f"- Next step: {item['recommendation']}")
                lines.append("")
        lines += [
            "## Limitations",
            "",
            "- Credentialed per-user isolation was not probed with Riley/admin passwords; "
            "policy checks use unauthenticated GETs plus code/config inspection. "
            "Dedicated throwaway test accounts would make that check stronger.",
            "- Static/log/CVE findings are candidates for review, not proof of exploitability.",
            "",
        ]
        text = "\n".join(lines)
        path.write_text(text)
        (self.reports_dir / "latest.md").write_text(text)
        state["latest_report"] = str(path)
        return path

    def sync_report(self, path):
        if not self.hcfg.get("sync_report", True) or self.remaining() < 8:
            return False
        dest_dir = self.hcfg.get(
            "report_server_dir",
            "/mnt/tank/files/rileyboughner/Documents/Idle Hunt")
        try:
            self.ssh_cmd(f"mkdir -p {shlex_quote(dest_dir)}", timeout=max(5, min(30, int(self.remaining()))))
            rsync = shutil.which("rsync") or "rsync"
            key = os.path.expanduser(self.cfg["server_key"])
            cmd = [rsync, "-az", "-e",
                   f"ssh -o BatchMode=yes -o ConnectTimeout=10 -i {key}",
                   str(path), str(self.reports_dir / "latest.md"),
                   f"{self.cfg['server_ssh']}:{dest_dir}/"]
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=max(5, min(60, int(self.remaining()))))
            if r.returncode == 0:
                self.run_notes.append(f"Report synced to server Documents/Idle Hunt/{path.name}.")
                return True
            self.run_notes.append("Report sync to server failed; local desktop report is authoritative.")
        except Exception as exc:
            self.run_notes.append(f"Report sync skipped: {type(exc).__name__}.")
        return False

    def set_status(self, activity, hunt_state="hunting"):
        counts = Counter(f["severity"] for f in self.run_findings)
        summary = (f"{len(self.run_findings)} new "
                   f"({counts.get('critical', 0)} critical, {counts.get('high', 0)} high, "
                   f"{counts.get('medium', 0)} medium)")
        self.status(state=hunt_state, current="idle bug/security hunt",
                    activity=activity, queue=0, queue_items=[],
                    hunt_state=hunt_state, hunt_activity=activity,
                    hunt_summary=summary,
                    hunt_report=str(self.reports_dir / "latest.md"))

    # ---------- subprocess / network helpers ----------
    def run_cmd(self, cmd, cwd=None, timeout=60, stdin=None):
        budget = max(1, min(timeout, int(self.remaining()) - 2))
        return subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True,
                              text=True, timeout=budget)

    def ensure_repo(self, name):
        self.repos_dir.mkdir(parents=True, exist_ok=True)
        path = self.repos_dir / name
        url = f"https://git.rileyboughner.dev/rileyboughner/{name}.git"
        git = shutil.which("git") or "git"
        try:
            if (path / ".git").exists():
                self.run_cmd([git, "-C", str(path), "fetch", "--depth", "1", "origin"],
                             timeout=90)
                self.run_cmd([git, "-C", str(path), "reset", "--hard", "FETCH_HEAD"],
                             timeout=30)
            else:
                if path.exists():
                    shutil.rmtree(path)
                self.run_cmd([git, "clone", "--depth", "1", url, str(path)], timeout=180)
        except Exception as exc:
            self.run_notes.append(f"Repo {name} clone/update failed: {type(exc).__name__}.")
            return None
        return path if path.exists() else None

    def iter_files(self, root, max_bytes=512_000):
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for filename in filenames:
                if not self.alive():
                    return
                path = Path(dirpath) / filename
                if path.suffix.lower() in BINARY_EXTS or path.name.endswith(".min.js"):
                    continue
                try:
                    if path.stat().st_size > max_bytes:
                        continue
                except OSError:
                    continue
                yield path

    def read_text(self, path):
        try:
            return path.read_text(errors="replace")
        except OSError:
            return ""

    # ---------- 1. static analysis ----------
    def task_static(self, state):
        idx = int(state.get("next_repo", 0)) % len(self.repos)
        repo = self.repos[idx]
        state["next_repo"] = idx + 1
        if state["next_repo"] >= len(self.repos):
            state["next_repo"] = 0
            state.setdefault("last_completed", {})["static"] = time.time()
        self.set_status(f"bug hunt: static scan {repo}")
        path = self.ensure_repo(repo)
        if path is None:
            return [finding("static", "info", f"Could not clone/update {repo}",
                            repo, "Gitea clone/update failed in idle window",
                            "Check Gitea reachability from desktop.")]
        rules = [
            ("eval-exec", "high", re.compile(r"(?<![\w.])(?:eval|exec)\s*\(|new\s+Function\s*\("),
             "Dynamic code execution", "Confirm input is never user-controlled; prefer explicit parsing/dispatch."),
            ("shell-true", "high", re.compile(r"shell\s*=\s*True|os\.system\s*\(|popen\s*\("),
             "Shell command execution", "Use argv arrays and validate every interpolated value."),
            ("unsafe-deserialize", "high", re.compile(r"pickle\.loads?|yaml\.load\s*\((?![^)]*SafeLoader)|marshal\.loads?"),
             "Unsafe deserialization", "Use JSON or yaml.safe_load for untrusted data."),
            ("sql-format", "high", re.compile(r"(?i)(?:execute|executemany|query)\s*\(\s*(?:f['\"]|['\"][^'\"]*['\"]\s*(?:%|\+|\.format))"),
             "SQL built by string formatting", "Use bound parameters."),
            ("tls-verify-off", "high", re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true"),
             "TLS verification disabled", "Restore certificate verification."),
            ("inner-html", "medium", re.compile(r"\.innerHTML\s*=|dangerouslySetInnerHTML|document\.write\s*\("),
             "HTML injection sink", "Escape/sanitize or build DOM nodes with textContent."),
            ("cors-wildcard", "medium", re.compile(r"Access-Control-Allow-Origin['\"]?\s*[:=]\s*['\"]\*|allow_origins\s*=\s*\[['\"]\*"),
             "Wildcard CORS", "Restrict origins, especially if credentials are allowed."),
            ("debug-on", "medium", re.compile(r"(?i)\bdebug\s*[:=]\s*(?:true|1)\b|FLASK_DEBUG\s*=\s*1"),
             "Debug mode enabled in code/config", "Ensure production cannot inherit debug mode."),
            ("bind-all", "low", re.compile(r"0\.0\.0\.0|::/0|hostNetwork\s*:\s*true"),
             "Wildcard bind / host networking", "Confirm exposure is intentional and firewalled."),
            ("weak-hash", "low", re.compile(r"\b(?:md5|sha1)\s*\(|createHash\(['\"](?:md5|sha1)['\"]\)"),
             "Weak hash use", "Use SHA-256+ for integrity and a password KDF for passwords."),
            ("insecure-random", "medium", re.compile(r"(?i)(?:token|secret|password|session|nonce|otp)[^\n]{0,80}(?:Math\.random|random\.random|random\.randint)"),
             "Non-cryptographic random near security value", "Use secrets/crypto.randomBytes."),
            ("curl-pipe-shell", "high", re.compile(r"curl[^\n|]*\|\s*(?:ba)?sh|wget[^\n|]*\|\s*(?:ba)?sh"),
             "Download piped to shell", "Pin and verify downloads before execution."),
            ("latest-image", "low", re.compile(r"(?i)^\s*image\s*:\s*\S+:latest\s*$|FROM\s+\S+:latest\b", re.M),
             "Unpinned latest container image", "Pin a version/digest for reproducible deploys."),
            ("privileged", "high", re.compile(r"privileged\s*:\s*true|runAsUser\s*:\s*0\b|user\s*:\s*['\"]?root['\"]?\s*$", re.M),
             "Privileged/root container setting", "Drop privileges unless the workload truly requires them."),
            ("todo-fixme", "info", re.compile(r"\b(?:TODO|FIXME|XXX|HACK)\b"),
             "Deferred-work marker", "Review whether this is a known bug or stale note."),
        ]
        findings = []
        files_scanned = 0
        for file_path in self.iter_files(path):
            if len(findings) >= 250:
                self.run_notes.append(f"Static scan {repo} capped at 250 findings.")
                break
            rel = f"{repo}/{file_path.relative_to(path)}"
            if repo == "platform" and rel.startswith("platform/dotfiles/"):
                continue
            text = self.read_text(file_path)
            if not text:
                continue
            files_scanned += 1
            if file_path.suffix == ".py":
                try:
                    ast.parse(text, filename=str(file_path))
                except SyntaxError as exc:
                    findings.append(finding(
                        "static", "high", "Python syntax error", f"{rel}:{exc.lineno or 1}",
                        exc.msg, "Fix syntax or remove dead file."))
            if file_path.suffix == ".json" and file_path.name not in {"package-lock.json"}:
                try:
                    json.loads(text)
                except Exception as exc:
                    findings.append(finding(
                        "static", "medium", "Invalid JSON", rel, str(exc)[:160],
                        "Fix or remove the malformed JSON file."))
            if file_path.suffix in {".sh", ".bash"} and self.alive():
                bash = "/run/current-system/sw/bin/bash"
                if Path(bash).exists():
                    try:
                        r = self.run_cmd([bash, "-n", str(file_path)], timeout=10)
                        if r.returncode != 0:
                            findings.append(finding(
                                "static", "medium", "Shell syntax error", rel,
                                (r.stderr or "bash -n failed")[:200],
                                "Fix shell syntax."))
                    except Exception:
                        pass
            inner_html = []
            for line_no, line in enumerate(text.splitlines(), 1):
                if len(line) > 2000:
                    continue
                for rule_id, severity, pattern, title, recommendation in rules:
                    if rule_id == "inner-html" and pattern.search(line):
                        inner_html.append((line_no, line))
                        continue
                    if pattern.search(line):
                        # TODOs are numerous; keep them as one info item per file.
                        if rule_id == "todo-fixme" and any(
                                f["title"] == title and f["location"].startswith(rel + ":")
                                for f in findings):
                            continue
                        sev = severity
                        if rule_id == "sql-format" and re.search(
                                r"\{(?:table|col|column|cols)\}", line) and not re.search(
                                r"(?i)user|request|input|params|args", line):
                            sev = "low"
                        findings.append(finding(
                            "static", sev, title, f"{rel}:{line_no}",
                            line, recommendation))
                for secret_type, pattern in SECRET_PATTERNS:
                    if pattern.search(line):
                        findings.append(finding(
                            "static", "critical", f"Possible committed secret ({secret_type})",
                            f"{rel}:{line_no}", "[matched value withheld]",
                            "Rotate if real, remove from history, move to secret storage."))
                        break
            if inner_html:
                risky = [(n, l) for n, l in inner_html
                         if "${" in l and "esc(" not in l and 'innerHTML=""' not in l.replace(" ", "")]
                first_no, first_line = (risky or inner_html)[0]
                findings.append(finding(
                    "static", "medium" if risky else "low",
                    f"HTML injection sink x{len(inner_html)} in file",
                    f"{rel}:{first_no}", first_line,
                    "Escape/sanitize interpolated values or build DOM nodes with textContent."))
        self.run_notes.append(f"Static scan {repo}: {files_scanned} text files scanned.")
        return findings

    # ---------- 2. log mining ----------
    def task_logs(self, state):
        self.set_status("bug hunt: mining fleet/server logs")
        script = r'''
set +e
echo "=== kubectl fleet ==="
kubectl -n fleet get pods --no-headers 2>/dev/null | head -80
for pod in $(kubectl -n fleet get pods -o name 2>/dev/null | sed 's#pod/##' | head -40); do
  echo "--- k8s/$pod ---"
  kubectl -n fleet logs "$pod" --all-containers=true --since=24h --tail=300 2>/dev/null
done
echo "=== docker ==="
docker ps --format '{{.Names}} {{.Status}}' 2>/dev/null | head -80
for name in $(docker ps --format '{{.Names}}' 2>/dev/null | head -40); do
  echo "--- docker/$name ---"
  docker logs --since 24h --tail 300 "$name" 2>&1
done
echo "=== journal user warnings ==="
journalctl --user -p warning --since "-24 hours" -n 500 --no-pager 2>/dev/null
echo "=== failed units ==="
systemctl --failed --no-legend 2>/dev/null | head -50
systemctl --user --failed --no-legend 2>/dev/null | head -50
'''
        try:
            r = self.ssh_cmd("bash -s", timeout=max(10, min(180, int(self.remaining()) - 5)),
                             stdin=script)
            output = (r.stdout or "")[-2_000_000:]
        except Exception as exc:
            return [finding("logs", "info", "Log collection failed", "server",
                            type(exc).__name__, "Check desktop-to-server SSH.")]
        interesting = re.compile(
            r"(?i)\b(error|exception|traceback|fatal|panic|failed|failure|denied|"
            r"unauthorized|forbidden|timeout|timed out|refused|unavailable|"
            r"crash|oom|killed|warning|warn)\b|\b5\d\d\b")
        clusters = {}
        source = "server"
        for raw in output.splitlines():
            if raw.startswith("--- ") and raw.endswith(" ---"):
                source = raw[4:-4]
                continue
            if not interesting.search(raw):
                continue
            clean = redact(raw, 500)
            normalized = re.sub(r"\b\d{4}-\d{2}-\d{2}[T ][0-9:.+-]+Z?\b", "<time>", clean)
            normalized = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", "<uuid>", normalized, flags=re.I)
            normalized = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b", "<ip>", normalized)
            normalized = re.sub(r"\b[0-9a-f]{16,}\b", "<hex>", normalized, flags=re.I)
            normalized = re.sub(r"\b\d+(?:\.\d+)?(?:ms|s|m|h)?\b", "<n>", normalized)
            key = (source.split("/")[0], normalized[:240].lower())
            bucket = clusters.setdefault(key, {"count": 0, "source": source,
                                               "example": clean, "pattern": normalized})
            bucket["count"] += 1
        findings = []
        for bucket in sorted(clusters.values(), key=lambda b: -b["count"])[:60]:
            severe = bool(re.search(r"(?i)traceback|fatal|panic|crash|oom|killed|unauthorized|denied",
                                    bucket["example"]))
            if bucket["count"] < 3 and not severe:
                continue
            severity = "high" if severe and bucket["count"] >= 5 else \
                "medium" if bucket["count"] >= 10 or severe else "low"
            findings.append(finding(
                "logs", severity,
                f"Recurring log issue x{bucket['count']}",
                bucket["source"], bucket["example"],
                "Inspect the service around the first occurrence; fix root cause or silence expected noise."))
        self.run_notes.append(
            f"Log mining: {len(output.splitlines())} lines reviewed, "
            f"{len(clusters)} normalized issue clusters.")
        return findings

    # ---------- 3. dependency CVEs ----------
    def parse_dependencies(self, repo, root):
        deps = []
        for path in self.iter_files(root, max_bytes=2_000_000):
            rel = path.relative_to(root)
            name = path.name
            text = self.read_text(path)
            if name.startswith("requirements") and name.endswith(".txt"):
                for line in text.splitlines():
                    m = re.match(r"\s*([A-Za-z0-9_.-]+)(?:\[[^\]]+\])?\s*==\s*([^\s;]+)", line)
                    if m:
                        deps.append(("PyPI", m.group(1), m.group(2), f"{repo}/{rel}"))
            elif name == "package-lock.json":
                try:
                    data = json.loads(text)
                    for pkg_path, meta in (data.get("packages") or {}).items():
                        if pkg_path.startswith("node_modules/") and meta.get("version"):
                            deps.append(("npm", pkg_path.split("node_modules/")[-1],
                                         str(meta["version"]), f"{repo}/{rel}"))
                except Exception:
                    pass
            elif name == "package.json":
                try:
                    data = json.loads(text)
                    for section in ("dependencies", "devDependencies"):
                        for pkg, version in (data.get(section) or {}).items():
                            exact = re.sub(r"^[\^~>=<\s]+", "", str(version)).split(" ")[0]
                            if re.match(r"^\d+\.\d+\.\d+", exact):
                                deps.append(("npm", pkg, exact, f"{repo}/{rel}"))
                except Exception:
                    pass
            elif name == "go.mod":
                for line in text.splitlines():
                    m = re.match(r"\s*(?:require\s+)?([\w./-]+)\s+(v\d+\.\d+\.\d+[^\s]*)", line)
                    if m and "." in m.group(1):
                        deps.append(("Go", m.group(1), m.group(2), f"{repo}/{rel}"))
            elif name == "Cargo.lock":
                current = None
                for line in text.splitlines():
                    m = re.match(r'name\s*=\s*"([^"]+)"', line)
                    if m:
                        current = m.group(1)
                    m = re.match(r'version\s*=\s*"([^"]+)"', line)
                    if m and current:
                        deps.append(("crates.io", current, m.group(1), f"{repo}/{rel}"))
                        current = None
        if any(d[3].endswith("package-lock.json") for d in deps):
            deps = [d for d in deps if not d[3].endswith("package.json")]
        uniq = {}
        for dep in deps:
            uniq.setdefault(dep[:3], dep)
        return list(uniq.values())

    def task_cve(self, state):
        self.set_status("bug hunt: dependency CVE audit")
        all_deps = []
        for repo in self.repos:
            if not self.alive():
                break
            path = self.repos_dir / repo
            if not path.exists():
                path = self.ensure_repo(repo)
            if path:
                all_deps.extend(self.parse_dependencies(repo, path))
        # OSV batch endpoint accepts bounded batches; cap one idle batch.
        all_deps = all_deps[:800]
        self.run_notes.append(f"CVE audit: {len(all_deps)} exact dependency versions checked via OSV.")
        if not all_deps:
            return [finding("cve", "info", "No exact dependency versions found",
                            "fleet repos", "Manifests may use ranges or unpinned images",
                            "Pin dependencies so CVE auditing is reliable.")]
        findings = []
        for start in range(0, len(all_deps), 100):
            if not self.alive():
                break
            chunk = all_deps[start:start + 100]
            payload = {"queries": [
                {"package": {"ecosystem": eco, "name": pkg}, "version": version}
                for eco, pkg, version, _ in chunk]}
            try:
                req = urllib.request.Request(
                    "https://api.osv.dev/v1/querybatch",
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json",
                             "User-Agent": "riley-idle-hunt/1.0"})
                with urllib.request.urlopen(req, timeout=max(5, min(45, int(self.remaining()) - 3))) as resp:
                    results = json.loads(resp.read()).get("results", [])
            except Exception as exc:
                self.run_notes.append(f"OSV query failed: {type(exc).__name__}.")
                break
            for dep, result in zip(chunk, results):
                eco, pkg, version, location = dep
                for vuln in (result.get("vulns") or [])[:5]:
                    vuln_id = vuln.get("id", "unknown")
                    summary = ""
                    severity = "medium"
                    if self.alive() and len(findings) < 80:
                        try:
                            req = urllib.request.Request(
                                f"https://api.osv.dev/v1/vulns/{urllib.parse.quote(vuln_id)}",
                                headers={"User-Agent": "riley-idle-hunt/1.0"})
                            with urllib.request.urlopen(
                                    req, timeout=max(5, min(20, int(self.remaining()) - 3))) as resp:
                                detail = json.loads(resp.read())
                            summary = detail.get("summary") or detail.get("details", "")[:180]
                            sev = json.dumps(detail.get("severity", [])).lower()
                            db_sev = str((detail.get("database_specific") or {}).get("severity", "")).lower()
                            if "critical" in db_sev:
                                severity = "critical"
                            elif "high" in db_sev:
                                severity = "high"
                            elif "low" in db_sev:
                                severity = "low"
                        except Exception:
                            pass
                    findings.append(finding(
                        "cve", severity, f"{pkg} {version}: {vuln_id}",
                        location, summary or f"{eco} dependency has a known vulnerability record.",
                        "Upgrade to a fixed version and retest; check OSV/GHSA guidance."))
        return findings

    # ---------- 4. exposure audit ----------
    def https_probe(self, host):
        context = ssl.create_default_context()
        cert_days = None
        with socket.create_connection((host, 443), timeout=8) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
                not_after = cert.get("notAfter")
                if not_after:
                    expiry = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z")
                    expiry = expiry.replace(tzinfo=timezone.utc)
                    cert_days = (expiry - datetime.now(timezone.utc)).days
                conn = http.client.HTTPSConnection(host, 443, timeout=8, context=context)
                conn.request("GET", "/", headers={"User-Agent": "riley-idle-hunt/1.0"})
                resp = conn.getresponse()
                body = resp.read(8192)
                headers = {k.lower(): v for k, v in resp.getheaders()}
                cookies = [v for k, v in resp.getheaders() if k.lower() == "set-cookie"]
                conn.close()
                return resp.status, headers, cookies, body, cert_days

    def task_exposure(self, state):
        self.set_status("bug hunt: exposed service/TLS/header audit")
        findings = []
        for host in self.hosts:
            if not self.alive():
                break
            try:
                status, headers, cookies, body, cert_days = self.https_probe(host)
            except Exception as exc:
                findings.append(finding(
                    "exposure", "medium", "HTTPS probe failed", host,
                    type(exc).__name__, "Check DNS/tunnel/service health."))
                continue
            if cert_days is not None and cert_days < 30:
                findings.append(finding(
                    "exposure", "high" if cert_days < 7 else "medium",
                    "TLS certificate expires soon", host, f"{cert_days} days remaining",
                    "Verify automatic renewal."))
            required = {
                "strict-transport-security": ("medium", "Missing HSTS"),
                "x-content-type-options": ("low", "Missing X-Content-Type-Options"),
                "content-security-policy": ("low", "Missing Content-Security-Policy"),
                "referrer-policy": ("info", "Missing Referrer-Policy"),
            }
            for header, (severity, title) in required.items():
                if header not in headers:
                    findings.append(finding(
                        "exposure", severity, title, host,
                        f"HTTPS {status}; header absent",
                        "Add the header at the app or tunnel/reverse-proxy layer."))
            if "x-frame-options" not in headers and "frame-ancestors" not in headers.get("content-security-policy", ""):
                findings.append(finding(
                    "exposure", "low", "No clickjacking frame policy", host,
                    f"HTTPS {status}", "Add frame-ancestors or X-Frame-Options."))
            for cookie in cookies:
                lower = cookie.lower()
                missing = [flag for flag in ("secure", "httponly", "samesite") if flag not in lower]
                if missing:
                    findings.append(finding(
                        "exposure", "medium", "Cookie missing security flags", host,
                        "Missing: " + ", ".join(missing),
                        "Set Secure, HttpOnly, and SameSite on session cookies."))
            if headers.get("server"):
                findings.append(finding(
                    "exposure", "info", "Server header disclosed", host,
                    headers["server"][:120], "Consider suppressing version disclosure."))
            # HTTP should redirect to HTTPS, not serve content.
            try:
                conn = http.client.HTTPConnection(host, 80, timeout=6)
                conn.request("GET", "/", headers={"User-Agent": "riley-idle-hunt/1.0"})
                resp = conn.getresponse()
                resp.read(2048)
                location = resp.getheader("Location") or ""
                conn.close()
                if resp.status < 300 or resp.status >= 400 or not location.startswith("https://"):
                    findings.append(finding(
                        "exposure", "medium", "HTTP does not redirect to HTTPS", host,
                        f"HTTP {resp.status}; Location={location[:120]}",
                        "Force HTTPS redirect at Cloudflare/tunnel/app."))
            except Exception:
                pass
        # Listening-socket inventory on server + desktop. This is not a
        # port scan; it reads the hosts' own socket tables over SSH/locally.
        inventories = []
        try:
            r = self.ssh_cmd("ss -lntup 2>/dev/null | head -200",
                             timeout=max(5, min(30, int(self.remaining()) - 3)))
            inventories.append(("server", r.stdout or ""))
        except Exception:
            pass
        try:
            r = self.run_cmd(["ss", "-lntup"], timeout=15)
            inventories.append(("desktop", r.stdout or ""))
        except Exception:
            pass
        sensitive_ports = {2375: "Docker API", 5432: "PostgreSQL", 6379: "Redis",
                           27017: "MongoDB", 11434: "Ollama", 9200: "Elasticsearch"}
        for host_name, output in inventories:
            wildcard = []
            for line in output.splitlines():
                m = re.search(r"\b(0\.0\.0\.0|\[::\]|\*):(\d+)\b", line)
                if not m:
                    continue
                port = int(m.group(2))
                wildcard.append(port)
                if port in sensitive_ports:
                    findings.append(finding(
                        "exposure", "high",
                        f"{sensitive_ports[port]} listening on wildcard address",
                        f"{host_name}:{port}", redact(line),
                        "Bind to loopback/tailnet or firewall it."))
            self.run_notes.append(
                f"Exposure inventory {host_name}: {len(set(wildcard))} wildcard TCP/UDP ports "
                f"({', '.join(str(p) for p in sorted(set(wildcard))[:40])}).")
        return findings

    # ---------- 5. policy / isolation / auth ----------
    def task_policy(self, state):
        self.set_status("bug hunt: policy/isolation/auth audit")
        findings = []
        probes = {
            "loom.rileyboughner.dev": ["/api/me", "/api/events", "/api/tasks", "/api/files", "/api/admin/users"],
            "calendar.rileyboughner.dev": ["/api/me", "/api/events"],
            "tasks.rileyboughner.dev": ["/api/me", "/api/tasks"],
            "inbox.rileyboughner.dev": ["/api/me", "/api/messages", "/api/accounts", "/api/admin/users"],
            "photos.rileyboughner.dev": ["/api/me", "/api/assets", "/api/admin/users"],
            "recipes.rileyboughner.dev": ["/api/me", "/api/recipes", "/api/admin/users"],
            "forge.rileyboughner.dev": ["/api/me", "/api/workouts", "/api/admin/users"],
            "goals.rileyboughner.dev": ["/api/me", "/api/goals", "/api/admin/users"],
            "reel.rileyboughner.dev": ["/api/me", "/api/admin/users", "/api/settings"],
            "weave.rileyboughner.dev": ["/api/me", "/api/admin/users", "/api/settings"],
            "dashboard.rileyboughner.dev": ["/api/me", "/api/users", "/api/platform-settings", "/api/services"],
            "jobs.rileyboughner.dev": ["/api/applications", "/api/admin/users"],
        }
        sensitive = re.compile(r"(?i)\"(?:email|username|user_id|owner|password|token|secret|"
                               r"applications|messages|events|tasks|files)\"\s*:")
        for host, paths in probes.items():
            for path in paths:
                if not self.alive():
                    break
                url = f"https://{host}{path}"
                try:
                    req = urllib.request.Request(
                        url, headers={"User-Agent": "riley-idle-hunt/1.0",
                                      "Accept": "application/json"})
                    with urllib.request.urlopen(
                            req, timeout=max(4, min(12, int(self.remaining()) - 3))) as resp:
                        status = resp.status
                        body = resp.read(16384).decode("utf-8", "replace")
                except urllib.error.HTTPError as exc:
                    status = exc.code
                    try:
                        body = exc.read(4096).decode("utf-8", "replace")
                    except Exception:
                        body = ""
                except Exception:
                    continue
                if status == 200 and sensitive.search(body):
                    findings.append(finding(
                        "policy", "critical",
                        "Unauthenticated API returned sensitive-looking data",
                        url, "HTTP 200 with sensitive JSON keys (values withheld)",
                        "Require authentication and per-user authorization on this endpoint."))
                elif status == 200 and path.startswith("/api/admin") and \
                        ("application/json" in str(resp.headers.get("Content-Type", "")).lower()
                         if 'resp' in locals() else False):
                    findings.append(finding(
                        "policy", "high", "Unauthenticated admin endpoint returned 200",
                        url, "HTTP 200 (body withheld)",
                        "Require admin authentication/authorization."))
        # Code/config policy inspection across cloned fleet repos.
        access_terms = Counter()
        for repo in self.repos:
            if not self.alive():
                break
            root = self.repos_dir / repo
            if not root.exists():
                continue
            # Committed env/secret-shaped files (names only).
            try:
                git = shutil.which("git") or "git"
                r = self.run_cmd([git, "-C", str(root), "ls-files"], timeout=20)
                for rel in (r.stdout or "").splitlines():
                    base = Path(rel).name.lower()
                    if base == ".env" or base.startswith(".env.") and not base.endswith((".example", ".sample")):
                        findings.append(finding(
                            "policy", "high", "Environment file tracked in git",
                            f"{repo}/{rel}", "Filename only; contents not read into report",
                            "Remove from git, rotate contained secrets, add ignore rule."))
                    if base in {"id_rsa", "id_ed25519"} or base.endswith((".pem", ".key", ".p12")):
                        findings.append(finding(
                            "policy", "critical", "Key material tracked in git",
                            f"{repo}/{rel}", "Filename only; contents withheld",
                            "Rotate the key and purge it from history."))
            except Exception:
                pass
            for path in self.iter_files(root):
                if len(findings) >= 250:
                    break
                rel = f"{repo}/{path.relative_to(root)}"
                text = self.read_text(path)
                if not text:
                    continue
                for term in ("app_access", "access_chip", "allowed_apps", "is_admin",
                             "admin role", "per-user", "owner_id", "user_id"):
                    if term in text:
                        access_terms[term] += 1
                inner_html = []
            for line_no, line in enumerate(text.splitlines(), 1):
                    for secret_type, pattern in SECRET_PATTERNS:
                        if pattern.search(line):
                            findings.append(finding(
                                "policy", "critical",
                                f"Possible secret in repo/log surface ({secret_type})",
                                f"{rel}:{line_no}", "[matched value withheld]",
                                "Rotate if real; move to secret storage and purge history."))
                            break
                    if re.search(r"(?i)\bif\s+.*\bis_admin\b.*\bor\b.*\b(?:user|owner|username)\b", line) or \
                       re.search(r"(?i)\badmin\b.*(?:see|access|read).*(?:all|every).*user", line):
                        findings.append(finding(
                            "policy", "medium",
                            "Admin-or-owner authorization pattern needs isolation review",
                            f"{rel}:{line_no}", line,
                            "Verify admin role does not expose another user's private data."))
                    if re.search(r"(?i)select\s+.+\s+from\s+(?:messages|events|tasks|files|photos|recipes|workouts|goals)\b", line) and \
                       not re.search(r"(?i)where|user|owner|username", line):
                        findings.append(finding(
                            "policy", "medium",
                            "Per-user table query without visible owner filter",
                            f"{rel}:{line_no}", line,
                            "Confirm the query is scoped to the authenticated user."))
        self.run_notes.append(
            "Policy code signals: " +
            (", ".join(f"{k}={v}" for k, v in sorted(access_terms.items())) or "none found") +
            ". Credentialed admin-vs-rileyboughner isolation not probed without dedicated test accounts.")
        return findings

    # ---------- qwen triage ----------
    def qwen_triage(self):
        if not self.run_findings or self.remaining() < 25:
            return
        ranked = sorted(self.run_findings,
                        key=lambda f: (SEVERITY_RANK[f["severity"]], f["task"]))[:30]
        compact = "\n".join(
            f"- [{f['severity']}] {f['task']} {f['title']} at {f['location']}: {f['evidence']}"
            for f in ranked)
        prompt = (
            "You are triaging read-only bug/security/policy findings from Riley's own "
            "homelab fleet. Do not invent facts. Group likely-real issues first, call out "
            "likely false positives, and give a short fix order. No secret values are "
            "included; do not ask for any.\n\nFindings:\n" + compact +
            "\n\nReply in concise markdown bullets, max 350 words.")
        try:
            body = json.dumps({
                "model": self.cfg.get("ollama_model", "qwen3:8b"),
                "prompt": prompt, "stream": False, "think": False,
                "options": {"temperature": 0, "num_predict": 700},
            }).encode()
            req = urllib.request.Request(
                self.cfg.get("ollama_url", "http://100.125.236.116:11434") + "/api/generate",
                data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(
                    req, timeout=max(10, min(90, int(self.remaining()) - 5))) as resp:
                self.triage = json.loads(resp.read()).get("response", "").strip()
            if self.triage:
                self.run_notes.append("qwen3:8b triage completed on redacted findings.")
        except Exception as exc:
            self.run_notes.append(f"qwen triage unavailable: {type(exc).__name__}; deterministic report stands.")

    # ---------- queue runner ----------
    def task_due(self, state, task):
        if task == "static":
            # Mid-cycle: resume next repo. Full cycle done (wrapped to
            # repo 0 with a completion stamp): cool down a day instead
            # of rescanning every repo for the whole idle window.
            if int(state.get("next_repo", 0)) != 0:
                return True
            last = float((state.get("last_completed") or {}).get("static", 0))
            return time.time() - last >= TASK_COOLDOWNS["static"]
        last = float((state.get("last_completed") or {}).get(task, 0))
        return time.time() - last >= TASK_COOLDOWNS.get(task, 0)

    def run_until(self, deadline):
        self.deadline = deadline
        self.started = datetime.now()
        self.run_findings = []
        self.run_tasks = []
        self.run_notes = []
        self.suppressed = 0
        self.triage = ""
        state = self.load_state()
        self.root.mkdir(parents=True, exist_ok=True)
        self.log(f"idle hunt starting: budget {int(self.remaining())}s, "
                 f"priority {' > '.join(TASK_ORDER)}")
        self.set_status("bug hunt: starting idle queue")
        handlers = {
            "static": self.task_static,
            "logs": self.task_logs,
            "cve": self.task_cve,
            "exposure": self.task_exposure,
            "policy": self.task_policy,
        }
        # Priority order every pass. Static advances one repo per pass, so
        # a long idle window can cover several repos while the other
        # tasks respect their cooldowns. Deadline checks inside every
        # task make job discovery preempt the hunt.
        while self.alive(reserve=8):
            progressed = False
            for task in TASK_ORDER:
                if not self.alive(reserve=8):
                    break
                if not self.task_due(state, task):
                    continue
                progressed = True
                self.run_tasks.append(task)
                started = time.time()
                try:
                    found = handlers[task](state)
                except Exception as exc:
                    found = [finding(task, "info", f"{task} hunt failed",
                                     "desktop idle queue", type(exc).__name__,
                                     "Check agent.log; hunt is report-only.")]
                    self.log(f"idle hunt {task} failed: {type(exc).__name__}: {exc}")
                added = self.add_findings(state, found)
                if task != "static":
                    state.setdefault("last_completed", {})[task] = time.time()
                self.log(f"idle hunt {task} done in {time.time()-started:.0f}s: "
                         f"{len(added)} new findings, {len(found)-len(added)} previously seen")
                report = self.write_report(state, final=False)
                self.save_state(state)
                self.set_status(f"bug hunt: {task} done, {len(self.run_findings)} new findings")
                # Sync incrementally so a report exists even if jobs
                # preempt the rest of the queue.
                if self.remaining() > 45 and time.time() - getattr(self, "last_sync", 0) > 120:
                    if self.sync_report(report):
                        self.last_sync = time.time()
            if not progressed:
                break
        self.qwen_triage()
        report = self.write_report(state, final=True)
        state.setdefault("runs", []).append({
            "started": self.started.isoformat(timespec="seconds"),
            "tasks": self.run_tasks,
            "new_findings": len(self.run_findings),
            "suppressed": self.suppressed,
            "report": str(report),
        })
        state["runs"] = state["runs"][-100:]
        self.save_state(state)
        self.sync_report(report)
        counts = Counter(f["severity"] for f in self.run_findings)
        summary = (f"idle hunt: {len(self.run_findings)} new findings "
                   f"({counts.get('critical', 0)} critical, {counts.get('high', 0)} high, "
                   f"{counts.get('medium', 0)} medium); report {report}")
        self.log(summary)
        self.status(state="waiting", current="", queue=0, queue_items=[],
                    activity="waiting for next discovery cycle",
                    hunt_state="idle", hunt_activity=summary,
                    hunt_summary=summary, hunt_report=str(report),
                    last_hunt=summary)
        return {"tasks": self.run_tasks, "new_findings": len(self.run_findings),
                "suppressed": self.suppressed, "report": str(report),
                "summary": summary}


def shlex_quote(value):
    return "'" + str(value).replace("'", "'\\''") + "'"


def selftest():
    import tempfile
    assert redact("password=hunter2hunter2 token: abcdefghijklmnopqrstuvwxyz") \
        .count("[redacted]") >= 1
    assert "hunter2" not in redact("password=hunter2hunter2")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "flag").touch()
        cfg = {"idle_hunt": {"repos": ["loom"], "hosts": [], "sync_report": False},
               "ollama_model": "qwen3:8b", "ollama_url": "http://127.0.0.1:9"}
        hunter = IdleHunter(base, cfg, lambda msg: None,
                            lambda **kw: None,
                            lambda *a, **kw: subprocess.CompletedProcess([], 0, "", ""),
                            base / "flag")
        repo = hunter.repos_dir / "loom"
        repo.mkdir(parents=True)
        (repo / "app.py").write_text("eval(user_input)\npassword = 'supersecretvalue'\n")
        hunter.ensure_repo = lambda name: repo
        hunter.deadline = time.time() + 30
        hunter.started = datetime.now()
        state = hunter.load_state()
        findings = hunter.task_static(state)
        assert any(f["severity"] == "high" for f in findings), findings
        assert any("secret" in f["title"] for f in findings), findings
        assert "supersecretvalue" not in json.dumps(findings)
        hunter.add_findings(state, findings)
        report = hunter.write_report(state, final=True)
        assert "supersecretvalue" not in report.read_text()
    print("idle_hunt selftest ok")


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        selftest()
    else:
        print("idle_hunt.py is imported by job_agent.py; use --selftest for checks")
