"use strict";
/* Cherry Server Panel - Minecraft server panel UI (no dependencies) */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const enc = encodeURIComponent;
const S = { st: null, cfg: null, view: "", obj: null, uploads: [], jobsRun: [], fast: 0, filesPath: "",
  csrf: "", permissions: [], dashboardWidgets: [], dateFormat: "locale" };

/* navigator.clipboard is unavailable on plain http://ip:port pages, so fall back to execCommand */
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try { await navigator.clipboard.writeText(text); return; } catch (e) { /* fall through */ }
  }
  const t = document.createElement("textarea");
  t.value = text; t.setAttribute("readonly", ""); t.style.cssText = "position:fixed;top:-1000px;opacity:0";
  document.body.appendChild(t); t.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { /* ignore */ }
  t.remove();
  if (!ok) throw new Error("Could not copy. Select the address and copy it manually.");
}
async function api(path, o = {}) {
  const opt = { method: "GET", headers: {} };
  if (S.csrf) opt.headers["X-CSRF-Token"] = S.csrf;
  if (o.body !== undefined) { opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(o.body); }
  let r;
  try { r = await fetch(path, opt); } catch (e) { throw Object.assign(new Error("Can't reach the panel. Is it still running?"), { status: 0 }); }
  let d = {};
  try { d = await r.json(); } catch (e) { /* not json */ }
  if (!r.ok) throw Object.assign(new Error(d.error || "Error " + r.status), { status: r.status });
  if (d.csrf) S.csrf = d.csrf;
  return d;
}
const post = (p, b = {}) => api(p, { body: b });

const fmtBytes = n => { if (n < 1024) return n + " B"; const u = ["KB", "MB", "GB", "TB"]; let i = -1; do { n /= 1024; i++; } while (n >= 1024 && i < 3); return n.toFixed(n < 10 ? 1 : 0) + " " + u[i]; };
const fmtDur = s => { s = Math.max(0, Math.floor(s)); const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m ${s % 60}s` : `${s}s`; };
const fmtDate = t => {
  const date = new Date(t * 1000);
  if (S.dateFormat === "iso") return new Intl.DateTimeFormat("en-CA", { dateStyle: "short", timeStyle: "short", hourCycle: "h23" }).format(date);
  if (S.dateFormat === "us") return new Intl.DateTimeFormat("en-US", { dateStyle: "short", timeStyle: "short" }).format(date);
  if (S.dateFormat === "eu") return new Intl.DateTimeFormat("en-GB", { dateStyle: "short", timeStyle: "short", hourCycle: "h23" }).format(date);
  return date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
};
const compact = n => new Intl.NumberFormat("en", { notation: "compact" }).format(n || 0);
const join = (a, b) => a ? a + "/" + b : b;
function configHighlight(text, ext) {
  if (ext === ".properties") {
    return text.split("\n").map(line => {
      const property = line.match(/^(\s*)([^#!\s][^=:]*?)(\s*[=:]\s*)(.*)$/);
      if (/^\s*[#!]/.test(line)) return `<span class="syntax-comment">${esc(line)}</span>`;
      if (!property) return esc(line);
      return esc(property[1]) + `<span class="syntax-key">${esc(property[2])}</span>` +
        `<span class="syntax-punct">${esc(property[3])}</span><span class="syntax-string">${esc(property[4])}</span>`;
    }).join("\n");
  }
  const pattern = ext === ".json"
    ? /("(?:\\.|[^"\\])*"(?=\s*:)|"(?:\\.|[^"\\])*"|\b(?:true|false|null)\b|-?\b\d+(?:\.\d+)?\b|[{}\[\],:])/g
    : /(^\s*#.*$|"(?:\\.|[^"\\])*"|'[^']*'|^[ \t]*[^:\n]+(?=:)|\b(?:true|false|null|yes|no)\b|-?\b\d+(?:\.\d+)?\b|[{}\[\],])/gim;
  return text.split("\n").map(line => {
    let html = "", last = 0, match;
    while ((match = pattern.exec(line)) !== null) {
      html += esc(line.slice(last, match.index));
      const token = match[0], kind = token.startsWith("#") ? "comment" :
        token.startsWith('"') || token.startsWith("'") ? (token.endsWith(":") ? "key" : "string") :
          /^[{}\[\],:]$/.test(token) ? "punct" : "value";
      html += `<span class="syntax-${kind}">${esc(token)}</span>`;
      last = match.index + token.length;
    }
    pattern.lastIndex = 0;
    return html + esc(line.slice(last));
  }).join("\n");
}

function toast(msg, kind = "") {
  const t = document.createElement("div");
  t.className = "toast " + kind; t.textContent = msg;
  $("#toasts").append(t);
  setTimeout(() => t.remove(), kind === "err" ? 7000 : 4000);
}

function dialog({ title, text = "", input = null, value = "", ok = "OK", danger = false, cancel = "Cancel", alt = "" }) {
  return new Promise(res => {
    const m = $("#modal");
    m.innerHTML = `<div class="ov"><form class="dlg"><h2>${esc(title)}</h2>${text ? `<p class="muted">${text}</p>` : ""}${input !== null ? `<input type="text" id="dlgIn" value="${esc(value)}" style="margin-top:12px" autocomplete="off" spellcheck="false">` : ""}<div class="acts">${cancel ? `<button type="button" class="btn" id="dlgNo">${cancel}</button>` : ""}${alt ? `<button type="button" class="btn" id="dlgAlt">${alt}</button>` : ""}<button class="btn ${danger ? "danger" : "primary"}" id="dlgOk">${ok}</button></div></form></div>`;
    const done = v => { m.innerHTML = ""; res(v); };
    $("form", m).onsubmit = e => { e.preventDefault(); done(input !== null ? $("#dlgIn").value.trim() : true); };
    if ($("#dlgNo")) $("#dlgNo").onclick = () => done(false);
    if ($("#dlgAlt")) $("#dlgAlt").onclick = () => done("alt");
    $(".ov", m).onmousedown = e => { if (e.target.classList.contains("ov")) done(false); };
    const f = input !== null ? $("#dlgIn") : $("#dlgOk");
    f.focus(); if (input !== null) f.select();
  });
}


/* ---------- queued updates ---------- */
async function askQueue() {
  const r = await dialog({ title: "Turn on queue mode?", text: "The server is running. With queue mode on, updates are downloaded now and swapped in at the next manual or automatic restart.", ok: "Turn on and queue", alt: "Replace now" });
  if (!r) return null;
  if (r === "alt") return "now";
  await post("/api/settings", { queue_mode: true });
  return "queue";
}
/* how to install an update right now: "" (let the panel decide), "queue", "now", or null if cancelled */
async function updateMode() {
  const st = await api("/api/status");
  if (st.state === "offline" || st.queue_mode) return "";
  return "queue";
}
function sendFile(url, file, progress) {
  return new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open("POST", url);
    if (S.csrf) x.setRequestHeader("X-CSRF-Token", S.csrf);
    x.upload.onprogress = e => { if (e.lengthComputable) progress(e.loaded / e.total); };
    x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch (e) { /* ignore */ } x.status === 200 ? res(d) : rej(new Error(d.error || "Upload failed")); };
    x.onerror = () => rej(new Error("Connection lost"));
    x.send(file);
  });
}
/* upload a plugin or mod jar; resolves to null if the user backs out */
async function uploadJar(file, type, replaces = "") {
  let mode = "", force = 0;
  const u = { name: file.name, progress: 0 };
  try {
    for (;;) {
      S.uploads.push(u); renderTasks();
      let d;
      try { d = await sendFile(`/api/queue/upload?type=${type}&name=${enc(file.name)}&replaces=${enc(replaces)}&mode=${mode}&force=${force}`, file, p => { u.progress = p; renderTasks(); }); }
      finally { S.uploads = S.uploads.filter(x => x !== u); renderTasks(); }
      if (d.ask === "queue") { mode = await askQueue(); if (!mode) return null; continue; }
      if (d.ask === "mismatch") {
        if (!await dialog({ title: "That looks like a different plugin", text: `The new jar is “${esc(d.new)}” but you're replacing “${esc(d.old)}”.`, ok: "Replace anyway", danger: true })) return null;
        force = 1; continue;
      }
      toast(d.queued ? `${d.name} is queued for the next restart` : `${d.name} installed. It loads at the next server start.`, "ok");
      return d;
    }
  } catch (e) { toast(`${file.name}: ${e.message}`, "err"); return null; }
}

function pickFolder(start = "") {
  return new Promise(res => {
    const m = $("#modal");
    m.innerHTML = `<div class="ov"><div class="dlg"><h2>Choose the server folder</h2><div class="mono sm" id="pfPath" style="margin-bottom:10px;word-break:break-all"></div><div class="pick" id="pfList"></div><div class="acts"><button class="btn" id="pfNo">Cancel</button><button class="btn primary" id="pfOk">Select this folder</button></div></div></div>`;
    let cur = "";
    const done = v => { m.innerHTML = ""; res(v); };
    async function go(p) {
      try {
        const d = await api("/api/fs/browse?path=" + enc(p));
        cur = d.path;
        $("#pfPath").textContent = cur || "This PC";
        $("#pfOk").disabled = !cur;
        const up = d.parent !== null ? `<button class="ghost" data-go="${esc(d.parent)}">↑ Up one level</button>` : "";
        $("#pfList").innerHTML = up + (d.dirs.length ? d.dirs.map(x => `<button class="ghost" data-go="${esc(cur ? (cur.endsWith("/") || cur.endsWith("\\") ? cur : cur + (cur.includes("\\") ? "\\" : "/")) + x.name : x.name)}">${FOLDER}${esc(x.name)}${x.srv ? ` <span class="tag ok">server</span>` : ""}</button>`).join("") : `<div class="muted sm" style="padding:10px">No folders in here.</div>`);
      } catch (e) { toast(e.message, "err"); }
    }
    $("#pfList").onclick = e => { const b = e.target.closest("[data-go]"); if (b) go(b.dataset.go); };
    $("#pfNo").onclick = () => done(false);
    $("#pfOk").onclick = () => done(cur);
    $(".ov", m).onmousedown = e => { if (e.target.classList.contains("ov")) done(false); };
    go(start);
  });
}

/* ---------- login / setup ---------- */
async function init() {
  await loadTheme();
  let a;
  try { a = await api("/api/auth/state"); } catch (e) { document.body.innerHTML = `<p style="padding:40px">${esc(e.message)}</p>`; return; }
  if (a.logged_in) return startApp();
  const setup = a.setup, g = $("#gate");
  g.hidden = false;
  setTimeout(applyTheme);
  g.innerHTML = `<form><span class="logo"><svg viewBox="0 0 15 15" aria-hidden="true"><use href="#blossom"/></svg></span>
    <h1>${esc(setup ? "Set up " + (S.theme.name || "Cherry Server Panel") : S.theme.welcome || "Welcome back ^w^")}</h1>
    <p class="muted" style="margin-bottom:20px">${setup ? "Create a password for this panel. The setup code is printed in the terminal window where the panel is running." : "Log in to manage your server."}</p>
    ${setup ? `<label class="f"><span>Setup code</span><input type="text" id="gc" autocomplete="off" autofocus></label>` : ""}
    ${setup ? "" : `<label class="f"><span>Username (leave empty if you are the owner)</span><input type="text" id="gu" autocomplete="username"></label>`}
    <label class="f"><span>Password</span><input type="password" id="gp" autocomplete="${setup ? "new-password" : "current-password"}" ${setup ? "" : "autofocus"}></label>
    ${setup ? `<label class="f"><span>Repeat password</span><input type="password" id="gp2" autocomplete="new-password"><span class="muted sm">Use at least 12 characters.</span></label>` : `<label class="f" id="totpWrap" hidden><span>Authenticator or recovery code</span><input type="text" id="gt" inputmode="numeric" autocomplete="one-time-code"></label>`}
    <div class="err-t" id="ge"></div><button class="btn primary" style="width:100%">${setup ? "Create password" : "Log in"}</button></form>`;
  $("form", g).onsubmit = async e => {
    e.preventDefault();
    const pw = $("#gp").value;
    if (setup && pw !== $("#gp2").value) { $("#ge").textContent = "The passwords don't match"; return; }
    try { await post(setup ? "/api/auth/setup" : "/api/auth/login", setup ? { code: $("#gc").value, password: pw } : { username: $("#gu").value, password: pw, totp: $("#gt")?.value || "" }); g.hidden = true; startApp(); }
    catch (err) {
      if (err.status === 428) { $("#totpWrap").hidden = false; $("#gt").focus(); }
      $("#ge").textContent = err.message;
    }
  };
}

/* ---------- app shell ---------- */
const IC = {
  overview: '<rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/>',
  console: '<path d="m4 17 6-6-6-6M12 19h8"/>',
  files: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  plugins: '<path d="M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0zM12 17v5"/>',
  properties: '<path d="M4 6h8M18 6h2M4 12h2M12 12h8M4 18h10M20 18h0"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  backups: '<path d="M12 4v11m0 0-4-4m4 4 4-4M4 20h16"/>',
  schedule: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  tasks: '<rect x="4" y="4" width="16" height="17" rx="2"/><path d="M8 2v4m8-4v4M8 11h8m-8 4h5"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
};
const NAV = [["overview", "Overview"], ["console", "Console"], ["files", "Files"], ["plugins", "Plugins & mods"], ["properties", "Properties"], ["backups", "Backups"], ["schedule", "Schedule"], ["tasks", "Task scheduler"], ["settings", "Settings"]];
const VIEWS = {};
NAV.splice(2, 0, ["players", "Players"]);
NAV.push(["users", "Users"], ["discord", "Discord"], ["custom", "Customization"], ["security", "Security"]);
IC.security = '<path d="M12 3 19 6v5c0 5-3 8-7 10-4-2-7-5-7-10V6z"/><path d="m9 12 2 2 4-4"/>';
IC.custom = '<path d="M12 3a9 9 0 1 0 0 18c2 0 1-3 3-3h3a3 3 0 0 0 3-3c0-7-4-12-9-12zM7 11h0M11 7h0M16 9h0"/>';

/* ---------- customization ---------- */
S.theme = {};
async function loadTheme() {
  if (new URLSearchParams(location.search).has("plain")) return; // escape hatch for broken custom CSS
  try { S.theme = await api("/api/theme"); } catch (e) { return; }
  applyTheme();
}
function applyTheme() {
  const t = S.theme, root = document.documentElement, colors = t.colors || {};
  ["accent", "accent-ink", "bg", "panel", "panel2", "line", "text", "muted"].forEach(k => colors[k] ? root.style.setProperty("--" + k, colors[k]) : root.style.removeProperty("--" + k));
  let st = $("#custom-css");
  if (!st) { st = document.createElement("style"); st.id = "custom-css"; document.head.append(st); }
  st.textContent = (colors.petal ? `#petals i{--c:${colors.petal}!important}` : "") + (t.background ? `body{background:var(--bg) url("${t.background}") center/cover fixed}` : "") + (t.no_petals ? "#petals{display:none}" : "") + "\n" + (t.css || "");
  const b = $(".brand b");
  if (b) b.innerHTML = `${esc(t.name || "Cherry")}<small>${esc(t.name ? t.subtitle || "" : t.subtitle || "Server Panel")}</small>`;
  $$(".logo").forEach(l => {
    l.dataset.original ||= l.innerHTML;
    l.innerHTML = t.logo ? `<img src="${esc(t.logo)}" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:inherit">` : l.dataset.original;
  });
}
VIEWS.custom = el => {
  const t = { ...S.theme, colors: { ...(S.theme.colors || {}) } };
  const labels = { accent: "Accent", "accent-ink": "Text on accent", bg: "Background", panel: "Sidebar and cards", panel2: "Buttons", line: "Borders", text: "Text", muted: "Faded text", petal: "Petals" };
  const field = (k, label, hint) => `<label class="f"><span>${label}</span><input type="text" data-k="${k}" value="${esc(t[k] || "")}" placeholder="${hint}"></label>`;
  const current = k => t.colors[k] || getComputedStyle(document.documentElement).getPropertyValue("--" + (k === "petal" ? "accent" : k)).trim();
  function draw() {
    el.innerHTML = `<div class="page-h"><h1>Customization</h1><div class="row"><button class="btn" id="cr">Reset all</button><button class="btn primary" id="cs">Save</button></div></div>
    <div class="cards"><div class="card"><h2>Name and logo</h2>${field("name", "Panel name", "Cherry")}${field("subtitle", "Line under the name", "Server Panel")}${field("welcome", "Login greeting", "Welcome back ^w^")}
      ${[["logo", "Logo"], ["background", "Background picture"]].map(([k, l]) => `<div class="kv"><span>${l}</span><label class="btn sm filebtn">${t[k] ? "Change image" : "Choose image"}<input type="file" data-img="${k}" accept="image/png,image/jpeg,image/gif,image/webp"></label></div>${t[k] ? `<button class="ghost sm" data-clear="${k}">Remove ${l.toLowerCase()}</button>` : ""}`).join("")}</div>
    <div class="card"><h2>Colours</h2>${Object.entries(labels).map(([k, l]) => `<div class="kv"><span>${l}</span><span class="row"><input type="color" data-c="${k}" value="${esc(current(k))}" aria-label="${l}"><button class="ghost sm" data-def="${k}" ${t.colors[k] ? "" : "disabled"}>Default</button></span></div>`).join("")}
      <label class="chk" style="margin-top:12px"><input type="checkbox" id="np" ${t.no_petals ? "checked" : ""}> Turn petals off for everyone</label></div>
    <div class="card"><h2>Custom CSS</h2><textarea id="css" rows="14" spellcheck="false" placeholder=".card { border-radius: 4px; }">${esc(t.css || "")}</textarea>
      <p class="muted sm">If your CSS hides the panel, open it with <span class="mono">?plain=1</span> at the end of the address.</p></div></div>`;
  }
  el.oninput = e => {
    const d = e.target.dataset;
    if (d.k) t[d.k] = e.target.value;
    if (d.c) { t.colors[d.c] = e.target.value; $(`[data-def="${d.c}"]`).disabled = false; }
    if (e.target.id === "css") t.css = e.target.value;
    if (e.target.id === "np") t.no_petals = e.target.checked;
  };
  el.onchange = e => {
    const k = e.target.dataset.img, f = k && e.target.files[0];
    if (!f) return;
    if (f.size > 2e6) return toast("Pick an image under 2 MB", "err");
    const r = new FileReader();
    r.onload = () => { t[k] = r.result; draw(); };
    r.readAsDataURL(f);
  };
  el.onclick = async e => {
    const d = e.target.dataset, id = e.target.id;
    if (d.clear) { t[d.clear] = ""; draw(); }
    if (d.def) { delete t.colors[d.def]; S.theme = t; applyTheme(); draw(); }
    if (id !== "cs" && id !== "cr") return;
    if (id === "cr" && !await dialog({ title: "Reset all customization?", ok: "Reset", danger: true })) return;
    try { await post("/api/custom", id === "cr" ? {} : t); toast("Saved", "ok"); setTimeout(() => location.reload(), 500); }
    catch (err) { toast(err.message, "err"); }
  };
  draw();
};
Object.assign(IC, {
  players: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  users: '<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0 1 14 0M19 8v6M16 11h6"/>',
  discord: '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 21h4"/>',
});
const VIEW_PERMISSIONS = {
  overview: ["overview"], console: ["console_read", "console_command"], players: ["players"],
  files: ["files"], plugins: ["plugins"], backups: ["backups"], schedule: ["settings"],
  tasks: ["tasks"], settings: ["settings"], users: ["users"], discord: ["discord"],
  custom: ["customization"], security: ["account"],
};
const allowed = id => id === "security" || S.role === "owner" ||
  (id === "users" ? false : (VIEW_PERMISSIONS[id] || []).some(permission => S.permissions.includes(permission)));

