# Desktop idle bug/security/policy hunting

Riley approved Dec 20, 2026. When the desktop job agent's discovery
cycle attempts 0 jobs, its 600-second wait runs `job-agent/idle_hunt.py`
instead of sleeping. Jobs preempt: the hunt deadline ends before the
next discovery cycle and every subprocess/network/qwen call is bounded
by the remaining time.

Priority queue:
1. Static/security scan of Gitea fleet repos (one repo per pass).
2. Fleet/server log mining, clustered by normalized error.
3. OSV dependency CVE audit.
4. Exposed HTTPS/TLS/header/cookie audit + listening-socket inventory.
5. Policy: unauthenticated GET probes, tracked env/key filenames,
   secret-pattern locations, admin/owner and per-user query heuristics.

qwen3:8b triages redacted findings. Report-only: nothing auto-fixed,
no login attempts, no destructive probes, media untouched. Secret
values are never written to reports; locations/types only.

Reports land in desktop `~/job-agent/idle-hunt/reports/latest.md` and
sync to server `Documents/Idle Hunt/` for Loom. The server-mode
dashboard shows hunting state/activity/summary.

Manual batch: `~/.local/bin/job-agent --idle-hunt-once 300`.
Self-test: `python3 ~/job-agent/idle_hunt.py --selftest`.

Limitation: credentialed admin-vs-rileyboughner isolation is not probed
with real passwords; dedicated throwaway test accounts would make that
check stronger. `job_agent.py` integration and `config.json` stay
desktop-local because they contain Riley's application profile.
