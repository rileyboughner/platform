const REFRESH_MS = 60000;

fetch("/api/me").then(r => r.ok ? r.json() : null).then(me => {
  const label = document.getElementById("user-label");
  if (label && me) label.textContent = me.username;
}).catch(() => {});

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "text") node.textContent = v;
    else if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const child of children) node.appendChild(child);
  return node;
}

function errorState(message) {
  return el("div", { class: "error-state", text: message });
}

function emptyState(message) {
  return el("div", { class: "empty-state", text: message });
}

function formatBytes(bytes) {
  if (bytes == null) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(1)} ${units[i]}`;
}

function formatUptime(seconds) {
  if (seconds == null) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  return `${days}d ${hours}h`;
}

function statusSlug(status) {
  return status.toLowerCase().replace(/\s+/g, "-");
}

// Main-server metric tile: label and value sit above a thin progress
// bar (fill never crosses the text, so it stays readable at any %).
function metricTile(label, percent, value) {
  const pct = percent != null ? Math.max(0, Math.min(100, percent)) : 0;
  const fill = el("div", { class: "metric-fill" });
  fill.style.width = `${pct}%`;
  return el("div", { class: "stat-tile metric-tile" }, [
    el("div", { class: "stat-label", text: label }),
    el("div", { class: "metric-value", text: value }),
    el("div", { class: "metric-bar" }, [fill]),
  ]);
}

function renderSeerr(data) {
  const body = document.querySelector("#card-seerr .card-body");
  body.innerHTML = "";
  if (data.error) {
    body.appendChild(errorState(data.error));
    return;
  }
  if (!data.items || data.items.length === 0) {
    body.appendChild(emptyState("No requests yet."));
    return;
  }
  const list = el("ul", { class: "item-list" });
  for (const item of data.items) {
    list.appendChild(
      el("li", { class: "request-row" }, [
        el("span", { class: "item-title", text: item.title }),
        el("span", { class: `badge status-${statusSlug(item.status)}`, text: item.status }),
      ])
    );
  }
  body.appendChild(list);
}


function renderServer(data) {
  const body = document.querySelector("#card-server .card-body");
  body.innerHTML = "";

  const grid = el("div", { class: "server-grid" });
  const host = data.host || {};
  const diskPct =
    data.disk && data.disk.total ? (data.disk.used / data.disk.total) * 100 : null;
  const diskLabel = data.disk
    ? `${formatBytes(data.disk.used)} / ${formatBytes(data.disk.total)}`
    : "—";
  grid.appendChild(metricTile("/mnt/tank", diskPct, diskLabel));
  const ramPct =
    host.memory_used_bytes != null && host.memory_total_bytes
      ? (host.memory_used_bytes / host.memory_total_bytes) * 100
      : null;
  const ramLabel =
    host.memory_used_bytes != null && host.memory_total_bytes != null
      ? `${formatBytes(host.memory_used_bytes)} / ${formatBytes(host.memory_total_bytes)}`
      : "—";
  grid.appendChild(metricTile("RAM", ramPct, ramLabel));
  grid.appendChild(
    metricTile("CPU", host.cpu_percent, host.cpu_percent != null ? `${host.cpu_percent}%` : "—")
  );
  grid.appendChild(
    el("div", { class: "stat-tile" }, [
      el("div", { class: "stat-label", text: "Uptime" }),
      el("div", { class: "stat-value", text: formatUptime(data.uptime_seconds) }),
    ])
  );
  body.appendChild(grid);

  if (data.host_error) body.appendChild(errorState(data.host_error));
  if (data.disk_error) body.appendChild(errorState(data.disk_error));
  if (data.uptime_error) body.appendChild(errorState(data.uptime_error));
}

let servicesFilterValue = "";
let servicesSources = { Docker: true, Kubernetes: true };
let servicesSortKey = "name";
let servicesSortDir = 1;

function serviceDot(source, status) {
  if (source === "Docker") {
    return status === "running" ? "running"
      : status === "exited" || status === "dead" ? "exited"
      : "other";
  }
  if (status === "Scaled to 0") return "exited";
  return status === "Running" ? "running"
    : status === "Succeeded" ? "completed"
    : status === "Failed" ? "exited"
    : "other";
}

// Sortable value per column; null means "no data" and always sorts last.
function serviceSortValue(s, key) {
  switch (key) {
    case "name": return s.name.toLowerCase();
    case "source": return s.source;
    case "status": return s.status.toLowerCase();
    case "cpu": return s.cpuNum;
    case "memory": return s.memNum;
    case "storage": return s.storageNum;
    case "ready": return s.readyNum;
    case "restarts": return s.restartsNum;
    default: return s.name.toLowerCase();
  }
}

function compareServices(a, b) {
  const va = serviceSortValue(a, servicesSortKey);
  const vb = serviceSortValue(b, servicesSortKey);
  if (va == null && vb == null) return 0;
  if (va == null) return 1;
  if (vb == null) return -1;
  const cmp = va < vb ? -1 : va > vb ? 1 : 0;
  if (cmp !== 0) return cmp * servicesSortDir;
  return a.name.toLowerCase() < b.name.toLowerCase() ? -1 : 1;
}

async function postAction(path) {
  const resp = await fetch(path, { method: "POST" });
  if (resp.status === 401) {
    window.location.href = "/login";
    throw new Error("unauthorized");
  }
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(body.error || `request failed (${resp.status})`);
  }
  return resp.json();
}

async function runAction(path) {
  try {
    await postAction(path);
  } catch (e) {
    if (e.message !== "unauthorized") alert(`Action failed: ${e.message}`);
  }
  refresh();
}

function confirmAndRun(message, path) {
  if (!window.confirm(message)) return;
  runAction(path);
}

function actionCell(s) {
  const td = el("td", { class: "actions-cell" });
  if (s.source === "Docker") {
    if (s.up) {
      if (!s.protected) {
        const btn = el("button", { class: "action-btn stop", type: "button", text: "Stop" });
        btn.addEventListener("click", () => confirmAndRun(`Stop ${s.name}?`, `/api/docker/${encodeURIComponent(s.rawName)}/stop`));
        td.appendChild(btn);
      }
    } else {
      const btn = el("button", { class: "action-btn start", type: "button", text: "Start" });
      btn.addEventListener("click", () => runAction(`/api/docker/${encodeURIComponent(s.rawName)}/start`));
      td.appendChild(btn);
    }
  } else if (s.source === "Kubernetes" && s.owner) {
    const ownerPath = `/api/k8s/${encodeURIComponent(s.owner.namespace)}/${s.owner.kind}/${encodeURIComponent(s.owner.name)}`;
    if (s.up) {
      const btn = el("button", { class: "action-btn stop", type: "button", text: "Stop" });
      btn.addEventListener("click", () => confirmAndRun(`Stop ${s.name}?`, `${ownerPath}/stop`));
      td.appendChild(btn);
    } else {
      const btn = el("button", { class: "action-btn start", type: "button", text: "Start" });
      btn.addEventListener("click", () => runAction(`${ownerPath}/start`));
      td.appendChild(btn);
    }
  }
  return td;
}

// One filterable list of every service, grouped by purpose: Docker
// containers and Kubernetes pods together. A name is a link when its
// published port (Docker) or its NodePort service (Kubernetes) has a
// public cloudflared hostname.
function renderServices(data) {
  const dockerData = data.docker || {};
  const k8sData = data.kubernetes || {};
  const groupOrder = data.group_order || [];
  const groupStorage = data.group_storage || {};
  const storageReady = !!data.storage_ready;

  const body = document.querySelector("#card-services .card-body");
  const existingFilter = body.querySelector(".services-filter");
  if (existingFilter) servicesFilterValue = existingFilter.value;
  body.innerHTML = "";

  if (dockerData.error) body.appendChild(errorState(dockerData.error));
  if (dockerData.stats_error) body.appendChild(errorState(dockerData.stats_error));
  if (k8sData.error) body.appendChild(errorState(k8sData.error));

  const services = [];
  for (const c of dockerData.containers || []) {
    const storageNum = c.storage_bytes != null ? c.storage_bytes : null;
    services.push({
      name: c.name,
      rawName: c.raw_name,
      sub: null,
      source: "Docker",
      group: c.group || "Other",
      status: c.state || "—",
      up: c.state === "running",
      dot: serviceDot("Docker", c.state),
      cpu: c.cpu_percent != null ? `${c.cpu_percent}%` : "—",
      cpuNum: c.cpu_percent != null ? c.cpu_percent : null,
      memory: c.memory_bytes != null ? formatBytes(c.memory_bytes) : "—",
      memNum: c.memory_bytes != null ? c.memory_bytes : null,
      storage: storageNum != null ? formatBytes(storageNum) : "—",
      storageNum,
      ready: "—",
      readyNum: null,
      restarts: "—",
      restartsNum: null,
      url: c.url || null,
      protected: !!c.protected,
      owner: null,
    });
  }
  for (const p of k8sData.pods || []) {
    const readyMatch = /^(\d+)\/(\d+)$/.exec(p.ready || "");
    const storageNum = p.storage_bytes != null ? p.storage_bytes : null;
    services.push({
      name: p.name,
      rawName: p.raw_name,
      sub: p.namespace,
      source: "Kubernetes",
      group: p.group || "Other",
      status: p.status || "—",
      up: p.status === "Running" || p.status === "Succeeded",
      dot: serviceDot("Kubernetes", p.status),
      cpu: "—",
      cpuNum: null,
      memory: "—",
      memNum: null,
      storage: storageNum != null ? formatBytes(storageNum) : "—",
      storageNum,
      ready: p.ready,
      readyNum: readyMatch ? parseInt(readyMatch[1], 10) : null,
      restarts: String(p.restarts),
      restartsNum: p.restarts,
      url: p.url || null,
      protected: false,
      owner: p.owner || null,
    });
  }

  if (services.length === 0) {
    if (!dockerData.error && !k8sData.error) {
      body.appendChild(emptyState("No services found."));
    }
    return;
  }

  const controls = el("div", { class: "services-controls" });
  const filterInput = el("input", {
    class: "services-filter",
    type: "text",
    placeholder: "Filter services…",
  });
  filterInput.value = servicesFilterValue;
  controls.appendChild(filterInput);
  for (const source of ["Docker", "Kubernetes"]) {
    const toggle = el("button", {
      type: "button",
      class: servicesSources[source] ? "source-toggle active" : "source-toggle",
      text: source,
    });
    toggle.addEventListener("click", () => {
      servicesSources[source] = !servicesSources[source];
      toggle.classList.toggle("active", servicesSources[source]);
      renderTable();
    });
    controls.appendChild(toggle);
  }
  body.appendChild(controls);

  const tableWrap = el("div");
  body.appendChild(tableWrap);

  function sortHeader(label, key) {
    const th = el("th", { class: "sortable", text: label });
    if (servicesSortKey === key) {
      th.appendChild(
        el("span", { class: "sort-ind", text: servicesSortDir === 1 ? " ▲" : " ▼" })
      );
    }
    th.addEventListener("click", () => {
      if (servicesSortKey === key) {
        servicesSortDir = -servicesSortDir;
      } else {
        servicesSortKey = key;
        servicesSortDir = 1;
      }
      renderTable();
    });
    return th;
  }

  function serviceTable(rows) {
    const table = el("table", { class: "container-table" });
    table.appendChild(
      el("tr", {}, [
        sortHeader("Service", "name"),
        sortHeader("Source", "source"),
        sortHeader("Status", "status"),
        sortHeader("CPU", "cpu"),
        sortHeader("Memory", "memory"),
        sortHeader("Storage", "storage"),
        sortHeader("Ready", "ready"),
        sortHeader("Restarts", "restarts"),
        el("th", { text: "" }),
      ])
    );
    for (const s of rows) {
      const nameCell = el("td", {});
      nameCell.appendChild(el("span", { class: `dot ${s.dot}` }));
      if (s.url) {
        nameCell.appendChild(
          el("a", {
            class: "service-link",
            href: s.url,
            target: "_blank",
            rel: "noopener",
            text: s.name,
          })
        );
      } else {
        nameCell.appendChild(el("span", { text: s.name }));
      }
      if (s.sub) {
        nameCell.appendChild(el("span", { class: "muted service-sub", text: ` ${s.sub}` }));
      }
      table.appendChild(
        el("tr", {}, [
          nameCell,
          el("td", {}, [el("span", { class: "badge", text: s.source })]),
          el("td", { text: s.status }),
          el("td", { text: s.cpu }),
          el("td", { text: s.memory }),
          el("td", { text: s.storage }),
          el("td", { text: s.ready }),
          el("td", { text: s.restarts }),
          actionCell(s),
        ])
      );
    }
    const wrap = el("div", { class: "table-scroll" });
    wrap.appendChild(table);
    return wrap;
  }

  function renderTable() {
    tableWrap.innerHTML = "";
    const query = filterInput.value.trim().toLowerCase();
    const visible = services.filter((s) => {
      if (!servicesSources[s.source]) return false;
      if (!query) return true;
      return (
        s.name.toLowerCase().includes(query) ||
        (s.sub && s.sub.toLowerCase().includes(query))
      );
    });
    if (visible.length === 0) {
      tableWrap.appendChild(emptyState("No matching services."));
      return;
    }

    let anyGroup = false;
    for (const group of groupOrder) {
      const groupServices = visible.filter((s) => s.group === group);
      if (groupServices.length === 0) continue;
      anyGroup = true;

      const totalBytes = groupStorage[group];
      const groupHeader = el("div", { class: "group-header" }, [
        el("span", { class: "group-title", text: group }),
        el("span", {
          class: "group-storage",
          text: totalBytes != null ? formatBytes(totalBytes) : storageReady ? "—" : "computing…",
        }),
      ]);
      tableWrap.appendChild(groupHeader);

      // Not-running services first so a stopped service is impossible to
      // miss; the chosen sort applies inside each group.
      const down = groupServices.filter((s) => !s.up).sort(compareServices);
      const up = groupServices.filter((s) => s.up).sort(compareServices);
      if (down.length > 0) {
        tableWrap.appendChild(
          el("div", { class: "subsection-title", text: `Not running (${down.length})` })
        );
        tableWrap.appendChild(serviceTable(down));
      }
      if (up.length > 0) {
        tableWrap.appendChild(
          el("div", { class: "subsection-title", text: `Running (${up.length})` })
        );
        tableWrap.appendChild(serviceTable(up));
      }
    }
    if (!anyGroup) {
      tableWrap.appendChild(emptyState("No matching services."));
    }
  }

  filterInput.addEventListener("input", renderTable);
  renderTable();
}

async function refresh() {
  try {
    const resp = await fetch("/api/all");
    if (resp.status === 401) {
      window.location.href = "/login";
      return;
    }
    const data = await resp.json();
    renderSeerr(data.seerr || {});
    renderServer(data.server || {});
    renderServices(data);
    const upd = document.getElementById("last-updated");
    upd.textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    upd.title = "Last updated " + new Date().toLocaleTimeString();
  } catch (e) {
    document.getElementById("last-updated").textContent = "update failed";
  }
}

const logoutBtn = document.getElementById("logout-btn");
if (logoutBtn) {
  logoutBtn.addEventListener("click", async () => {
    await fetch("/logout", { method: "POST" });
    window.location.href = "/login";
  });
}

refresh();
setInterval(refresh, REFRESH_MS);

/* Platform universal settings + user management. Settings are shared
   with the S22 Dashboard (same server file); users proxy to Weave. */
const escHtml = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));
let PSET = { accent: "#e6e6e6", glass: 0.13, radius: 4, night_mode: true, auto_return_mins: 3 };
const ACCENTS = ["#1ed760", "#38bdf8", "#a78bfa", "#fbbf24", "#f472b6", "#60a5fa", "#e6e6e6"];

function applySettings(st) {
  if (!st) return;
  PSET = { ...PSET, ...st };
  const r = document.documentElement.style;
  r.setProperty("--accent", PSET.accent);
  r.setProperty("--accent-dim", `color-mix(in srgb, ${PSET.accent} 16%, transparent)`);
  r.setProperty("--color-semantic-accent", PSET.accent);
  r.setProperty("--glass", `rgba(255,255,255,${PSET.glass})`);
  r.setProperty("--glass-hover", `rgba(255,255,255,${Math.min(1, PSET.glass + 0.04).toFixed(3)})`);
  r.setProperty("--glass-strong", `rgba(255,255,255,${Math.min(1, PSET.glass + 0.04).toFixed(3)})`);
  r.setProperty("--border", "rgba(255,255,255,.08)");
  r.setProperty("--glass-border", "rgba(255,255,255,.08)");
  r.setProperty("--bg", "#121212");
  r.setProperty("--surface", "#18181a");
  r.setProperty("--muted", "#a7a7a7");
  const _n = parseInt(PSET.accent.slice(1), 16);
  const _lum = (0.2126 * (_n >> 16) + 0.7152 * ((_n >> 8) & 255) + 0.0722 * (_n & 255)) / 255;
  r.setProperty("--on-accent", _lum > 0.55 ? "#111" : "#fff");
  r.setProperty("--accent-hover", PSET.accent);
  r.setProperty("--radius-card", PSET.radius + "px");
  r.setProperty("--radius-btn", PSET.radius + "px");
  paintSettings();
}

function paintSettings() {
  const sw = document.getElementById("s-swatches");
  if (!sw) return;
  sw.innerHTML = ACCENTS.map((c) =>
    `<button type="button" class="swatch${c === PSET.accent ? " sel" : ""}" style="background:${c}" data-accent="${c}" aria-label="Accent ${c}"></button>`
  ).join("") +
    `<input type="color" id="s-accent-custom" value="${PSET.accent}" aria-label="Custom accent color">`;
  sw.querySelectorAll("[data-accent]").forEach((b) =>
    b.addEventListener("click", () => setSetting("accent", b.dataset.accent)));
  document.getElementById("s-accent-custom")
    .addEventListener("change", (e) => setSetting("accent", e.target.value));
  document.getElementById("s-glass").value = Math.round(PSET.glass * 100);
  document.getElementById("s-radius").value = PSET.radius;
  document.getElementById("s-night").classList.toggle("on", !!PSET.night_mode);
  const seg = document.getElementById("s-return");
  seg.innerHTML = [0, 1, 3, 5, 10].map((m) =>
    `<button type="button" class="${m === PSET.auto_return_mins ? "sel" : ""}" data-mins="${m}">${m === 0 ? "Off" : m + "m"}</button>`
  ).join("");
  seg.querySelectorAll("[data-mins]").forEach((b) =>
    b.addEventListener("click", () => setSetting("auto_return_mins", +b.dataset.mins)));
}

let saveTimer = null;
function setSetting(k, v) {
  applySettings({ [k]: v });
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    try {
      const r = await fetch("/api/settings", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(PSET),
      });
      if (r.ok) applySettings((await r.json()).settings);
    } catch (e) { /* next refresh re-reads server state */ }
  }, 250);
}

async function loadSettings() {
  try {
    const r = await fetch("/api/settings");
    if (r.ok) applySettings((await r.json()).settings);
  } catch (e) { /* defaults stand */ }
}

function openSettings() {
  paintSettings();
  loadUsers();
  document.getElementById("settings").classList.add("open");
}
function closeSettings() {
  document.getElementById("settings").classList.remove("open");
}

const FLEET = ["weave", "reel", "practice", "beast", "platform", "loom", "goals", "photos", "mail", "recipes", "forge"];
let USERS = [], newApps = new Set(["weave"]), newAdmin = false;
function uMsg(m) { document.getElementById("u-msg").textContent = m || ""; }

async function loadUsers() {
  try {
    const r = await fetch("/api/users");
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
    USERS = d.users || d;
    paintUsers();
  } catch (e) {
    document.getElementById("u-list").innerHTML =
      '<p class="sub">Users unavailable: ' + escHtml(e.message) + "</p>";
  }
}

function paintUsers() {
  document.getElementById("u-list").innerHTML = USERS.map((u) => `
    <div class="urow"><div class="uhead"><span class="uname">${escHtml(u.username)}</span>
    <span class="adminlab">Admin</span>
    <button type="button" class="switch${u.is_admin ? " on" : ""}" data-admin="${u.id}" aria-label="Toggle admin for ${escHtml(u.username)}"><i></i></button>
    <button type="button" class="udel" data-del="${u.id}">Delete</button></div>
    <div class="uchips">${FLEET.map((a) =>
      `<button type="button" class="uchip${(u.apps || []).includes(a) ? " on" : ""}" data-app="${u.id}:${a}">${a}</button>`).join("")}</div></div>`
  ).join("");
  document.querySelectorAll("[data-admin]").forEach((b) => b.addEventListener("click", () => {
    const u = USERS.find((x) => x.id === b.dataset.admin);
    if (u) patchUser(u.id, { is_admin: !u.is_admin });
  }));
  document.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", () => {
    const u = USERS.find((x) => x.id === b.dataset.del);
    if (u) deleteUser(u.id, u.username);
  }));
  document.querySelectorAll("[data-app]").forEach((b) => b.addEventListener("click", () => {
    const [id, app] = b.dataset.app.split(":");
    toggleApp(id, app);
  }));
  paintNewApps();
}

function paintNewApps() {
  const wrap = document.getElementById("u-new-apps");
  wrap.innerHTML =
    FLEET.map((a) =>
      `<button type="button" class="uchip${newApps.has(a) ? " on" : ""}" data-newapp="${a}">${a}</button>`).join("") +
    `<span class="newadmin"><span class="adminlab">Admin</span>` +
    `<button type="button" class="switch${newAdmin ? " on" : ""}" data-newadmin="1" aria-label="Toggle admin for new user"><i></i></button></span>`;
  wrap.querySelector("[data-newadmin]").addEventListener("click", () => { newAdmin = !newAdmin; paintNewApps(); });
  wrap.querySelectorAll("[data-newapp]").forEach((b) => b.addEventListener("click", () => {
    newApps.has(b.dataset.newapp) ? newApps.delete(b.dataset.newapp) : newApps.add(b.dataset.newapp);
    paintNewApps();
  }));
}

async function patchUser(id, body) {
  uMsg("");
  try {
    const r = await fetch("/api/users/" + id, {
      method: "PATCH", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
    await loadUsers();
  } catch (e) { uMsg(e.message); }
}

function toggleApp(id, app) {
  const u = USERS.find((x) => x.id === id);
  if (!u) return;
  const apps = new Set(u.apps || []);
  apps.has(app) ? apps.delete(app) : apps.add(app);
  patchUser(id, { apps: [...apps] });
}

async function createUser() {
  const username = document.getElementById("u-name").value.trim();
  const password = document.getElementById("u-pass").value;
  if (!username || !password) { uMsg("Username and password required"); return; }
  uMsg("");
  try {
    const r = await fetch("/api/users", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password, is_admin: newAdmin, apps: [...newApps] }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
    document.getElementById("u-name").value = "";
    document.getElementById("u-pass").value = "";
    newApps = new Set(["weave"]); newAdmin = false;
    await loadUsers();
    uMsg("Created " + username);
  } catch (e) { uMsg(e.message); }
}

async function deleteUser(id, name) {
  if (!confirm("Delete user " + name + "? This removes their fleet account.")) return;
  uMsg("");
  try {
    const r = await fetch("/api/users/" + id, { method: "DELETE" });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || ("HTTP " + r.status));
    await loadUsers();
  } catch (e) { uMsg(e.message); }
}

document.getElementById("gear-btn").addEventListener("click", openSettings);
document.getElementById("s-close").addEventListener("click", closeSettings);
document.getElementById("settings").addEventListener("click", (e) => {
  if (e.target.id === "settings") closeSettings();
});
document.getElementById("s-glass").addEventListener("input", (e) => setSetting("glass", e.target.value / 100));
document.getElementById("s-radius").addEventListener("input", (e) => setSetting("radius", +e.target.value));
document.getElementById("s-night").addEventListener("click", () => setSetting("night_mode", !PSET.night_mode));
document.getElementById("u-create").addEventListener("click", createUser);
loadSettings();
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
/* Platform gestures: swipe between the Server/Services/Requests cards,
   swipe a service row toward its Start/Stop action (Stop keeps its
   existing confirm), pull to refresh. The settings sheet (sliders,
   user management) is never claimed. On narrow screens where the
   services table overflows, horizontal table scrolling wins and row
   gestures stay off. */
fleetGestures({
  accent: "var(--color-semantic-accent,#d4d4d8)",
  accentInk: "#000",
  enabled: () => !document.getElementById("settings").classList.contains("open"),
  ignore: "#settings,.page-header,.services-controls",
  mainEl: () => document.querySelector("main.grid"),
  enabledFor: (t) =>
    !(t.closest(".container-table") &&
      document.documentElement.scrollWidth > window.innerWidth + 4),
  rowFor: (t) => {
    const tr = t.closest(".container-table tr");
    return tr && tr.querySelector(".action-btn") ? tr : null;
  },
  setRowX: (row, x) => {
    row.querySelectorAll("td").forEach((td) => {
      td.style.transition = "none";
      td.style.transform = x ? `translateX(${x}px)` : "";
    });
  },
  releaseRow: (row) => {
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    row.querySelectorAll("td").forEach((td) => {
      td.style.transition = reduced ? "" : "transform .22s cubic-bezier(.2,.8,.25,1)";
      td.style.transform = "";
      if (!reduced) setTimeout(() => { td.style.transition = ""; }, 240);
    });
  },
  rowAction: (row, dir) => {
    const btn = row.querySelector(".action-btn");
    if (!btn) return null;
    if (btn.textContent === "Stop" && dir < 0)
      return { label: "Stop", danger: true, run: () => btn.click() };
    if (btn.textContent === "Start" && dir > 0)
      return { label: "Start", run: () => btn.click() };
    return null; /* other direction = card swipe */
  },
  navAction: (dir) => {
    const cards = [["card-server", "Server"], ["card-services", "Services"], ["card-seerr", "Requests"]];
    const y = window.scrollY + 120;
    let cur = 0;
    cards.forEach(([id], i) => {
      const el = document.getElementById(id);
      if (el && el.offsetTop <= y) cur = i;
    });
    const next = cur - dir; /* swipe left advances, swipe right goes back */
    if (next < 0 || next >= cards.length) return null;
    const [id, label] = cards[next];
    return { label, run: () =>
      document.getElementById(id).scrollIntoView({
        behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      }) };
  },
  pull: { allowed: () => true, run: () => refresh() },
});