VIEWS.players = el => {
  let profiles = [], punishments = [], searchTimer;
  el.innerHTML = `<div class="page-h"><h1>Players</h1></div>
    <div class="card" style="margin-bottom:16px"><h2>Find and manage players</h2><div class="grid2">
      <label class="f"><span>Search name, UUID or notes</span><input id="playerSearch" type="text" placeholder="Search players"></label>
      <label class="f"><span>Filter</span><select id="playerFilter"><option value="all">Everyone</option><option value="online">Online</option><option value="offline">Offline</option><option value="banned">Banned</option><option value="whitelist">Whitelisted</option><option value="operators">Operators</option></select></label></div>
      <div class="row"><button class="btn" data-bulk="allow">Whitelist selected</button><button class="btn" data-bulk="unallow">Remove selected from whitelist</button>
      ${S.role === "owner" ? `<button class="btn" data-player-act="op">Make op</button>` : ""}<input id="bulkName" type="text" placeholder="Player name" aria-label="Player name for quick action" style="max-width:180px">
      <button class="btn" data-player-act="allow">Whitelist</button></div>
      <p class="muted sm" style="margin-top:10px">Mute commands require a server plugin that provides <span class="mono">/mute</span> and <span class="mono">/unmute</span>. Temporary bans and mutes are expired by the panel while the server is online.</p></div>
    <div class="cards" id="playerCards"></div>
    <div class="card" style="margin-top:16px"><h2>Punishment history</h2><div id="punishmentHistory"></div></div>`;
  async function load() {
    try {
      const selected = new Set($$("[data-select]:checked", el).map(input => input.dataset.select));
      const params = new URLSearchParams({ search: $("#playerSearch").value, filter: $("#playerFilter").value });
      const d = await api("/api/players?" + params);
      profiles = d.profiles; punishments = d.punishments;
      $("#playerCards").innerHTML = profiles.map(p => `<article class="card">
        <div class="kv"><span><label style="display:inline-flex;gap:8px;align-items:center"><input type="checkbox" data-select="${esc(p.name)}"><b>${esc(p.name)}</b></label></span>
          <span>${p.online ? `<span class="tag ok">Online</span>` : `<span class="tag">Offline</span>`}${p.banned ? ` <span class="tag off">Banned</span>` : ""}${p.whitelisted ? ` <span class="tag">Whitelisted</span>` : ""}${p.operator ? ` <span class="tag">Operator</span>` : ""}</span></div>
        <div class="kv"><span class="muted">UUID</span><span class="mono sm">${esc(p.uuid || "Unknown")}</span></div>
        <div class="kv"><span class="muted">First joined</span><span>${p.first_join ? esc(fmtDate(p.first_join)) : "Unknown"}</span></div>
        <div class="kv"><span class="muted">Last seen</span><span>${p.last_seen ? esc(fmtDate(p.last_seen)) : "Unknown"}</span></div>
        <div class="kv"><span class="muted">Tracked playtime</span><span>${esc(fmtDur(p.playtime_seconds))}</span></div>
        ${p.username_history.length > 1 ? `<p class="muted sm" style="margin:8px 0">Previous names: ${p.username_history.slice(0, -1).map(esc).join(", ")}</p>` : ""}
        <label class="f" style="margin-top:10px"><span>Staff notes</span><textarea rows="2" data-notes="${esc(p.name)}">${esc(p.notes)}</textarea></label>
        <div class="row"><button class="ghost sm" data-save-notes="${esc(p.name)}">Save notes</button>
        ${p.online ? `<button class="ghost sm" data-player-act="kick" data-n="${esc(p.name)}">Kick</button>` : ""}
        <button class="ghost sm" data-player-act="ban" data-n="${esc(p.name)}">Ban</button><button class="ghost sm" data-player-act="tempban" data-n="${esc(p.name)}">Temp ban</button>
        <button class="ghost sm" data-player-act="mute" data-n="${esc(p.name)}">Mute</button><button class="ghost sm" data-player-act="tempmute" data-n="${esc(p.name)}">Temp mute</button>
        <button class="ghost sm" data-player-act="${p.whitelisted ? "unallow" : "allow"}" data-n="${esc(p.name)}">${p.whitelisted ? "Remove whitelist" : "Whitelist"}</button>
        ${S.role === "owner" ? `<button class="ghost sm" data-player-act="${p.operator ? "deop" : "op"}" data-n="${esc(p.name)}">${p.operator ? "Deop" : "Make op"}</button>` : ""}
        ${p.banned ? `<button class="ghost sm" data-player-act="unban" data-n="${esc(p.name)}">Unban</button>` : ""}</div></article>`).join("") || `<div class="card"><p class="muted">No matching players. Players are added after a join or when present in the server cache, whitelist, operator or ban lists.</p></div>`;
      $$("[data-select]", el).forEach(input => { input.checked = selected.has(input.dataset.select); });
      $("#punishmentHistory").innerHTML = punishments.map(p => `<div class="kv"><span><b>${esc(p.player)}</b> · ${esc(p.type)} <span class="tag ${p.status === "active" ? "off" : ""}">${esc(p.status)}</span><br>
        <span class="muted sm">${esc(fmtDate(p.created))}${p.expires ? ` · expires ${esc(fmtDate(p.expires))}` : ""}${p.reason ? ` · ${esc(p.reason)}` : ""}${p.actor ? ` · by ${esc(p.actor)}` : ""}</span></span>
        ${p.status === "active" && ["ban", "tempban", "mute", "tempmute"].includes(p.type) ? `<button class="ghost sm" data-revoke="${esc(p.id)}">Revoke</button>` : ""}</div>`).join("") || `<p class="muted">No punishments recorded.</p>`;
    } catch (e) { toast(e.message, "err"); }
  }
  async function playerAction(action, name) {
    name = name || $("#bulkName").value.trim();
    if (!name) throw new Error("Enter a player name");
    const body = { action, name };
    if (["tempban", "tempmute"].includes(action)) {
      const value = await dialog({ title: `${action === "tempban" ? "Temporary ban" : "Temporary mute"} duration`, text: "Enter the duration in minutes.", input: true, value: "60", ok: "Continue" });
      if (value === false) return;
      body.duration_minutes = Number(value);
    }
    if (["kick", "ban", "tempban"].includes(action)) {
      const reason = await dialog({ title: action === "kick" ? "Kick reason (optional)" : "Punishment reason (optional)", input: true, ok: "Continue" });
      if (reason === false) return;
      body.reason = reason;
    }
    if (["kick", "ban", "tempban"].includes(action) &&
        !await dialog({ title: `${action === "kick" ? "Kick" : "Ban"} ${name}?`, text: action === "tempban" ? `For ${body.duration_minutes} minutes.` : "", ok: "Confirm", danger: true })) return;
    await post("/api/players", body);
    toast("Player action sent", "ok");
    setTimeout(load, 1000);
  }
  el.onclick = async e => {
    const b = e.target.closest("button"); if (!b) return;
    try {
      if (b.dataset.bulk) {
        const names = $$("[data-select]:checked", el).map(input => input.dataset.select);
        if (!names.length) throw new Error("Select at least one player");
        await post("/api/players", { action: "bulk_whitelist", mode: b.dataset.bulk, names });
        toast(`${names.length} whitelist command${names.length === 1 ? "" : "s"} sent`, "ok"); setTimeout(load, 1000); return;
      }
      if (b.dataset.playerAct) { await playerAction(b.dataset.playerAct, b.dataset.n); return; }
      if (b.dataset.saveNotes) {
        const field = $$("[data-notes]", el).find(node => node.dataset.notes === b.dataset.saveNotes);
        const notes = field ? field.value : "";
        await post("/api/players", { action: "notes", name: b.dataset.saveNotes, notes }); toast("Notes saved", "ok"); return;
      }
      if (b.dataset.revoke && await dialog({ title: "Revoke this punishment?", ok: "Revoke", danger: true })) {
        await post("/api/players", { action: "revoke", id: b.dataset.revoke }); toast("Punishment revoked", "ok"); await load();
      }
    } catch (err) { toast(err.message, "err"); }
  };
  el.oninput = e => {
    if (e.target.id !== "playerSearch") return;
    clearTimeout(searchTimer); searchTimer = setTimeout(load, 250);
  };
  el.onchange = e => { if (e.target.id === "playerFilter") load(); };
  load();
  const timer = setInterval(() => {
    if (el.contains(document.activeElement) && document.activeElement.matches("input,textarea")) return;
    load();
  }, 5000);
  return { destroy: () => { clearInterval(timer); clearTimeout(searchTimer); } };
};

VIEWS.users = el => {
  let roles = {}, permissions = [], selectedRole = "moderator";
  el.innerHTML = `<div class="page-h"><h1>Administrators and roles</h1><button class="btn" id="refreshUsers">Refresh</button></div>
    <div class="cards"><div class="card"><h2>Add administrator or update access</h2>
      <label class="f"><span>Username</span><input id="un" type="text" maxlength="24" autocomplete="off"></label>
      <label class="f"><span>Role</span><select id="ur"></select></label>
      <label class="f"><span>New password (leave empty to keep it unchanged)</span><input id="up" type="password" autocomplete="new-password" placeholder="12 characters minimum for new/reset passwords"></label>
      <button class="btn primary" id="us">Save administrator</button>
      <p class="muted sm" style="margin-top:10px">Passwords are stored as salted PBKDF2 hashes. Disabled accounts are immediately signed out.</p>
    </div><div class="card"><h2>Role permissions</h2>
      <div class="row"><select id="rolePick" style="max-width:180px"></select><input id="roleName" type="text" maxlength="32" placeholder="New role key (e.g. backup_admin)" style="max-width:220px"><button class="btn" id="newRole">New role</button></div>
      <div id="rolePermissions" class="widget-options"></div><div class="row"><button class="btn primary" id="saveRole">Save role</button><button class="ghost" id="deleteRole">Delete custom role</button></div>
      <p class="muted sm" style="margin-top:10px">User and role administration remain owner-only. Assign only the permissions each person needs.</p>
    </div><div class="card"><h2>Administrators</h2><div id="ul"></div></div>
    <div class="card"><h2>Active sessions</h2><div id="sessionList"></div></div>
    <div class="card"><h2>Audit log</h2><div id="auditList"></div></div></div>`;
  const permNames = {
    overview: "Server overview", console_read: "Read console", console_command: "Send console commands",
    server_power: "Start/stop/restart server", players: "Player management", files: "File manager",
    plugins: "Plugin management", backups: "Backup management", settings: "Server and panel settings",
    tasks: "Task scheduler", users: "Administrator management", discord: "Discord settings",
    customization: "Panel customization", audit: "Audit and session history",
  };
  async function load() {
    try {
      const [usersData, sessionData, auditData] = await Promise.all([
        api("/api/users"), api("/api/sessions"), api("/api/audit?limit=100"),
      ]);
      roles = usersData.roles; permissions = usersData.permissions;
      const select = $("#ur");
      select.innerHTML = Object.keys(roles).map(role => `<option value="${esc(role)}">${esc(role)}</option>`).join("");
      if (!roles[selectedRole]) selectedRole = Object.keys(roles)[0] || "";
      select.value = selectedRole;
      $("#rolePick").innerHTML = Object.keys(roles).map(role => `<option value="${esc(role)}">${esc(role)}</option>`).join("");
      $("#rolePick").value = selectedRole;
      drawRolePermissions();
      $("#ul").innerHTML = usersData.items.map(user => `<div class="kv"><span><b>${esc(user.name)}</b> <span class="tag">${esc(user.role)}</span>
        ${user.disabled ? `<span class="tag off">Disabled</span>` : ""}${user.totp_enabled ? `<span class="tag ok">2FA</span>` : ""}
        <br><span class="muted sm">${user.sessions} active session${user.sessions === 1 ? "" : "s"}</span></span>
        <span class="row"><button class="ghost sm" data-edit-user="${esc(user.name)}" data-role="${esc(user.role)}">Edit</button>
        <button class="ghost sm" data-disable-user="${esc(user.name)}" data-disabled="${!user.disabled}">${user.disabled ? "Enable" : "Disable"}</button>
        <button class="ghost sm danger-ghost" data-del-user="${esc(user.name)}">Delete</button></span></div>`).join("") || `<p class="muted">No administrator accounts yet.</p>`;
      $("#sessionList").innerHTML = sessionData.items.map(item => `<div class="kv"><span><b>${esc(item.name)}</b>${item.current ? ` <span class="tag ok">Current</span>` : ""}
        <br><span class="muted sm">${esc(item.ip)} · ${esc(fmtDate(item.created))} · active ${esc(fmtDate(item.last_seen))}<br>${esc(item.user_agent)}</span></span>
        ${item.current ? "" : `<button class="ghost sm danger-ghost" data-revoke-session="${esc(item.id)}">Revoke</button>`}</div>`).join("") || `<p class="muted">No active sessions.</p>`;
      $("#auditList").innerHTML = auditData.items.map(item => `<div class="activity-entry"><b>${esc(item.message)}</b>
        <span class="muted sm">${esc(item.actor || "System")} · ${esc(item.ip || "local")} · ${esc(fmtDate(item.time))}</span></div>`).join("") || `<p class="muted">No actions recorded.</p>`;
    } catch (e) { toast(e.message, "err"); }
  }
  function drawRolePermissions() {
    const role = $("#rolePick").value || selectedRole;
    selectedRole = role;
    const enabled = new Set((roles[role] || {}).permissions || []);
    $("#rolePermissions").innerHTML = permissions.map(permission => `<label class="chk sm"><input type="checkbox" data-permission="${esc(permission)}" ${enabled.has(permission) ? "checked" : ""}>${esc(permNames[permission] || permission)}</label>`).join("");
    $("#roleName").value = role;
    $("#deleteRole").disabled = ["viewer", "moderator"].includes(role);
  }
  el.onclick = async e => {
    const button = e.target.closest("button");
    if (!button) return;
    try {
      if (button.id === "refreshUsers") return load();
      if (button.id === "newRole") { selectedRole = ""; $("#roleName").value = ""; $("#rolePermissions").querySelectorAll("input").forEach(input => { input.checked = false; }); return; }
      if (button.id === "saveRole") {
        const name = $("#roleName").value.trim().toLowerCase();
        const selected = $$("[data-permission]:checked", el).map(input => input.dataset.permission);
        const result = await post("/api/roles", { action: "save", name, permissions: selected });
        roles = result.items; selectedRole = name; toast("Role saved", "ok"); await load(); return;
      }
      if (button.id === "deleteRole") {
        const name = $("#rolePick").value;
        if (await dialog({ title: `Delete role ${name}?`, text: "The role must not be assigned to any administrator.", ok: "Delete", danger: true })) {
          await post("/api/roles", { action: "delete", name }); selectedRole = "moderator"; await load();
        }
        return;
      }
      if (button.id === "us") {
        await post("/api/users", { name: $("#un").value, password: $("#up").value, role: $("#ur").value });
        $("#up").value = ""; toast("Administrator saved", "ok"); await load(); return;
      }
      if (button.dataset.editUser) {
        $("#un").value = button.dataset.editUser; $("#ur").value = button.dataset.role; $("#up").value = "";
        $("#un").focus(); return;
      }
      if (button.dataset.disableUser) {
        await post("/api/users", { name: button.dataset.disableUser, disabled: button.dataset.disabled === "true" });
        toast(button.dataset.disabled === "true" ? "Administrator enabled" : "Administrator disabled", "ok"); await load(); return;
      }
      if (button.dataset.delUser && await dialog({ title: `Delete ${button.dataset.delUser}?`, text: "This immediately revokes the account's sessions.", ok: "Delete", danger: true })) {
        await post("/api/users", { name: button.dataset.delUser, delete: true }); await load(); return;
      }
      if (button.dataset.revokeSession && await dialog({ title: "Revoke this session?", ok: "Revoke", danger: true })) {
        await post("/api/sessions", { id: button.dataset.revokeSession }); await load(); return;
      }
    } catch (err) { toast(err.message, "err"); }
  };
  $("#rolePick").onchange = drawRolePermissions;
  load();
};

VIEWS.security = el => {
  let state, sessions = [], pendingSecret = "", recoveryCodes = [];
  el.innerHTML = `<div class="page-h"><h1>Security and sessions</h1><button class="btn" id="reloadSecurity">Refresh</button></div>
    <div class="cards"><div class="card"><h2>Change your password</h2>
      <label class="f"><span>Current password</span><input id="secOld" type="password" autocomplete="current-password"></label>
      <label class="f"><span>New password</span><input id="secNew" type="password" autocomplete="new-password" minlength="12" placeholder="12 characters minimum"></label>
      <label class="f" id="passwordTotpField" hidden><span>Authenticator code</span><input id="passwordTotp" type="text" inputmode="numeric" autocomplete="one-time-code"></label>
      <button class="btn primary" id="changeOwnPassword">Change password</button></div>
    <div class="card"><h2>Two-factor authentication</h2><p id="totpSummary" class="muted sm"></p>
      <div id="totpSetup"><label class="f"><span>Current password</span><input id="totpPassword" type="password" autocomplete="current-password"></label>
        <button class="btn" id="beginTotp">Set up authenticator</button></div>
      <div id="totpPending" hidden><p class="muted sm">Add this secret to an authenticator app, then enter its current six-digit code to confirm.</p>
        <div class="security-code mono" id="totpSecret"></div><a id="totpUri" target="_blank" rel="noopener">Authenticator setup URI</a>
        <label class="f" style="margin-top:12px"><span>Confirmation code</span><input id="confirmTotp" inputmode="numeric" autocomplete="one-time-code"></label>
        <button class="btn primary" id="confirmTotpButton">Enable two-factor authentication</button></div>
      <div id="totpDisable" hidden><label class="f"><span>Current password</span><input id="disableTotpPassword" type="password" autocomplete="current-password"></label>
        <label class="f"><span>Authenticator code</span><input id="disableTotpCode" inputmode="numeric" autocomplete="one-time-code"></label>
        <button class="btn danger-ghost" id="disableTotpButton">Disable two-factor authentication</button></div>
      <div id="recoveryCodes" hidden><p class="muted sm">Save these one-time recovery codes somewhere private. They are shown only once.</p><div class="security-code mono" id="recoveryCodeList"></div></div>
    </div><div class="card"><h2>Your active sessions</h2><div class="row" style="margin-bottom:10px"><button class="btn danger-ghost" id="revokeOthers">Sign out other sessions</button></div><div id="mySessions"></div></div></div>`;
  async function load() {
    try {
      state = await api("/api/auth/state");
      S.csrf = state.csrf || S.csrf;
      sessions = (await api("/api/auth/sessions")).items;
      $("#totpSummary").textContent = state.totp_enabled
        ? "Two-factor authentication is enabled for this account."
        : "Two-factor authentication is optional. Enable it with an authenticator app.";
      $("#totpSetup").hidden = state.totp_enabled || !!pendingSecret;
      $("#totpPending").hidden = state.totp_enabled || !pendingSecret;
      $("#totpDisable").hidden = !state.totp_enabled;
      $("#passwordTotpField").hidden = !state.totp_enabled;
      $("#mySessions").innerHTML = sessions.map(item => `<div class="kv"><span><b>${item.current ? "This browser" : "Other session"}</b> <span class="tag">${esc(item.ip)}</span><br>
        <span class="muted sm">Started ${esc(fmtDate(item.created))} · active ${esc(fmtDate(item.last_seen))}<br>${esc(item.user_agent)}</span></span></div>`).join("") || `<p class="muted">No active sessions.</p>`;
    } catch (e) { toast(e.message, "err"); }
  }
  el.onclick = async e => {
    const button = e.target.closest("button"); if (!button) return;
    try {
      if (button.id === "reloadSecurity") return load();
      if (button.id === "changeOwnPassword") {
        await post("/api/auth/password", { old: $("#secOld").value, new: $("#secNew").value, totp: $("#passwordTotp").value });
        $("#secOld").value = $("#secNew").value = $("#passwordTotp").value = "";
        toast("Password changed. Other sessions were signed out.", "ok"); await load(); return;
      }
      if (button.id === "beginTotp") {
        const result = await post("/api/auth/totp", { action: "start", password: $("#totpPassword").value });
        pendingSecret = result.secret; $("#totpSecret").textContent = result.secret; $("#totpUri").href = result.uri;
        $("#totpSetup").hidden = true; $("#totpPending").hidden = false; return;
      }
      if (button.id === "confirmTotpButton") {
        const result = await post("/api/auth/totp", { action: "enable", password: $("#totpPassword").value, code: $("#confirmTotp").value });
        pendingSecret = ""; recoveryCodes = result.recovery_codes;
        $("#recoveryCodeList").textContent = recoveryCodes.join("\n"); $("#recoveryCodes").hidden = false;
        toast("Two-factor authentication enabled", "ok"); await load(); return;
      }
      if (button.id === "disableTotpButton") {
        await post("/api/auth/totp", { action: "disable", password: $("#disableTotpPassword").value, code: $("#disableTotpCode").value });
        $("#disableTotpPassword").value = $("#disableTotpCode").value = ""; toast("Two-factor authentication disabled", "ok"); await load(); return;
      }
      if (button.id === "revokeOthers" && await dialog({ title: "Sign out other sessions?", text: "Other browsers and devices will need to log in again.", ok: "Sign out", danger: true })) {
        const result = await post("/api/auth/sessions"); toast(`${result.revoked} session${result.revoked === 1 ? "" : "s"} revoked`, "ok"); await load();
      }
    } catch (err) { toast(err.message, "err"); }
  };
  load();
};

