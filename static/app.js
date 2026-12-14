"use strict";
/* Cherry Server Panel - Minecraft server panel UI (no dependencies) */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const enc = encodeURIComponent;
const S = { st: null, cfg: null, view: "", obj: null, uploads: [], jobsRun: [], fast: 0, filesPath: "" };

async function api(path, o = {}) {
  const opt = { method: "GET", headers: {} };
  if (o.body !== undefined) { opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(o.body); }
  let r;
  try { r = await fetch(path, opt); } catch (e) { throw Object.assign(new Error("Can't reach the panel. Is it still running?"), { status: 0 }); }
  let d = {};
  try { d = await r.json(); } catch (e) { /* not json */ }
  if (!r.ok) throw Object.assign(new Error(d.error || "Error " + r.status), { status: r.status });
  return d;
}
const post = (p, b = {}) => api(p, { body: b });

const fmtBytes = n => { if (n < 1024) return n + " B"; const u = ["KB", "MB", "GB", "TB"]; let i = -1; do { n /= 1024; i++; } while (n >= 1024 && i < 3); return n.toFixed(n < 10 ? 1 : 0) + " " + u[i]; };
const fmtDur = s => { s = Math.max(0, Math.floor(s)); const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m ${s % 60}s` : `${s}s`; };
const fmtDate = t => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const compact = n => new Intl.NumberFormat("en", { notation: "compact" }).format(n || 0);
const join = (a, b) => a ? a + "/" + b : b;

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
  return askQueue();
}
function sendFile(url, file, progress) {
  return new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open("POST", url);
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
    ${setup ? `<label class="f"><span>Repeat password</span><input type="password" id="gp2" autocomplete="new-password"></label>` : ""}
    <div class="err-t" id="ge"></div><button class="btn primary" style="width:100%">${setup ? "Create password" : "Log in"}</button></form>`;
  $("form", g).onsubmit = async e => {
    e.preventDefault();
    const pw = $("#gp").value;
    if (setup && pw !== $("#gp2").value) { $("#ge").textContent = "The passwords don't match"; return; }
    try { await post(setup ? "/api/auth/setup" : "/api/auth/login", setup ? { code: $("#gc").value, password: pw } : { username: $("#gu").value, password: pw }); g.hidden = true; startApp(); }
    catch (err) { $("#ge").textContent = err.message; }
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
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
};
const NAV = [["overview", "Overview"], ["console", "Console"], ["files", "Files"], ["plugins", "Plugins & mods"], ["properties", "Properties"], ["backups", "Backups"], ["schedule", "Schedule"], ["settings", "Settings"]];
const VIEWS = {};
NAV.splice(2, 0, ["players", "Players"]);
NAV.push(["users", "Users"], ["discord", "Discord"], ["custom", "Customization"]);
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
const allowed = id => S.role === "owner" || (S.role === "moderator" ? ["overview", "console", "players"] : ["overview"]).includes(id);

VIEWS.players = el => {
  el.innerHTML = `<div class="page-h"><h1>Players</h1></div>
    <div class="card" style="margin-bottom:16px"><div class="row"><div class="grow"><input type="text" id="pn" placeholder="Player name" aria-label="Player name"></div>
    ${[["allow", "Whitelist"], ["kick", "Kick"], ["ban", "Ban"], ["op", "Make op"]].filter(([a]) => a !== "op" || S.role === "owner").map(([a, t]) => `<button class="btn" data-pa="${a}">${t}</button>`).join("")}</div></div><div class="cards" id="pls"></div>`;
  async function load() {
    try {
      const d = await api("/api/players");
      $("#pls").innerHTML = [["Online", d.online, [["kick", "Kick"], ["ban", "Ban"]]], ["Whitelist", d.whitelist, [["unallow", "Remove"]]], ["Operators", d.ops, S.role === "owner" ? [["deop", "Remove"]] : []], ["Banned", d.banned, [["unban", "Unban"]]]]
        .map(([title, names, acts]) => `<div class="card"><h2>${title} <span class="muted">${names.length}</span></h2>${names.map(n => `<div class="kv"><span>${esc(n)}</span><span>${acts.map(([a, t]) => `<button class="ghost sm" data-pa="${a}" data-n="${esc(n)}">${t}</button>`).join("")}</span></div>`).join("") || `<p class="muted">None</p>`}</div>`).join("");
    } catch (e) { toast(e.message, "err"); }
  }
  el.onclick = async e => {
    const b = e.target.closest("[data-pa]"); if (!b) return;
    const name = b.dataset.n || $("#pn").value.trim(), action = b.dataset.pa;
    if (action === "ban" && !await dialog({ title: "Ban this player?", text: esc(name), ok: "Ban", danger: true })) return;
    try { await post("/api/players", { action, name }); toast("Sent to the server", "ok"); setTimeout(load, 1500); } catch (err) { toast(err.message, "err"); }
  };
  load();
  const timer = setInterval(load, 5000);
  return { destroy: () => clearInterval(timer) };
};

VIEWS.users = el => {
  el.innerHTML = `<div class="page-h"><h1>Users</h1></div>
    <div class="card" style="margin-bottom:16px"><h2>Add a user or reset a password</h2><div class="row">
      <input type="text" id="un" placeholder="Username" style="width:180px"><input type="password" id="up" placeholder="Password" autocomplete="new-password" style="width:180px">
      <select id="ur" style="width:150px"><option>moderator</option><option>viewer</option></select><button class="btn primary" id="us">Save user</button></div>
      <p class="muted sm" style="margin-top:10px">Moderators can start, stop and restart, read the console and manage players. Viewers only see the overview.</p></div><div class="card" id="ul"></div>`;
  const load = async () => { const d = await api("/api/users"); $("#ul").innerHTML = d.items.map(u => `<div class="kv"><span>${esc(u.name)} <span class="tag">${esc(u.role)}</span></span><button class="ghost sm" data-del="${esc(u.name)}">Delete</button></div>`).join("") || `<p class="muted">Only you, the owner.</p>`; };
  el.onclick = async e => {
    try {
      const del = e.target.dataset.del;
      if (del && await dialog({ title: "Delete " + del + "?", ok: "Delete", danger: true })) { await post("/api/users", { name: del, delete: true }); load(); }
      if (e.target.id === "us") { await post("/api/users", { name: $("#un").value, password: $("#up").value, role: $("#ur").value }); $("#un").value = $("#up").value = ""; toast("User saved", "ok"); load(); }
    } catch (err) { toast(err.message, "err"); }
  };
  load();
};

VIEWS.discord = el => {
  async function load() {
    const d = await api("/api/discord"), saved = v => v ? "saved, leave empty to keep" : "";
    el.innerHTML = `<div class="page-h"><h1>Discord notifications</h1></div><div class="card">
      <label class="f"><span>Webhook URL (easiest)</span><input type="password" id="dw" placeholder="${saved(d.webhook_set)}" autocomplete="off"></label>
      <p class="muted sm" style="margin-bottom:12px">Or use your own bot instead of a webhook:</p>
      <label class="f"><span>Bot token</span><input type="password" id="dt" placeholder="${saved(d.token_set)}" autocomplete="off"></label>
      <label class="f"><span>Channel ID</span><input type="text" id="dc" value="${esc(d.channel)}"></label>
      <div class="row" style="margin-bottom:14px">${d.all.map(x => `<label class="chk"><input type="checkbox" value="${x}" ${d.events.includes(x) ? "checked" : ""}> ${x}</label>`).join("")}</div>
      <div class="row"><button class="btn primary" id="ds">Save</button><button class="btn" id="dx">Send test</button><button class="ghost" id="dr">Remove saved keys</button></div></div>`;
  }
  el.onclick = async e => {
    const id = e.target.id;
    try {
      if (id === "ds" || id === "dr") { await post("/api/discord", { webhook: id === "dr" ? "" : $("#dw").value, token: id === "dr" ? "" : $("#dt").value, channel: id === "dr" ? "" : $("#dc").value, clear: id === "dr", events: $$("input[type=checkbox]:checked", el).map(x => x.value) }); toast("Saved", "ok"); load(); }
      if (id === "dx") { await post("/api/discord/test"); toast("Test message sent", "ok"); }
    } catch (err) { toast(err.message, "err"); }
  };
  load();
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
  S.role = (await api("/api/auth/state")).role;
  document.body.dataset.role = S.role;
  $("#app").hidden = false;
  initDecor();
  applyTheme();
  $("#nav").innerHTML = NAV.filter(([id]) => allowed(id)).map(([id, name]) => `<a href="#${id}" data-id="${id}"><svg viewBox="0 0 24 24">${IC[id]}</svg><span>${name}</span></a>`).join("");
  $("#logout").onclick = async () => { await post("/api/auth/logout"); location.reload(); };
  $("#power").onclick = e => { const b = e.target.closest("[data-p]"); if (b) power(b.dataset.p); };
  await pollOnce();
  setTimeout(loop, 2000);
  window.addEventListener("hashchange", route);
  route();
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
  $("#stateName").textContent = names[st.state];
  const bits = [];
  if (st.state === "online" || st.state === "starting") bits.push("up " + fmtDur(st.uptime));
  if (st.state === "online") bits.push(`${st.players.length}/${st.max_players} players`);
  if (st.mc_version) bits.push("Minecraft " + st.mc_version);
  $("#stateSub").textContent = bits.join(" · ");
  const off = st.state === "offline";
  $('[data-p="start"]').disabled = !off;
  $('[data-p="restart"]').disabled = off;
  $('[data-p="stop"]').disabled = off || st.state === "stopping";
  $('[data-p="kill"]').disabled = off;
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
  el.innerHTML = `<div class="page-h"><h1>Overview</h1></div><div id="ovn"></div><div class="cards" id="ovc"></div>`;
  if (S.role === "owner") api("/api/settings").then(c => { S.cfg = c; draw(S.st); });
  const bar = (v, max) => `<div class="bar"><i style="width:${Math.min(100, max ? v / max * 100 : 0)}%"></i></div>`;
  const xmx = c => { const m = /^(\d+)([MG])/i.exec(c?.xmx || ""); return m ? +m[1] * (m[2].toUpperCase() === "G" ? 1024 : 1) : 0; };
  function draw(st) {
    if (!st) return;
    const gb = mb => (mb / 1024).toFixed(1) + " GB";
    let n = "";
    if (!st.jar_ok) n = `<div class="notice"><b>No server software yet.</b> <span class="muted">Install Paper, Purpur, Fabric or Vanilla in one click, or upload your own jar in Files.</span><div class="row" style="margin-top:10px"><a class="btn primary" href="#settings" style="text-decoration:none">Install server software</a><a class="btn" href="#files" style="text-decoration:none">Open files</a></div></div>`;
    else if (!st.eula_ok) n = `<div class="notice"><b>The Minecraft EULA isn't accepted yet.</b> <span class="muted">The server can't start until you agree to it.</span><div class="row" style="margin-top:10px"><button class="btn primary" data-a="eula">Review and accept</button></div></div>`;
    if (st.queued) n += `<div class="notice"><b>${st.queued} update${st.queued > 1 ? "s" : ""} queued.</b> <span class="muted">${st.queued > 1 ? "They install" : "It installs"} at the next server ${st.state === "offline" ? "start" : "restart"}.</span></div>`;
    $("#ovn").innerHTML = n;
    const pl = st.players.length ? st.players.map(p => `<span class="chip">${esc(p)}</span>`).join("") : `<span class="muted">Nobody is online.</span>`;
    const addr = `${location.hostname}:${st.server_port}`;
    $("#ovc").innerHTML = `
      <div class="card"><h2>Join address</h2><div class="big mono" style="font-size:20px">${esc(addr)}</div>
        <p class="muted sm" style="margin:6px 0 12px">For players on your home network. Friends outside need a port forward for ${esc(st.server_port)}.</p>
        <button class="btn sm" data-a="copy" data-v="${esc(addr)}">Copy address</button></div>
      <div class="card"><h2>Players <span class="muted">${st.players.length}/${esc(st.max_players)}</span></h2><div class="chips">${pl}</div></div>
      <div class="card"><h2>Resources</h2>
        ${st.has_psutil ? `<div class="kv"><span>Server CPU</span><b>${st.cpu != null ? st.cpu + "%" : "–"}</b></div>${bar(st.cpu || 0, 100)}
        <div class="kv"><span>Server memory</span><b>${st.ram != null ? (st.ram / 1024).toFixed(2) + " GB" : "–"}${S.cfg && xmx(S.cfg) ? ` <span class="muted">(heap limit ${esc(S.cfg.xmx)})</span>` : ""}</b></div>${bar(st.ram || 0, xmx(S.cfg))}
        <div class="kv"><span>Host PC memory <span class="muted">${esc(st.host_name)}</span></span><b>${gb(st.sys_ram_used)} <span class="muted">of ${gb(st.sys_ram)} (${Math.round(st.sys_ram_used / st.sys_ram * 100)}%)</span></b></div>${bar(st.sys_ram_used, st.sys_ram)}`
        : `<p class="muted sm" style="margin-bottom:10px">Run <span class="mono">pip install psutil</span> on the server PC to see CPU and memory here.</p>`}
        ${st.disk_total ? `<div class="kv"><span>Disk space left</span><b>${fmtBytes(st.disk_free * 1048576)}</b></div>` : ""}</div>
      <div class="card"><h2>Automation</h2>
        <div class="kv"><span>Next daily restart</span><b>${st.next_restart_at ? `${st.next_restart_at} <span class="muted">in ${fmtDur(st.next_restart_in)}</span>` : `<span class="muted">none scheduled</span>`}</b></div>
        <div class="kv"><span>Last backup</span><b>${st.last_backup ? fmtDate(st.last_backup) : `<span class="muted">none yet</span>`}</b></div>
        <div class="row" style="margin-top:12px"><a class="btn sm" href="#schedule" style="text-decoration:none">Edit schedule</a></div></div>
      <div class="card"><h2>Quick actions</h2><div class="row">
        <button class="btn" data-a="cmd" data-v="save-all" ${st.state !== "online" ? "disabled" : ""}>Save world</button>
        <button class="btn" data-a="backup" ${st.backup_running ? "disabled" : ""}>Back up now</button>
        <a class="btn" href="#console" style="text-decoration:none">Open console</a></div></div>`;
  }
  el.onclick = async e => {
    const b = e.target.closest("[data-a]"); if (!b) return;
    try {
      if (b.dataset.a === "eula") { await eulaFlow(); }
      if (b.dataset.a === "copy") { await navigator.clipboard.writeText(b.dataset.v); toast("Address copied", "ok"); }
      if (b.dataset.a === "cmd") { await post("/api/command", { command: b.dataset.v }); toast("Sent: " + b.dataset.v, "ok"); }
      if (b.dataset.a === "backup") { await post("/api/backups/create"); fastPoll(); }
    } catch (err) { toast(err.message, "err"); }
  };
  draw(S.st);
  return { onStatus: draw };
};

/* ---------- console ---------- */
VIEWS.console = el => {
  el.innerHTML = `<div class="page-h"><h1>Console</h1><label class="chk" style="margin:0"><input type="checkbox" id="follow" checked> Follow new output</label></div>
    <div class="console-wrap"><div class="log" id="log" tabindex="0"></div>
    <form class="cmdline" id="cf"><span>&gt;</span><input id="cmd" type="text" placeholder="Type a command, for example: say hello" autocomplete="off" spellcheck="false"></form></div>
    <div class="quick">${["list", "save-all", "whitelist reload", "tps"].map(c => `<button class="ghost sm mono" data-c="${c}">${c}</button>`).join("")}</div>`;
  const log = $("#log"), cmd = $("#cmd"), follow = $("#follow");
  let seq = 0, timer, hist = JSON.parse(sessionStorage.getItem("hist") || "[]"), hi = hist.length, dead = false;
  const cls = l => /^\[panel\]/.test(l) ? "pan" : /^> /.test(l) ? "cmd" : /\/ERROR\]|Exception|^\s+at [\w.$]+\(|\bSEVERE\b/.test(l) ? "err" : /\/WARN\]|\bWARNING\b/.test(l) ? "warn" : /joined the game/.test(l) ? "join" : "";
  async function tick() {
    if (dead) return;
    try {
      const d = await api("/api/console?since=" + seq);
      if (d.seq < seq) log.innerHTML = "";
      seq = d.seq;
      if (d.lines.length) {
        const frag = document.createDocumentFragment();
        for (const l of d.lines) { const div = document.createElement("div"); div.className = "l " + cls(l); div.textContent = l || " "; frag.append(div); }
        log.append(frag);
        while (log.childElementCount > 2000) log.firstChild.remove();
        if (follow.checked) log.scrollTop = log.scrollHeight;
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
  let path = S.filesPath, items = [], sel = new Set();
  el.innerHTML = `<div class="page-h"><div class="crumbs" id="crumbs"></div><div class="row">
      <button class="btn primary" id="upF">Upload files</button><button class="btn" id="upD">Upload folder</button><button class="btn" id="nf">New file</button><button class="btn" id="nd">New folder</button><button class="ghost" id="rf">Refresh</button></div></div>
    <div class="card flat drop" id="drop"><div class="selbar" id="selbar" hidden></div><div id="list"></div></div>
    <input type="file" id="fi" multiple hidden><input type="file" id="fd" webkitdirectory hidden>`;
  async function load(p = path) {
    try { const d = await api("/api/files/list?path=" + enc(p)); path = d.path; S.filesPath = path; items = d.items; sel.clear(); draw(); }
    catch (e) { toast(e.message, "err"); if (p) load(""); }
  }
  function draw() {
    const parts = path.split("/").filter(Boolean);
    $("#crumbs").innerHTML = `<a data-go="">server</a>` + parts.map((p, i) => `<i>/</i><a data-go="${esc(parts.slice(0, i + 1).join("/"))}">${esc(p)}</a>`).join("");
    const rows = items.map(i => {
      const p = join(path, i.name), isZip = /\.zip$/i.test(i.name);
      return `<tr data-n="${esc(i.name)}" class="${sel.has(i.name) ? "sel" : ""}"><td style="width:34px"><input type="checkbox" class="ck" ${sel.has(i.name) ? "checked" : ""} aria-label="Select ${esc(i.name)}"></td>
        <td class="n"><a data-a="open">${i.dir ? FOLDER : FILEI}${esc(i.name)}</a></td><td class="num">${i.dir ? "" : fmtBytes(i.size)}</td><td class="num">${fmtDate(i.mtime)}</td>
        <td class="act">${!i.dir && !BIN.test(i.name) ? `<button class="ghost sm" data-a="edit">Edit</button>` : ""}${isZip ? `<button class="ghost sm" data-a="unzip">Extract</button>` : ""}<button class="ghost sm" data-a="dl">Download</button><button class="ghost sm" data-a="rename">Rename</button><button class="ghost sm" data-a="del">Delete</button></td></tr>`;
    }).join("");
    $("#list").innerHTML = items.length ? `<table><thead><tr><th><input type="checkbox" id="all" aria-label="Select all"></th><th>Name</th><th class="num">Size</th><th class="num">Modified</th><th></th></tr></thead><tbody>${rows}</tbody></table>`
      : `<div class="empty">This folder is empty. Drop files here or use Upload.</div>`;
    if ($("#all")) $("#all").checked = sel.size === items.length && items.length > 0;
    const sb = $("#selbar"); sb.hidden = !sel.size;
    sb.innerHTML = `<b>${sel.size} selected</b><button class="btn sm" data-s="zip">Zip</button><button class="btn sm" data-s="move">Move</button><button class="btn sm" data-s="copy">Copy</button><button class="btn sm danger-ghost" data-s="del">Delete</button><button class="ghost sm" data-s="clear">Clear</button>`;
  }
  const selPaths = () => [...sel].map(n => join(path, n));
  async function del(names) {
    if (!await dialog({ title: `Delete ${names.length === 1 ? "“" + names[0] + "”" : names.length + " items"}?`, text: "This can't be undone.", ok: "Delete", danger: true })) return;
    try { await post("/api/files/delete", { paths: names.map(n => join(path, n)) }); } catch (e) { toast(e.message, "err"); }
    load();
  }
  el.onclick = async e => {
    const g = e.target.closest("[data-go]"); if (g) return load(g.dataset.go);
    const s = e.target.closest("[data-s]");
    if (s) {
      const k = s.dataset.s;
      try {
        if (k === "clear") { sel.clear(); draw(); }
        if (k === "del") del([...sel]);
        if (k === "zip") { const n = await dialog({ title: "Create zip", text: "Name of the zip file:", input: "", value: "archive.zip", ok: "Create zip" }); if (n) { await post("/api/files/zip", { paths: selPaths(), name: n }); fastPoll(); } }
        if (k === "move" || k === "copy") { const d = await dialog({ title: (k === "move" ? "Move" : "Copy") + " to folder", text: "Folder path inside the server folder (leave empty for the main folder):", input: "", value: path, ok: k === "move" ? "Move" : "Copy" }); if (d !== false) { await post("/api/files/transfer", { paths: selPaths(), dest: d, op: k }); load(); } }
      } catch (err) { toast(err.message, "err"); }
      return;
    }
    const tr = e.target.closest("tr[data-n]"); if (!tr) return;
    const name = tr.dataset.n, it = items.find(i => i.name === name), p = join(path, name);
    if (e.target.classList.contains("ck")) { e.target.checked ? sel.add(name) : sel.delete(name); return draw(); }
    const b = e.target.closest("[data-a]"); if (!b) return;
    const a = b.dataset.a;
    try {
      if (a === "open") { if (it.dir) load(p); else if (BIN.test(name)) location.href = "/api/files/download?path=" + enc(p); else editor(p); }
      if (a === "edit") editor(p);
      if (a === "dl") location.href = "/api/files/download?path=" + enc(p);
      if (a === "del") del([name]);
      if (a === "unzip") { await post("/api/files/unzip", { path: p }); fastPoll(); toast("Extracting…"); }
      if (a === "rename") { const n = await dialog({ title: "Rename", input: "", value: name, ok: "Rename" }); if (n && n !== name) { await post("/api/files/rename", { path: p, name: n }); load(); } }
    } catch (err) { toast(err.message, "err"); }
  };
  el.onchange = e => { if (e.target.id === "all") { sel = e.target.checked ? new Set(items.map(i => i.name)) : new Set(); draw(); } };

  async function editor(p) {
    let d;
    try { d = await api("/api/files/read?path=" + enc(p)); } catch (e) { return toast(e.message, "err"); }
    const m = $("#modal");
    m.innerHTML = `<div class="ov"><div class="dlg wide"><div class="row" style="margin-bottom:12px"><h2 class="grow mono" style="margin:0;font-size:14px;overflow:hidden;text-overflow:ellipsis">${esc(p)}</h2><span class="muted sm" id="dirty"></span><button class="btn" id="edX">Close</button><button class="btn primary" id="edS">Save</button></div><textarea class="editor" id="ed" spellcheck="false" wrap="off"></textarea></div></div>`;
    const ta = $("#ed"); ta.value = d.content; let orig = d.content;
    const dirty = () => ta.value !== orig;
    ta.oninput = () => { $("#dirty").textContent = dirty() ? "Unsaved changes" : ""; };
    const save = async () => { try { await post("/api/files/write", { path: p, content: ta.value, encoding: d.encoding, crlf: d.crlf }); orig = ta.value; ta.oninput(); toast("Saved " + p.split("/").pop(), "ok"); } catch (e) { toast(e.message, "err"); } };
    const close = async () => { if (dirty() && !await dialog({ title: "Discard your changes?", text: "You have unsaved edits.", ok: "Discard", danger: true })) return; m.innerHTML = ""; document.removeEventListener("keydown", keys, true); load(); };
    const keys = e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); } };
    document.addEventListener("keydown", keys, true);
    ta.onkeydown = e => { if (e.key === "Tab") { e.preventDefault(); ta.setRangeText("  ", ta.selectionStart, ta.selectionEnd, "end"); ta.oninput(); } };
    $("#edS").onclick = save; $("#edX").onclick = close;
    ta.focus(); ta.setSelectionRange(0, 0);
  }

  async function uploadAll(list) {
    if (!list.length) return;
    const dir = path, exist = new Set(items.map(i => i.name));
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
    if (S.view === "files") load(path === dir ? dir : path);
  }
  const send = (it, dir, u) => new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/files/upload?path=${enc(dir)}&name=${enc(it.name)}&overwrite=1`);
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
  $("#rf").onclick = () => load();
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
  return { onJob: () => load() };
};

/* ---------- plugins & mods (Modrinth) ---------- */
const LOADER_OPTS = { plugin: ["paper", "purpur", "spigot", "bukkit", "folia"], mod: ["fabric", "forge", "neoforge", "quilt"], datapack: ["datapack"] };
const TYPE_NAMES = { plugin: "Plugins", mod: "Mods", datapack: "Datapacks" };
VIEWS.plugins = el => {
  const P = { tab: "browse", type: localStorage.getItem("mc.type") || "plugin", loader: localStorage.getItem("mc.loader") || "paper", q: "", ver: (S.st && S.st.mc_version) || "", ignore: false, sort: "relevance", offset: 0, total: 0, hits: [], ids: new Set(), inst: [], dir: "", upd: {}, busy: false };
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
      const [r, q, cfg] = await Promise.all([api("/api/mr/installed?type=" + P.type), api("/api/queue"), api("/api/settings")]); P.inst = r.items; P.dir = r.dir;
      if ($("#qm")) $("#qm").checked = cfg.queue_mode;
      const waiting = q.items.filter(x => x.type === P.type);
      const queueCard = waiting.length ? `<div class="card flat" style="margin-bottom:16px"><table><thead><tr><th>Queued for the next restart</th><th>Replaces</th><th></th></tr></thead><tbody>${waiting.map(x => `<tr><td class="n mono sm">${esc(x.name)}</td><td class="mono sm muted">${esc(x.replaces.join(", "))}</td><td class="act"><button class="ghost sm" data-cq="${esc(x.id)}">Cancel</button></td></tr>`).join("")}</tbody></table></div>` : "";
      $("#pb").innerHTML = `${queueCard}<div class="card flat">${r.items.length ? `<table><thead><tr><th>Name</th><th class="num">Size</th><th>Status</th><th class="num">Enabled</th><th></th></tr></thead><tbody>${r.items.map(f => {
        const u = P.upd[f.name.replace(/\.disabled$/, "")];
        const st = f.queued ? `<span class="tag ok">Update queued</span>` : !u ? "" : !u.known ? `<span class="tag">Not on Modrinth</span>` : u.update ? `<span class="tag ok">${esc(u.current)} → ${esc(u.latest)}</span> <button class="btn sm primary" data-u="${esc(f.name)}" data-v="${esc(u.version_id)}" data-title="${esc(u.title)}">Update</button>` : `<span class="tag">Up to date</span>`;
        return `<tr><td class="n"><div>${esc(f.title || f.name)} ${f.version ? `<span class="muted sm">${esc(f.version)}</span>` : ""}</div>${f.title ? `<div class="muted sm mono">${esc(f.name)}</div>` : ""}</td><td class="num">${fmtBytes(f.size)}</td><td>${st}</td>
        <td class="num"><label class="sw"><input type="checkbox" data-tg="${esc(f.name)}" ${f.enabled ? "checked" : ""} aria-label="Enabled"><i></i></label></td><td class="act">${P.type !== "datapack" ? `<button class="ghost sm" data-rp="${esc(f.name)}">Replace jar</button>` : ""}<button class="ghost sm" data-rm="${esc(f.name)}">Remove</button></td></tr>`;
      }).join("")}</tbody></table>` : `<div class="empty">Nothing installed in <span class="mono">${esc(P.dir)}</span> yet. Browse Modrinth to add some.</div>`}</div>
      <p class="muted sm" style="margin-top:12px">Changes take effect after the next server restart.</p>`;
    } catch (e) { $("#pb").innerHTML = `<div class="card"><p style="color:var(--bad)">${esc(e.message)}</p></div>`; }
  }
  const show = () => { $$(".tabs button", el).forEach(b => b.classList.toggle("on", b.dataset.t === P.tab)); toolbar(); P.tab === "browse" ? browse() : installed(); };
  let deb;
  el.oninput = e => {
    if (e.target.id === "fq") { P.q = e.target.value; clearTimeout(deb); deb = setTimeout(() => browse(), 400); }
    if (e.target.id === "fv") { P.ver = e.target.value.trim(); clearTimeout(deb); deb = setTimeout(() => P.tab === "browse" ? browse() : null, 500); }
  };
  el.onchange = async e => {
    const id = e.target.id;
    if (id === "qm") { try { await post("/api/settings", { queue_mode: e.target.checked }); } catch (err) { toast(err.message, "err"); } }
    if (id === "jf") {
      const files = [...e.target.files]; e.target.value = "";
      for (const f of files) await uploadJar(f, P.type, P.replacing);
      P.upd = {}; installed();
    }
    if (id === "ft") { P.type = e.target.value; P.loader = LOADER_OPTS[P.type][0]; localStorage.setItem("mc.type", P.type); localStorage.setItem("mc.loader", P.loader); P.upd = {}; show(); }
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
      if (b.dataset.i) {
        const mode = P.ids.has(b.dataset.i) && P.type !== "datapack" ? await updateMode() : "";
        if (mode === null) return;
        b.disabled = true; b.textContent = "Installing…"; await post("/api/mr/install", { project_id: b.dataset.i, title: b.dataset.title, type: P.type, loader: P.loader, version: P.ver, ignore_version: P.ignore, mode }); fastPoll();
      }
      if (b.id === "addJar" || b.dataset.rp) { P.replacing = b.dataset.rp || ""; $("#jf").multiple = !P.replacing; $("#jf").click(); }
      if (b.dataset.cq) { await post("/api/queue/cancel", { id: b.dataset.cq }); installed(); }
      if (b.dataset.rm && await dialog({ title: "Remove " + b.dataset.rm + "?", text: "The file is deleted from the server. Its config folder stays.", ok: "Remove", danger: true })) { await post("/api/mr/remove", { type: P.type, name: b.dataset.rm }); installed(); }
      if (b.id === "chk") { b.disabled = true; b.textContent = "Checking…"; const r = await api(`/api/mr/updates?type=${P.type}&loader=${P.loader}&version=${enc(P.ver)}`); P.upd = Object.fromEntries(r.items.map(x => [x.file, x])); const n = r.items.filter(x => x.update).length; toast(n ? `${n} update${n > 1 ? "s" : ""} available` : "Everything is up to date", n ? "" : "ok"); await installed(); b.disabled = false; b.textContent = "Check for updates"; }
      if (b.dataset.u) {
        const mode = P.type !== "datapack" ? await updateMode() : "";
        if (mode === null) return;
        b.disabled = true; b.textContent = "Updating…"; await post("/api/mr/update", { type: P.type, file: b.dataset.u, version_id: b.dataset.v, title: b.dataset.title, mode }); fastPoll();
      }
    } catch (err) { toast(err.message, "err"); if (b.id === "chk") { b.disabled = false; b.textContent = "Check for updates"; } else if (P.tab === "browse") browse(); }
  };
  show();
  return { onJob: j => { if (P.tab === "installed") { if (/^(Update|Install)/.test(j.title)) P.upd = {}; installed(); } else browse(); } };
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
  el.innerHTML = `<div class="page-h"><h1>Backups</h1><button class="btn primary" id="bn">Back up now</button></div><div class="card flat" id="bl"></div>
    <p class="muted sm" style="margin-top:12px">Backups are zip files stored in the panel's <span class="mono">backups</span> folder, next to panel.py. Logs and cache are skipped. The world is saved and paused while a backup of a running server is made.</p>`;
  async function load() {
    try {
      const d = await api("/api/backups");
      $("#bl").innerHTML = d.items.length ? `<table><thead><tr><th>Backup</th><th class="num">Size</th><th class="num">Created</th><th></th></tr></thead><tbody>${d.items.map(b => `<tr><td class="n mono">${esc(b.name)}</td><td class="num">${fmtBytes(b.size)}</td><td class="num">${fmtDate(b.mtime)}</td><td class="act"><button class="ghost sm" data-d="${esc(b.name)}">Download</button><button class="ghost sm" data-r="${esc(b.name)}">Restore</button><button class="ghost sm" data-x="${esc(b.name)}">Delete</button></td></tr>`).join("")}</tbody></table>` : `<div class="empty">No backups yet. Press “Back up now”, or turn on scheduled backups in Schedule.</div>`;
    } catch (e) { toast(e.message, "err"); }
  }
  $("#bn").onclick = async () => { try { await post("/api/backups/create"); fastPoll(); toast("Backup started"); } catch (e) { toast(e.message, "err"); } };
  el.onclick = async e => {
    const b = e.target.closest("button[data-d],button[data-r],button[data-x]"); if (!b) return;
    try {
      if (b.dataset.d) location.href = "/api/backups/download?name=" + enc(b.dataset.d);
      if (b.dataset.x && await dialog({ title: "Delete this backup?", text: esc(b.dataset.x), ok: "Delete", danger: true })) { await post("/api/backups/delete", { name: b.dataset.x }); load(); }
      if (b.dataset.r && await dialog({ title: "Restore this backup?", text: "Files from the backup replace the current ones in the server folder. A safety backup of the current state is made first. The server must be stopped.", ok: "Restore", danger: true })) { await post("/api/backups/restore", { name: b.dataset.r }); fastPoll(); }
    } catch (err) { toast(err.message, "err"); }
  };
  load();
  return { onJob: load };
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
        <label class="chk"><input type="checkbox" id="bbr" ${c.backup_before_restart ? "checked" : ""}> Back up the world before each restart</label>
        <div class="row" style="margin-top:6px"><button class="btn" id="rn">Restart now</button></div></div>
      <div class="card"><h2>Scheduled backups</h2>
        <label class="chk"><input type="checkbox" id="be" ${c.backup_enabled ? "checked" : ""}> Back up every day</label>
        <div class="grid2"><label class="f"><span>Time</span><input type="time" id="bt" value="${c.backup_time}"></label>
        <label class="f"><span>Keep the newest</span><input type="number" id="bk" min="1" max="100" value="${c.backup_keep}"></label></div>
        <p class="muted sm">Older automatic backups are deleted. Manual backups are never removed.</p></div>
      <div class="card"><h2>Reliability</h2>
        <label class="chk"><input type="checkbox" id="crash" ${c.restart_on_crash ? "checked" : ""}> Restart the server if it crashes</label>
        <label class="chk"><input type="checkbox" id="auto" ${c.auto_start ? "checked" : ""}> Start the server when the panel starts</label>
        <p class="muted sm">A crash loop (4 crashes in 10 minutes) pauses auto-restart.</p></div>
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
      try { c = await post("/api/settings", { restart_times: c.restart_times, restart_warn: c.restart_warn, backup_before_restart: c.backup_before_restart, backup_enabled: c.backup_enabled, backup_time: c.backup_time, backup_keep: c.backup_keep, restart_on_crash: c.restart_on_crash, auto_start: c.auto_start }); toast("Schedule saved", "ok"); draw(); }
      catch (err) { toast(err.message, "err"); }
    }
  };
  function keep() {
    if (!$("#warn")) return;
    Object.assign(c, { restart_warn: $("#warn").checked, backup_before_restart: $("#bbr").checked, backup_enabled: $("#be").checked, backup_time: $("#bt").value || c.backup_time, backup_keep: +$("#bk").value || c.backup_keep, restart_on_crash: $("#crash").checked, auto_start: $("#auto").checked });
  }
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
      <label class="f"><span>Jar file (inside the server folder)</span><input type="text" id="jar" value="${esc(c.jar)}"></label>
      <label class="f"><span>Minimum memory (-Xms)</span><input type="text" id="xms" value="${esc(c.xms)}"></label>
      <label class="f"><span>Maximum memory (-Xmx)</span><input type="text" id="xmx" value="${esc(c.xmx)}"></label></div>
      <label class="f"><span>Extra Java arguments</span><textarea id="jvm_args" rows="4" spellcheck="false">${esc(c.jvm_args)}</textarea></label>
      <div class="row" style="margin:-6px 0 14px"><button class="btn sm" id="aikar">Use Aikar's flags</button><button class="ghost sm" id="clrj">Clear</button><button class="ghost sm" id="tj">Test Java</button><span class="muted sm" id="jr"></span></div>
      <label class="f"><span>Server arguments</span><input type="text" id="server_args" value="${esc(c.server_args)}"></label>
      <label class="f"><span>Full command (preview)</span><div class="mono sm" id="cmdp" style="background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:10px 12px;word-break:break-all"></div></label>
      <div class="grid2"><label class="f"><span>Server folder</span><input type="text" id="server_dir" value="${esc(c.server_dir)}"><div class="muted sm" style="margin-top:4px">Currently ${esc(c.server_dir_abs)}</div></label>
      <label class="f"><span>Seconds to wait before force-stopping</span><input type="number" id="stop_timeout" min="10" value="${c.stop_timeout}"></label></div>
      <div class="row end"><button class="btn primary" id="save">Save launch settings</button></div></div>
    <div class="card"><h2>Panel</h2>
      <div class="grid2"><label class="f"><span>Listen address</span><input type="text" id="host" value="${esc(c.host)}"></label><label class="f"><span>Port</span><input type="number" id="port" value="${c.port}"></label></div>
      <p class="muted sm" style="margin-bottom:14px">0.0.0.0 makes the panel reachable from other PCs on your network. Address and port changes apply after the panel restarts.</p>
      <div class="row end" style="margin-bottom:22px"><button class="btn" id="savep">Save panel settings</button></div>
      <h2 style="margin-bottom:10px">Change password</h2>
      <div class="grid2"><label class="f"><span>Current password</span><input type="password" id="pw0" autocomplete="current-password"></label><label class="f"><span>New password</span><input type="password" id="pw1" autocomplete="new-password"></label></div>
      <div class="row end"><button class="btn" id="pwb">Change password</button></div></div>
    <div class="card" style="margin-top:16px"><h2>Panel updates</h2>
      <p class="muted sm" style="margin-bottom:12px">Pulls the newest panel from the GitHub repository named in <span class="mono">github_repo.txt</span>. Your servers, worlds, backups and settings are not touched. Stop the server first.</p>
      <div class="row"><button class="btn" id="upc">Check GitHub</button><button class="btn primary" id="upa" disabled>Update now</button><span class="muted sm" id="upr"></span></div></div>`;
    preview(); loadVersions();
  }
  async function loadVersions() {
    const sel = $("#jv"); sel.innerHTML = "<option>Loading…</option>";
    try { const d = await api("/api/jar/versions?type=" + val("jt")); sel.innerHTML = d.versions.slice(0, 80).map(v => `<option>${esc(v)}</option>`).join(""); }
    catch (e) { sel.innerHTML = "<option value=''>Unavailable</option>"; toast(e.message, "err"); }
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
  el.onchange = e => { if (e.target.id === "jt") loadVersions(); };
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
      if (id === "aikar") { $("#jvm_args").value = AIKAR; $("#xms").value = val("xmx"); preview(); toast("Aikar's flags applied. Minimum memory now matches maximum, as these flags expect."); }
      if (id === "clrj") { $("#jvm_args").value = ""; preview(); }
      if (id === "tj") { const r = await api("/api/java"); $("#jr").textContent = r.text.split("\n")[0]; $("#jr").style.color = r.ok ? "var(--ok)" : "var(--bad)"; }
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
        if (S.st.state !== "offline") return toast("Stop the server first", "err");
        if (!await dialog({ title: "Update the panel?", text: "The panel restarts and you log in again. The previous program files are kept in the panel-backups folder.", ok: "Update" })) return;
        $("#upa").disabled = true; $("#upr").textContent = "Downloading…";
        const r = await post("/api/update/apply");
        if (!r.changed.length) { $("#upr").textContent = "Already up to date"; return; }
        $("#upr").textContent = "Updated. Restarting the panel…";
        setTimeout(() => location.reload(), 6000);
      }
      if (id === "pwb") { await post("/api/auth/password", { old: val("pw0"), new: val("pw1") }); $("#pw0").value = $("#pw1").value = ""; toast("Password changed", "ok"); }
    } catch (err) { toast(err.message, "err"); }
  };
  api("/api/settings").then(r => { c = r; draw(); });
  return { onJob: j => { if (/^Install/.test(j.title)) api("/api/settings").then(r => { c = r; $("#jar") && ($("#jar").value = r.jar); preview(); }); } };
};

init();