VIEWS.discord = el => {
  function renderBotStatus(bot) {
    const status = $("#discordBotStatus");
    if (!status) return;
    const labels = { stopped: "Stopped", starting: "Starting…", stopping: "Stopping…", online: "Online", error: "Error" };
    status.textContent = `Hosted bot: ${labels[bot.status] || "Unknown"}${bot.error ? ` — ${bot.error}` : ""}`;
  }
  async function load() {
    const d = await api("/api/discord"), saved = v => v ? "saved, leave empty to keep" : "";
    const eventNames = {
      start: "Server startup", stop: "Server shutdown", restart: "Server restart", crash: "Server crash",
      join: "Player joined", leave: "Player left", backup: "Backup completed", backup_failure: "Backup failed",
      backup_progress: "Live backup progress",
      plugin_install: "Plugin installed", plugin_update: "Plugin updated", plugin_remove: "Plugin removed",
      task_failure: "Scheduled task failed", performance_warning: "Performance warning",
    };
    el.innerHTML = `<div class="page-h"><h1>Discord notifications</h1></div><div class="card">
      <label class="f"><span>Webhook URL (easiest)</span><input type="password" id="dw" placeholder="${saved(d.webhook_set)}" autocomplete="off"></label>
      <p class="muted sm" style="margin-bottom:12px">Or use your own bot instead of a webhook:</p>
      <div class="f"><span>Bot token</span><div class="row"><input type="password" id="dt" placeholder="${saved(d.token_set)}" autocomplete="off" style="flex:1"><button class="btn primary" id="discordStart">Save &amp; Start</button></div></div>
      <p class="muted sm" id="discordBotStatus"></p>
      <label class="f"><span>Channel ID</span><input type="text" id="dc" value="${esc(d.channel)}"></label>
      <h2 style="margin:18px 0 10px">Plugin changelog destination (optional)</h2>
      <p class="muted sm" style="margin-bottom:12px">The changelog webhook selects its own destination. The channel ID is used only with a bot token.</p>
      <label class="f"><span>Changelog webhook URL</span><input type="password" id="dcw" placeholder="${saved(d.changelog_webhook_set)}" autocomplete="off"></label>
      <label class="f"><span>Changelog channel ID (bot only)</span><input type="text" id="dcc" value="${esc(d.changelog_channel)}"></label>
      <label class="f"><span>New plugin message template</span><input type="text" id="dit" value="${esc(d.plugin_install_template)}"></label>
      <label class="f"><span>Plugin update message template</span><input type="text" id="dut" value="${esc(d.plugin_update_template)}"></label>
      <p class="muted sm" style="margin-bottom:12px">Available placeholders: {plugin}, {old_version}, {new_version}, {timestamp}</p>
      <h2 style="margin:18px 0 10px">Event notifications</h2>
      <div class="row" style="margin-bottom:14px">${d.all.map(x => `<label class="chk"><input type="checkbox" data-event="${esc(x)}" ${d.events.includes(x) ? "checked" : ""}> ${eventNames[x] || x}</label>`).join("")}</div>
      <h2 style="margin:18px 0 10px">Per-event bot channel overrides</h2>
      <p class="muted sm">These IDs override the default channel when sending with a bot. Webhooks always use the channel configured on Discord.</p>
      <div class="grid2">${d.all.map(x => `<label class="f"><span>${eventNames[x] || x} channel ID</span><input type="text" data-event-channel="${esc(x)}" value="${esc((d.event_channels || {})[x] || "")}" inputmode="numeric"></label>`).join("")}</div>
      <h2 style="margin:18px 0 10px">Embed style</h2>
      <label class="chk"><input type="checkbox" id="embedEnabled" ${d.embed_enabled ? "checked" : ""}> Send notifications as embeds</label>
      <div class="grid2"><label class="f"><span>Embed title</span><input id="embedTitle" maxlength="256" value="${esc(d.embed_title)}"></label>
      <label class="f"><span>Embed footer</span><input id="embedFooter" maxlength="2048" value="${esc(d.embed_footer)}"></label></div>
      <label class="f"><span>Embed colour</span><input type="color" id="embedColor" value="${esc(d.embed_color)}" style="width:72px;height:40px;padding:3px"></label>
      <h2 style="margin:18px 0 10px">Performance warnings</h2>
      <div class="grid2"><label class="f"><span>Warn below this 1-minute TPS</span><input id="perfTps" type="number" min="0" max="20" step="0.1" value="${esc(d.performance_tps_threshold)}"></label>
      <label class="f"><span>Warn above this MSPT</span><input id="perfMspt" type="number" min="1" max="10000" step="1" value="${esc(d.performance_mspt_threshold)}"></label></div>
      <label class="f"><span>Repeat warning cooldown (seconds)</span><input id="perfCooldown" type="number" min="60" max="86400" step="60" value="${esc(d.performance_cooldown)}"></label>
      <div class="row"><label class="f"><span>Test delivery to event channel</span><select id="discordTestEvent"><option value="">Default channel</option>${d.all.map(x => `<option value="${esc(x)}">${eventNames[x] || x}</option>`).join("")}</select></label>
        <button class="btn primary" id="ds">Save</button><button class="btn" id="dx">Send test</button><button class="ghost" id="dr">Remove saved keys</button></div>
      <p class="muted sm">Delivery queue: ${d.delivery.pending} pending · ${d.delivery.failed.length} exhausted retries. Failed messages can be retried below.</p>
      ${d.delivery.failed.length ? `<div style="margin-top:10px">${d.delivery.failed.map(f => `<div class="kv"><span>${esc(eventNames[f.event] || f.event)} · ${esc(fmtDate(f.failed))}<br><span class="muted sm">${esc(f.error || "Delivery failed")}</span></span><button class="ghost sm" data-retry="${esc(f.key)}">Retry</button></div>`).join("")}</div>` : ""}
      </div>`;
    renderBotStatus(d.bot);
  }
  el.onclick = async e => {
    const button = e.target.closest("button"), id = button && button.id;
    try {
      if (button && button.dataset.retry) { await post("/api/discord/retry", { key: button.dataset.retry }); toast("Retry queued", "ok"); load(); return; }
      if (id === "discordStart") {
        button.disabled = true; button.textContent = "Starting…";
        try {
          const result = await post("/api/discord/start", { token: $("#dt").value });
          $("#dt").value = "";
          renderBotStatus(result.bot);
          toast(result.bot.status === "online" ? "Discord bot is online" : "Discord bot is starting", "ok");
        } finally { button.disabled = false; button.textContent = "Save & Start"; }
        return;
      }
      if (id === "ds" || id === "dr") {
        const clear = id === "dr";
        const eventChannels = Object.fromEntries($$("[data-event-channel]", el).map(input => [input.dataset.eventChannel, input.value.trim()]));
        await post("/api/discord", {
          webhook: clear ? "" : $("#dw").value, token: clear ? "" : $("#dt").value,
          channel: clear ? "" : $("#dc").value, changelog_webhook: clear ? "" : $("#dcw").value,
          changelog_channel: clear ? "" : $("#dcc").value, clear,
          plugin_install_template: $("#dit").value, plugin_update_template: $("#dut").value,
          events: $$("[data-event]:checked", el).map(x => x.dataset.event), event_channels: eventChannels,
          embed_enabled: $("#embedEnabled").checked, embed_title: $("#embedTitle").value,
          embed_footer: $("#embedFooter").value, embed_color: $("#embedColor").value,
          performance_tps_threshold: +$("#perfTps").value, performance_mspt_threshold: +$("#perfMspt").value,
          performance_cooldown: +$("#perfCooldown").value,
        });
        toast("Saved", "ok"); load();
      }
      if (id === "dx") { await post("/api/discord/test", { event: $("#discordTestEvent").value }); toast("Test message sent", "ok"); }
    } catch (err) { toast(err.message, "err"); }
  };
  load();
  const statusTimer = setInterval(async () => {
    try { renderBotStatus(await api("/api/discord/status")); }
    catch (err) { renderBotStatus({ status: "error", error: err.message }); }
  }, 3000);
  return { destroy: () => clearInterval(statusTimer) };
};

/* petals + theme */
function initDecor() {
  const root = document.documentElement, store = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  const P = $("#petals"), cols = ["#f7a8c8", "#ffc2d9", "#ffdbe8", "#f08db5"];
  P.innerHTML = Array.from({ length: 22 }, () => { const r = Math.random; return `<i style="left:${(r() * 100).toFixed(1)}%;--s:${(8 + r() * 9).toFixed(1)}px;--c:${cols[Math.floor(r() * cols.length)]};--d:${(11 + r() * 12).toFixed(1)}s;--w:${(-r() * 22).toFixed(1)}s;--x:${Math.round(r() * 140 - 40)}px"></i>`; }).join("");
  const tb = $("#themeBtn"), pb = $("#petalBtn");
  const paint = () => { const l = root.dataset.theme === "light"; tb.textContent = l ? "☀ Day" : "☾ Night"; pb.style.opacity = root.classList.contains("no-petals") ? ".5" : "1"; };
  tb.onclick = () => { const n = root.dataset.theme === "light" ? "dark" : "light"; root.dataset.theme = n; store("cherry-theme", n); paint(); };
  pb.onclick = () => { root.classList.toggle("no-petals"); store("cherry-petals", root.classList.contains("no-petals") ? "off" : "on"); paint(); };
  paint();
}

async function startApp() {
  const auth = await api("/api/auth/state");
  S.role = auth.role;
  S.csrf = auth.csrf;
  S.permissions = auth.permissions || [];
  const preferences = await api("/api/preferences");
  S.dashboardWidgets = preferences.widgets;
  S.dateFormat = preferences.date_time_format || "locale";
  document.body.dataset.role = S.role;
  document.body.dataset.permissions = S.permissions.join(" ");
  $("#app").hidden = false;
  initDecor();
  applyTheme();
  $("#nav").innerHTML = NAV.filter(([id]) => allowed(id)).map(([id, name]) => `<a href="#${id}" data-id="${id}"><svg viewBox="0 0 24 24">${IC[id]}</svg><span>${name}</span></a>`).join("");
  $("#power").hidden = !S.permissions.includes("server_power") && S.role !== "owner";
  initTopTools();
  $("#logout").onclick = async () => { await post("/api/auth/logout"); location.reload(); };
  $("#power").onclick = e => { const b = e.target.closest("[data-p]"); if (b) power(b.dataset.p); };
  await pollOnce();
  setTimeout(loop, 2000);
  window.addEventListener("hashchange", route);
  route();
}

function initTopTools() {
  const search = $("#globalSearch"), results = $("#globalResults");
  const notifyButton = $("#notificationButton"), panel = $("#notificationPanel");
  let searchTimer, searchSequence = 0;
  search.oninput = () => {
    clearTimeout(searchTimer);
    const query = search.value.trim();
    if (query.length < 2) { results.hidden = true; return; }
    searchTimer = setTimeout(async () => {
      const sequence = ++searchSequence;
      try {
        const data = await api("/api/search?q=" + enc(query));
        if (sequence !== searchSequence) return;
        results.innerHTML = data.items.length
          ? data.items.map(item => `<a href="${esc(item.href)}"><b>${esc(item.label)}</b><span>${esc(item.kind)}${item.detail ? " · " + esc(item.detail) : ""}</span></a>`).join("")
          : `<p class="muted sm">No matches found.</p>`;
        results.hidden = false;
      } catch (e) { toast(e.message, "err"); }
    }, 220);
  };
  search.onkeydown = e => { if (e.key === "Escape") results.hidden = true; };
  results.onclick = () => { results.hidden = true; search.value = ""; };
  notifyButton.onclick = async () => {
    const opening = panel.hidden;
    panel.hidden = !opening;
    notifyButton.setAttribute("aria-expanded", String(opening));
    if (!opening) return;
    try {
      const data = await api("/api/activity");
      panel.innerHTML = `<div class="notification-head"><b>Recent activity</b><button class="ghost sm" id="markActivityRead">Mark read</button></div>
        ${data.items.length ? data.items.slice(0, 12).map(item => `<div class="notification-item"><b>${esc(item.message)}</b><span>${esc(item.actor || "System")} · ${esc(fmtDate(item.time))}</span></div>`).join("") : `<p class="muted sm">No activity recorded yet.</p>`}`;
      const badge = $("#notificationCount");
      badge.hidden = !data.unread;
      badge.textContent = data.unread > 99 ? "99+" : String(data.unread);
      $("#markActivityRead").onclick = async () => {
        await post("/api/preferences", { read_activity: true });
        badge.hidden = true; badge.textContent = ""; panel.hidden = true;
      };
    } catch (e) { toast(e.message, "err"); }
  };
  const refreshActivityCount = () => api("/api/activity").then(data => {
    const badge = $("#notificationCount");
    badge.hidden = !data.unread;
    badge.textContent = data.unread > 99 ? "99+" : String(data.unread);
  }).catch(e => { if (e.status === 401) location.reload(); });
  const refreshAdminPresence = () => {
    if (S.role !== "owner") return;
    api("/api/sessions").then(data => {
      const active = [...new Set(data.items.map(item => item.name))];
      const indicator = $("#adminPresence");
      indicator.hidden = false;
      indicator.textContent = `Admins active: ${active.length}`;
      indicator.title = active.length ? active.join(", ") : "No active administrator sessions";
    }).catch(e => { if (e.status === 401) location.reload(); });
  };
  refreshActivityCount(); refreshAdminPresence();
  setInterval(() => { refreshActivityCount(); refreshAdminPresence(); }, 30000);
}

function route() {
  const id = location.hash.slice(1).split("?")[0] || "overview";
  const name = VIEWS[id] && allowed(id) ? id : "overview";
  if (S.obj && S.obj.destroy) S.obj.destroy();
  S.view = name;
  $$("#nav a").forEach(a => a.classList.toggle("on", a.dataset.id === name));
  const el = $("#view"); el.innerHTML = "";
  S.obj = VIEWS[name](el) || {};
}

let firstPoll = true; const seen = {};
async function pollOnce() {
  try {
    const st = await api("/api/status");
    S.st = st; header(st); jobs(st.jobs);
    if (S.obj && S.obj.onStatus) S.obj.onStatus(st);
  } catch (e) {
    if (e.status === 401) return location.reload();
    $("#stateName").textContent = "Panel unreachable"; $("#dot").className = "dot";
  }
}
async function loop() { await pollOnce(); setTimeout(loop, (S.jobsRun.length || S.fast > Date.now()) ? 800 : 2000); }
const fastPoll = () => { S.fast = Date.now() + 15000; };

function header(st) {
  const names = { offline: "Offline", starting: "Starting…", online: "Online", stopping: "Stopping…" };
  $("#dot").className = "dot " + st.state;
  const restartNames = { stopping: "Restarting: stopping…", starting: "Restarting: starting…", complete: "Restart complete", failed: "Restart failed" };
  $("#stateName").textContent = restartNames[st.restart_progress] || names[st.state];
  const bits = [];
  if (st.state === "online" || st.state === "starting") bits.push("up " + fmtDur(st.uptime));
  if (st.state === "online") bits.push(`${st.players.length}/${st.max_players} players`);
  if (st.mc_version) bits.push("Minecraft " + st.mc_version);
  $("#stateSub").textContent = bits.join(" · ");
  const off = st.state === "offline";
  const restarting = ["stopping", "starting"].includes(st.restart_progress);
  $('[data-p="start"]').disabled = !off || restarting;
  $('[data-p="restart"]').disabled = off || restarting || st.state === "stopping" || st.state === "starting";
  $('[data-p="stop"]').disabled = off || st.state === "stopping" || restarting;
  $('[data-p="kill"]').disabled = off || restarting;
}

function jobs(list) {
  S.jobsRun = list.filter(j => j.state === "running");
  renderTasks();
  for (const j of list) {
    const prev = seen[j.id]; seen[j.id] = j.state;
    if (firstPoll || j.state === "running" || prev === j.state) continue;
    toast(`${j.title}: ${j.message}`, j.state === "done" ? "ok" : "err");
    if (S.obj && S.obj.onJob) S.obj.onJob(j);
  }
  firstPoll = false;
}
function renderTasks() {
  const box = $("#tasks"), all = [...S.jobsRun.map(j => [j.title, j.progress]), ...S.uploads.map(u => ["Uploading " + u.name, u.progress])];
  box.hidden = !all.length;
  box.innerHTML = all.map(([t, p]) => `<div class="t"><div class="sm" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t)}</div><div class="bar"><i style="width:${Math.round(p * 100)}%"></i></div></div>`).join("");
}

async function power(a) {
  const n = S.st.players.length;
  if (a === "stop" || a === "restart") {
    if (!await dialog({ title: a === "stop" ? "Stop the server?" : "Restart the server?", text: n ? `${n} player${n > 1 ? "s are" : " is"} online right now.` : "The world is saved before it stops.", ok: a === "stop" ? "Stop" : "Restart" })) return;
  }
  if (a === "kill" && !await dialog({ title: "Force-kill the server?", text: "This ends the process immediately. Unsaved progress can be lost.", ok: "Kill server", danger: true })) return;
  try { await post("/api/power", { action: a }); fastPoll(); pollOnce(); }
  catch (e) { if (e.status === 412) return eulaFlow(); toast(e.message, "err"); }
}
async function eulaFlow() {
  if (!await dialog({ title: "Accept the Minecraft EULA?", text: `Mojang requires you to agree to the <a href="https://aka.ms/MinecraftEULA" target="_blank" rel="noopener">Minecraft EULA</a> before a server can run.`, ok: "I agree, start the server" })) return;
  await post("/api/eula"); power("start");
}

/* ---------- overview ---------- */
VIEWS.overview = el => {
  el.innerHTML = `<div class="page-h"><h1>Overview</h1><button class="btn" id="widgetSettings">Customize dashboard</button></div>
    <div id="widgetChooser" class="card" hidden></div><div id="ovn"></div><div class="cards" id="ovc"></div>`;
  if (S.role === "owner") api("/api/settings").then(c => { S.cfg = c; draw(S.st); });
  let metricTimer, metricsClosed = false, activityTimer, activityItems = [];
  const widgetNames = {
    join_address: "Join address", players: "Online players", health: "Server health",
    resources: "Live resources", performance: "Performance history", automation: "Automation",
    quick_actions: "Quick actions", activity: "Recent activity", updates: "Plugin updates",
    backups: "Backup status",
  };
  let draftWidgets = [...(S.dashboardWidgets.length ? S.dashboardWidgets : Object.keys(widgetNames))];
  function drawWidgetChooser() {
    const box = $("#widgetChooser");
    box.innerHTML = `<h2>Dashboard layout</h2><p class="muted sm">Choose which cards to show and use arrows to change their order.</p>
      <div id="widgetOptions">${Object.entries(widgetNames).map(([key, title]) => `<div class="kv"><label class="chk sm" style="margin:0"><input type="checkbox" data-widget-check="${key}" ${draftWidgets.includes(key) ? "checked" : ""}>${title}</label>
        <span><button class="ghost sm" data-widget-move="${key}" data-dir="-1" aria-label="Move ${title} up">↑</button><button class="ghost sm" data-widget-move="${key}" data-dir="1" aria-label="Move ${title} down">↓</button></span></div>`).join("")}</div>
      <div class="row end" style="margin-top:10px"><button class="ghost" id="cancelWidgets">Cancel</button><button class="btn primary" id="saveWidgets">Save layout</button></div>`;
  }
  $("#widgetSettings").onclick = () => {
    const box = $("#widgetChooser");
    draftWidgets = [...(S.dashboardWidgets.length ? S.dashboardWidgets : Object.keys(widgetNames))];
    drawWidgetChooser(); box.hidden = !box.hidden;
  };
  $("#widgetChooser").onclick = async e => {
    const check = e.target.closest("[data-widget-check]");
    if (check) {
      if (check.checked && !draftWidgets.includes(check.dataset.widgetCheck)) draftWidgets.push(check.dataset.widgetCheck);
      if (!check.checked) draftWidgets = draftWidgets.filter(key => key !== check.dataset.widgetCheck);
      return;
    }
    const move = e.target.closest("[data-widget-move]");
    if (move) {
      const index = draftWidgets.indexOf(move.dataset.widgetMove), target = index + Number(move.dataset.dir);
      if (index >= 0 && target >= 0 && target < draftWidgets.length) {
        [draftWidgets[index], draftWidgets[target]] = [draftWidgets[target], draftWidgets[index]];
      }
      drawWidgetChooser(); return;
    }
    if (e.target.closest("#cancelWidgets")) { $("#widgetChooser").hidden = true; return; }
    if (e.target.closest("#saveWidgets")) {
      if (!draftWidgets.length) return toast("Keep at least one dashboard card visible", "err");
      try {
        await post("/api/preferences", { widgets: draftWidgets });
        S.dashboardWidgets = [...draftWidgets]; $("#widgetChooser").hidden = true; draw(S.st); toast("Dashboard layout saved", "ok");
      } catch (err) { toast(err.message, "err"); }
    }
  };
  async function loadActivity() {
    if (metricsClosed) return;
    try { activityItems = (await api("/api/activity")).items.slice(0, 8); draw(S.st); }
    catch (e) { if (e.status === 401) location.reload(); else toast(e.message, "err"); }
    if (!metricsClosed) activityTimer = setTimeout(loadActivity, 30000);
  }
  function applyWidgetLayout() {
    const box = $("#ovc");
    if (!box) return;
    const selected = new Set(S.dashboardWidgets.length ? S.dashboardWidgets : Object.keys(widgetNames));
    for (const card of $$(".card[data-widget]", box)) card.hidden = !selected.has(card.dataset.widget);
    const ordered = [...S.dashboardWidgets, ...Object.keys(widgetNames).filter(key => !S.dashboardWidgets.includes(key))];
    for (const key of ordered) {
      const card = $(`[data-widget="${key}"]`, box);
      if (card) box.append(card);
    }
  }
  const graph = (items, key, title, max, unit) => {
    const values = items.map(x => Array.isArray(x[key]) ? x[key][0] : x[key]);
    const valid = values.filter(Number.isFinite);
    if (!valid.length) return "";
    const ceiling = Math.max(max, ...valid);
    const points = values.map((v, i) => Number.isFinite(v) ?
      `${(i / Math.max(1, values.length - 1) * 280).toFixed(1)},${(48 - v / ceiling * 42).toFixed(1)}` : "").filter(Boolean).join(" ");
    return `<div class="metric-graph"><div class="kv"><span>${title}</span><b>${valid[valid.length - 1].toFixed(1)} ${unit}</b></div><svg viewBox="0 0 280 52" role="img" aria-label="${title} history"><polyline points="${points}"/></svg></div>`;
  };
  async function loadMetrics() {
    if (metricsClosed) return;
    try {
      const { items } = await api("/api/metrics");
      const box = $("#metricGraphs");
      if (box) box.innerHTML = items.length ?
        [graph(items, "cpu", "CPU", 100, "%"), graph(items, "ram", "Memory", 1024, "MB"),
         graph(items, "tps", "TPS (1 min)", 20, ""), graph(items, "mspt", "MSPT (median)", 50, "ms"),
         graph(items, "net_in", "Host network in", 100, "KB/s"), graph(items, "net_out", "Host network out", 100, "KB/s")].filter(Boolean).join("") ||
        `<p class="muted sm">Waiting for the first performance sample. Samples are saved once per minute.</p>` :
        `<p class="muted sm">Waiting for the first performance sample. Samples are saved once per minute.</p>`;
    } catch (e) {
      if (e.status === 401) return location.reload();
      const box = $("#metricGraphs");
      if (box) box.textContent = `Unable to load performance history: ${e.message}`;
    }
    if (!metricsClosed) metricTimer = setTimeout(loadMetrics, 60000);
  }
  const bar = (v, max) => `<div class="bar"><i style="width:${Math.min(100, max ? v / max * 100 : 0)}%"></i></div>`;
  const xmx = c => { const m = /^(\d+)([MG])/i.exec(c?.xmx || ""); return m ? +m[1] * (m[2].toUpperCase() === "G" ? 1024 : 1) : 0; };
  function draw(st) {
    if (!st) return;
    const gb = mb => (mb / 1024).toFixed(1) + " GB";
    let n = "";
    if (st.maintenance_mode) n += `<div class="notice"><b>Maintenance mode is on.</b> <span class="muted">${esc(st.maintenance_message)}</span></div>`;
    if (st.health_warnings?.length) n += `<div class="notice"><b>Server health warnings</b><div class="sm">${st.health_warnings.map(w => `<div>${esc(w.message)}</div>`).join("")}</div>`;
    if (st.plugin_update_error) n += `<div class="notice"><b>Plugin update check failed.</b> <span class="muted">${esc(st.plugin_update_error)}</span></div>`;
    if (!st.jar_ok) n += `<div class="notice"><b>No server software yet.</b> <span class="muted">Install Paper, Purpur, Fabric or Vanilla in one click, or upload your own jar in Files.</span><div class="row" style="margin-top:10px"><a class="btn primary" href="#settings" style="text-decoration:none">Install server software</a><a class="btn" href="#files" style="text-decoration:none">Open files</a></div></div>`;
    else if (!st.eula_ok) n += `<div class="notice"><b>The Minecraft EULA isn't accepted yet.</b> <span class="muted">The server can't start until you agree to it.</span><div class="row" style="margin-top:10px"><button class="btn primary" data-a="eula">Review and accept</button></div></div>`;
    if (st.queued) n += `<div class="notice"><b>${st.queued} update${st.queued > 1 ? "s" : ""} queued.</b> <span class="muted">${st.queued > 1 ? "They install" : "It installs"} at the next server ${st.state === "offline" ? "start" : "restart"}.</span></div>`;
    $("#ovn").innerHTML = n;
    const pl = st.players.length ? st.players.map(p => `<span class="chip">${esc(p)}</span>`).join("") : `<span class="muted">Nobody is online.</span>`;
    const addr = `${location.hostname}:${st.server_port}`;
    $("#ovc").innerHTML = `
      <div class="card" data-widget="join_address"><h2>Join address</h2><div class="big mono" style="font-size:20px">${esc(addr)}</div>
        <p class="muted sm" style="margin:6px 0 12px">For players on your home network. Friends outside need a port forward for ${esc(st.server_port)}.</p>
        <button class="btn sm" data-a="copy" data-v="${esc(addr)}">Copy address</button></div>
      <div class="card" data-widget="players"><h2>Players <span class="muted">${st.players.length}/${esc(st.max_players)}</span></h2><div class="chips">${pl}</div></div>
      <div class="card" data-widget="health"><h2>Server health</h2>
        <div class="kv"><span>Status</span><b>${esc(st.state)}</b></div>
        <div class="kv"><span>Uptime</span><b>${st.uptime ? fmtDur(st.uptime) : "–"}</b></div>
        <div class="kv"><span>Minecraft version</span><b>${esc(st.mc_version || "Not detected")}</b></div>
        ${st.startup_diagnostic ? `<p class="muted sm" style="margin-top:10px">${esc(st.startup_diagnostic)}</p>` : ""}</div>
      <div class="card" data-widget="resources"><h2>Resources</h2>
        ${st.has_psutil ? `<div class="kv"><span>Server CPU</span><b>${st.cpu != null ? st.cpu + "%" : "–"}</b></div>${bar(st.cpu || 0, 100)}
        <div class="kv"><span>Server memory</span><b>${st.ram != null ? (st.ram / 1024).toFixed(2) + " GB" : "–"}${S.cfg && xmx(S.cfg) ? ` <span class="muted">(heap limit ${esc(S.cfg.xmx)})</span>` : ""}</b></div>${bar(st.ram || 0, xmx(S.cfg))}
        ${st.heap_used != null ? `<div class="kv"><span>Java heap used</span><b>${(st.heap_used / 1024).toFixed(2)} GB${st.heap_committed != null ? ` <span class="muted">(${(st.heap_committed / 1024).toFixed(2)} GB committed)</span>` : ""}</b></div>${bar(st.heap_used, st.heap_limit)}` : ""}
        <div class="kv"><span>Host PC memory <span class="muted">${esc(st.host_name)}</span></span><b>${gb(st.sys_ram_used)} <span class="muted">of ${gb(st.sys_ram)} (${Math.round(st.sys_ram_used / st.sys_ram * 100)}%)</span></b></div>${bar(st.sys_ram_used, st.sys_ram)}</div>`
        : `<p class="muted sm" style="margin-bottom:10px">Run <span class="mono">pip install psutil</span> on the server PC to see CPU and memory here.</p>`}
        ${st.tps ? `<div class="kv"><span>TPS (1m / 5m / 15m)</span><b>${st.tps.map(v => v.toFixed(1)).join(" / ")}</b></div>` : ""}
        ${st.mspt != null ? `<div class="kv"><span>MSPT median</span><b>${st.mspt.toFixed(1)} ms</b></div>` : ""}
        ${st.net_in != null ? `<div class="kv"><span>Host network in / out</span><b>${st.net_in.toFixed(1)} / ${st.net_out.toFixed(1)} KB/s</b></div>` : ""}
        ${st.disk_total ? `<div class="kv"><span>Disk space left</span><b>${fmtBytes(st.disk_free * 1048576)} <span class="muted">of ${fmtBytes(st.disk_total * 1048576)}</span></b></div>` : ""}</div>
      <div class="card" data-widget="performance"><h2>Performance history</h2><p class="muted sm" style="margin-bottom:8px">Saved every minute; TPS/MSPT appear when reported in server logs. Network values cover the host PC.</p><div id="metricGraphs"><span class="muted sm">Loading…</span></div></div>
      <div class="card" data-widget="automation"><h2>Automation</h2>
        <div class="kv"><span>Next daily restart</span><b>${st.next_restart_at ? `${st.next_restart_at} <span class="muted">in ${fmtDur(st.next_restart_in)}</span>` : `<span class="muted">none scheduled</span>`}</b></div>
        <div class="row" style="margin-top:12px"><a class="btn sm" href="#schedule" style="text-decoration:none">Edit schedule</a></div></div>
      <div class="card" data-widget="updates"><h2>Plugin updates</h2><div class="kv"><span>Updates available</span><b>${esc(st.plugin_update_available || 0)}</b></div>
        <div class="kv"><span>Queued for next restart</span><b>${esc(st.queued || 0)}</b></div>
        <a class="btn sm" href="#plugins" style="text-decoration:none;margin-top:8px">Manage plugins</a></div>
      <div class="card" data-widget="backups"><h2>Backup status</h2><div class="kv"><span>Latest backup</span><b>${st.last_backup ? esc(fmtDate(st.last_backup)) : "No backup yet"}</b></div>
        <div class="kv"><span>State</span><b>${st.backup_running ? "Running" : st.last_backup ? "Ready" : "Not configured"}</b></div>
        <a class="btn sm" href="#backups" style="text-decoration:none;margin-top:8px">Open backups</a></div>
      <div class="card" data-widget="activity"><h2>Recent activity</h2>${activityItems.length ? activityItems.map(item => `<div class="activity-entry"><b>${esc(item.message)}</b><span class="muted sm">${esc(item.actor || "System")} · ${esc(fmtDate(item.time))}</span></div>`).join("") : `<p class="muted sm">No activity recorded yet.</p>`}
        <a class="btn sm" href="${S.role === "owner" ? "#users" : "#security"}" style="text-decoration:none;margin-top:8px">${S.role === "owner" ? "Audit log" : "Security settings"}</a></div>
      <div class="card" data-widget="quick_actions"><h2>Quick actions</h2><div class="row">
        <button class="btn" data-a="cmd" data-v="save-all" ${st.state !== "online" ? "disabled" : ""}>Save world</button>
        <button class="btn" data-a="cmd" data-v="tps" ${st.state !== "online" ? "disabled" : ""}>Refresh TPS/MSPT</button>
        <button class="btn" data-a="backup" ${st.backup_running ? "disabled" : ""}>Back up now</button>
        <a class="btn" href="#console" style="text-decoration:none">Open console</a></div></div>`;
    applyWidgetLayout();
  }
  el.onclick = async e => {
    const b = e.target.closest("[data-a]"); if (!b) return;
    try {
      if (b.dataset.a === "eula") { await eulaFlow(); }
      if (b.dataset.a === "copy") { await copyText(b.dataset.v); toast("Address copied", "ok"); }
      if (b.dataset.a === "cmd") { await post("/api/command", { command: b.dataset.v }); toast("Sent: " + b.dataset.v, "ok"); }
      if (b.dataset.a === "backup") { await post("/api/backups/create"); fastPoll(); }
    } catch (err) { toast(err.message, "err"); }
  };
  draw(S.st);
  loadMetrics();
  loadActivity();
  return { onStatus: draw, destroy() { metricsClosed = true; clearTimeout(metricTimer); clearTimeout(activityTimer); } };
};

/* ---------- console ---------- */
VIEWS.console = el => {
  el.innerHTML = `<div class="page-h"><h1>Console</h1><div class="row"><label class="chk" style="margin:0"><input type="checkbox" id="follow" checked> Follow new output</label><a class="btn sm" href="/api/console/download">Download logs</a></div></div>
    <div class="row" style="margin-bottom:10px"><input id="logSearch" type="text" placeholder="Search console" aria-label="Search console" style="max-width:320px"><select id="logFilter" aria-label="Filter console" style="max-width:180px"><option value="">All log lines</option><option value="warn">Warnings</option><option value="err">Errors</option><option value="cmd">Commands</option><option value="join">Player activity</option></select></div>
    <div class="console-wrap"><div class="log" id="log" tabindex="0"></div>
    <form class="cmdline" id="cf"><span>&gt;</span><input id="cmd" type="text" placeholder="Type a command, for example: say hello" autocomplete="off" spellcheck="false"></form></div>
    <div class="quick">${["list", "save-all", "whitelist reload", "tps"].map(c => `<button class="ghost sm mono" data-c="${c}">${c}</button>`).join("")}</div>`;
  const log = $("#log"), cmd = $("#cmd"), follow = $("#follow"), search = $("#logSearch"), filter = $("#logFilter");
  let seq = 0, timer, hist = JSON.parse(sessionStorage.getItem("hist") || "[]"), hi = hist.length, dead = false, logLines = [];
  const cls = l => /^\[panel\]/.test(l) ? "pan" : /^> /.test(l) ? "cmd" : /\/ERROR\]|Exception|^\s+at [\w.$]+\(|\bSEVERE\b/.test(l) ? "err" : /\/WARN\]|\bWARNING\b/.test(l) ? "warn" : /joined the game/.test(l) ? "join" : "";
  function renderLog(scroll) {
    const query = search.value.toLowerCase(), category = filter.value;
    const frag = document.createDocumentFragment();
    for (const item of logLines) {
      if (query && !item.line.toLowerCase().includes(query)) continue;
      if (category && item.kind !== category && !(category === "warn" && item.kind === "err")) continue;
      const div = document.createElement("div"); div.className = "l " + item.kind; div.textContent = item.line || " "; frag.append(div);
    }
    log.replaceChildren(frag);
    if (scroll) log.scrollTop = log.scrollHeight;
  }
  search.oninput = () => renderLog(follow.checked);
  filter.onchange = () => renderLog(follow.checked);
  async function tick() {
    if (dead) return;
    try {
      const d = await api("/api/console?since=" + seq);
      if (d.seq < seq) logLines = [];
      seq = d.seq;
      if (d.lines.length) {
        logLines.push(...d.lines.map(line => ({ line, kind: cls(line) })));
        if (logLines.length > 2000) logLines.splice(0, logLines.length - 2000);
        renderLog(follow.checked);
      }
    } catch (e) { if (e.status === 401) return location.reload(); }
    timer = setTimeout(tick, 1000);
  }
  log.onscroll = () => { follow.checked = log.scrollHeight - log.scrollTop - log.clientHeight < 40; };
  async function send(c) {
    if (!c) return;
    try { await post("/api/command", { command: c }); hist.push(c); hist = hist.slice(-50); hi = hist.length; sessionStorage.setItem("hist", JSON.stringify(hist)); clearTimeout(timer); tick(); }
    catch (e) { toast(e.message, "err"); }
  }
  $("#cf").onsubmit = e => { e.preventDefault(); const c = cmd.value.trim(); cmd.value = ""; send(c); };
  cmd.onkeydown = e => {
    if (e.key === "ArrowUp" && hi > 0) { cmd.value = hist[--hi]; e.preventDefault(); }
    if (e.key === "ArrowDown") { hi = Math.min(hi + 1, hist.length); cmd.value = hist[hi] || ""; e.preventDefault(); }
  };
  el.querySelector(".quick").onclick = e => { const b = e.target.closest("[data-c]"); if (b) send(b.dataset.c); };
  tick(); cmd.focus();
  return { destroy() { dead = true; clearTimeout(timer); } };
};

/* ---------- files ---------- */
const FOLDER = '<svg width="16" height="16" viewBox="0 0 24 24" fill="var(--accent)" style="vertical-align:-3px;margin-right:9px"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>';
const FILEI = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--muted)" stroke-width="2" stroke-linejoin="round" style="vertical-align:-3px;margin-right:9px"><path d="M6 3h8l4 4v14H6z"/></svg>';
const BIN = /\.(jar|zip|gz|7z|rar|png|jpe?g|gif|webp|ico|dat|dat_old|mca|mcc|nbt|class|exe|dll|so|db|sqlite|ogg|mp3|mp4|ttf|otf|bin|lock|part|uploading)$/i;

VIEWS.files = el => {
  let path = S.filesPath, items = [], sel = new Set(), searching = false, searchMore = false;
  el.innerHTML = `<div class="page-h"><div class="crumbs" id="crumbs"></div><div class="row">
      <button class="btn primary" id="upF">Upload files</button><button class="btn" id="upD">Upload folder</button><button class="btn" id="nf">New file</button><button class="btn" id="nd">New folder</button><button class="ghost" id="rf">Refresh</button></div></div>
    <div class="row" style="margin-bottom:14px"><button class="ghost sm" data-shortcut="plugins">Plugins</button><button class="ghost sm" data-shortcut="mods">Mods</button><button class="ghost sm" data-shortcut="world">World</button><button class="ghost sm" data-shortcut="config">Config</button>
      <input id="fileSearch" type="text" placeholder="Search files and folders by name" style="max-width:320px"><button class="btn" data-search>Search</button><button class="ghost" data-clear-search>Clear</button></div>
    <div class="card flat drop" id="drop"><div class="selbar" id="selbar" hidden></div><div id="list"></div></div>
    <input type="file" id="fi" multiple hidden><input type="file" id="fd" webkitdirectory hidden>`;
  async function load(p = path) {
    try { const d = await api("/api/files/list?path=" + enc(p)); path = d.path; S.filesPath = path; searching = false; searchMore = false; $("#fileSearch").value = ""; items = d.items.map(i => ({ ...i, path: join(path, i.name) })); sel.clear(); draw(); }
    catch (e) { toast(e.message, "err"); if (p) load(""); }
  }
  async function searchFiles() {
    const query = $("#fileSearch").value.trim();
    if (!query) return load(path);
    try {
      const d = await api("/api/files/search?q=" + enc(query) + "&path=" + enc(path));
      searching = true; searchMore = d.more; items = d.items; sel.clear(); draw();
    } catch (e) { toast(e.message, "err"); }
  }
  const refreshView = () => searching ? searchFiles() : load(path);
  function draw() {
    const parts = path.split("/").filter(Boolean);
    $("#crumbs").innerHTML = `<a data-go="">server</a>` + parts.map((p, i) => `<i>/</i><a data-go="${esc(parts.slice(0, i + 1).join("/"))}">${esc(p)}</a>`).join("") + (searching ? `<i>/</i><span>Search results</span>` : "");
    const rows = items.map(i => {
      const p = i.path, isZip = /\.zip$/i.test(i.name);
      return `<tr data-p="${esc(p)}" class="${sel.has(p) ? "sel" : ""}"><td style="width:34px"><input type="checkbox" class="ck" ${sel.has(p) ? "checked" : ""} aria-label="Select ${esc(i.name)}"></td>
        <td class="n"><a data-a="open">${i.dir ? FOLDER : FILEI}${esc(searching ? p : i.name)}${i.is_link ? ` <span class="tag">link</span>` : ""}</a></td><td class="num">${i.dir ? "" : fmtBytes(i.size)}</td><td class="num">${fmtDate(i.mtime)}</td>
        <td class="act">${!i.dir && !BIN.test(i.name) ? `<button class="ghost sm" data-a="edit">Edit</button>` : ""}${isZip ? `<button class="ghost sm" data-a="unzip">Extract</button>` : ""}<button class="ghost sm" data-a="dl">Download</button><button class="ghost sm" data-a="rename">Rename</button><button class="ghost sm" data-a="del">Delete</button></td></tr>`;
    }).join("");
    $("#list").innerHTML = items.length ? `<table><thead><tr><th><input type="checkbox" id="all" aria-label="Select all"></th><th>Name</th><th class="num">Size</th><th class="num">Modified</th><th></th></tr></thead><tbody>${rows}</tbody></table>${searchMore ? `<p class="muted sm" style="padding:10px">Showing the first 500 matches; narrow the search to see more.</p>` : ""}`
      : `<div class="empty">${searching ? "No matching files or folders." : "This folder is empty. Drop files here or use Upload."}</div>`;
    if ($("#all")) $("#all").checked = sel.size === items.length && items.length > 0;
    const sb = $("#selbar"); sb.hidden = !sel.size;
    sb.innerHTML = `<b>${sel.size} selected</b><button class="btn sm" data-s="download">Download ZIP</button><button class="btn sm" data-s="zip">Create ZIP</button><button class="btn sm" data-s="move">Move</button><button class="btn sm" data-s="copy">Copy</button><button class="btn sm danger-ghost" data-s="del">Delete</button><button class="ghost sm" data-s="clear">Clear</button>`;
  }
  const selPaths = () => [...sel];
  async function del(paths) {
    if (!await dialog({ title: `Delete ${paths.length === 1 ? "“" + paths[0] + "”" : paths.length + " items"}?`, text: "This can't be undone.", ok: "Delete", danger: true })) return;
    try { await post("/api/files/delete", { paths }); } catch (e) { toast(e.message, "err"); }
    refreshView();
  }
  el.onclick = async e => {
    const g = e.target.closest("[data-go]"); if (g) return load(g.dataset.go);
    const shortcut = e.target.closest("[data-shortcut]");
    if (shortcut) return load(shortcut.dataset.shortcut);
    if (e.target.closest("[data-search]")) return searchFiles();
    if (e.target.closest("[data-clear-search]")) return load(path);
    const s = e.target.closest("[data-s]");
    if (s) {
      const k = s.dataset.s;
      try {
        if (k === "clear") { sel.clear(); draw(); }
        if (k === "del") del(selPaths());
        if (k === "download") location.href = "/api/files/download-zip?paths=" + enc(JSON.stringify(selPaths()));
        if (k === "zip") { const n = await dialog({ title: "Create zip", text: "Name of the zip file:", input: "", value: "archive.zip", ok: "Create zip" }); if (n) { await post("/api/files/zip", { paths: selPaths(), name: n }); fastPoll(); refreshView(); } }
        if (k === "move" || k === "copy") { const d = await dialog({ title: (k === "move" ? "Move" : "Copy") + " to folder", text: "Folder path inside the server folder (leave empty for the main folder):", input: "", value: path, ok: k === "move" ? "Move" : "Copy" }); if (d !== false) { await post("/api/files/transfer", { paths: selPaths(), dest: d, op: k }); refreshView(); } }
      } catch (err) { toast(err.message, "err"); }
      return;
    }
    const tr = e.target.closest("tr[data-p]"); if (!tr) return;
    const p = tr.dataset.p, it = items.find(i => i.path === p), name = it.name;
    if (e.target.classList.contains("ck")) { e.target.checked ? sel.add(p) : sel.delete(p); return draw(); }
    const b = e.target.closest("[data-a]"); if (!b) return;
    const a = b.dataset.a;
    try {
      if (a === "open") { if (it.dir) load(p); else if (BIN.test(name)) location.href = "/api/files/download?path=" + enc(p); else editor(p); }
      if (a === "edit") editor(p);
      if (a === "dl") location.href = "/api/files/download?path=" + enc(p);
      if (a === "del") del([p]);
      if (a === "unzip") {
        let result = await post("/api/files/unzip", { path: p });
        if (result.confirm_overwrite) {
          const names = result.conflicts.join(", ") + (result.more ? " and more" : "");
          if (!await dialog({ title: "Replace extracted files?", text: `${esc(names)} already exist.`, ok: "Replace", danger: true })) return;
          result = await post("/api/files/unzip", { path: p, overwrite: true });
        }
        if (result.ok) { fastPoll(); toast("Extraction started", "ok"); }
      }
      if (a === "rename") { const n = await dialog({ title: "Rename", input: "", value: name, ok: "Rename" }); if (n && n !== name) { await post("/api/files/rename", { path: p, name: n }); refreshView(); } }
    } catch (err) { toast(err.message, "err"); }
  };
  el.onchange = e => { if (e.target.id === "all") { sel = e.target.checked ? new Set(items.map(i => i.path)) : new Set(); draw(); } };
  $("#fileSearch").onkeydown = e => { if (e.key === "Enter") searchFiles(); };

  async function editor(p) {
    let d;
    try { d = await api("/api/files/read?path=" + enc(p)); } catch (e) { return toast(e.message, "err"); }
    const m = $("#modal"), ext = "." + p.split(".").pop().toLowerCase();
    const validateable = [".json", ".yml", ".yaml", ".properties"].includes(ext);
    m.innerHTML = `<div class="ov"><div class="dlg wide"><div class="row" style="margin-bottom:12px"><h2 class="grow mono" style="margin:0;font-size:14px;overflow:hidden;text-overflow:ellipsis">${esc(p)}</h2><span class="muted sm" id="dirty"></span><button class="btn" id="edHistory">History</button>${validateable ? `<button class="btn" id="edValidate">Validate</button>` : ""}<button class="btn" id="edX">Close</button><button class="btn primary" id="edS">Save</button></div>
      <div id="fileEditor" class="config-editor"><pre id="fileHighlight" aria-hidden="true"></pre><textarea class="editor" id="ed" spellcheck="false" wrap="off" aria-label="File contents"></textarea></div>
      <div id="fileHistoryView" hidden style="flex:1;min-height:0;overflow:auto"></div></div></div>`;
    const ta = $("#ed"), highlight = $("#fileHighlight"); ta.value = d.content; let orig = d.content;
    const dirty = () => ta.value !== orig;
    const paint = () => { highlight.innerHTML = configHighlight(ta.value, ext) + "\n"; highlight.scrollTop = ta.scrollTop; highlight.scrollLeft = ta.scrollLeft; };
    ta.oninput = () => { paint(); $("#dirty").textContent = dirty() ? "Unsaved changes" : ""; };
    ta.onscroll = paint; paint();
    const save = async () => {
      try {
        const result = await post("/api/files/write", { path: p, content: ta.value, encoding: d.encoding, crlf: d.crlf, mtime: d.mtime });
        orig = ta.value; d.mtime = result.mtime; ta.oninput(); toast("Saved with a history snapshot", "ok");
      } catch (e) { $("#dirty").textContent = e.message; toast(e.message, "err"); }
    };
    const close = async () => { if (dirty() && !await dialog({ title: "Discard your changes?", text: "You have unsaved edits.", ok: "Discard", danger: true })) return; m.innerHTML = ""; document.removeEventListener("keydown", keys, true); refreshView(); };
    const historyView = $("#fileHistoryView");
    const showHistory = async () => {
      try {
        const result = await api("/api/files/history?path=" + enc(p));
        $("#fileEditor").hidden = true; historyView.hidden = false;
        historyView.innerHTML = `<h2 style="margin-bottom:12px">Previous versions</h2>${result.items.map(item => `<div class="kv"><span>${esc(fmtDate(item.created))} · ${esc(fmtBytes(item.size))}</span><button class="btn sm" data-file-compare="${esc(item.id)}">Compare with current</button></div>`).join("") || `<p class="muted">No saved versions yet. The panel saves the previous text file before each edit.</p>`}
          <div class="acts"><button class="btn" id="historyBack">Back to editor</button></div>`;
        $("#historyBack").onclick = () => { historyView.hidden = true; $("#fileEditor").hidden = false; };
        $$("[data-file-compare]", historyView).forEach(button => button.onclick = async () => {
          try {
            const comparison = await api("/api/files/compare?path=" + enc(p) + "&id=" + enc(button.dataset.fileCompare));
            historyView.innerHTML = `<div class="row" style="margin-bottom:12px"><h2 class="grow">Compare saved version with current</h2><button class="btn" id="compareBack">Back to history</button></div>
              <div class="grid2"><label class="f"><span>Saved version</span><textarea id="fileBefore" class="editor" readonly spellcheck="false"></textarea></label>
              <label class="f"><span>Current file</span><textarea id="fileCurrent" class="editor" readonly spellcheck="false"></textarea></label></div>`;
            $("#fileBefore").value = comparison.before; $("#fileCurrent").value = comparison.current;
            $("#compareBack").onclick = showHistory;
          } catch (err) { toast(err.message, "err"); }
        });
      } catch (err) { toast(err.message, "err"); }
    };
    $("#edHistory").onclick = showHistory;
    if (validateable) $("#edValidate").onclick = async () => {
      try { await post("/api/files/validate", { path: p, content: ta.value }); $("#dirty").textContent = "Valid configuration"; toast("Configuration is valid", "ok"); }
      catch (err) { $("#dirty").textContent = err.message; toast(err.message, "err"); }
    };
    const keys = e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); } };
    document.addEventListener("keydown", keys, true);
    ta.onkeydown = e => { if (e.key === "Tab") { e.preventDefault(); ta.setRangeText("  ", ta.selectionStart, ta.selectionEnd, "end"); ta.oninput(); } };
    $("#edS").onclick = save; $("#edX").onclick = close;
    $(".ov", m).onmousedown = e => { if (e.target.classList.contains("ov")) close(); };
    ta.focus(); ta.setSelectionRange(0, 0);
  }

  async function uploadAll(list) {
    if (!list.length) return;
    const dir = path;
    let currentItems;
    try { currentItems = (await api("/api/files/list?path=" + enc(dir))).items; }
    catch (e) { toast(e.message, "err"); return; }
    const exist = new Set(currentItems.map(i => i.name));
    const clash = new Set(list.map(x => x.name.split("/")[0]).filter(n => exist.has(n)));
    if (clash.size && !await dialog({ title: "Replace existing files?", text: `${esc([...clash].slice(0, 3).join(", "))}${clash.size > 3 ? " and more" : ""} already exist${clash.size === 1 ? "s" : ""} and will be overwritten.`, ok: "Replace", danger: true })) return;
    let okN = 0;
    for (const it of list) {
      const type = { plugins: "plugin", mods: "mod" }[dir];
      if (type && /\.jar$/i.test(it.name) && !it.name.includes("/")) { await uploadJar(it.file, type); continue; }
      const u = { name: it.name, progress: 0 }; S.uploads.push(u); renderTasks();
      try { await send(it, dir, u); okN++; } catch (e) { toast(`${it.name}: ${e.message}`, "err"); }
      S.uploads = S.uploads.filter(x => x !== u); renderTasks();
    }
    if (okN) toast(`Uploaded ${okN} file${okN > 1 ? "s" : ""}`, "ok");
    if (S.view === "files") refreshView();
  }
  const send = (it, dir, u) => new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/files/upload?path=${enc(dir)}&name=${enc(it.name)}&overwrite=1`);
    if (S.csrf) x.setRequestHeader("X-CSRF-Token", S.csrf);
    x.upload.onprogress = e => { if (e.lengthComputable) { u.progress = e.loaded / e.total; renderTasks(); } };
    x.onload = () => { if (x.status === 200) res(); else { let m = "Upload failed"; try { m = JSON.parse(x.responseText).error; } catch (e) { /* ignore */ } rej(new Error(m)); } };
    x.onerror = () => rej(new Error("Connection lost"));
    x.send(it.file);
  });
  async function walk(entry, prefix, out) {
    if (entry.isFile) await new Promise(r => entry.file(f => { out.push({ file: f, name: prefix + f.name }); r(); }, r));
    else { const rd = entry.createReader(); let all = []; for (;;) { const b = await new Promise(r => rd.readEntries(r, () => r([]))); if (!b.length) break; all = all.concat(b); } for (const c of all) await walk(c, prefix + entry.name + "/", out); }
  }
  $("#upF").onclick = () => $("#fi").click(); $("#upD").onclick = () => $("#fd").click();
  $("#fi").onchange = e => { uploadAll([...e.target.files].map(f => ({ file: f, name: f.name }))); e.target.value = ""; };
  $("#fd").onchange = e => { uploadAll([...e.target.files].map(f => ({ file: f, name: f.webkitRelativePath || f.name }))); e.target.value = ""; };
  $("#rf").onclick = refreshView;
  $("#nf").onclick = async () => { const n = await dialog({ title: "New file", input: "", value: "", ok: "Create" }); if (n) try { await post("/api/files/newfile", { path, name: n }); await load(); editor(join(path, n)); } catch (e) { toast(e.message, "err"); } };
  $("#nd").onclick = async () => { const n = await dialog({ title: "New folder", input: "", value: "", ok: "Create" }); if (n) try { await post("/api/files/mkdir", { path, name: n }); load(); } catch (e) { toast(e.message, "err"); } };
  const drop = $("#drop");
  drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = e => { if (!drop.contains(e.relatedTarget)) drop.classList.remove("over"); };
  drop.ondrop = async e => {
    e.preventDefault(); drop.classList.remove("over");
    const ents = [...e.dataTransfer.items].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
    const out = []; for (const en of ents) await walk(en, "", out);
    uploadAll(out);
  };
  load();
  return { onJob: refreshView };
};

/* ---------- plugins & mods (Modrinth) ---------- */
const LOADER_OPTS = { plugin: ["paper", "purpur", "spigot", "bukkit", "folia"], mod: ["fabric", "forge", "neoforge", "quilt"], datapack: ["datapack"] };
const TYPE_NAMES = { plugin: "Plugins", mod: "Mods", datapack: "Datapacks" };
VIEWS.plugins = el => {
  const P = { tab: "browse", type: localStorage.getItem("mc.type") || "plugin", loader: localStorage.getItem("mc.loader") || "paper", q: "", ver: (S.st && S.st.mc_version) || "", ignore: false, sort: "relevance", offset: 0, total: 0, hits: [], ids: new Set(), inst: [], dir: "", upd: {}, queued: new Set(), selected: new Set(), bulkBusy: false, filter: "", categoryFilter: "", collection: "", busy: false };
  if (!LOADER_OPTS[P.type].includes(P.loader)) P.loader = LOADER_OPTS[P.type][0];
  const opts = (arr, cur) => arr.map(v => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(TYPE_NAMES[v] || v)}</option>`).join("");
  el.innerHTML = `<div class="page-h"><h1>Plugins &amp; mods</h1></div>
    <div class="tabs"><button data-t="browse">Browse Modrinth</button><button data-t="installed">Installed</button></div><div id="tb"></div><div id="pb"></div>`;
  function toolbar() {
    const b = P.tab === "browse";
    $("#tb").innerHTML = `<div class="filters" style="grid-template-columns:${b ? "2fr 1fr 1fr 1fr 1fr" : "1fr 1fr 1fr auto"}">
      ${b ? `<input type="text" id="fq" placeholder="Search ${TYPE_NAMES[P.type].toLowerCase()}…" value="${esc(P.q)}" aria-label="Search">` : ""}
      <select id="ft" aria-label="Type">${opts(Object.keys(TYPE_NAMES), P.type)}</select>
      <select id="fl" aria-label="Loader">${LOADER_OPTS[P.type].map(l => `<option ${l === P.loader ? "selected" : ""}>${l}</option>`).join("")}</select>
      <input type="text" id="fv" placeholder="Game version" value="${esc(P.ver)}" aria-label="Minecraft version">
      ${b ? `<select id="fs" aria-label="Sort">${["relevance", "downloads", "follows", "newest", "updated"].map(s => `<option ${s === P.sort ? "selected" : ""}>${s}</option>`).join("")}</select>` : `<div class="row">${P.type !== "datapack" ? `<button class="btn primary" id="addJar">Upload jar</button>` : ""}<button class="btn" id="chk">Check for updates</button></div>`}</div>
      ${!b && P.type !== "datapack" ? `<label class="chk sm muted"><input type="checkbox" id="qm"> Queue mode: while the server is running, hold updates until the next restart</label><input type="file" id="jf" accept=".jar" hidden>` : ""}
      ${!b ? `<input type="text" id="pluginSearch" placeholder="Filter installed ${TYPE_NAMES[P.type].toLowerCase()}…" value="${esc(P.filter)}" aria-label="Filter installed plugins">` : ""}
      ${b ? `<label class="chk sm muted"><input type="checkbox" id="fi" ${P.ignore ? "checked" : ""}> Install the newest version even if it isn't marked for this Minecraft version</label>` : ""}`;
  }
  const hit = h => {
    const done = P.ids.has(h.project_id);
    return `<div class="hit">${h.icon_url ? `<img src="${esc(h.icon_url)}" alt="" loading="lazy">` : `<div class="ph"></div>`}
      <div class="grow"><h3>${esc(h.title)} <span class="muted sm">by ${esc(h.author)} · ${compact(h.downloads)} downloads</span></h3><p>${esc(h.description)}</p></div>
      <button class="btn ${done ? "" : "primary"} sm" data-i="${esc(h.project_id)}" data-title="${esc(h.title)}">${done ? "Reinstall" : "Install"}</button></div>`;
  };
  async function browse(more) {
    if (P.busy) return; P.busy = true;
    if (!more) { P.offset = 0; $("#pb").innerHTML = `<div class="card"><p class="muted">Searching…</p></div>`; }
    try {
      const qs = `type=${P.type}&loader=${P.loader}&version=${enc(P.ver)}&sort=${P.sort}&offset=${P.offset}&q=${enc(P.q)}`;
      const [r, i] = await Promise.all([api("/api/mr/search?" + qs), api("/api/mr/installed?type=" + P.type)]);
      P.ids = new Set(i.items.map(x => x.project_id).filter(Boolean));
      P.hits = more ? P.hits.concat(r.hits) : r.hits; P.total = r.total; P.offset = P.hits.length;
      $("#pb").innerHTML = P.hits.length ? `<div class="card flat">${P.hits.map(hit).join("")}${P.offset < P.total ? `<div class="row end" style="padding:12px 16px"><button class="btn" id="more">Show more</button></div>` : ""}</div>`
        : `<div class="card empty">Nothing found. Try a different search, or clear the game version filter.</div>`;
    } catch (e) { $("#pb").innerHTML = `<div class="card"><p style="color:var(--bad)">${esc(e.message)}</p></div>`; }
    P.busy = false;
  }
  async function installed() {
    try {
      const [r, q, cfg, history, management, pluginHistory] = await Promise.all([api("/api/mr/installed?type=" + P.type), api("/api/queue"), api("/api/settings"), api("/api/mr/history?type=" + P.type), api("/api/mr/management"), api("/api/mr/plugin-history")]); P.inst = r.items; P.dir = r.dir; P.management = management;
      if ($("#qm")) $("#qm").checked = cfg.queue_mode;
      const waiting = q.items.filter(x => x.type === P.type);
      P.queued = new Set(waiting.flatMap(x => x.replaces.map(n => n.replace(/\.disabled$/, ""))));
      P.autoExcluded = new Set(cfg.plugin_update_exclusions || []);
      P.selected = new Set([...P.selected].filter(n => r.items.some(f => f.name === n)));
      const queueCard = waiting.length ? `<div class="card flat" style="margin-bottom:16px"><table><thead><tr><th>Queued for the next restart</th><th>Replaces</th><th></th></tr></thead><tbody>${waiting.map(x => `<tr><td class="n mono sm">${esc(x.name)}</td><td class="mono sm muted">${esc(x.replaces.join(", "))}</td><td class="act"><button class="ghost sm" data-cq="${esc(x.id)}">Cancel</button></td></tr>`).join("")}</tbody></table></div>` : "";
      const available = Object.values(P.upd).filter(x => x.update && !x.ignored &&
        !management.ignored_updates.includes(x.project_id || x.file) && !P.queued.has(x.file)).length;
      const categories = [...new Set(r.items.map(x => x.category).filter(Boolean))].sort();
      const selection = P.type !== "datapack" ? `<div class="selbar" style="margin-bottom:12px"><label class="chk sm" style="margin:0"><input type="checkbox" id="selectAll" ${r.items.length && P.selected.size === r.items.length ? "checked" : ""}> Select all</label><span class="muted sm">${P.selected.size} selected</span><button class="btn sm" id="us" ${!P.selected.size || P.bulkBusy ? "disabled" : ""}>Update selected</button>${available ? `<button class="ghost sm" id="ua2" ${P.bulkBusy ? "disabled" : ""}>Update all (${available})</button>` : ""}</div>` : "";
      const collections = P.type === "plugin" ? `<div class="card" style="margin-bottom:16px"><h2>Plugin collections</h2><div class="row">
        <select id="collectionPick" style="max-width:220px"><option value="">Choose collection</option>${Object.keys(management.collections).map(n => `<option ${P.collection === n ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
        <button class="btn sm" id="collectionAdd" ${!P.selected.size || !P.collection ? "disabled" : ""}>Add selected</button>${P.collection ? `<button class="ghost sm" id="collectionRemoveSelected" ${!P.selected.size ? "disabled" : ""}>Remove selected</button>` : ""}<button class="ghost sm" id="collectionCreate">New collection</button>
        ${P.collection ? `<button class="ghost sm" id="collectionRemove">Delete collection</button>` : ""}
        <span class="muted sm">${P.collection ? `${(management.collections[P.collection] || []).length} plugins in collection` : ""}</span></div></div>` : "";
      const automatic = P.type === "plugin" ? `<div class="card" style="margin-bottom:16px"><h2>Automatic plugin updates</h2>
        <label class="chk"><input type="checkbox" id="autoCheck" ${cfg.plugin_auto_check ? "checked" : ""}> Check automatically</label>
        <div class="grid2"><label class="f"><span>Check interval (minutes)</span><select id="autoInterval">${[15, 30, 60, 120, 360, 720, 1440].map(n => `<option value="${n}" ${n === cfg.plugin_update_interval ? "selected" : ""}>${n === 60 ? "1 hour" : n < 60 ? `${n} minutes` : `${n / 60} hours`}</option>`).join("")}</select></label>
        <label class="f"><span>Plugin loader</span><select id="autoLoader">${LOADER_OPTS.plugin.map(l => `<option ${l === cfg.plugin_update_loader ? "selected" : ""}>${l}</option>`).join("")}</select></label></div>
        <label class="chk"><input type="checkbox" id="autoQueue" ${cfg.plugin_auto_queue ? "checked" : ""}> Queue available updates automatically (updates install at the next start/restart)</label>
        <label class="chk"><input type="checkbox" id="pluginBackup" ${cfg.plugin_backup_before_update ? "checked" : ""}> Back up plugin jars and config before updating</label>
        <p class="muted sm">Last check: ${cfg.plugin_update_last_check ? fmtDate(cfg.plugin_update_last_check) : "not yet"} · ${cfg.plugin_update_available || 0} update${cfg.plugin_update_available === 1 ? "" : "s"} available${cfg.plugin_update_error ? ` · <span style="color:var(--bad)">${esc(cfg.plugin_update_error)}</span>` : ""}</p></div>` : "";
      const historyCard = history.items.length ? `<div class="card" style="margin-top:16px"><h2>Update history</h2>${history.items.map(x => `<div class="kv"><span><b>${esc(x.title)}</b> <span class="muted">${esc(x.old_version || "unknown")} → ${esc(x.new_version || "unknown")}</span><div class="muted sm">${fmtDate(x.created)}</div></span><button class="ghost sm" data-rollback="${esc(x.id)}" ${x.rollback_available ? "" : "disabled"}>Roll back</button></div>`).join("")}</div>` : "";
      const historyEvents = pluginHistory.items.map(x => `<div class="kv"><span><b>${esc(x.title)}</b> <span class="tag">${esc(x.event)}</span><div class="muted sm">${esc(x.name)} ${x.old_version || x.new_version ? `· ${esc(x.old_version || "new")} → ${esc(x.new_version || "removed")}` : ""}</div></span><span class="muted sm">${fmtDate(x.created)}</span></div>`).join("");
      const eventCard = P.type === "plugin" && historyEvents ? `<div class="card" style="margin-top:16px"><h2>Installation and removal history</h2>${historyEvents}</div>` : "";
      $("#pb").innerHTML = `${collections}${automatic}${queueCard}${selection}<div class="row" style="margin:0 0 10px"><select id="categoryFilter" style="max-width:220px"><option value="">All categories</option>${categories.map(n => `<option ${P.categoryFilter === n ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></div><div class="card flat">${r.items.length ? `<table><thead><tr>${P.type !== "datapack" ? `<th></th>` : ""}<th>Name</th><th class="num">Size</th><th>Status</th>${P.type === "plugin" ? `<th>Category</th><th>Automatic</th>` : ""}<th class="num">Enabled</th><th></th></tr></thead><tbody>${r.items.map(f => {
        const u = P.upd[f.name.replace(/\.disabled$/, "")];
        const excludeKey = f.project_id || f.name;
        const ignored = u?.ignored || P.management.ignored_updates.includes(excludeKey);
        const st = `${f.missing_dependencies?.length ? `<span class="tag off" title="Missing: ${esc(f.missing_dependencies.join(", "))}">Missing dependencies</span> ` : ""}${P.type === "plugin" && f.game_versions?.length && S.st?.mc_version && !f.game_versions.includes(S.st.mc_version) ? `<span class="tag off">Potential incompatibility</span> ` : ""}${f.queued ? `<span class="tag ok">Update queued</span>` : !u ? "" : !u.known ? `<span class="tag">Not on Modrinth</span>` : ignored ? `<span class="tag">Update ignored</span> <button class="ghost sm" data-ignore="${esc(excludeKey)}">Unignore</button>` : u.update ? `<span class="tag ok">${esc(u.current)} → ${esc(u.latest)}</span> <button class="btn sm primary" data-u="${esc(f.name)}" data-v="${esc(u.version_id)}" data-title="${esc(u.title)}" ${P.bulkBusy ? "disabled" : ""}>Update</button><button class="ghost sm" data-ignore="${esc(excludeKey)}">Ignore</button>` : `<span class="tag">Up to date</span>`}`;
        const collectionMatches = !P.collection || (management.collections[P.collection] || []).includes(f.project_id || f.name);
        const categoryMatches = !P.categoryFilter || f.category === P.categoryFilter;
        const searchMatches = !P.filter || `${f.title || ""} ${f.name} ${f.author || ""}`.toLowerCase().includes(P.filter.toLowerCase());
        return `<tr data-plugin-row="${esc(f.name)}" data-category="${esc(f.category || "")}" ${collectionMatches && categoryMatches && searchMatches ? "" : "hidden"}>${P.type !== "datapack" ? `<td><input type="checkbox" data-select="${esc(f.name)}" ${P.selected.has(f.name) ? "checked" : ""} aria-label="Select ${esc(f.title || f.name)}"></td>` : ""}<td class="n"><div>${P.type === "plugin" ? `<button class="ghost sm" data-detail="${esc(f.name)}">${esc(f.title || f.name)}</button>` : esc(f.title || f.name)} ${f.version ? `<span class="muted sm">${esc(f.version)}</span>` : ""}</div>${f.title ? `<div class="muted sm mono">${esc(f.name)}</div>` : ""}</td><td class="num">${fmtBytes(f.size)}</td><td>${st}</td>${P.type === "plugin" ? `<td><input type="text" class="category-input" data-category="${esc(excludeKey)}" value="${esc(f.category || "")}" placeholder="Category" aria-label="Category for ${esc(f.title || f.name)}"></td><td><label class="chk sm" style="margin:0"><input type="checkbox" data-exclude="${esc(excludeKey)}" ${P.autoExcluded.has(excludeKey) ? "checked" : ""} aria-label="Ignore automatic updates for ${esc(f.title || f.name)}"> Ignore</label></td>` : ""}
        <td class="num"><label class="sw"><input type="checkbox" data-tg="${esc(f.name)}" ${f.enabled ? "checked" : ""} aria-label="Enabled"><i></i></label></td><td class="act">${P.type !== "datapack" ? `<button class="ghost sm" data-rp="${esc(f.name)}">Replace jar</button>` : ""}<button class="ghost sm" data-rm="${esc(f.name)}">Remove</button></td></tr>`;
      }).join("")}</tbody></table>` : `<div class="empty">Nothing installed in <span class="mono">${esc(P.dir)}</span> yet. Browse Modrinth to add some.</div>`}</div>${historyCard}${eventCard}
      <p class="muted sm" style="margin-top:12px">Changes take effect after the next server restart.</p>`;
    } catch (e) { $("#pb").innerHTML = `<div class="card"><p style="color:var(--bad)">${esc(e.message)}</p></div>`; }
  }
  async function showPluginDetails(name) {
    try {
      const d = await api("/api/mr/details?name=" + enc(name));
      const missing = d.missing_dependencies.map(x => `<li>${esc(x.project_id)}</li>`).join("");
      const errorList = d.errors.map(x => `<li class="mono sm">${esc(x)}</li>`).join("");
      const infoWarnings = d.info_errors.map(esc).join("; ");
      const version = d.latest_version ? `${esc(d.latest_version.version)} ${d.compatible ? `<span class="tag ok">compatible</span>` : `<span class="tag off">potentially incompatible</span>`}` : "Unknown";
      const m = $("#modal");
      m.innerHTML = `<div class="ov"><div class="dlg wide"><div class="row"><h2 class="grow">${esc(d.item.title || d.item.name)}</h2><button class="btn" id="detailClose">Close</button></div>
        <p class="muted sm">${esc(d.author || "Unknown author")}${d.authors.length ? ` · ${d.authors.map(esc).join(", ")}` : ""}</p>
        ${infoWarnings ? `<p class="muted sm" style="margin-top:8px">${infoWarnings}</p>` : ""}
        <p style="margin:12px 0">${esc(d.description || "No description available.")}</p>
        <div class="kv"><span>Installed version</span><b>${esc(d.item.version || "Unknown")}</b></div>
        <div class="kv"><span>Latest version for ${esc(d.game_version || "this server")}</span><b>${version}</b></div>
        <div class="kv"><span>Download source</span><b>${d.modrinth_url ? `<a href="${esc(d.modrinth_url)}" target="_blank" rel="noopener">Modrinth</a>` : "Uploaded jar"}${d.source_url ? ` · <a href="${esc(d.source_url)}" target="_blank" rel="noopener">Project source</a>` : ""}</b></div>
        <div class="kv"><span>Categories</span><b>${esc((d.categories || []).join(", ") || "Uncategorized")}</b></div>
        <div class="kv"><span>Health</span><b><span class="tag ${d.health === "healthy" ? "ok" : "off"}">${esc(d.health)}</span></b></div>
        ${missing ? `<div class="notice" style="margin-top:12px"><b>Missing required dependencies</b><ul>${missing}</ul></div>` : ""}
        ${d.dependencies.length ? `<h3 style="margin-top:14px">Dependencies</h3><ul>${d.dependencies.map(x => `<li>${esc(x.project_id || "Unknown")} — ${x.present ? "installed" : `missing (${esc(x.type)})`}</li>`).join("")}</ul>` : ""}
        ${errorList ? `<h3 style="margin-top:14px">Recent plugin errors / enable failures</h3><ul>${errorList}</ul>` : ""}
        ${d.config_folder ? `<div class="row" style="margin-top:16px"><button class="btn primary" id="pluginConfigs" data-configs="${esc(d.config_folder)}">Open configuration files</button></div>` : `<p class="muted sm" style="margin-top:14px">No plugin configuration folder found yet.</p>`}
      </div></div>`;
      $("#detailClose").onclick = () => { m.innerHTML = ""; };
      if ($("#pluginConfigs")) $("#pluginConfigs").onclick = () => showPluginConfigs(d.config_folder);
      $(".ov", m).onmousedown = e => { if (e.target.classList.contains("ov")) m.innerHTML = ""; };
    } catch (e) { toast(e.message, "err"); }
  }
  async function showPluginConfigs(pluginName) {
    try {
      const d = await api("/api/mr/configs?name=" + enc(pluginName));
      const m = $("#modal");
      m.innerHTML = `<div class="ov"><div class="dlg"><h2>${esc(pluginName)} configuration</h2>${d.items.length ? d.items.map(f => `<div class="kv"><span>${esc(f.name)} <span class="muted sm">${fmtBytes(f.size)}</span></span><button class="btn sm" data-edit-config="${esc(f.name)}">Edit</button></div>`).join("") : `<p class="muted">No YAML or JSON configuration files found.</p>`}<div class="acts"><button class="btn" id="configClose">Close</button></div></div></div>`;
      $("#configClose").onclick = () => { m.innerHTML = ""; };
      $$("[data-edit-config]", m).forEach(button => button.onclick = () => editPluginConfig(pluginName, button.dataset.editConfig));
      $(".ov", m).onmousedown = e => { if (e.target.classList.contains("ov")) m.innerHTML = ""; };
    } catch (e) { toast(e.message, "err"); }
  }
  async function editPluginConfig(pluginName, file) {
    try {
      const d = await api("/api/mr/config?name=" + enc(pluginName) + "&file=" + enc(file));
      const m = $("#modal"), ext = file.toLowerCase().endsWith(".json") ? ".json" : ".yaml";
      m.innerHTML = `<div class="ov"><div class="dlg wide"><div class="row" style="margin-bottom:12px"><h2 class="grow mono">${esc(pluginName)}/${esc(file)}</h2><span id="configStatus" class="muted sm"></span><button class="btn" id="configHistory">History</button><button class="btn" id="configClose">Close</button><button class="btn" id="configValidate">Validate</button><button class="btn primary" id="configSave">Save</button></div>
        <div class="config-editor"><pre id="configHighlight" aria-hidden="true"></pre><textarea class="editor" id="configEditor" spellcheck="false" wrap="off"></textarea></div></div></div>`;
      const editor = $("#configEditor"), highlight = $("#configHighlight");
      editor.value = d.content;
      const paint = () => { highlight.innerHTML = configHighlight(editor.value, ext) + "\n"; highlight.scrollTop = editor.scrollTop; highlight.scrollLeft = editor.scrollLeft; };
      editor.oninput = () => { paint(); $("#configStatus").textContent = "Unsaved changes"; };
      editor.onscroll = paint; paint();
      $("#configValidate").onclick = async () => {
        try { await post("/api/mr/config-validate", { name: pluginName, file, content: editor.value }); $("#configStatus").textContent = "Valid configuration"; toast("Configuration is valid", "ok"); }
        catch (e) { $("#configStatus").textContent = e.message; toast(e.message, "err"); }
      };
      $("#configSave").onclick = async () => {
        try { await post("/api/mr/config", { name: pluginName, file, content: editor.value }); d.content = editor.value; $("#configStatus").textContent = "Saved · previous version backed up"; toast("Configuration saved", "ok"); }
        catch (e) { $("#configStatus").textContent = e.message; toast(e.message, "err"); }
      };
      $("#configHistory").onclick = () => showPluginConfigHistory(pluginName, file);
      $("#configClose").onclick = () => { m.innerHTML = ""; };
      $(".ov", m).onmousedown = e => { if (e.target.classList.contains("ov")) m.innerHTML = ""; };
    } catch (e) { toast(e.message, "err"); }
  }
  async function showPluginConfigHistory(pluginName, file) {
    try {
      const d = await api("/api/mr/config-history?name=" + enc(pluginName) + "&file=" + enc(file));
      const m = $("#modal");
      m.innerHTML = `<div class="ov"><div class="dlg"><h2>Configuration history</h2>${d.items.length ? d.items.map(x => `<div class="kv"><span>${fmtDate(x.created)}</span><button class="btn sm" data-restore="${esc(x.id)}">Restore</button></div>`).join("") : `<p class="muted">No saved versions.</p>`}<div class="acts"><button class="btn" id="configHistoryClose">Close</button></div></div></div>`;
      $("#configHistoryClose").onclick = () => editPluginConfig(pluginName, file);
      $$("[data-restore]", m).forEach(button => button.onclick = async () => {
        if (!await dialog({ title: "Restore this configuration?", text: "The current version will be saved in history first.", ok: "Restore", danger: true })) return;
        try { await post("/api/mr/config-restore", { name: pluginName, file, id: button.dataset.restore }); toast("Configuration restored", "ok"); editPluginConfig(pluginName, file); }
        catch (e) { toast(e.message, "err"); }
      });
    } catch (e) { toast(e.message, "err"); }
  }
  const show = () => { $$(".tabs button", el).forEach(b => b.classList.toggle("on", b.dataset.t === P.tab)); toolbar(); P.tab === "browse" ? browse() : installed(); };
  let deb;
  el.oninput = e => {
    if (e.target.id === "fq") { P.q = e.target.value; clearTimeout(deb); deb = setTimeout(() => browse(), 400); }
    if (e.target.id === "fv") { P.ver = e.target.value.trim(); clearTimeout(deb); deb = setTimeout(() => P.tab === "browse" ? browse() : null, 500); }
    if (e.target.id === "pluginSearch") {
      P.filter = e.target.value;
      $$("#pb tr[data-plugin-row]").forEach(row => row.hidden = !`${row.dataset.pluginRow} ${row.textContent}`.toLowerCase().includes(P.filter.toLowerCase()) ||
        (P.categoryFilter && row.dataset.category !== P.categoryFilter) ||
        (P.collection && !(P.management.collections[P.collection] || []).some(n => n === row.dataset.pluginRow || n === P.inst.find(x => x.name === row.dataset.pluginRow)?.project_id)));
    }
  };
  el.onchange = async e => {
    const id = e.target.id;
    if (id === "qm") { try { await post("/api/settings", { queue_mode: e.target.checked }); } catch (err) { toast(err.message, "err"); } }
    if (e.target.dataset.select) { e.target.checked ? P.selected.add(e.target.dataset.select) : P.selected.delete(e.target.dataset.select); installed(); }
    if (id === "selectAll") { P.selected = e.target.checked ? new Set(P.inst.map(x => x.name)) : new Set(); installed(); }
    if (e.target.dataset.exclude) {
      const key = e.target.dataset.exclude;
      e.target.checked ? P.autoExcluded.add(key) : P.autoExcluded.delete(key);
      try { await post("/api/settings", { plugin_update_exclusions: [...P.autoExcluded] }); }
      catch (err) { toast(err.message, "err"); installed(); }
    }
    if (e.target.id === "categoryFilter") {
      P.categoryFilter = e.target.value;
      $$("#pb tr[data-plugin-row]").forEach(row => row.hidden = (!!P.categoryFilter && row.dataset.category !== P.categoryFilter) ||
        (!!P.filter && !`${row.dataset.pluginRow} ${row.textContent}`.toLowerCase().includes(P.filter.toLowerCase())) ||
        (!!P.collection && !(P.management.collections[P.collection] || []).some(n => n === row.dataset.pluginRow || n === P.inst.find(x => x.name === row.dataset.pluginRow)?.project_id)));
    }
    if (e.target.id === "collectionPick") { P.collection = e.target.value; installed(); }
    if (e.target.dataset.category) {
      try { await post("/api/mr/management", { action: "category", key: e.target.dataset.category, category: e.target.value }); installed(); }
      catch (err) { toast(err.message, "err"); }
    }
    const autoSettings = { autoCheck: "plugin_auto_check", autoInterval: "plugin_update_interval", autoQueue: "plugin_auto_queue", autoLoader: "plugin_update_loader", pluginBackup: "plugin_backup_before_update" };
    if (autoSettings[id]) {
      const value = ["autoCheck", "autoQueue", "pluginBackup"].includes(id) ? e.target.checked : id === "autoInterval" ? +e.target.value : e.target.value;
      try { await post("/api/settings", { [autoSettings[id]]: value }); }
      catch (err) { toast(err.message, "err"); installed(); }
    }
    if (id === "jf") {
      const files = [...e.target.files]; e.target.value = "";
      for (const f of files) await uploadJar(f, P.type, P.replacing);
      P.upd = {}; installed();
    }
    if (id === "ft") { P.type = e.target.value; P.loader = LOADER_OPTS[P.type][0]; P.categoryFilter = P.collection = ""; localStorage.setItem("mc.type", P.type); localStorage.setItem("mc.loader", P.loader); P.upd = {}; show(); }
    if (id === "fl") { P.loader = e.target.value; localStorage.setItem("mc.loader", P.loader); P.upd = {}; P.tab === "browse" ? browse() : installed(); }
    if (id === "fs") { P.sort = e.target.value; browse(); }
    if (id === "fi") P.ignore = e.target.checked;
    if (e.target.dataset.tg) { try { await post("/api/mr/toggle", { type: P.type, name: e.target.dataset.tg }); installed(); } catch (err) { toast(err.message, "err"); installed(); } }
  };
  el.onclick = async e => {
    const t = e.target.closest("[data-t]"); if (t) { P.tab = t.dataset.t; return show(); }
    const b = e.target.closest("button"); if (!b) return;
    try {
      if (b.id === "more") browse(true);
      if (b.dataset.detail) showPluginDetails(b.dataset.detail);
      if (b.id === "collectionCreate") {
        const name = await dialog({ title: "Create plugin collection", text: "Choose a unique collection name.", input: "", ok: "Create" });
        if (name) { await post("/api/mr/management", { action: "collection-create", name }); P.collection = name; installed(); }
      }
      if (b.id === "collectionAdd") {
        if (!P.collection || !P.selected.size) return;
        const names = P.inst.filter(x => P.selected.has(x.name)).map(x => x.project_id || x.name);
        await post("/api/mr/management", { action: "collection-add", collection: P.collection, names });
        toast("Plugins added to collection", "ok"); installed();
      }
      if (b.id === "collectionRemoveSelected") {
        if (!P.collection || !P.selected.size) return;
        const names = P.inst.filter(x => P.selected.has(x.name)).map(x => x.project_id || x.name);
        await post("/api/mr/management", { action: "collection-remove", collection: P.collection, names });
        toast("Plugins removed from collection", "ok"); installed();
      }
      if (b.id === "collectionRemove") {
        if (!P.collection || !await dialog({ title: `Delete ${P.collection}?`, ok: "Delete", danger: true })) return;
        await post("/api/mr/management", { action: "collection-delete", collection: P.collection }); P.collection = ""; installed();
      }
      if (b.dataset.i) {
        const mode = P.ids.has(b.dataset.i) && P.type !== "datapack" ? await updateMode() : "";
        if (mode === null) return;
        b.disabled = true; b.textContent = "Installing…"; await post("/api/mr/install", { project_id: b.dataset.i, title: b.dataset.title, type: P.type, loader: P.loader, version: P.ver, ignore_version: P.ignore, mode }); fastPoll();
      }
      if (b.id === "addJar" || b.dataset.rp) { P.replacing = b.dataset.rp || ""; $("#jf").multiple = !P.replacing; $("#jf").click(); }
      if (b.dataset.cq) { await post("/api/queue/cancel", { id: b.dataset.cq }); installed(); }
      if (b.dataset.ignore) {
        const ignored = !P.management.ignored_updates.includes(b.dataset.ignore);
        await post("/api/mr/management", { action: "ignore-update", key: b.dataset.ignore, ignored });
        toast(ignored ? "Plugin update ignored" : "Plugin update unignored", "ok"); installed();
      }
      if (b.dataset.rollback) {
        const item = await api("/api/mr/history?type=" + P.type);
        const entry = item.items.find(x => x.id === b.dataset.rollback);
        if (!entry || !await dialog({ title: `Roll back ${entry.title}?`, text: `Restore ${entry.old_version || "the previous version"} instead of ${entry.new_version || "the current version"}?`, ok: "Roll back", danger: true })) return;
        const mode = await updateMode();
        const result = await post("/api/mr/rollback", { id: b.dataset.rollback, mode });
        toast(result.queued ? `${entry.title} queued for rollback` : `${entry.title} rolled back`, "ok"); installed();
      }
      if (b.dataset.rm && await dialog({ title: "Remove " + b.dataset.rm + "?", text: "The file is deleted from the server. Its config folder stays.", ok: "Remove", danger: true })) { await post("/api/mr/remove", { type: P.type, name: b.dataset.rm }); installed(); }
      if (b.id === "chk") { b.disabled = true; b.textContent = "Checking…"; const r = await api(`/api/mr/updates?type=${P.type}&loader=${P.loader}&version=${enc(P.ver)}`); P.upd = Object.fromEntries(r.items.map(x => [x.file, x])); const n = r.items.filter(x => x.update && !x.ignored).length; toast(n ? `${n} update${n > 1 ? "s" : ""} available` : "Everything is up to date", n ? "" : "ok"); await installed(); b.disabled = false; b.textContent = "Check for updates"; }
      if (b.id === "ua2" || b.id === "us") {
        if (P.bulkBusy) return;
        const wanted = b.id === "us" ? P.selected : null;
        const items = Object.values(P.upd).filter(x => x.update && !x.ignored &&
          !P.management.ignored_updates.includes(x.project_id || x.file) &&
          !P.queued.has(x.file) && (!wanted || wanted.has(x.file)));
        if (!items.length) return toast("Check for updates first", "err");
        const mode = P.type !== "datapack" ? await updateMode() : "";
        P.bulkBusy = true; installed();
        await post("/api/mr/update-all", { type: P.type, items: items.map(x => ({ file: x.file, version_id: x.version_id, title: x.title })), mode });
        P.selected.clear(); fastPoll(); toast(`Started ${items.length} update${items.length === 1 ? "" : "s"}`, "ok");
      }
      if (b.dataset.u) {
        const mode = P.type !== "datapack" ? await updateMode() : "";
        if (mode === null) return;
        b.disabled = true; b.textContent = "Updating…"; await post("/api/mr/update", { type: P.type, file: b.dataset.u, version_id: b.dataset.v, title: b.dataset.title, mode }); fastPoll();
      }
    } catch (err) { toast(err.message, "err"); if (b.id === "chk") { b.disabled = false; b.textContent = "Check for updates"; } if (b.id === "ua2" || b.id === "us") { P.bulkBusy = false; installed(); } else if (P.tab === "browse") browse(); }
  };
  show();
  return { onJob: j => { if (/^Update \d+ plugins$/.test(j.title)) P.bulkBusy = false; if (P.tab === "installed") { if (/^(Update|Install)/.test(j.title)) P.upd = {}; installed(); } else browse(); } };
};

/* ---------- properties ---------- */
VIEWS.properties = el => {
  el.innerHTML = `<div class="page-h"><h1>Server properties</h1><div class="row"><input type="text" id="pf" placeholder="Filter…" style="width:200px" aria-label="Filter"><button class="btn primary" id="ps">Save changes</button></div></div><div class="card flat" id="pl"></div>
    <p class="muted sm" style="margin-top:12px">Restart the server after saving for changes to apply.</p>`;
  const SEL = { difficulty: ["peaceful", "easy", "normal", "hard"], gamemode: ["survival", "creative", "adventure", "spectator"] };
  let props = [];
  const field = ([k, v]) => {
    const o = SEL[k] || (v === "true" || v === "false" ? ["true", "false"] : null);
    const inp = o ? `<select data-k="${esc(k)}" data-o="${esc(v)}">${o.map(x => `<option ${x === v ? "selected" : ""}>${x}</option>`).join("")}</select>` : `<input type="text" data-k="${esc(k)}" data-o="${esc(v)}" value="${esc(v)}">`;
    return `<tr data-row="${esc(k)}"><td class="mono" style="width:260px">${esc(k)}</td><td>${inp}</td></tr>`;
  };
  api("/api/properties").then(d => {
    if (!d.exists) { $("#pl").innerHTML = `<div class="empty">server.properties doesn't exist yet.<br>Start the server once and it will be created.</div>`; $("#ps").disabled = true; return; }
    props = d.props; $("#pl").innerHTML = `<table><tbody>${props.map(field).join("")}</tbody></table>`;
  }).catch(e => toast(e.message, "err"));
  $("#pf").oninput = e => { const q = e.target.value.toLowerCase(); $$("#pl tr").forEach(r => r.hidden = !r.dataset.row.toLowerCase().includes(q)); };
  $("#ps").onclick = async () => {
    const ch = {}; $$("#pl [data-k]").forEach(i => { if (i.value !== i.dataset.o) ch[i.dataset.k] = i.value; });
    if (!Object.keys(ch).length) return toast("Nothing changed");
    try { await post("/api/properties", { changes: ch }); $$("#pl [data-k]").forEach(i => i.dataset.o = i.value); toast("Saved server.properties", "ok"); } catch (e) { toast(e.message, "err"); }
  };
};

/* ---------- backups ---------- */
VIEWS.backups = el => {
  el.innerHTML = `<div class="page-h"><h1>Backups</h1><div class="row"><select id="backupType" style="width:auto" aria-label="Backup type"><option value="full">Full server</option><option value="world">Worlds only</option><option value="config">Configuration only</option></select><button class="btn primary" id="bn">Back up now</button></div></div>
    <div class="card" id="bt-status" style="margin-bottom:16px" aria-live="polite"></div>
    <div class="card flat" id="bl"></div><div id="backupPreview"></div>
    <p class="muted sm" style="margin-top:12px">New backups are verified ZIP files stored in the panel's <span class="mono">backups</span> folder, next to panel.py; use Verify to check existing archives. Full backups exclude logs, cache, crash reports and the update queue. World and full backups save and briefly pause world writes when the server is running.</p>`;
  const STEPS = ["Copy changes", "Final copy", "Compress", "Verify"];
  const span = s => s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor(s / 60) % 60}m`;
  const COLOR = { success: "var(--ok)", failed: "var(--bad)", running: "var(--warn)" };
  const NAME = { success: "Succeeded", failed: "Failed", running: "Running" };
  const badge = state => `<span class="tag" style="color:${COLOR[state]}">${NAME[state]}</span>`;
  function track(d) {
    const c = d.current, a = d.last_automatic, box = $("#bt-status", el);
    if (!box) return;
    let live = `<p class="muted sm">No backup is running.</p>`;
    if (c && c.state === "running") {
      const pct = Math.round((c.progress || 0) * 100);
      const steps = c.step == null ? "" : `<div class="row" style="margin:8px 0">${STEPS.map((n, i) => `<span class="tag" style="color:${i < c.step ? "var(--ok)" : i === c.step ? "var(--accent)" : "var(--muted)"}">${i < c.step ? "✓" : i === c.step ? "●" : "○"} ${n}</span>`).join("")}</div>`;
      live = `<div class="kv"><span>${esc(c.type)} backup (${esc(c.label)})</span><b>${badge("running")} ${span(Math.max(0, Math.floor(Date.now() / 1000) - c.started))}</b></div>${steps}
        <div class="sm muted">${esc(c.message)} · ${pct}% of this step</div><div class="bar"><i style="width:${pct}%"></i></div>`;
    } else if (c) {
      live = `<div class="kv"><span>Last run (${esc(c.label)})</span><b>${badge(c.state)} ${fmtDate(c.finished)}</b></div>`;
    }
    const last = a ? `${badge(a.state === "running" ? "failed" : a.state)} ${fmtDate(a.finished)} · took ${span(a.finished - a.started)}` : "Not run yet";
    box.innerHTML = `<h2>Backup tracker</h2>${live}
      <div class="kv"><span>Last automatic backup</span><b>${last}</b></div>
      ${a && a.state === "failed" ? `<p class="sm" style="color:var(--bad)">${esc(a.message)}</p>` : ""}
      <div class="kv"><span>Next daily backup</span><b>${d.next_automatic ? fmtDate(d.next_automatic) : "Turned off (see Schedule)"}</b></div>`;
  }
  let wasRunning = false;
  const tracker = setInterval(async () => {
    if (!el.querySelector("#bt-status")) return clearInterval(tracker);
    try {
      const d = await api("/api/backups");
      track(d);
      if (wasRunning && !d.running) load();
      wasRunning = d.running;
    } catch (e) { /* the next tick tries again */ }
  }, 2000);
  async function load() {
    try {
      const d = await api("/api/backups");
      track(d);
      $("#bl").innerHTML = d.items.length ? `<table><thead><tr><th>Backup</th><th>Type</th><th class="num">Size</th><th class="num">Created</th><th></th></tr></thead><tbody>${d.items.map(b => `<tr><td class="n mono">${esc(b.name)}</td><td>${esc(b.type)}</td><td class="num">${fmtBytes(b.size)}</td><td class="num">${fmtDate(b.mtime)}</td><td class="act"><div class="backup-actions"><button class="ghost sm" data-d="${esc(b.name)}">Download</button><button class="ghost sm" data-p="${esc(b.name)}">Preview</button><button class="ghost sm" data-v="${esc(b.name)}">Verify</button><button class="ghost sm" data-r="${esc(b.name)}">Restore</button><button class="ghost sm" data-x="${esc(b.name)}">Delete</button></div></td></tr>`).join("")}</tbody></table>` : `<div class="empty">No backups yet. Press “Back up now”, or turn on scheduled backups in Schedule.</div>`;
    } catch (e) { toast(e.message, "err"); }
  }
  async function showPreview(name, query = "", focusSearch = false) {
    try {
      const d = await api("/api/backups/preview?name=" + enc(name) + "&q=" + enc(query));
      const box = $("#backupPreview"), modal = document.createElement("div");
      modal.id = "backupPreviewModal";
      modal.innerHTML = `<div class="ov"><div class="dlg wide"><h2>Restore preview: ${esc(d.name)}</h2>
        <p class="muted sm">${esc(d.type)} backup · ${d.total} files · ${d.new} new · ${d.replace} replaced${d.type === "full" ? ` · ${d.remove} removed from the current server` : ""} · ${d.verified ? "verified at creation" : "verification not recorded"}</p>
        <p class="muted sm" style="margin:8px 0">A safety backup is created before restoring. Full restore removes files not in the snapshot; partial backups only replace included files.</p>
        <div class="row" style="margin:10px 0"><input id="backupFileSearch" value="${esc(query)}" placeholder="Filter files by path" aria-label="Filter backup files"><button class="btn primary" data-restore-backup="${esc(d.name)}" ${S.st?.state === "offline" ? "" : "disabled"}>${d.type === "full" ? "Restore full snapshot" : `Restore ${esc(d.type)} backup`}</button><button class="btn" data-close-preview>Close</button></div>
        ${S.st?.state !== "offline" ? `<p class="sm" style="color:var(--warn);margin-bottom:8px">Stop the server before restoring. Individual restore is disabled while it is online.</p>` : ""}
        <div class="backup-file-list">${d.items.length ? `<table><thead><tr><th>File path</th><th>Status</th><th class="num">Size</th><th></th></tr></thead><tbody>${d.items.map(item => `<tr><td class="n mono">${esc(item.path)}</td><td><span class="tag">${esc(item.state)}</span></td><td class="num">${fmtBytes(item.size)}</td><td class="act"><button class="ghost sm" data-restore-file="${esc(item.path)}" ${S.st?.state === "offline" ? "" : "disabled"}>Restore file</button></td></tr>`).join("")}</tbody></table>` : `<div class="empty">No files match this filter.</div>`}</div>
        ${d.more ? `<p class="muted sm" style="margin-top:8px">Showing the first 300 matching files. Refine the search to find other paths.</p>` : ""}</div></div>`;
      box.replaceChildren(modal);
      const search = $("#backupFileSearch", modal);
      if (focusSearch) { search.focus(); search.setSelectionRange(query.length, query.length); }
      let timer;
      search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => showPreview(name, search.value, true), 250); };
      modal.onclick = async e => {
        const button = e.target.closest("button"); if (!button) return;
        if (button.hasAttribute("data-close-preview")) { clearTimeout(timer); box.replaceChildren(); }
        if (button.dataset.restoreBackup && await dialog({ title: "Restore this backup?", text: `${d.type} restore: ${d.new} new, ${d.replace} replaced${d.type === "full" ? `, ${d.remove} removed` : ""}. A safety backup is created first. Stop the server before restoring.`, ok: "Restore", danger: true })) {
          try { await post("/api/backups/restore", { name: d.name }); fastPoll(); toast("Restore started"); box.replaceChildren(); }
          catch (err) { toast(err.message, "err"); }
        }
        if (button.dataset.restoreFile && await dialog({ title: "Restore this file?", text: `${button.dataset.restoreFile} will be restored from the snapshot, replacing it if it already exists. A safety backup is created first. The server must be stopped.`, ok: "Restore file", danger: true })) {
          try { await post("/api/backups/restore-file", { name: d.name, path: button.dataset.restoreFile }); fastPoll(); toast("File restore started"); box.replaceChildren(); }
          catch (err) { toast(err.message, "err"); }
        }
      };
    } catch (e) { toast(e.message, "err"); }
  }
  $("#bn").onclick = async () => { try { await post("/api/backups/create", { type: $("#backupType").value }); fastPoll(); toast("Backup started"); } catch (e) { toast(e.message, "err"); } };
  el.onclick = async e => {
    const b = e.target.closest("button[data-d],button[data-r],button[data-x],button[data-p],button[data-v]"); if (!b) return;
    try {
      if (b.dataset.d) location.href = "/api/backups/download?name=" + enc(b.dataset.d);
      if (b.dataset.x && await dialog({ title: "Delete this backup?", text: esc(b.dataset.x), ok: "Delete", danger: true })) { await post("/api/backups/delete", { name: b.dataset.x }); load(); }
      if (b.dataset.p) showPreview(b.dataset.p);
      if (b.dataset.v) { await post("/api/backups/verify", { name: b.dataset.v }); fastPoll(); toast("Backup verification started"); }
      if (b.dataset.r) showPreview(b.dataset.r);
    } catch (err) { toast(err.message, "err"); }
  };
  load();
  return { onJob: load, destroy: () => clearInterval(tracker) };
};

/* ---------- schedule ---------- */
VIEWS.schedule = el => {
  let c;
  const draw = () => {
    el.innerHTML = `<div class="page-h"><h1>Schedule</h1><button class="btn primary" id="sv">Save schedule</button></div>
    <div class="cards">
      <div class="card"><h2>Daily restarts</h2>
        <p class="muted sm" style="margin-bottom:12px">Uses this PC's local time. Players get a countdown in chat before each restart.</p>
        <div class="chips" id="times" style="margin-bottom:12px">${c.restart_times.length ? c.restart_times.map(t => `<span class="chip">${t}<button data-rm="${t}" aria-label="Remove ${t}">×</button></span>`).join("") : `<span class="muted">No restarts scheduled.</span>`}</div>
        <div class="row" style="margin-bottom:14px"><input type="time" id="tn" value="05:00" style="width:130px"><button class="btn" id="ta">Add time</button></div>
        <label class="chk"><input type="checkbox" id="warn" ${c.restart_warn ? "checked" : ""}> Warn players 5 min, 1 min, 30 s, 10 s and 5 s before</label>
        <label class="chk"><input type="checkbox" id="bbr" ${c.backup_before_restart ? "checked" : ""}> Create a full server backup before each restart</label>
        <div class="row" style="margin-top:6px"><button class="btn" id="rn">Restart now</button></div></div>
      <div class="card"><h2>Scheduled backups</h2>
        <label class="chk"><input type="checkbox" id="be" ${c.backup_enabled ? "checked" : ""}> Back up every day</label>
        <div class="grid2"><label class="f"><span>Time</span><input type="time" id="bt" value="${c.backup_time}"></label>
        <label class="f"><span>Backup type</span><select id="backupType"><option value="full" ${c.backup_type === "full" ? "selected" : ""}>Full server</option><option value="world" ${c.backup_type === "world" ? "selected" : ""}>Worlds only</option><option value="config" ${c.backup_type === "config" ? "selected" : ""}>Configuration only</option></select></label>
        <label class="f"><span>Keep the newest automatic backups</span><input type="number" id="bk" min="1" max="100" value="${c.backup_keep}"></label>
        <label class="f"><span>Compression level</span><select id="backupCompressionLevel"><option value="0" ${c.backup_compression_level === 0 ? "selected" : ""}>None</option><option value="1" ${c.backup_compression_level === 1 ? "selected" : ""}>Fast</option><option value="6" ${c.backup_compression_level === 6 ? "selected" : ""}>Balanced</option><option value="9" ${c.backup_compression_level === 9 ? "selected" : ""}>Maximum</option></select></label></div>
        <label class="chk"><input type="checkbox" id="backupCompression" ${c.backup_compression ? "checked" : ""}> Compress backup archives</label>
        <p class="muted sm">Older automatic backups are deleted according to the retention limit. Manual and restore-safety backups are kept until deleted.</p></div>
      <div class="card"><h2>Reliability</h2>
        <label class="chk"><input type="checkbox" id="crash" ${c.restart_on_crash ? "checked" : ""}> Restart the server if it crashes</label>
        <label class="chk"><input type="checkbox" id="auto" ${c.auto_start ? "checked" : ""}> Start the server when the panel starts</label>
        <p class="muted sm">A crash loop (4 crashes in 10 minutes) pauses auto-restart.</p></div>
      <div class="card"><h2>Maintenance mode</h2>
        <label class="chk"><input type="checkbox" id="maintenance" ${c.maintenance_mode ? "checked" : ""}> Show maintenance banner and announce mode changes</label>
        <label class="f"><span>Maintenance message</span><input type="text" id="maintenanceMessage" maxlength="200" value="${esc(c.maintenance_message)}"></label>
        <p class="muted sm">This informs players and panel users; it does not block Minecraft connections.</p></div>
    </div>`;
  };
  api("/api/settings").then(r => { c = r; draw(); });
  el.onclick = async e => {
    const b = e.target.closest("button"); if (!b || !c) return;
    if (b.dataset.rm) { c.restart_times = c.restart_times.filter(t => t !== b.dataset.rm); keep(); draw(); }
    if (b.id === "ta") { const t = $("#tn").value; if (t && !c.restart_times.includes(t)) { keep(); c.restart_times = [...c.restart_times, t].sort(); draw(); } }
    if (b.id === "rn") power("restart");
    if (b.id === "sv") {
      keep();
      try { c = await post("/api/settings", { restart_times: c.restart_times, restart_warn: c.restart_warn, backup_before_restart: c.backup_before_restart, backup_enabled: c.backup_enabled, backup_time: c.backup_time, backup_keep: c.backup_keep, backup_type: c.backup_type, backup_compression: c.backup_compression, backup_compression_level: c.backup_compression_level, restart_on_crash: c.restart_on_crash, auto_start: c.auto_start, maintenance_mode: c.maintenance_mode, maintenance_message: c.maintenance_message }); toast("Schedule saved", "ok"); draw(); }
      catch (err) { toast(err.message, "err"); }
    }
  };
  function keep() {
    if (!$("#warn")) return;
    Object.assign(c, { restart_warn: $("#warn").checked, backup_before_restart: $("#bbr").checked, backup_enabled: $("#be").checked, backup_time: $("#bt").value || c.backup_time, backup_keep: +$("#bk").value || c.backup_keep, backup_type: $("#backupType").value, backup_compression: $("#backupCompression").checked, backup_compression_level: +$("#backupCompressionLevel").value, restart_on_crash: $("#crash").checked, auto_start: $("#auto").checked, maintenance_mode: $("#maintenance").checked, maintenance_message: $("#maintenanceMessage").value });
  }
};

/* ---------- task scheduler ---------- */
VIEWS.tasks = el => {
  let tasks = [], history = [], editId = "";
  const taskNames = { command: "Minecraft command", restart: "Restart server", backup: "Create backup", plugin_check: "Check plugin updates", log_cleanup: "Clean old logs", discord: "Discord announcement" };
  const rules = { always: "Always", server_online: "Server is online", server_offline: "Server is offline", maintenance: "Maintenance mode is on" };
  function lists() {
    $("#taskList").innerHTML = tasks.map(t => `<div class="kv" style="align-items:flex-start"><span class="grow"><b>${esc(t.name)}</b> <span class="tag">${esc(taskNames[t.type] || t.type)}</span><br>
      <span class="muted sm">${t.enabled ? `Next: ${t.next_run ? esc(fmtDate(t.next_run)) : "Not scheduled"} · Every ${t.interval_minutes} min` : "Disabled"} · ${esc(rules[t.rule] || "Always")}</span></span>
      <span class="row"><button class="ghost sm" data-run="${esc(t.id)}">Run now</button><button class="ghost sm" data-edit="${esc(t.id)}">Edit</button>
      <button class="ghost sm" data-toggle="${esc(t.id)}" data-enabled="${!t.enabled}">${t.enabled ? "Disable" : "Enable"}</button><button class="ghost sm" data-delete="${esc(t.id)}">Delete</button></span></div>`).join("") || `<p class="muted">No scheduled tasks yet.</p>`;
    $("#taskHistory").innerHTML = history.map(h => `<div class="kv"><span><b>${esc(h.task_name)}</b> <span class="tag ${h.status === "completed" ? "ok" : h.status === "failed" ? "bad" : ""}">${esc(h.status)}</span><br>
      <span class="muted sm">${esc(fmtDate(h.started))} · ${esc(fmtDur(h.duration))}${h.message ? " · " + esc(h.message) : ""}</span></span></div>`).join("") || `<p class="muted">No task runs recorded.</p>`;
  }
  function drawForm(t = {}) {
    editId = t.id || "";
    el.innerHTML = `<div class="page-h"><h1>Task scheduler</h1><button class="btn" id="taskNew">New task</button></div>
      <div class="cards"><div class="card"><h2>${editId ? "Edit task" : "Create recurring task"}</h2>
        <label class="f"><span>Task name</span><input id="taskName" maxlength="60" value="${esc(t.name || "")}" placeholder="Daily announcement"></label>
        <div class="grid2"><label class="f"><span>Task type</span><select id="taskType">${Object.entries(taskNames).map(([v, n]) => `<option value="${v}" ${t.type === v ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="f"><span>Repeat every (minutes)</span><input id="taskInterval" type="number" min="1" max="10080" value="${t.interval_minutes || 60}"></label></div>
        <div class="grid2"><label class="f"><span>Automation rule</span><select id="taskRule">${Object.entries(rules).map(([v, n]) => `<option value="${v}" ${t.rule === v ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="f"><span>Enabled</span><select id="taskEnabled"><option value="true" ${t.enabled !== false ? "selected" : ""}>Yes</option><option value="false" ${t.enabled === false ? "selected" : ""}>No</option></select></label></div>
        <p class="muted sm">Optional local-time maintenance window: tasks wait until the window opens.</p>
        <div class="grid2"><label class="f"><span>Window opens</span><input type="time" id="taskWindowStart" value="${esc(t.window_start || "")}"></label><label class="f"><span>Window closes</span><input type="time" id="taskWindowEnd" value="${esc(t.window_end || "")}"></label></div>
        <div class="grid2"><label class="f"><span>Retries after failure</span><input id="taskRetries" type="number" min="0" max="10" value="${t.retries ?? 0}"></label><label class="f"><span>Delay between retries (minutes)</span><input id="taskRetryDelay" type="number" min="1" max="1440" value="${t.retry_delay || 5}"></label></div>
        <div data-task-specific="command"><label class="f"><span>Minecraft command</span><input id="taskCommand" maxlength="256" value="${esc(t.command || "")}" placeholder="say Scheduled server notice"></label></div>
        <div data-task-specific="backup"><label class="f"><span>Backup type</span><select id="taskBackupType"><option value="full" ${t.backup_type === "full" ? "selected" : ""}>Full server</option><option value="world" ${t.backup_type === "world" ? "selected" : ""}>Worlds only</option><option value="config" ${t.backup_type === "config" ? "selected" : ""}>Configuration only</option></select></label></div>
        <div data-task-specific="log_cleanup"><label class="f"><span>Keep logs newer than (days)</span><input id="taskRetention" type="number" min="1" max="3650" value="${t.retention_days || 30}"></label></div>
        <div data-task-specific="discord"><label class="f"><span>Announcement message</span><textarea id="taskMessage" rows="3" maxlength="1900">${esc(t.message || "")}</textarea></label></div>
        <div class="row"><button class="btn primary" id="taskSave">Save task</button>${editId ? `<button class="btn" id="taskCancel">Cancel</button>` : ""}</div>
      </div><div class="card"><h2>Scheduled tasks <span class="muted">${tasks.length}</span></h2><div id="taskList"></div></div>
      <div class="card"><h2>Execution history</h2><div id="taskHistory"></div></div></div>`;
    const type = $("#taskType");
    const showSpecific = () => $$("[data-task-specific]", el).forEach(node => { node.hidden = node.dataset.taskSpecific !== type.value; });
    type.onchange = showSpecific;
    showSpecific(); lists();
  }
  async function load() {
    try { const d = await api("/api/tasks"); tasks = d.tasks; history = d.history; if ($("#taskList")) lists(); }
    catch (e) { toast(e.message, "err"); }
  }
  el.onclick = async e => {
    const b = e.target.closest("button"); if (!b) return;
    try {
      if (b.id === "taskNew") { drawForm(); return; }
      if (b.id === "taskCancel") { drawForm(); return; }
      if (b.dataset.edit) { drawForm(tasks.find(t => t.id === b.dataset.edit) || {}); return; }
      if (b.dataset.delete && await dialog({ title: "Delete this scheduled task?", text: "Its execution history will remain available.", ok: "Delete", danger: true })) {
        await post("/api/tasks", { action: "delete", id: b.dataset.delete }); await load(); return;
      }
      if (b.dataset.toggle) { await post("/api/tasks", { action: "toggle", id: b.dataset.toggle, enabled: b.dataset.enabled === "true" }); await load(); return; }
      if (b.dataset.run) { await post("/api/tasks", { action: "run", id: b.dataset.run }); toast("Task started", "ok"); return; }
      if (b.id === "taskSave") {
        const type = $("#taskType").value;
        const payload = { action: "save", id: editId, name: $("#taskName").value, type,
          interval_minutes: +$("#taskInterval").value, rule: $("#taskRule").value, enabled: $("#taskEnabled").value === "true",
          window_start: $("#taskWindowStart").value, window_end: $("#taskWindowEnd").value,
          retries: +$("#taskRetries").value, retry_delay: +$("#taskRetryDelay").value };
        if (type === "command") payload.command = $("#taskCommand").value;
        if (type === "backup") payload.backup_type = $("#taskBackupType").value;
        if (type === "log_cleanup") payload.retention_days = +$("#taskRetention").value;
        if (type === "discord") payload.message = $("#taskMessage").value;
        await post("/api/tasks", payload); toast("Task saved", "ok"); drawForm(); await load(); return;
      }
    } catch (err) { toast(err.message, "err"); }
  };
  drawForm();
  load();
  const timer = setInterval(load, 15000);
  return { destroy: () => clearInterval(timer), onJob: load };
};

/* ---------- settings ---------- */
const AIKAR = "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200 -XX:+UnlockExperimentalVMOptions -XX:+DisableExplicitGC -XX:+AlwaysPreTouch -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 -XX:G1HeapRegionSize=8M -XX:G1ReservePercent=20 -XX:G1HeapWastePercent=5 -XX:G1MixedGCCountTarget=4 -XX:InitiatingHeapOccupancyPercent=15 -XX:G1MixedGCLiveThresholdPercent=90 -XX:G1RSetUpdatingPauseTimePercent=5 -XX:SurvivorRatio=32 -XX:+PerfDisableSharedMem -XX:MaxTenuringThreshold=1 -Dusing.aikars.flags=https://mcflags.emc.gs -Daikars.new.flags=true";
VIEWS.settings = el => {
  let c;
  const val = id => $("#" + id).value;
  const split = s => (s.match(/"[^"]*"|\S+/g) || []).map(t => t.length > 1 && t[0] === '"' && t.endsWith('"') ? t.slice(1, -1) : t);
  const preview = () => { $("#cmdp").textContent = [val("java_path") || "java", "-Xms" + val("xms"), "-Xmx" + val("xmx"), ...split(val("jvm_args")), "-jar", val("jar"), ...split(val("server_args"))].join(" "); };
  function draw() {
    el.innerHTML = `<div class="page-h"><h1>Settings</h1></div>
    <div class="card" style="margin-bottom:16px" id="ex"><h2>Use an existing server</h2>
      <p class="muted sm" style="margin-bottom:12px">Already have a server on this PC? Pick its folder and the panel will use it where it is. Nothing is copied or moved. Currently using <span class="mono">${esc(c.server_dir_abs)}</span>.</p>
      <div class="row"><div class="grow"><input type="text" id="exp" placeholder="C:\\Servers\\my-server" aria-label="Server folder path" spellcheck="false"></div><button class="btn" id="exb">Browse…</button><button class="btn primary" id="exc">Check folder</button></div>
      <div id="exr"></div></div>
    <div class="card" style="margin-bottom:16px" id="sw"><h2>Server software</h2>
      <p class="muted sm" style="margin-bottom:12px">Download the latest stable build straight from the official source. It is saved as <span class="mono">server.jar</span> and replaces the current one. Stop the server first.</p>
      <div class="row"><select id="jt" style="width:150px" aria-label="Software"><option value="paper">Paper</option><option value="purpur">Purpur</option><option value="folia">Folia</option><option value="fabric">Fabric</option><option value="vanilla">Vanilla</option></select>
      <select id="jv" style="width:170px" aria-label="Version"><option>Loading…</option></select><button class="btn primary" id="ji">Install</button></div></div>
    <div class="card" style="margin-bottom:16px"><h2>Launch</h2>
      <div class="grid2"><label class="f"><span>Java path</span><input type="text" id="java_path" value="${esc(c.java_path)}"></label>
      <label class="f"><span>Detected Java installations</span><select id="javaChoices"><option value="">Searching…</option></select></label>
      <label class="f"><span>Jar file (inside the server folder)</span><input type="text" id="jar" value="${esc(c.jar)}"></label>
      <label class="f"><span>Minimum memory (-Xms)</span><input type="text" id="xms" value="${esc(c.xms)}"></label>
      <label class="f"><span>Maximum memory (-Xmx)</span><input type="text" id="xmx" value="${esc(c.xmx)}"></label></div>
      <label class="f"><span>Extra Java arguments</span><textarea id="jvm_args" rows="4" spellcheck="false">${esc(c.jvm_args)}</textarea></label>
      <div class="row" style="margin:-6px 0 14px"><select id="argPreset" aria-label="Java argument preset" style="width:auto"><option value="">Java argument presets…</option><option value="aikar">Aikar (Minecraft)</option><option value="g1">General G1GC</option></select><button class="ghost sm" id="aikar">Use Aikar's flags</button><button class="ghost sm" id="clrj">Clear</button><button class="ghost sm" id="tj">Test Java</button><span class="muted sm" id="jr"></span></div>
      <label class="f"><span>Server arguments</span><input type="text" id="server_args" value="${esc(c.server_args)}"></label>
      <label class="f"><span>Full command (preview)</span><div class="mono sm" id="cmdp" style="background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:10px 12px;word-break:break-all"></div></label>
      <div class="card" style="margin:0 0 14px;padding:14px"><h2>Saved startup configurations</h2>
        <div class="row"><select id="startupProfile" style="max-width:260px"><option value="">Choose a profile</option>${(c.startup_profiles || []).map(p => `<option value="${esc(p.name)}">${esc(p.name)}</option>`).join("")}</select><button class="btn sm" id="applyProfile">Load profile</button></div>
        <div class="row" style="margin-top:10px"><input type="text" id="profileName" maxlength="48" placeholder="Profile name" aria-label="Profile name" style="max-width:260px"><button class="btn sm" id="saveProfile">Save current launch as profile</button></div>
        <p class="muted sm" style="margin-top:8px">Profiles save Java path, jar, memory limits and launch arguments. Save launch settings to apply a loaded profile.</p></div>
      <div class="grid2"><label class="f"><span>Server folder</span><input type="text" id="server_dir" value="${esc(c.server_dir)}"><div class="muted sm" style="margin-top:4px">Currently ${esc(c.server_dir_abs)}</div></label>
      <label class="f"><span>Seconds to wait before force-stopping</span><input type="number" id="stop_timeout" min="10" value="${c.stop_timeout}"></label></div>
      <div class="row end"><button class="btn primary" id="save">Save launch settings</button></div></div>
    ${S.role === "owner" ? `<div class="card" style="margin-bottom:16px" id="profilesCard"><h2>Server profiles</h2>
      <p class="muted sm">Profiles isolate server folders, plugin queues, backups and scheduled tasks. Stop the active server and wait for tasks before switching.</p>
      <div class="row"><select id="serverProfile" aria-label="Server profile" style="max-width:320px"></select><button class="btn primary" id="switchServerProfile">Switch</button><button class="btn" id="deleteServerProfile">Delete selected</button></div>
      <div class="row" style="margin-top:12px"><input type="text" id="newServerProfile" maxlength="48" placeholder="New server name" aria-label="New server name"><button class="btn" id="createServerProfile">Create profile</button><button class="btn" id="exportServerProfile">Export active</button><label class="btn" for="importServerProfileFile">Import profile</label><input id="importServerProfileFile" type="file" accept=".json,application/json" hidden></div>
      <div id="serverProfileInfo" class="muted sm" style="margin-top:12px"></div></div>
    <div class="card" style="margin-bottom:16px" id="tokenCard"><h2>Scoped API tokens</h2>
      <p class="muted sm">Tokens are shown once when created. Store them securely; revoke any token that may have been exposed.</p>
      <div class="grid2"><label class="f"><span>Token name</span><input id="apiTokenName" maxlength="48" placeholder="e.g. monitoring"></label>
      <div class="f"><span>Permissions</span><div id="apiTokenPermissions" class="grid2"></div></div></div>
      <div class="row end"><button class="btn primary" id="createApiToken">Create token</button></div>
      <pre id="newApiToken" class="mono" hidden style="white-space:pre-wrap;overflow-wrap:anywhere"></pre>
      <div id="apiTokenList" style="margin-top:12px"></div></div>
    <div class="card" style="margin-bottom:16px" id="diagnosticsCard"><h2>Panel diagnostics</h2><p class="muted sm">Check server files, task state and recent panel/server errors.</p>
      <button class="btn" id="runDiagnostics">Run diagnostics</button><div id="diagnosticsResult" style="margin-top:12px"></div></div>` : ""}
    <div class="card"><h2>Panel</h2>
      <div class="grid2"><label class="f"><span>Listen address</span><input type="text" id="host" value="${esc(c.host)}"></label><label class="f"><span>Port</span><input type="number" id="port" value="${c.port}"></label></div>
      <p class="muted sm" style="margin-bottom:14px">0.0.0.0 makes the panel reachable from other PCs on your network. Address and port changes apply after the panel restarts.</p>
      <div class="row end" style="margin-bottom:22px"><button class="btn" id="savep">Save panel settings</button></div>
      <h2 style="margin-bottom:10px">Change password</h2>
      <div class="grid2"><label class="f"><span>Current password</span><input type="password" id="pw0" autocomplete="current-password"></label><label class="f"><span>New password (12 characters minimum)</span><input type="password" id="pw1" autocomplete="new-password"></label></div>
      <label class="f"><span>Authenticator or recovery code (if enabled)</span><input type="text" id="pwTotp" autocomplete="one-time-code"></label>
      <div class="row end"><button class="btn" id="pwb">Change password</button></div></div>
    <div class="card" style="margin-top:16px"><h2>Security and dashboard defaults</h2>
      <div class="grid2"><label class="f"><span>Session idle timeout (minutes)</span><input type="number" id="sessionTimeout" min="5" max="1440" value="${c.session_timeout_minutes}"></label>
      <label class="f"><span>Date and time format</span><select id="dateFormat"><option value="locale" ${c.date_time_format === "locale" ? "selected" : ""}>Browser locale</option><option value="iso" ${c.date_time_format === "iso" ? "selected" : ""}>ISO / 24-hour</option><option value="us" ${c.date_time_format === "us" ? "selected" : ""}>US / 12-hour</option><option value="eu" ${c.date_time_format === "eu" ? "selected" : ""}>Day-first / 24-hour</option></select></label></div>
      <h2>Dashboard warning thresholds</h2><div class="grid2">
        <label class="f"><span>CPU warning (%)</span><input type="number" id="thresholdCpu" min="1" max="100" value="${c.dashboard_thresholds.cpu}"></label>
        <label class="f"><span>Host RAM warning (%)</span><input type="number" id="thresholdRam" min="1" max="100" value="${c.dashboard_thresholds.ram}"></label>
        <label class="f"><span>Disk-free warning (%)</span><input type="number" id="thresholdDisk" min="1" max="99" value="${c.dashboard_thresholds.disk}"></label>
        <label class="f"><span>Warn below TPS</span><input type="number" id="thresholdTps" min="0" max="20" step="0.1" value="${c.dashboard_thresholds.tps}"></label>
        <label class="f"><span>Warn above MSPT</span><input type="number" id="thresholdMspt" min="1" max="10000" value="${c.dashboard_thresholds.mspt}"></label></div>
      <h2>HTTPS transport</h2><label class="chk"><input type="checkbox" id="httpsEnabled" ${c.https_enabled ? "checked" : ""}> Serve the panel over HTTPS</label>
      <div class="grid2"><label class="f"><span>Certificate file (PEM)</span><input type="text" id="httpsCert" value="${esc(c.https_certfile)}" placeholder="C:\\certs\\panel.crt"></label>
      <label class="f"><span>Private key file (PEM)</span><input type="text" id="httpsKey" value="${esc(c.https_keyfile)}" placeholder="C:\\certs\\panel.key"></label></div>
      <h2>Public status page</h2><label class="chk"><input type="checkbox" id="publicStatusEnabled" ${c.public_status_enabled ? "checked" : ""}> Enable the read-only public status page</label>
      <label class="f"><span>Status page title</span><input type="text" id="publicStatusTitle" maxlength="80" value="${esc(c.public_status_title)}"></label>
      <p class="muted sm">The public page shows server state and online player count only. Share <a href="/status" target="_blank" rel="noopener">/status</a> when enabled.</p>
      <p class="muted sm">TLS 1.2 or newer. The certificate and key are checked before saving; restart the panel to apply HTTPS. Credential storage: ${esc(c.credential_encryption)}. On Windows, saved Discord and authenticator secrets are protected with DPAPI for this Windows account.</p>
      <div class="row end" style="margin-top:14px"><button class="btn primary" id="saveSecuritySettings">Save security settings</button></div></div>
    <div class="card" style="margin-top:16px"><h2>Panel updates</h2>
      <p class="muted sm" style="margin-bottom:12px">Pulls the newest panel from the GitHub repository named in <span class="mono">github_repo.txt</span>. Your servers, worlds, backups and settings are not touched. Stop the server first.</p>
      <div class="row"><button class="btn" id="upc">Check GitHub</button><button class="btn primary" id="upa" disabled>Update now</button><span class="muted sm" id="upr"></span></div></div>`;
    preview(); loadVersions(); loadJavaChoices();
    if (S.role === "owner") { loadServerProfiles(); loadApiTokens(); }
  }
  async function loadServerProfiles() {
    try {
      const { active, items } = await api("/api/servers");
      const select = $("#serverProfile");
      if (!select) return;
      select.innerHTML = items.map(item =>
        `<option value="${esc(item.id)}" ${item.active ? "selected" : ""}>${esc(item.name)}${item.active ? " (active)" : ""}</option>`
      ).join("");
      $("#serverProfileInfo").innerHTML = items.map(item =>
        `<div class="kv"><span>${esc(item.name)}${item.active ? " (active)" : ""}</span><span>${esc(item.state)} · ${item.queued} queued updates · ${item.backups} backups · ${item.exists ? "folder ready" : "folder missing"}</span></div>`
      ).join("");
      select.value = active;
    } catch (error) { toast(error.message, "err"); }
  }
  async function loadApiTokens() {
    try {
      const { items, permissions } = await api("/api/auth/api-tokens");
      const permissionBox = $("#apiTokenPermissions");
      if (!permissionBox) return;
      permissionBox.innerHTML = permissions.map(permission =>
        `<label class="chk"><input type="checkbox" data-api-permission="${esc(permission)}" ${permission === "overview" ? "checked" : ""}> ${esc(permission.replaceAll("_", " "))}</label>`
      ).join("");
      $("#apiTokenList").innerHTML = items.length ? items.map(item =>
        `<div class="kv"><span>${esc(item.name)} · ${esc(item.permissions.join(", "))}<small class="muted">Created ${esc(fmtDate(item.created))}</small></span><button class="btn danger-ghost sm" data-api-token-revoke="${esc(item.id)}">Revoke</button></div>`
      ).join("") : `<p class="muted sm">No API tokens created.</p>`;
    } catch (error) { toast(error.message, "err"); }
  }
  async function runDiagnostics() {
    const box = $("#diagnosticsResult");
    if (!box) return;
    box.textContent = "Checking…";
    try {
      const report = await api("/api/diagnostics");
      box.innerHTML = report.checks.map(check =>
        `<div class="kv"><span>${esc(check.name)}</span><span class="tag ${check.ok ? "ok" : "bad"}">${check.ok ? "OK" : "Needs attention"} · ${esc(check.detail)}</span></div>`
      ).join("") +
      (report.suggestions.length ? `<h3>Suggestions</h3><ul>${report.suggestions.map(item => `<li>${esc(item)}</li>`).join("")}</ul>` : "") +
      (report.crash_correlation && report.crash_correlation.count ? `<h3>Crash correlation</h3><p class="muted sm">${report.crash_correlation.count} unexpected exit(s) in the last 10 minutes${report.crash_correlation.repeated ? `; ${report.crash_correlation.same_signature_count} share the same error signature` : ""}.</p>` : "") +
      (report.incidents && report.incidents.length ? `<h3>Recent incident timeline</h3>${report.incidents.map(item => `<div class="activity-entry"><b>${esc(item.message)}</b><span class="muted sm">${esc(item.type)} · ${esc(fmtDate(item.time))}</span></div>`).join("")}` : `<p class="muted sm">No incidents recorded.</p>`) +
      (report.recent_errors.length ? `<h3>Recent errors</h3><pre class="mono" style="white-space:pre-wrap">${esc(report.recent_errors.join("\n"))}</pre>` : "");
    } catch (error) { box.textContent = error.message; }
  }
  async function loadVersions() {
    const sel = $("#jv"); sel.innerHTML = "<option>Loading…</option>";
    try { const d = await api("/api/jar/versions?type=" + val("jt")); sel.innerHTML = d.versions.slice(0, 80).map(v => `<option>${esc(v)}</option>`).join(""); }
    catch (e) { sel.innerHTML = "<option value=''>Unavailable</option>"; toast(e.message, "err"); }
  }
  async function loadJavaChoices() {
    try {
      const { candidates } = await api("/api/java");
      const choices = $("#javaChoices");
      if (!choices) return;
      const paths = [...new Set([c.java_path, ...(candidates || [])].filter(Boolean))];
      choices.innerHTML = `<option value="">Select detected Java…</option>${paths.map(path => `<option value="${esc(path)}">${esc(path)}</option>`).join("")}`;
    } catch (e) { toast(e.message, "err"); }
  }
  let ex = null;
  async function inspectFolder() {
    const box = $("#exr"), p = val("exp").trim();
    if (!p) { box.innerHTML = ""; return toast("Type or browse to a folder first", "err"); }
    try {
      ex = await api("/api/server/inspect?path=" + enc(p));
      const kv = (k, v) => `<div class="kv"><span>${k}</span><b>${v}</b></div>`;
      const warn = [];
      if (!ex.jars.length) warn.push("There's no .jar file in this folder. Pick the folder that holds your server jar (the one with server.properties).");
      if (ex.forge) warn.push("This looks like a Forge or NeoForge server. The panel launches a single jar, so it only works if you have a ready-to-run server jar.");
      if (ex.jars.length && !ex.has_properties) warn.push("No server.properties yet. That's fine, it will be created on first start.");
      box.innerHTML = `<div style="margin-top:14px">${kv("Folder", `<span class="mono">${esc(ex.path)}</span>`)}
        ${ex.jars.length ? `<div class="kv"><span>Server jar</span><select id="exj" style="width:auto;max-width:60%">${ex.jars.map(j => `<option ${j === ex.suggested ? "selected" : ""}>${esc(j)}</option>`).join("")}</select></div>` : ""}
        ${ex.version ? kv("Minecraft version", esc(ex.version)) : ""}
        ${kv("Worlds", ex.worlds.length ? esc(ex.worlds.join(", ")) : "none found")}
        ${kv("Plugins / mods", `${ex.plugins} / ${ex.mods}`)}
        ${ex.port ? kv("Server port", esc(ex.port)) : ""}
        ${kv("EULA", ex.eula ? `<span class="tag ok">accepted</span>` : `<span class="tag">not accepted yet</span>`)}
        ${warn.map(w => `<p class="sm" style="color:var(--warn);margin-top:10px">${esc(w)}</p>`).join("")}
        <div class="row end" style="margin-top:14px">${ex.is_current ? `<span class="tag ok">Already in use</span>` : `<button class="btn primary" id="exu" ${ex.jars.length ? "" : "disabled"}>Use this server</button>`}</div></div>`;
    } catch (e) { ex = null; box.innerHTML = ""; toast(e.message, "err"); }
  }
  const collect = ids => Object.fromEntries(ids.map(i => [i, i === "port" || i === "stop_timeout" ? +val(i) : val(i)]));
  const saveSettings = async ids => { try { c = await post("/api/settings", collect(ids)); toast(c.panel_restart_needed ? "Saved. Restart the panel for the address change." : "Saved", "ok"); preview(); } catch (e) { toast(e.message, "err"); } };
  el.oninput = e => { if (["java_path", "jar", "xms", "xmx", "jvm_args", "server_args"].includes(e.target.id)) preview(); };
  el.onchange = e => {
    if (e.target.id === "jt") loadVersions();
    if (e.target.id === "javaChoices" && e.target.value) { $("#java_path").value = e.target.value; preview(); }
    if (e.target.id === "importServerProfileFile" && e.target.files?.[0]) {
      const file = e.target.files[0];
      file.text().then(text => {
        const data = JSON.parse(text);
        if (data.version !== 1 || typeof data.name !== "string" || !data.config || typeof data.config !== "object") throw new Error("Unsupported server profile export");
        return post("/api/servers", { action: "import", name: data.name, config: data.config });
      }).then(() => { toast("Server profile imported", "ok"); loadServerProfiles(); })
        .catch(error => toast(error.message, "err"))
        .finally(() => { e.target.value = ""; });
    }
    if (e.target.id === "argPreset") {
      if (e.target.value === "aikar") { $("#jvm_args").value = AIKAR; $("#xms").value = val("xmx"); }
      if (e.target.value === "g1") $("#jvm_args").value = "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200";
      preview();
    }
  };
  el.onclick = async e => {
    const id = e.target.id;
    try {
      if (id === "exb") { const p = await pickFolder(val("exp").trim()); if (p) { $("#exp").value = p; inspectFolder(); } }
      if (id === "exc") inspectFolder();
      if (id === "exu") {
        if (S.st.state !== "offline") return toast("Stop the server first", "err");
        c = await post("/api/server/use", { path: ex.path, jar: val("exj") });
        toast("Now using " + c.server_dir_abs, "ok"); S.filesPath = ""; draw(); pollOnce();
      }
      if (id === "switchServerProfile") {
        const selected = $("#serverProfile").value;
        if (!selected || !await dialog({ title: "Switch server profile?", text: "The active server must be stopped and background tasks finished. This changes the server, plugin queue, backup and task storage.", ok: "Switch" })) return;
        await post("/api/servers", { action: "switch", id: selected });
        toast("Server profile switched", "ok");
        location.reload();
      }
      if (id === "createServerProfile") {
        const name = $("#newServerProfile").value.trim();
        if (!name) return toast("Enter a server profile name", "err");
        await post("/api/servers", { action: "create", name });
        $("#newServerProfile").value = "";
        toast("Server profile created", "ok");
        loadServerProfiles();
      }
      if (id === "deleteServerProfile") {
        const selected = $("#serverProfile").value;
        if (!selected || !await dialog({ title: "Delete server profile?", text: "The profile entry will be removed. Its server folder and files will be kept.", ok: "Delete", danger: true })) return;
        await post("/api/servers", { action: "delete", id: selected });
        toast("Server profile removed", "ok");
        loadServerProfiles();
      }
      if (id === "exportServerProfile") window.location.assign("/api/servers/export");
      if (id === "runDiagnostics") runDiagnostics();
      if (id === "createApiToken") {
        const permissions = $$("[data-api-permission]:checked", el).map(input => input.dataset.apiPermission);
        const result = await post("/api/auth/api-tokens", { name: $("#apiTokenName").value.trim(), permissions });
        $("#apiTokenName").value = "";
        $("#newApiToken").hidden = false;
        $("#newApiToken").textContent = `Copy this token now. It cannot be shown again:\n${result.token}`;
        toast("API token created", "ok");
        loadApiTokens();
      }
      const revokeToken = e.target.closest("[data-api-token-revoke]");
      if (revokeToken) {
        if (!await dialog({ title: "Revoke API token?", text: "Applications using this token will immediately lose access.", ok: "Revoke", danger: true })) return;
        await post("/api/auth/api-tokens", { action: "revoke", id: revokeToken.dataset.apiTokenRevoke });
        toast("API token revoked", "ok");
        loadApiTokens();
      }
      if (id === "aikar") { $("#jvm_args").value = AIKAR; $("#xms").value = val("xmx"); preview(); toast("Aikar's flags applied. Minimum memory now matches maximum, as these flags expect."); }
      if (id === "clrj") { $("#jvm_args").value = ""; preview(); }
      if (id === "tj") { const r = await api("/api/java"); $("#jr").textContent = r.text.split("\n")[0]; $("#jr").style.color = r.ok ? "var(--ok)" : "var(--bad)"; }
      if (id === "applyProfile") {
        const profile = (c.startup_profiles || []).find(p => p.name === $("#startupProfile").value);
        if (!profile) return toast("Choose a saved profile first", "err");
        for (const key of ["java_path", "jar", "xms", "xmx", "jvm_args", "server_args"]) $("#" + key).value = profile[key];
        preview(); toast(`Loaded "${profile.name}". Save launch settings to apply it.`, "ok");
      }
      if (id === "saveProfile") {
        const name = $("#profileName").value.trim();
        if (!name) return toast("Enter a profile name", "err");
        const profile = { name, ...Object.fromEntries(["java_path", "jar", "xms", "xmx", "jvm_args", "server_args"].map(key => [key, val(key)])) };
        const profiles = [...(c.startup_profiles || [])];
        const index = profiles.findIndex(p => p.name.toLowerCase() === name.toLowerCase());
        if (index >= 0) profiles[index] = profile; else profiles.push(profile);
        c = await post("/api/settings", { startup_profiles: profiles });
        $("#profileName").value = "";
        $("#startupProfile").innerHTML = `<option value="">Choose a profile</option>${c.startup_profiles.map(p => `<option value="${esc(p.name)}">${esc(p.name)}</option>`).join("")}`;
        toast("Startup profile saved", "ok");
      }
      if (id === "save") saveSettings(["java_path", "jar", "xms", "xmx", "jvm_args", "server_args", "server_dir", "stop_timeout"]);
      if (id === "savep") saveSettings(["host", "port"]);
      if (id === "ji") {
        if (S.st.state !== "offline") return toast("Stop the server first", "err");
        const t = val("jt"), v = val("jv"); if (!v) return;
        if (await dialog({ title: `Install ${t} ${v}?`, text: "This replaces server.jar in the server folder.", ok: "Install" })) { await post("/api/jar/install", { type: t, version: v }); fastPoll(); toast("Downloading…"); }
      }
      if (id === "upc") {
        $("#upr").textContent = "Checking…";
        const r = await api("/api/update/check");
        $("#upr").textContent = r.error_text || (r.available ? `New on ${r.repo}: ${r.message} (${r.sha.slice(0, 7)})` : `Up to date with ${r.repo}`);
        $("#upa").disabled = !r.available;
      }
      if (id === "upa") {
        if (!await dialog({ title: "Update the panel?", text: "The panel restarts and you log in again. The Minecraft server keeps running. The previous program files are kept in the panel-backups folder.", ok: "Update" })) return;
        $("#upa").disabled = true; $("#upr").textContent = "Downloading…";
        const r = await post("/api/update/apply");
        if (!r.changed.length) { $("#upr").textContent = "Already up to date"; return; }
        $("#upr").textContent = "Updated. Restarting the panel…";
        setTimeout(() => location.reload(), 6000);
      }
      if (id === "pwb") { await post("/api/auth/password", { old: val("pw0"), new: val("pw1"), totp: val("pwTotp") }); $("#pw0").value = $("#pw1").value = $("#pwTotp").value = ""; toast("Password changed", "ok"); }
      if (id === "saveSecuritySettings") {
        const thresholds = { cpu: +val("thresholdCpu"), ram: +val("thresholdRam"), disk: +val("thresholdDisk"),
          tps: +val("thresholdTps"), mspt: +val("thresholdMspt") };
        c = await post("/api/settings", {
          session_timeout_minutes: +val("sessionTimeout"), date_time_format: val("dateFormat"),
          dashboard_thresholds: thresholds, https_enabled: $("#httpsEnabled").checked,
          https_certfile: val("httpsCert"), https_keyfile: val("httpsKey"),
          public_status_enabled: $("#publicStatusEnabled").checked,
          public_status_title: val("publicStatusTitle"),
        });
        S.dateFormat = c.date_time_format;
        toast(c.panel_restart_needed ? "Saved. Restart the panel to apply its HTTPS settings." : "Security settings saved", "ok");
        draw();
      }
    } catch (err) { toast(err.message, "err"); }
  };
  api("/api/settings").then(r => { c = r; draw(); });
  return { onJob: j => { if (/^Install/.test(j.title)) api("/api/settings").then(r => { c = r; $("#jar") && ($("#jar").value = r.jar); preview(); }); } };
};

init();
