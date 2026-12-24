/* RankScope frontend — plain JS, no build step. */
const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
let STATUS = null;
let charts = [];
let pollTimer = null;

// ---------- utils ----------
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (n) => (n == null ? "—" : Number(n).toLocaleString());
const fmt = (n) => {
  if (n == null) return "—";
  n = Number(n);
  if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, "") + "B";
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
  if (Math.abs(n) >= 1e4) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
  return n.toLocaleString();
};
const money = (n) => (n == null ? "—" : "$" + fmt(Math.round(n)));
const ago = (ts) => {
  if (!ts) return "never";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return Math.round(s / 60) + " min ago";
  if (s < 86400) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " d ago";
};
const store = {
  get(k, d) { try { const v = localStorage.getItem("rs." + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("rs." + k, JSON.stringify(v)); } catch {} },
};
function toast(msg, err = false) {
  if (msg === "__stale__" || /: __stale__$/.test(msg)) return;  // the page changed; nothing to say about the old one
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  clearTimeout(t._t);
  t._t = setTimeout(() => t.classList.add("hidden"), 3800);
}
let navSeq = 0;  // bumps on every page change; late responses from an old page are dropped
const inflight = new Map();  // identical saves already on their way (double clicks share one request)
function api(path, opts = {}) {
  const o = { headers: { "Content-Type": "application/json" }, ...opts };
  if (o.body && typeof o.body !== "string") o.body = JSON.stringify(o.body);
  const isGet = !o.method || o.method === "GET";
  if (isGet) return apiSend(path, o, true);
  const key = `${o.method} ${path} ${o.body || ""}`;
  if (inflight.has(key)) return inflight.get(key);
  const pr = apiSend(path, o, false).finally(() => inflight.delete(key));
  inflight.set(key, pr);
  return pr;
}
async function apiSend(path, o, isGet) {
  const seq = navSeq;
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch {}
  if (seq !== navSeq && (isGet || r.ok)) throw new Error("__stale__");  // a save still went through; only its old page is gone
  if (r.status === 401 && !path.startsWith("/api/auth")) { showAuth(); throw new Error("Please log in"); }
  if (!r.ok) {
    let d = data?.detail;
    if (Array.isArray(d)) d = d.map((x) => x.msg).join("; ");
    throw new Error(d || `Request failed (${r.status})`);
  }
  const saved = Number(r.headers.get("X-Saved-At"));
  if (isGet && saved) savedNote(saved);
  return data;
}

// Results that came from RankScope's saved copy (to save DataForSEO credit) say how old they are.
function savedNote(ts) {
  if (Date.now() / 1000 - ts < 3600) return;
  let n = $("#savedNote");
  if (n && Number(n.dataset.seq) === navSeq && Number(n.dataset.ts) <= ts) return;  // already showing an older one
  if (!n || !view.contains(n)) { n = document.createElement("div"); n.id = "savedNote"; n.className = "saved-note"; view.prepend(n); }
  n.dataset.seq = navSeq; n.dataset.ts = ts;
  n.textContent = `Showing saved results from ${ago(ts)}. New data is fetched automatically when they expire.`;
}

// A button that was clicked, so it can be switched back on if its request fails without its own error handling.
let lastBtn = null;
document.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) lastBtn = { b, text: b.innerHTML }; }, true);
window.addEventListener("unhandledrejection", (e) => {
  const m = e.reason?.message || String(e.reason || "");
  if (m === "__stale__" || m === "Please log in") { e.preventDefault(); return; }
  e.preventDefault();
  toast(m || "Something went wrong. Try again.", true);
  if (lastBtn && lastBtn.b.isConnected && lastBtn.b.disabled) { lastBtn.b.disabled = false; lastBtn.b.innerHTML = lastBtn.text; }
});

// A page with unsaved typing registers a function here; it runs before leaving the page or closing the tab.
let leaveHook = null;
window.addEventListener("pagehide", () => { if (leaveHook) leaveHook(true); });
window.addEventListener("beforeunload", (e) => { if (leaveHook && leaveHook(true) === false) { e.preventDefault(); e.returnValue = ""; } });
function loc() {
  const code = Number($("#locSelect").value);
  const l = STATUS.locations.find((x) => x.code === code);
  const area = store.get("area:" + code, null);  // optional city / ZIP inside the country (picker in explorer.js)
  return { location: code, language: l ? l.lang : STATUS.default_language, ...(area ? { area: area.name } : {}) };
}
const qs = (o) => new URLSearchParams(o).toString();
function hashParams() {
  const [, q = ""] = location.hash.split("?");
  return Object.fromEntries(new URLSearchParams(q));
}
function setHashParams(viewName, params) {
  const h = `#/${viewName}?${qs(params)}`;
  if (location.hash !== h) history.replaceState(null, "", h);
}
function destroyCharts() { charts.forEach((c) => c.destroy()); charts = []; }

function kdColor(kd) {
  if (kd == null) return "#c4c8d0";
  if (kd < 15) return "#1a9e5c";
  if (kd < 30) return "#6cc04a";
  if (kd < 50) return "#e8b400";
  if (kd < 70) return "#f07a1a";
  return "#d93f3f";
}
const kd = (v) => `<span class="kd" style="--c:${kdColor(v)}">${v == null ? "—" : v}</span>`;
const intent = (v) => (v ? `<span class="chip ${esc(v)}">${esc(v).slice(0, 4)}.</span>` : "");
function spark(trend, w = 70, h = 22) {
  if (!trend || trend.length < 2) return "";
  const v = trend.map((t) => (typeof t === "number" ? t : t.volume));
  const max = Math.max(...v, 1), min = Math.min(...v);
  const pts = v.map((x, i) => `${(i / (v.length - 1)) * w},${h - 2 - ((x - min) / (max - min || 1)) * (h - 4)}`).join(" ");
  return `<svg class="spark" width="${w}" height="${h}"><polyline fill="none" stroke="#2f6fec" stroke-width="1.5" points="${pts}"/></svg>`;
}
function posSpark(history, w = 80, h = 22) {
  const v = history.map((x) => x.position ?? 101);
  if (v.length < 2) return "";
  const max = Math.max(...v), min = Math.min(...v);
  const pts = v.map((x, i) => `${(i / (v.length - 1)) * w},${2 + ((x - min) / (max - min || 1)) * (h - 4)}`).join(" ");
  return `<svg class="spark" width="${w}" height="${h}"><polyline fill="none" stroke="#ff642d" stroke-width="1.5" points="${pts}"/></svg>`;
}
// Links from scraped pages and APIs: only http(s), relative paths and mailto/tel may become real links.
const safeHref = (u) => { const s = String(u || "").trim(); return /^(https?:|mailto:|tel:|\/|#|\?)/i.test(s) || !/^[a-z][a-z0-9+.-]*:/i.test(s.replace(/[\s\u0000-\u001f]/g, "")) ? s : "#"; };
// ...and a page-wide net for every other spot that builds <a href="${esc(x.url)}">: a javascript:/data:/vbscript: link never runs.
["click", "auxclick"].forEach((ev) => document.addEventListener(ev, (e) => {
  const a = e.target.closest && e.target.closest("a[href]");
  if (a && !a.hasAttribute("download") && /^\s*(javascript|data|vbscript):/i.test(a.getAttribute("href").replace(/[\u0000-\u001f\s]/g, ""))) { e.preventDefault(); e.stopImmediatePropagation(); }
}, true));
const urlCell = (u) => (u ? `<a href="${esc(safeHref(u))}" target="_blank" rel="noopener" title="${esc(u)}">${esc(String(u).replace(/^https?:\/\//, ""))}</a>` : "—");
const domainLink = (d) => `<a href="#/explorer?d=${encodeURIComponent(d)}">${esc(d)}</a>`;
const kwLink = (k) => `<a href="#/keywords?q=${encodeURIComponent(k)}">${esc(k)}</a>`;
const loading = (msg = "Loading…") => `<div class="loading">${esc(msg)}</div>`;
const errorBox = (e) => ((e && e.message === "__stale__") ? "" : `<div class="error-box">${esc(e.message || e)}</div>`);

// ---------- table component ----------
function makeTable(el, { columns, rows, pageSize = 50, csv = "export", selectable = false, empty = "No data" }) {
  const st = { sort: null, dir: -1, page: 0, rows, selected: new Set(), filters: {} };
  const raw = (r, c) => { const v = r[c.key]; return v == null ? "" : typeof v === "object" ? "" : String(v); };
  function render() {
    let data = st.rows.slice();
    for (const [k, v] of Object.entries(st.filters)) { const c = columns.find((x) => x.key === k); data = data.filter((r) => raw(r, c) === v); }
    if (st.sort) {
      const c = columns.find((c) => c.key === st.sort);
      const get = c.value || ((r) => r[c.key]);
      data.sort((a, b) => {
        const x = get(a), y = get(b);
        if (x == null && y == null) return 0;
        if (x == null) return 1;
        if (y == null) return -1;
        return (typeof x === "string" ? x.localeCompare(y) : x - y) * st.dir;
      });
    }
    const pages = Math.max(1, Math.ceil(data.length / pageSize));
    st.page = Math.min(st.page, pages - 1);
    const slice = data.slice(st.page * pageSize, (st.page + 1) * pageSize);
    const head = (selectable ? `<th style="width:28px"><input type="checkbox" data-all></th>` : "") +
      columns.map((c) => `<th class="${c.num ? "num" : ""}" data-k="${c.key}">${esc(c.label)} <span class="arrow">${st.sort === c.key ? (st.dir > 0 ? "▲" : "▼") : ""}</span></th>`).join("");
    const body = slice.length
      ? slice.map((r, i) => `<tr>${selectable ? `<td><input type="checkbox" data-i="${st.rows.indexOf(r)}" ${st.selected.has(st.rows.indexOf(r)) ? "checked" : ""}></td>` : ""}${columns
          .map((c) => `<td class="${c.num ? "num" : ""} ${c.cls || ""}">${c.render ? c.render(r) : esc(r[c.key])}</td>`).join("")}</tr>`).join("")
      : `<tr><td colspan="${columns.length + (selectable ? 1 : 0)}" class="empty">${esc(empty)}</td></tr>`;
    const fl = Object.entries(st.filters);
    el.innerHTML = `${fl.length ? `<div class="tbl-filters" style="display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px">${fl.map(([k, v]) => `<span class="chip" style="cursor:pointer" data-unf="${esc(k)}">${esc(columns.find((c) => c.key === k).label)}: <b>${esc(v)}</b> ✕</span>`).join("")}<button class="link-btn" data-unf="*" style="font-size:12px">Clear all</button></div>` : ""}<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>
      <div class="tbl-foot"><span>${num(data.length)} rows${selectable && st.selected.size ? ` · ${st.selected.size} selected` : ""}</span>
      <span>${pages > 1 ? `<button class="btn secondary small" data-p="-1" ${st.page === 0 ? "disabled" : ""}>‹</button> ${st.page + 1} / ${pages} <button class="btn secondary small" data-p="1" ${st.page >= pages - 1 ? "disabled" : ""}>›</button> &nbsp;` : ""}
      <button class="btn secondary small" data-csv>Export CSV</button></span></div>`;
    el.querySelectorAll("th[data-k]").forEach((th) => (th.onclick = () => {
      const k = th.dataset.k;
      if (st.sort === k) st.dir *= -1; else { st.sort = k; st.dir = columns.find((c) => c.key === k).num ? -1 : 1; }
      render();
    }));
    el.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => { st.page += Number(b.dataset.p); render(); }));
    el.querySelectorAll("[data-unf]").forEach((b) => (b.onclick = () => { if (b.dataset.unf === "*") st.filters = {}; else delete st.filters[b.dataset.unf]; st.page = 0; render(); }));
    // Click any text cell to show only rows with the same value (sort by clicking a column header)
    el.querySelectorAll("tbody tr").forEach((tr, ri) => tr.querySelectorAll("td").forEach((td, ci) => {
      const c = columns[ci - (selectable ? 1 : 0)];
      if (!c || c.num || c.nofilter) return;
      const r = slice[ri]; if (!r) return;
      const v = raw(r, c); if (!v || v.length > 60) return;
      td.style.cursor = "pointer"; td.title = `Show only “${v}”`;
      td.addEventListener("click", (e) => { if (e.target.closest("a,button,input,select,textarea")) return; st.filters[c.key] = v; st.page = 0; render(); });
    }));
    el.querySelector("[data-csv]").onclick = () => exportCsv(csv, columns, data);
    el.querySelectorAll("input[data-i]").forEach((cb) => (cb.onchange = () => { const i = Number(cb.dataset.i); cb.checked ? st.selected.add(i) : st.selected.delete(i); render(); }));
    const all = el.querySelector("input[data-all]");
    if (all) all.onchange = () => { slice.forEach((r) => { const i = st.rows.indexOf(r); all.checked ? st.selected.add(i) : st.selected.delete(i); }); render(); };
  }
  render();
  return {
    setRows(r) { st.rows = r; st.page = 0; st.selected.clear(); render(); },
    refresh() { render(); },
    selected() { return [...st.selected].map((i) => st.rows[i]); },
  };
}
function exportCsv(name, columns, rows) {
  const cell = (v) => { v = v == null ? "" : Array.isArray(v) ? v.join(" | ") : typeof v === "object" ? JSON.stringify(v) : String(v); return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v; };
  const lines = [columns.map((c) => cell(c.label)).join(",")].concat(rows.map((r) => columns.map((c) => cell(c.csv ? c.csv(r) : c.value ? c.value(r) : r[c.key])).join(",")));
  const blob = new Blob(["﻿" + lines.join("\n")], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${name}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}
const kwColumns = (extra = []) => [
  { key: "keyword", label: "Keyword", render: (r) => kwLink(r.keyword), cls: "kw" },
  { key: "intent", label: "Intent", render: (r) => intent(r.intent) },
  { key: "volume", label: "Volume", num: true, render: (r) => num(r.volume) },
  { key: "trend", label: "Trend", render: (r) => spark(r.trend), value: (r) => (r.trend?.length ? r.trend.at(-1).volume - r.trend[0].volume : null), csv: (r) => (r.trend || []).map((t) => t.volume).join(" ") },
  { key: "kd", label: "KD %", num: true, render: (r) => kd(r.kd) },
  { key: "cpc", label: "CPC", num: true, render: (r) => (r.cpc ? "$" + r.cpc.toFixed(2) : "—") },
  { key: "competition", label: "Comp.", num: true, render: (r) => (r.competition ?? "—") },
  ...extra,
];

function searchForm(placeholder, value, btn = "Search", extra = "") {
  return `<form class="searchbar" id="sf"><input type="text" id="q" placeholder="${esc(placeholder)}" value="${esc(value || "")}" autocomplete="off">${extra}<button class="btn">${esc(btn)}</button></form>`;
}

// ---------- views ----------
const views = {};
const rankEvery = () => { const h = STATUS.rank_interval_hours; return h === 24 ? "every day" : h === 168 ? "every week" : h % 24 ? `every ${h} hours` : `every ${h / 24} days`; };

const kpi = (label, value, note = "", accent = false) => `<div class="card kpi"><div class="label">${esc(label)}</div><div class="value ${accent ? "accent" : ""}">${value}</div><div class="note">${esc(note)}</div></div>`;
const emptyState = (msg) => ($("#out").innerHTML = `<div class="card empty">${esc(msg)}</div>`);

const kdLabel = (v) => (v == null ? "" : v < 15 ? "Very easy" : v < 30 ? "Easy" : v < 50 ? "Possible" : v < 70 ? "Difficult" : v < 85 ? "Hard" : "Very hard");

function addTrackButton(container, table) {
  const bar = document.createElement("div");
  bar.className = "filters";
  bar.style.justifyContent = "flex-end";
  bar.id = "trkBar";
  bar.innerHTML = `<span class="muted" style="font-size:12px">Selected keywords:</span>
    <select id="kwList"><option value="">Add to keyword list…</option><option value="new">+ New list…</option></select><button class="btn secondary small" id="kwListBtn">Save</button>
    <select id="trkProj"><option value="">Track in project…</option></select><button class="btn secondary small" id="trkBtn">Track</button>`;
  container.appendChild(bar);
  api("/api/projects").then((r) => { $("#trkProj").innerHTML += r.items.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join(""); });
  api("/api/lists").then((r) => { $("#kwList").innerHTML += r.items.map((l) => `<option value="${l.id}">${esc(l.name)} (${l.n})</option>`).join(""); });
  $("#kwListBtn").onclick = async () => {
    let lid = $("#kwList").value;
    const sel = table.selected();
    if (!sel.length) return toast("Tick some keywords first.", true);
    if (!lid) return toast("Pick a keyword list first.", true);
    if (lid === "new") {
      const name = prompt("Name for the new keyword list:");
      if (!name) return;
      lid = (await api("/api/lists", { method: "POST", body: { name } })).id;
    }
    const r = await api(`/api/lists/${lid}/items`, { method: "POST", body: { keywords: sel } });
    toast(`${r.added} keyword(s) saved to the list.`);
  };
  $("#trkBtn").onclick = async () => {
    const pid = $("#trkProj").value, sel = table.selected();
    if (!pid) return toast("Pick a tracking project first (create one in Position Tracking).", true);
    if (!sel.length) return toast("Tick some keywords first.", true);
    const r = await api(`/api/projects/${pid}/keywords`, { method: "POST", body: { keywords: sel.map((k) => k.keyword) } });
    toast(`${r.added} keyword(s) added to tracking.`);
  };
}

views.tracking = async (p) => {
  if (p.id) return projectView(Number(p.id));
  view.innerHTML = `<h1>Position Tracking</h1><p class="sub">Track your Google rankings for the keywords that matter, checked ${rankEvery()}.</p>
    <div class="grid g2" style="grid-template-columns:1.3fr 1fr">
      <div class="card"><h2>Projects</h2><div id="plist">${loading()}</div></div>
      <div class="card"><h2>New project</h2>
        <form id="pf" class="grid" style="gap:10px">
          <input type="text" id="pdomain" placeholder="Domain to track, e.g. example.com" required>
          <input type="text" id="pname" placeholder="Project name (optional)">
          <div style="display:flex;gap:8px"><select id="pdev" style="flex:1"><option value="desktop">Desktop</option><option value="mobile">Mobile</option></select>
          <span class="muted" style="align-self:center;font-size:12px">Database: ${esc($("#locSelect").selectedOptions[0]?.text || "")}</span></div>
          <textarea id="pkws" placeholder="Keywords, one per line"></textarea>
          <button class="btn">Create &amp; check rankings</button>
        </form></div>
    </div>`;
  const recBody = () => ({ ...loc(), domain: $("#pdomain").value.trim(), area: areaName($("#parea").value), competitors: $("#pcomp").value.split(/\n|,/).map((x) => x.trim()).filter(Boolean) });
  const ST = { AL: "Alabama", AK: "Alaska", AZ: "Arizona", AR: "Arkansas", CA: "California", CO: "Colorado", CT: "Connecticut", DE: "Delaware", FL: "Florida", GA: "Georgia", HI: "Hawaii", ID: "Idaho", IL: "Illinois", IN: "Indiana", IA: "Iowa", KS: "Kansas", KY: "Kentucky", LA: "Louisiana", ME: "Maine", MD: "Maryland", MA: "Massachusetts", MI: "Michigan", MN: "Minnesota", MS: "Mississippi", MO: "Missouri", MT: "Montana", NE: "Nebraska", NV: "Nevada", NH: "New Hampshire", NJ: "New Jersey", NM: "New Mexico", NY: "New York", NC: "North Carolina", ND: "North Dakota", OH: "Ohio", OK: "Oklahoma", OR: "Oregon", PA: "Pennsylvania", RI: "Rhode Island", SC: "South Carolina", SD: "South Dakota", TN: "Tennessee", TX: "Texas", UT: "Utah", VT: "Vermont", VA: "Virginia", WA: "Washington", WV: "West Virginia", WI: "Wisconsin", WY: "Wyoming" };
  areaPicker($("#pareaK"), $("#parea"), $("#pareaL")); prefillArea($("#pareaK"), $("#parea"));
  const areaName = (v) => { const m = (v || "").trim().match(/^(.+?),\s*([A-Za-z]{2})$/); return m && ST[m[2].toUpperCase()] ? `${m[1].trim()},${ST[m[2].toUpperCase()]},United States` : (v || "").trim(); };
  $("#pFindC").onclick = async () => {
    if (!$("#pdomain").value.trim()) return toast("Enter the website first", true);
    const bt = $("#pFindC"); bt.disabled = true; bt.textContent = "Looking…";
    try {
      const r = await api("/api/projects/find-competitors", { method: "POST", body: recBody() });
      if (!r.items.length) toast("No competitors found for this site yet.", true);
      else { const cur = recBody().competitors; $("#pcomp").value = [...new Set([...cur, ...r.items.map((x) => x.domain)])].slice(0, 5).join("\n"); toast(`Added ${r.items.length} competitors. Edit the list if needed.`); }
    } catch (e) { toast(e.message, true); }
    bt.disabled = false; bt.textContent = "🔍 Find my competitors";
  };
  $("#pRec").onclick = async () => {
    if (!$("#pdomain").value.trim()) return toast("Enter the website first", true);
    const bt = $("#pRec"), out = $("#pRecOut"); bt.disabled = true; bt.textContent = "Scanning your site and competitors…";
    out.innerHTML = loading("Checking what you and your competitors rank for on Google. About 30 seconds…");
    try {
      const r = await api("/api/projects/recommend-keywords", { method: "POST", body: recBody() });
      if (!r.items.length) { out.innerHTML = `<p class="muted">No keyword data yet for these sites.${r.errors.length ? " " + esc(r.errors.join("; ")) : ""}</p>`; }
      else {
        const gc = { "Local search": "#0f766e", "Almost there": "var(--good)", "Competitor gap": "#c2410c", Protect: "#1d4ed8", "Deep in results": "var(--muted)", "Blog idea": "#7c3aed" };
        out.innerHTML = `<div class="card" style="padding:12px;margin:4px 0;max-height:420px;overflow:auto">
          <p class="muted" style="font-size:12px;margin:0 0 6px">Best ${r.items.length} keywords from ${esc(r.domain)}${r.competitors.length ? " and " + r.competitors.map(esc).join(", ") : ""}. Brand names left out. ${esc(r.note || "")}</p>
          <table style="font-size:12px"><thead><tr><th></th><th>Keyword</th><th class="num">Searches/mo</th><th class="num">Difficulty</th><th class="num">You</th><th>Why</th></tr></thead><tbody>
          ${r.items.map((x, i) => `<tr><td><input type="checkbox" data-k="${i}" ${i < 25 ? "checked" : ""}></td><td><b>${esc(x.keyword)}</b><div style="color:${gc[x.group] || "inherit"};font-size:11px">${esc(x.group)}</div></td>
            <td class="num">${num(x.volume)}</td><td class="num">${x.kd ?? "—"}</td><td class="num">${x.ours ? "#" + x.ours : "—"}</td><td class="muted">${esc(x.why)}</td></tr>`).join("")}</tbody></table>
          <button type="button" class="btn small" id="pUse" style="margin-top:8px">Use selected keywords</button></div>`;
        $("#pUse").onclick = () => {
          const pick = [...out.querySelectorAll("[data-k]:checked")].map((c) => r.items[Number(c.dataset.k)].keyword);
          const cur = $("#pkws").value.split("\n").map((x) => x.trim()).filter(Boolean);
          $("#pkws").value = [...new Set([...cur, ...pick])].join("\n"); toast(`${pick.length} keywords added below.`);
        };
      }
    } catch (e) { out.innerHTML = errorBox(e); }
    bt.disabled = false; bt.textContent = "✨ Recommend keywords";
  };
  $("#pf").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/projects", { method: "POST", body: { rank_area: $("#pareaK").value === "country" ? "" : areaName($("#parea").value), domain: $("#pdomain").value, name: $("#pname").value, device: $("#pdev").value, keywords: $("#pkws").value.split("\n"), ...loc() } });
      location.hash = `#/tracking?id=${r.id}`;
    } catch (err) { toast(err.message, true); }
  };
  const r = await api("/api/projects");
  $("#plist").innerHTML = r.items.length ? r.items.map((x) => `<div class="list-row"><div class="grow"><a href="#/tracking?id=${x.id}"><b>${esc(x.name)}</b></a><div class="muted" style="font-size:12px">${esc(x.domain)} · ${x.keyword_count} keywords · ${esc(x.device)} · ${locName(x.location_code)} · checked ${ago(x.last_checked)}</div></div><a class="btn secondary small" href="#/tracking?id=${x.id}">Open</a></div>`).join("")
    : `<div class="empty">No projects yet — create one on the right.</div>`;
};
const locName = (code) => STATUS.locations.find((l) => l.code === code)?.name || code;

async function projectView(id) {
  let pr;
  try { pr = await api(`/api/projects/${id}?days=90`); } catch (e) { view.innerHTML = errorBox(e); return; }
  const s = pr.stats;
  view.innerHTML = `<p><a href="#/tracking">← All projects</a></p>
    <div class="card-head"><div><h1>${esc(pr.name)} <a href="#/project?id=${pr.id}&tab=settings" style="font-size:14px;font-weight:500" title="Edit name, keywords, competitors and area">✏️ Edit</a></h1><p class="sub" style="margin:0">${esc(pr.domain)} · ${esc(pr.device)} · ${locName(pr.location_code)} · last checked ${ago(pr.last_checked)}</p></div>
    <div style="display:flex;gap:8px"><button class="btn" id="chk" ${pr.checking ? "disabled" : ""}>${pr.checking ? "Checking…" : "Check now"}</button><button class="btn danger" id="delP">Delete</button></div></div>
    <div class="card section" style="font-size:13px;padding:12px 18px">${pr.source === "google" ? `${GLOGO} <b>Real Google positions (top 100)</b> for you and your competitors, checked ${rankEvery()} via DataForSEO.` : pr.source === "gsc" ? `${GLOGO} <b>Real positions from Google Search Console</b> — free, updated daily (Google's data runs ~2 days behind).`
      : `Positions from a live web search (DuckDuckGo / Bing results, top 30). ${pr.domain ? `If <b>${esc(pr.domain)}</b> is your site, add it to Google Search Console and <a href="#/settings">connect Google</a> to track your exact Google positions instead.` : ""}`}</div>
    <div class="kpis section">
      ${kpi("Visibility", s.visibility + "%", "share of possible clicks", true)}
      ${kpi("Avg. position", s.avg_position ?? "—", "of ranking keywords")}
      ${kpi("Top 3", s.top3, `of ${s.tracked} tracked`)}
      ${kpi("Top 10", s.top10)}
      ${kpi("Top 100", s.top100)}
    </div>
    <div class="card"><h2>Average position over time</h2><div class="chart-box" style="height:200px"><canvas id="avgChart"></canvas></div></div>
    <div class="card section"><div class="card-head"><h2>Keywords</h2>
      <form id="akf" style="display:flex;gap:8px"><input type="text" id="ak" placeholder="Add keywords (comma separated)" style="width:280px"><button class="btn secondary">Add</button></form></div><div id="t"></div></div>`;
  $("#chk").onclick = async () => { await api(`/api/projects/${id}/check`, { method: "POST" }); toast("Rank check started — results appear in a moment."); pollProject(id); projectView(id); };
  $("#delP").onclick = async () => { if (confirm(`Delete project “${pr.name}” and its ranking history?`)) { await api(`/api/projects/${id}`, { method: "DELETE" }); location.hash = "#/tracking"; } };
  $("#akf").onsubmit = async (e) => {
    e.preventDefault();
    const kws = $("#ak").value.split(",").map((x) => x.trim()).filter(Boolean);
    if (!kws.length) return;
    const r = await api(`/api/projects/${id}/keywords`, { method: "POST", body: { keywords: kws } });
    toast(`${r.added} keyword(s) added — checking positions…`);
    pollProject(id); projectView(id);
  };
  // average position chart by day
  const byDay = {};
  pr.keywords.forEach((k) => k.history.forEach((h) => {
    const d = new Date(h.checked * 1000).toISOString().slice(0, 10);
    (byDay[d] = byDay[d] || []).push(h.position ?? 101);
  }));
  const days = Object.keys(byDay).sort();
  destroyCharts();
  charts.push(new Chart($("#avgChart"), {
    type: "line",
    data: { labels: days, datasets: [{ data: days.map((d) => +(byDay[d].reduce((a, b) => a + b, 0) / byDay[d].length).toFixed(1)), borderColor: "#ff642d", backgroundColor: "#ff642d22", fill: true, tension: .3, pointRadius: 3 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { reverse: true, title: { display: true, text: "position (lower is better)" }, grid: { color: "#eef0f3" } }, x: { grid: { display: false } } } },
  }));
  makeTable($("#t"), { csv: `${pr.domain}-rankings`, rows: pr.keywords, pageSize: 100, empty: "No keywords yet", columns: [
    { key: "keyword", label: "Keyword", render: (k) => kwLink(k.keyword), cls: "kw" },
    { key: "position", label: "Position", num: true, render: (k) => (k.history.length ? `<span class="pos">${k.position ?? "100+"}</span>` : '<span class="muted">pending</span>') },
    { key: "change", label: "Change", num: true, render: (k) => (k.change ? `<span class="${k.change > 0 ? "up" : "down"}">${k.change > 0 ? "▲" : "▼"} ${Math.abs(k.change)}</span>` : '<span class="muted">—</span>') },
    { key: "best", label: "Best", num: true, render: (k) => k.best ?? "—" },
    ...(pr.keywords.some((k) => k.aio != null) ? [{ key: "pack", label: "Map pack", value: (k) => (k.pack ? 4 - k.pack : 0), csv: (k) => k.pack || "",
      render: (k) => (k.pack ? `<span class="chip transactional" title="You're in Google's top-3 map results at the top of the page">📍 #${k.pack}</span>` : '<span class="muted">—</span>') }] : []),
    ...(pr.keywords.some((k) => k.aio != null) ? [{ key: "aio", label: "AI Overview", value: (k) => (k.aio_cited ? 2 : k.aio ? 1 : 0), csv: (k) => (k.aio_cited ? "cited" : k.aio ? "shown" : ""),
      render: (k) => (k.aio_cited ? '<span class="chip transactional" title="Google shows an AI Overview and cites your site">✨ cited</span>' : k.aio ? '<span class="chip warning" title="Google shows an AI Overview, but doesn\'t cite you">✨ not cited</span>' : '<span class="muted">—</span>') }] : []),
    { key: "hist", label: "History", render: (k) => posSpark(k.history), csv: (k) => k.history.map((h) => h.position ?? "").join(" ") },
    { key: "url", label: "Ranking URL", render: (k) => urlCell(k.url), cls: "url" },
    { key: "del", label: "", render: (k) => `<button class="link-btn" data-del="${k.id}" title="Stop tracking">✕</button>`, csv: () => "" },
  ] });
  $("#t").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-del]");
    if (!b) return;
    await api(`/api/projects/${id}/keywords/${b.dataset.del}`, { method: "DELETE" });
    projectView(id);
  });
  if (pr.checking) pollProject(id);
}
function pollProject(id) {
  clearInterval(pollTimer);
  let n = 0;
  pollTimer = setInterval(async () => {
    if (!location.hash.includes(`id=${id}`) || ++n > 120) return clearInterval(pollTimer);
    const pr = await api(`/api/projects/${id}`);
    if (!pr.checking) { clearInterval(pollTimer); route(); }
  }, 3000);
}

views.audit = async (p) => {
  if (p.id) return auditView(Number(p.id), p.issue);
  view.innerHTML = `<h1>Site Audit</h1><p class="sub">Crawl a website and find technical and on-page SEO problems. Free — no API needed.</p>
    <form class="searchbar" id="af"><input type="text" id="aurl" placeholder="https://example.com"><input type="number" id="amax" value="${Math.min(100, STATUS.audit_max_pages)}" min="1" max="${STATUS.audit_max_pages}" style="width:110px" title="Max pages"><button class="btn">Start audit</button></form>
    <div class="card"><h2>Recent audits</h2><div id="alist">${loading()}</div></div>`;
  $("#af").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/audits", { method: "POST", body: { url: $("#aurl").value.trim(), max_pages: Number($("#amax").value) } });
      location.hash = `#/audit?id=${r.id}`;
    } catch (err) { toast(err.message, true); }
  };
  const r = await api("/api/audits");
  $("#alist").innerHTML = r.items.length ? r.items.map((a) => `<div class="list-row">${scoreDot(a)}<div class="grow"><a href="#/audit?id=${a.id}"><b>${esc(a.start_url)}</b></a>
    <div class="muted" style="font-size:12px">${a.status === "running" ? `crawling… ${a.pages_crawled} pages` : a.status === "failed" ? "failed: " + esc(a.error) : `${a.pages_crawled} pages`} · ${ago(a.created)}</div></div>
    <button class="link-btn" data-del="${a.id}">Delete</button></div>`).join("") : `<div class="empty">No audits yet.</div>`;
  $("#alist").onclick = async (e) => { const b = e.target.closest("[data-del]"); if (b) { await api(`/api/audits/${b.dataset.del}`, { method: "DELETE" }); views.audit({}); } };
  if (r.items.some((a) => a.status === "running")) { clearTimeout(pollTimer); pollTimer = setTimeout(() => location.hash.startsWith("#/audit") && !hashParams().id && views.audit({}), 3000); }
};
const scoreColor = (s) => (s == null ? "#c4c8d0" : s >= 80 ? "#1a9e5c" : s >= 60 ? "#e8b400" : "#d93f3f");
const scoreDot = (a) => `<div class="score-dot" style="background:${scoreColor(a.health_score)}">${a.status === "done" ? a.health_score : a.status === "running" ? "…" : "!"}</div>`;

async function auditView(id, issue) {
  let a;
  try { a = await api(`/api/audits/${id}`); } catch (e) { view.innerHTML = errorBox(e); return; }
  const head = `<p><a href="#/audit">← All audits</a></p><h1>${esc(a.start_url)}</h1>`;
  if (a.status === "running") {
    view.innerHTML = `${head}<div class="card section"><b>Crawling…</b> ${a.pages_crawled} of up to ${a.max_pages} pages
      <div class="progress"><span style="width:${Math.min(100, (a.pages_crawled / a.max_pages) * 100)}%"></span></div></div>`;
    clearTimeout(pollTimer);
    pollTimer = setTimeout(() => hashParams().id == id && auditView(id, issue), 1500);
    return;
  }
  if (a.status === "failed") { view.innerHTML = head + errorBox("Audit failed: " + a.error); return; }
  const s = a.summary;
  const pv = a.previous;
  const delta = pv ? a.health_score - pv.health_score : null;
  view.innerHTML = `${head}<p class="sub">${s.pages} pages crawled · finished ${ago(a.finished)} · avg response ${s.avg_load_time ?? "—"}s
    ${pv ? ` · vs <a href="#/audit?id=${pv.id}">previous audit</a>: <span class="${delta >= 0 ? "delta-up" : "delta-down"}">${delta >= 0 ? "+" : ""}${delta} health</span>, errors ${pv.errors} → ${s.errors}` : ""}
    · <button class="link-btn" id="rerun">Re-run audit</button></p>
    <div class="grid" style="grid-template-columns:240px 1fr">
      <div class="card" style="text-align:center"><div class="label muted" style="font-size:12px">Site health</div>
        <div class="gauge" style="--v:${s.health_score};--gc:${scoreColor(s.health_score)}"><div><div><b>${s.health_score}</b><span class="muted">/ 100</span></div></div></div>
        <div style="display:flex;justify-content:space-around;margin-top:10px">${["errors", "warnings", "notices"].map((k, i) => `<div><b style="font-size:18px;color:${["#d93f3f", "#d98a00", "#2f6fec"][i]}">${s[k]}</b><div class="muted" style="font-size:11px;text-transform:capitalize">${k}</div></div>`).join("")}</div>
        <div class="muted" style="font-size:12px;margin-top:14px;text-align:left">${Object.entries(s.status_codes).map(([k, v]) => `${k}: <b>${v}</b>`).join(" · ")}</div>
      </div>
      <div class="card"><h2>Issues</h2>${s.issues.length ? s.issues.map((i) => `<div class="issue-row" data-issue="${i.id}" ${i.pages == null ? 'style="cursor:default"' : ""}>
        <span class="chip ${i.severity}">${i.severity}</span><div class="t"><b>${esc(i.title)}</b><div class="why">${esc(i.why)}</div></div>
        <span class="n">${i.pages == null ? "site" : i.pages + " pg"}</span></div>`).join("") : '<div class="empty">No issues found 🎉</div>'}</div>
    </div>
    <div class="card section"><div class="card-head"><h2 id="pagesTitle">${issue ? "Pages with: " + esc(s.issues.find((i) => i.id === issue)?.title || issue) : "All crawled pages"}</h2>${issue ? `<a href="#/audit?id=${id}">Show all pages</a>` : ""}</div><div id="t">${loading()}</div></div>`;
  $("#rerun").onclick = async () => { const r = await api("/api/audits", { method: "POST", body: { url: a.start_url, max_pages: a.max_pages } }); location.hash = `#/audit?id=${r.id}`; };
  view.querySelectorAll("[data-issue]").forEach((el) => (el.onclick = () => {
    const i = s.issues.find((x) => x.id === el.dataset.issue);
    if (i && i.pages != null) location.hash = `#/audit?id=${id}&issue=${el.dataset.issue}`;
  }));
  const pages = (await api(`/api/audits/${id}/pages?${issue ? qs({ issue }) : ""}`)).items;
  const issueTitle = Object.fromEntries(s.issues.map((i) => [i.id, i]));
  makeTable($("#t"), { csv: `audit-${id}${issue ? "-" + issue : ""}`, rows: pages, pageSize: 50, columns: [
    { key: "url", label: "URL", render: (x) => urlCell(x.url), cls: "url" },
    { key: "status_code", label: "Status", num: true, render: (x) => x.status_code ?? "failed" },
    { key: "title", label: "Title", render: (x) => esc((x.title || "").slice(0, 70)) || '<span class="muted">—</span>' },
    { key: "word_count", label: "Words", num: true, render: (x) => num(x.word_count) },
    { key: "load_time", label: "Load s", num: true },
    { key: "depth", label: "Depth", num: true },
    { key: "issues", label: "Issues", value: (x) => x.issues.length, csv: (x) => x.issues.join("; "),
      render: (x) => {
        const e = x.issues.filter((i) => issueTitle[i]?.severity === "error").length, w = x.issues.filter((i) => issueTitle[i]?.severity === "warning").length;
        const extra = x.broken_links?.length ? `<div class="muted" style="font-size:11px">broken: ${x.broken_links.slice(0, 3).map(esc).join(", ")}</div>` : "";
        return `${e ? `<span class="chip error">${e} err</span> ` : ""}${w ? `<span class="chip warning">${w} warn</span>` : ""}${!e && !w ? '<span class="muted">ok</span>' : ""}${extra}`;
      } },
  ] });
}

// ---------- shared helpers for the newer tools ----------
const pageColumns = [
  { key: "url", label: "Page", render: (p) => urlCell(p.url), cls: "url" },
  { key: "traffic", label: "Traffic", num: true, render: (p) => num(p.traffic) },
  { key: "keywords", label: "Keywords", num: true, render: (p) => num(p.keywords) },
  { key: "top3", label: "Top 3", num: true, render: (p) => num(p.top3) },
  { key: "top10", label: "Top 10", num: true, render: (p) => num(p.top10) },
  { key: "traffic_cost", label: "Traffic value", num: true, render: (p) => money(p.traffic_cost) },
];
const PALETTE = ["#2f6fec", "#ff642d", "#1a9e5c", "#8b5cf6", "#e8b400"];
function historyChart(canvas, hist, { secondKey = "organic_keywords", firstKey = "organic_traffic", firstLabel = "Traffic", secondLabel = "Keywords" } = {}) {
  charts.push(new Chart(canvas, {
    type: "line",
    data: { labels: hist.map((h) => h.month), datasets: [
      { label: firstLabel, data: hist.map((h) => h[firstKey]), borderColor: "#2f6fec", backgroundColor: "#2f6fec18", fill: true, tension: .3, pointRadius: 2, yAxisID: "y" },
      { label: secondLabel, data: hist.map((h) => h[secondKey]), borderColor: "#ff642d", tension: .3, pointRadius: 2, borderDash: [4, 3], yAxisID: "y1" },
    ] },
    options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { display: false } },
      scales: { y: { grid: { color: "#eef0f3" }, ticks: { callback: (v) => fmt(v) } }, y1: { position: "right", grid: { display: false }, ticks: { callback: (v) => fmt(v) } }, x: { grid: { display: false } } } },
  }));
}
function domainForm(id, value, placeholder = "Enter a domain, e.g. example.com", btn = "Search") {
  return `<form class="searchbar" id="${id}"><input type="text" id="${id}q" placeholder="${esc(placeholder)}" value="${esc(value || "")}" autocomplete="off"><button class="btn">${esc(btn)}</button></form>`;
}
const TOOL_LINKS = {
  overview: (q) => `#/overview?d=${encodeURIComponent(q)}`, keywords: (q) => `#/keywords?q=${encodeURIComponent(q)}`,
  serp: (q) => `#/serp?q=${encodeURIComponent(q)}`, backlinks: (q) => `#/backlinks?d=${encodeURIComponent(q)}`,
  pages: (q) => `#/pages?d=${encodeURIComponent(q)}`, ads: (q) => `#/ads?d=${encodeURIComponent(q)}`,
  gap: (q) => `#/gap?d=${encodeURIComponent(q)}`, compare: (q) => `#/compare?d=${encodeURIComponent(q)}`,
  linkgap: (q) => `#/linkgap?d=${encodeURIComponent(q)}`,
  onpage: (q) => { const [u, k] = q.split(" | "); return `#/onpage?${qs({ url: u, kw: k || "" })}`; },
};
const TOOL_NAMES = { overview: "Overview", keywords: "Keywords", serp: "SERP", backlinks: "Backlinks", pages: "Top pages", ads: "Ads", gap: "Content gap", compare: "Compare", linkgap: "Link gap", onpage: "On-page" };

// ---------- Home ----------
views.home = async () => {
  view.innerHTML = loading();
  const h = await api("/api/home");
  const u = STATUS.user;
  view.innerHTML = `<h1>Welcome${u.name ? ", " + esc(u.name.split(" ")[0]) : ""} 👋</h1><p class="sub">Start with a domain or keyword, or jump back into your work.</p>
    <form class="searchbar" id="hf"><input type="text" id="hq" placeholder="Enter a domain (example.com) or a keyword (running shoes)"><button class="btn">Analyze</button></form>
    ${!STATUS.google ? `<div class="card" style="margin-bottom:16px;border-color:#f2dfb0;background:#fffbf0"><b>Connect Google</b> <span class="muted">to see your own site's clicks, positions, visitors, reviews and Business Profile — free. <a href="#/settings">Set it up →</a></span></div>` : ""}
    ${h.searches.length ? `<div class="card recent" style="margin-bottom:16px"><h2>Recent searches</h2>${h.searches.map((s) => `<a href="${(TOOL_LINKS[s.tool] || TOOL_LINKS.overview)(s.query)}"><small>${TOOL_NAMES[s.tool] || s.tool}</small>${esc(s.query)}</a>`).join("")}</div>` : ""}
    <div class="grid g2">
      <div class="card"><div class="card-head"><h2>Position Tracking</h2><a href="#/projects">All projects →</a></div>
        ${h.projects.length ? h.projects.map((p) => `<div class="list-row"><div class="grow"><a href="#/project?id=${p.id}"><b>${esc(p.name)}</b></a><div class="muted" style="font-size:12px">${esc(p.domain)} · ${p.keyword_count} keywords</div></div>
          <div style="text-align:right"><b>${p.visibility}%</b><div class="muted" style="font-size:11px">visibility</div></div><div style="text-align:right;width:60px"><b>${p.top10}</b><div class="muted" style="font-size:11px">top 10</div></div></div>`).join("")
          : `<div class="empty">No projects yet. <a href="#/projects">Create a project →</a></div>`}</div>
      <div class="card"><div class="card-head"><h2>Site Audits</h2><a href="#/audit">All audits →</a></div>
        ${h.audits.length ? h.audits.map((a) => `<div class="list-row">${scoreDot(a)}<div class="grow"><a href="#/audit?id=${a.id}"><b>${esc(a.start_url)}</b></a><div class="muted" style="font-size:12px">${a.pages_crawled} pages · ${ago(a.created)}</div></div></div>`).join("")
          : `<div class="empty">No audits yet. <a href="#/audit">Audit your site →</a></div>`}</div>
    </div>
    <div class="card section"><h2>All tools</h2><div class="tool-grid">
      ${[["explorer", "Site Explorer", "Any site on one page: authority, keywords, pages, links, competitors"], ["gsc", "Search Console", "Your real clicks, positions & almost-page-1 keywords"], ["ga", "Analytics", "Your organic visitors & landing pages"], ["overview", "Domain Overview", "Traffic, keywords & competitors"], ["compare", "Compare Domains", "Up to 5 sites side by side"], ["pages", "Top Pages", "Pages that bring the most traffic"],
         ["gap", "Content Gap", "Topics competitors cover and you don't"], ["ads", "Advertising Research", "Where competitors advertise + their live ads"], ["keywords", "Keyword Magic", "Ideas, questions & difficulty"],
         ["lists", "Keyword Manager", `${h.lists.length} saved list${h.lists.length === 1 ? "" : "s"}, auto-clustered`], ["serp", "SERP Checker", "Live search results"], ["backlinks", "Backlinks", "Your backlinks + mentions of any site"],
         ["linkgap", "Backlink Gap", "Sites mentioning competitors, not you"], ["projects", "Projects", "Rankings vs competitors, dashboard, reports"], ["content", "Content Editor", "Write content that outranks page 1"], ["index", "Index Checker", "Which pages Google has indexed"], ["speed", "Page Speed", "Core Web Vitals & fixes"], ["monitor", "Change Monitor", "Get alerted when pages change"], ["audit", "Site Audit", "30+ technical SEO checks"], ["onpage", "On-Page Checker", "Score a page for a keyword"], ["local", "Local SEO", "Maps grid, reviews, profile & listings"], ["localkw", "Local Keyword Finder", "Biggest searches in your towns"], ["jobphotos", "Job Photos", "Crew photos to the nearest office's Google profile"]]
        .map(([k, t, d]) => `<a class="tool-tile" href="#/${k}"><b>${t}</b><small>${d}</small></a>`).join("")}
    </div></div>`;
  $("#hf").onsubmit = (e) => {
    e.preventDefault();
    const q = $("#hq").value.trim();
    if (!q) return;
    location.hash = /^(https?:\/\/)?[\w-]+(\.[\w-]+)+(\/.*)?$/i.test(q) && !q.includes(" ") ? `#/explorer?d=${encodeURIComponent(cleanDomain(q))}` : `#/kwoverview?q=${encodeURIComponent(q)}`;
  };
};

// ---------- Top Pages ----------
// ---------- Compare Domains ----------
// ---------- Advertising Research ----------
// ---------- Backlink Gap ----------
// ---------- On-Page SEO Checker ----------
views.onpage = async (p) => {
  view.innerHTML = `<h1>On-Page SEO Checker</h1><p class="sub">Score a single page for the keyword you want it to rank for, with a to-do list of fixes. Free — no API needed.</p>
    <form class="searchbar" id="of"><input type="text" id="ou" placeholder="Page URL, e.g. https://example.com/blog/post" value="${esc(p.url || "")}"><input type="text" id="ok" placeholder="Target keyword" value="${esc(p.kw || "")}" style="flex:0 1 260px;min-width:180px"><button class="btn">Check page</button></form><div id="out"></div>`;
  $("#of").onsubmit = (e) => { e.preventDefault(); location.hash = `#/onpage?${qs({ url: $("#ou").value.trim(), kw: $("#ok").value.trim() })}`; };
  if (!p.url || !p.kw) return emptyState("Enter a page URL and the keyword it should rank for.");
  $("#out").innerHTML = loading("Analysing the page…");
  let r;
  try { r = await api("/api/onpage", { method: "POST", body: { url: p.url, keyword: p.kw } }); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const groups = [...new Set(r.checks.map((c) => c.group))];
  const counts = { pass: 0, warn: 0, fail: 0 };
  r.checks.forEach((c) => counts[c.status]++);
  const icon = { pass: "✓", warn: "!", fail: "✕" };
  $("#out").innerHTML = `<div class="grid" style="grid-template-columns:240px 1fr">
    <div class="card" style="text-align:center"><div class="muted" style="font-size:12px">On-page score for “${esc(r.keyword)}”</div>
      <div class="gauge" style="--v:${r.score};--gc:${scoreColor(r.score)}"><div><div><b>${r.score}</b><span class="muted">/ 100</span></div></div></div>
      <div style="display:flex;justify-content:space-around;margin-top:10px">${[["pass", "Passed", "#1a9e5c"], ["warn", "Improve", "#d98a00"], ["fail", "Failed", "#d93f3f"]].map(([k, l, c]) => `<div><b style="font-size:18px;color:${c}">${counts[k]}</b><div class="muted" style="font-size:11px">${l}</div></div>`).join("")}</div>
      <div class="muted" style="font-size:12px;text-align:left;margin-top:14px;line-height:1.7">${num(r.stats.words)} words · ${r.stats.occurrences} mentions (${r.stats.density}%)<br>${r.stats.internal_links} internal / ${r.stats.external_links} external links<br>${r.stats.images} images · ${r.stats.load_time}s response</div>
      <p style="margin:12px 0 0"><a href="${esc(r.url)}" target="_blank" rel="noopener" style="font-size:12px;word-break:break-all">${esc(r.url)}</a></p></div>
    <div class="card">${groups.map((g) => `<h2 style="margin-top:6px">${esc(g)}</h2>${r.checks.filter((c) => c.group === g).sort((a, b) => ({ fail: 0, warn: 1, pass: 2 }[a.status] - { fail: 0, warn: 1, pass: 2 }[b.status]))
      .map((c) => `<div class="check-row"><span class="check-icon ${c.status}">${icon[c.status]}</span><div><b>${esc(c.title)}</b><div class="d">${esc(c.detail)}</div></div></div>`).join("")}`).join("")}</div></div>`;
  aiOnPage(r);
};

// ---------- Keyword Manager ----------
views.lists = async (p) => {
  if (p.id) return listView(Number(p.id), p.view);
  view.innerHTML = `<h1>Keyword Manager</h1><p class="sub">Save keywords from any report into lists. Each list is grouped into topics automatically so you can plan one page per cluster.</p>
    <div class="grid g2" style="grid-template-columns:1.3fr 1fr"><div class="card"><h2>Your lists</h2><div id="ll">${loading()}</div></div>
    <div class="card"><h2>New list</h2><form id="nl" class="grid" style="gap:10px"><input type="text" id="nln" placeholder="List name, e.g. Blog ideas" required>
      <textarea id="nlk" placeholder="Paste keywords, one per line (optional) — metrics are looked up for you"></textarea><button class="btn">Create list</button></form>
      <p class="muted" style="font-size:12px">Tip: in Keyword Magic or Keyword Gap, tick keywords and use “Add to keyword list”.</p></div></div>`;
  $("#nl").onsubmit = async (e) => {
    e.preventDefault();
    const { id } = await api("/api/lists", { method: "POST", body: { name: $("#nln").value } });
    const kws = $("#nlk").value.split("\n").map((x) => x.trim()).filter(Boolean);
    if (kws.length) await api(`/api/lists/${id}/items`, { method: "POST", body: { keywords: kws } });
    location.hash = `#/lists?id=${id}`;
  };
  const r = await api("/api/lists");
  $("#ll").innerHTML = r.items.length ? r.items.map((l) => `<div class="list-row"><div class="grow"><a href="#/lists?id=${l.id}"><b>${esc(l.name)}</b></a><div class="muted" style="font-size:12px">${l.n} keywords · ${fmt(l.volume)} total volume · ${ago(l.created)}</div></div><a class="btn secondary small" href="#/lists?id=${l.id}">Open</a></div>`).join("")
    : `<div class="empty">No lists yet.</div>`;
};

async function listView(id, mode) {
  let L;
  try { L = await api(`/api/lists/${id}`); } catch (e) { view.innerHTML = errorBox(e); return; }
  const clustersMode = mode !== "table";
  const vol = L.items.reduce((a, k) => a + (k.volume || 0), 0);
  view.innerHTML = `<p><a href="#/lists">← All lists</a></p>
    <div class="card-head"><div><h1>${esc(L.name)}</h1><p class="sub" style="margin:0">${L.items.length} keywords · ${fmt(vol)} total monthly searches · ${L.clusters.length} topic clusters</p></div>
    <div style="display:flex;gap:8px"><button class="btn secondary" id="ren">Rename</button><button class="btn danger" id="delL">Delete</button></div></div>
    <div class="card section"><div class="card-head"><div class="tabs" style="margin:0;border:0"><a class="tab ${clustersMode ? "active" : ""}" href="#/lists?id=${id}">Topic clusters</a><a class="tab ${clustersMode ? "" : "active"}" href="#/lists?id=${id}&view=table">All keywords</a></div>
      <form id="ak" style="display:flex;gap:8px"><input type="text" id="akq" placeholder="Add keywords (comma separated)" style="width:260px"><button class="btn secondary">Add</button></form></div>
      <div id="lc"></div></div>`;
  $("#ren").onclick = async () => { const n = prompt("New name:", L.name); if (n) { await api(`/api/lists/${id}/rename`, { method: "POST", body: { name: n } }); listView(id, mode); } };
  $("#delL").onclick = async () => { if (confirm(`Delete the list “${L.name}”?`)) { await api(`/api/lists/${id}`, { method: "DELETE" }); location.hash = "#/lists"; } };
  $("#ak").onsubmit = async (e) => {
    e.preventDefault();
    const kws = $("#akq").value.split(",").map((x) => x.trim()).filter(Boolean);
    if (!kws.length) return;
    const r = await api(`/api/lists/${id}/items`, { method: "POST", body: { keywords: kws } });
    toast(`${r.added} keyword(s) added.`); listView(id, mode);
  };
  const cols = kwColumns([{ key: "del", label: "", render: (k) => `<button class="link-btn" data-del="${k.item_id}" title="Remove">✕</button>`, csv: () => "" }]);
  if (!L.items.length) { $("#lc").innerHTML = `<div class="empty">This list is empty. Add keywords above or from Keyword Magic.</div>`; return; }
  if (clustersMode) {
    $("#lc").innerHTML = L.clusters.map((c, i) => `<details class="cluster" ${i < 3 ? "open" : ""}><summary><b>${esc(c.topic)}</b><span class="muted">${c.keywords.length} keywords</span><span>${fmt(c.volume)} vol.</span><span>${kd(c.avg_kd)}</span></summary><div class="inner" id="cl${i}"></div></details>`).join("")
      + `<div style="text-align:right"><button class="btn secondary small" id="expC">Export clusters CSV</button></div>`;
    L.clusters.forEach((c, i) => makeTable($(`#cl${i}`), { csv: `${L.name}-${c.topic}`, rows: c.keywords, columns: cols, pageSize: 100 }));
    $("#expC").onclick = () => exportCsv(`${L.name}-clusters`, [{ key: "topic", label: "Cluster" }, { key: "keyword", label: "Keyword" }, { key: "volume", label: "Volume" }, { key: "kd", label: "KD" }, { key: "cpc", label: "CPC" }, { key: "intent", label: "Intent" }],
      L.clusters.flatMap((c) => c.keywords.map((k) => ({ ...k, topic: c.topic }))));
  } else {
    makeTable($("#lc"), { csv: L.name, rows: L.items, columns: cols });
  }
  $("#lc").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-del]");
    if (!b) return;
    await api(`/api/lists/${id}/items/${b.dataset.del}`, { method: "DELETE" });
    listView(id, mode);
  });
}

// ---------- Settings ----------
// ---------- Local SEO ----------
const rankColor = (r) => (r == null ? "#9aa1ad" : r <= 3 ? "#1a9e5c" : r <= 10 ? "#e8a400" : r <= 15 ? "#f07a1a" : "#d93f3f");
const stars = (v) => { const n = Math.round(v || 0); return `<span class="stars">${"★".repeat(n)}${'<span style="color:#d6d9df">' + "★".repeat(5 - n) + "</span>"}</span>`; };
const LOCAL_TABS = [["audit", "📋 Local Audit"], ["map", "Map Rank Tracker"], ["reviews", "Reviews"], ["requests", "⭐ Get Reviews"], ["listings", "Citations"], ["profile", "Business Profile"], ["performance", "Performance"]];
let leafletMap = null;
function copyText(t) {
  try { navigator.clipboard.writeText(t); toast("Copied."); } catch { prompt("Copy this:", t); }
}

async function bizView(id, tab, p) {
  let b;
  try { b = await api(`/api/local/businesses/${id}`); } catch (e) { view.innerHTML = errorBox(e); return; }
  view.innerHTML = `<p><a href="#/local">← All businesses</a></p>
    <div class="card-head"><div><h1>${esc(b.title)}</h1><p class="sub" style="margin:0">${[esc(b.address || ""), esc(b.category || ""), b.rating ? `${stars(b.rating)} ${b.rating} (${num(b.votes)} reviews)` : ""].filter(Boolean).join(" · ")}</p></div>
      <button class="btn danger small" id="delB">Remove</button></div>
    <div class="tabs section">${LOCAL_TABS.map(([k, l]) => `<a class="tab ${k === tab ? "active" : ""}" href="#/local?id=${id}&tab=${k}">${l}</a>`).join("")}</div>
    <div id="lt"></div>`;
  $("#delB").onclick = async () => { if (confirm(`Remove ${b.title} and all its scans?`)) { await api(`/api/local/businesses/${id}`, { method: "DELETE" }); location.hash = "#/local"; } };
  const el = $("#lt");
  if (tab === "map") return mapTab(b, el, p);
  if (tab === "audit") return localAuditTab(b, el, p);
  if (tab === "requests") return requestsTab(b, el, p);
  if (tab === "reviews") {
    const top = document.createElement("div"), main = document.createElement("div");
    el.append(top, main);
    reviewSitesCard(b, top);
    return reviewsTab(b, main, p);
  }
  if (tab === "profile") return profileTab(b, el, p);
  if (tab === "listings") return citationsTab(b, el, p);
  if (tab === "performance") return performanceTab(b, el, p);
}

async function reviewsTab(b, el, p) {
  el.innerHTML = loading("Collecting Google reviews… (up to a minute the first time)");
  let r;
  const linkBox = await gbpLinkBox(b);
  try { r = await api(`/api/local/businesses/${b.id}/reviews${p.refresh ? "?refresh=1" : ""}`); } catch (e) { el.innerHTML = ""; el.appendChild(linkBox); el.insertAdjacentHTML("beforeend", errorBox(e)); return; }
  const maxD = Math.max(1, ...Object.values(r.distribution));
  const filter = p.f || "all";
  const items = r.items.filter((x) => filter === "all" || (filter === "unanswered" ? !x.owner_answer : filter === "negative" ? x.rating <= 3 : x.rating >= 4));
  const smsT = `Hi! Thanks for choosing ${b.title}. If you have a moment, we'd really appreciate a quick Google review: ${r.review_link}`;
  const emailT = `Subject: How did we do?\n\nHi {name},\n\nThank you for choosing ${b.title}! Reviews help other customers find us, and we read every one.\n\nCould you take 30 seconds to share your experience on Google?\n${r.review_link}\n\nThank you,\nThe ${b.title} team`;
  el.innerHTML = `<div class="kpis">${kpi("Google rating", (r.rating ?? "—") + "★", `${num(r.count)} reviews total`, true)}${kpi("Response rate", (r.response_rate ?? "—") + "%", `of the latest ${r.sample} reviews`)}
      ${kpi("Unanswered", r.unanswered, "in the latest reviews")}${kpi("Unanswered 1–3★", r.unanswered_negative, "reply to these first")}</div>
    <div class="grid g3">
      <div class="card"><h2>Rating breakdown</h2>${["5", "4", "3", "2", "1"].map((k) => `<div class="bar-row" style="grid-template-columns:30px 1fr 40px"><span>${k}★</span><div class="bar"><span style="width:${(r.distribution[k] / maxD) * 100}%;background:${Number(k) >= 4 ? "#1a9e5c" : k === "3" ? "#e8a400" : "#d93f3f"}"></span></div><span class="num">${r.distribution[k]}</span></div>`).join("")}
        <p class="muted" style="font-size:12px">Latest ${r.sample} reviews · updated ${ago(r.fetched)} · <a href="#/local?id=${b.id}&tab=reviews&refresh=1">refresh</a></p></div>
      <div class="card"><h2>Rating by month</h2><div class="chart-box" style="height:170px"><canvas id="rt"></canvas></div></div>
      <div class="card"><h2>What customers mention</h2><div class="recent">${r.top_words.map(([w, c]) => `<a href="javascript:void 0"><small>${c}</small>${esc(w)}</a>`).join("") || '<span class="muted">Not enough text</span>'}</div>
        ${r.negative_words.length ? `<p class="muted" style="font-size:12px;margin-bottom:4px">In 1–2★ reviews:</p><div class="recent">${r.negative_words.map(([w, c]) => `<a href="javascript:void 0" style="background:var(--bad-2)"><small>${c}</small>${esc(w)}</a>`).join("")}</div>` : ""}</div>
    </div>
    <div class="card section"><h2>Get more reviews</h2><div class="grid" style="grid-template-columns:200px 1fr 1fr">
      <div><div class="qr-box" id="qr"></div><button class="btn secondary small" id="qrdl" style="width:100%;margin-top:8px">Download QR code</button>
        <p class="muted" style="font-size:11px">Print it on receipts, the counter or business cards.</p></div>
      <div class="form-grid" style="max-width:none"><label>Your review link<div class="copy-field"><input type="text" value="${esc(r.review_link)}" readonly><button class="btn secondary small" data-copy="${esc(r.review_link)}">Copy</button></div></label>
        <label>Text message (SMS / WhatsApp)<textarea class="tpl" id="smsT">${esc(smsT)}</textarea></label><div><button class="btn secondary small" data-copyfrom="smsT">Copy message</button></div></div>
      <div class="form-grid" style="max-width:none"><label>Email request<textarea class="tpl" id="emT" style="min-height:190px">${esc(emailT)}</textarea></label><div><button class="btn secondary small" data-copyfrom="emT">Copy email</button></div></div>
    </div>${(b.gbp && b.gbp.place_id) || (b.place_id && !String(b.place_id).startsWith("demo")) ? "" : `<p class="muted" style="font-size:12px">Tip: link your Google Business Profile to turn this into Google's direct “write a review” link.</p>`}</div>
    <div class="card section"><div class="card-head"><h2>Reviews</h2><div class="tabs" style="margin:0;border:0">${[["all", "All"], ["unanswered", "Unanswered"], ["negative", "1–3★"], ["positive", "4–5★"]].map(([k, l]) => `<a class="tab ${k === filter ? "active" : ""}" href="#/local?id=${b.id}&tab=reviews&f=${k}">${l}</a>`).join("")}</div></div>
      <div id="revList"></div><div style="text-align:center" id="revMore"></div>
    </div>`;
  const reviewHtml = (x) => `<div class="review"><div class="head"><b>${esc(x.author)}</b>${x.local_guide ? '<span class="chip">Local Guide</span>' : ""}${stars(x.rating)}<span class="muted" style="font-size:12px">${esc(x.time_ago)}</span>
        ${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener" style="font-size:12px;margin-left:auto">Open on Google ↗</a>` : ""}</div>
        <div style="margin-top:6px">${esc(x.text) || '<span class="muted">(rating only, no text)</span>'}</div>
        ${x.owner_answer ? `<div class="owner"><b>Your reply:</b> ${esc(x.owner_answer)}</div>`
          : r.can_reply ? `<div class="draft reply-box"><b>Reply</b> (suggested — edit it, then post):<textarea id="rp_${esc(x.id)}">${esc(x.reply_draft)}</textarea><div style="margin-top:6px;display:flex;gap:6px"><button class="btn small" data-post="${esc(x.id)}">${GLOGO} Post reply to Google</button><button class="btn secondary small" data-ai="${esc(x.id)}">✨ Write with AI</button></div></div>`
          : `<div class="draft"><b>Suggested reply</b> — edit and post it on Google:<br>${esc(x.reply_draft)}<div style="margin-top:6px;display:flex;gap:6px"><button class="btn secondary small" data-copy="${esc(x.reply_draft)}">Copy reply</button><button class="btn secondary small" data-ai="${esc(x.id)}">✨ Write with AI</button></div></div>`}</div>`;
  let shown = 0;
  const more = () => {
    const next = items.slice(shown, shown + 10);
    shown += next.length;
    $("#revList").insertAdjacentHTML("beforeend", next.map(reviewHtml).join("") || (shown ? "" : '<div class="empty">No reviews in this filter.</div>'));
    $("#revList").querySelectorAll("[data-copy]:not([data-w])").forEach((x) => { x.dataset.w = 1; x.onclick = () => copyText(x.dataset.copy); });
    $("#revList").querySelectorAll("[data-post]:not([data-w])").forEach((x) => {
      x.dataset.w = 1;
      x.onclick = async () => {
        const text = document.getElementById("rp_" + x.dataset.post).value.trim();
        if (!text) return toast("Write a reply first.", true);
        x.disabled = true;
        try {
          await api(`/api/local/businesses/${b.id}/reviews/${encodeURIComponent(x.dataset.post)}/reply`, { method: "POST", body: { text } });
          x.closest(".reply-box").outerHTML = `<div class="owner"><b>Your reply:</b> ${esc(text)} <span class="muted">(just posted)</span></div>`;
          toast("Reply posted on Google.");
        } catch (e) { x.disabled = false; toast(e.message, true); }
      };
    });
    $("#revList").querySelectorAll("[data-ai]:not([data-w])").forEach((x) => { x.dataset.w = 1; x.onclick = () => aiReviewReply(b, items.find((it) => String(it.id) === x.dataset.ai), x); });
    $("#revMore").innerHTML = shown < items.length ? `<button class="btn secondary" id="revMoreBtn" style="margin-top:12px">Show more (${items.length - shown} left)</button>` : "";
    if ($("#revMoreBtn")) $("#revMoreBtn").onclick = more;
  };
  el.prepend(linkBox);
  more();
  el.querySelectorAll("[data-copy]").forEach((x) => (x.onclick = () => copyText(x.dataset.copy)));
  el.querySelectorAll("[data-copyfrom]").forEach((x) => (x.onclick = () => copyText($("#" + x.dataset.copyfrom).value)));
  if (window.qrcode) {
    const q = qrcode(0, "M"); q.addData("https://experts-crm.netlify.app/f.html?s=shmbnaobr&k=8604202e139d06023b8e3d04"); q.make();
    $("#qr").innerHTML = q.createImgTag(5, 8);
    $("#qrdl").onclick = () => { const a = document.createElement("a"); a.href = q.createDataURL(10, 16); a.download = `${b.title}-review-qr.gif`; a.click(); };
  }
  if (r.trend.length) charts.push(new Chart($("#rt"), {
    data: { labels: r.trend.map((t) => t.month), datasets: [
      { type: "line", label: "Avg rating", data: r.trend.map((t) => t.avg), borderColor: "#f5a623", yAxisID: "y", tension: .3 },
      { type: "bar", label: "Reviews", data: r.trend.map((t) => t.count), backgroundColor: "#2f6fec33", yAxisID: "y1", borderRadius: 3 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { min: 1, max: 5, grid: { color: "#eef0f3" } }, y1: { position: "right", grid: { display: false } }, x: { grid: { display: false }, ticks: { font: { size: 10 } } } } },
  }));
}

// ---------- Google connection ----------
const GLOGO = `<svg width="18" height="18" viewBox="0 0 48 48" style="vertical-align:-4px"><path fill="#FFC107" d="M43.6 20.1H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.6-.4-3.9z"/><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"/><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z"/><path fill="#1976D2" d="M43.6 20.1H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.6-.4-3.9z"/></svg>`;
let GSTATUS = null;
async function gstatus(force) {
  if (!GSTATUS || force) GSTATUS = await api("/api/google/status");
  return GSTATUS;
}
async function connectGoogle() {
  try { const r = await api("/api/google/connect"); location.href = r.url; } catch (e) { toast(e.message, true); }
}
function needGoogle(el, what) {
  const g = GSTATUS;
  el.innerHTML = `<div class="card" style="text-align:center;padding:40px"><div style="font-size:40px">${GLOGO.replace(/18/g, "44")}</div>
    <h2 style="margin-top:12px">Connect Google to see ${esc(what)}</h2>
    <p class="muted">Sign in with the Google account that manages your website and Business Profile. RankScope only reads your data, and only posts to Google when you press a button.</p>
    ${g.configured ? `<button class="btn" id="cg">${GLOGO} Connect Google</button>` : `<p><b>Google isn't set up yet.</b> ${STATUS.user.is_admin ? `Finish the one-time setup in <a href="#/settings">Settings → Admin</a>.` : "Ask your RankScope admin to set it up."}</p>`}</div>`;
  if ($("#cg")) $("#cg").onclick = connectGoogle;
}

views.connected = async (p) => {
  await gstatus(true);
  toast(p.google === "ok" ? "Google connected!" : "Google connection failed", p.google !== "ok");
  location.replace("#/gsc");
};

// ---------- Search Console ----------
views.gsc = async (p) => {
  view.innerHTML = `<h1>Search Console</h1><p class="sub">Your real Google search performance: clicks, impressions, positions and the keywords that are close to page 1.</p><div id="gacc"></div><div id="out">${loading()}</div>`;
  const g = await gstatus(true);
  let accts = [];
  try { accts = (await api("/api/google/gsc-accounts")).items; } catch (e) { /* older server */ }
  const addAcct = async () => { try { location.href = (await api("/api/google/connect?purpose=gsc")).url; } catch (e) { toast(e.message, true); } };
  $("#gacc").innerHTML = `<div class="card" style="margin-bottom:14px;display:flex;gap:10px;align-items:center;flex-wrap:wrap"><b>Google accounts:</b>
    ${accts.length ? accts.map((a) => `<span class="chip">${esc(a.email || "Google account")}${a.main ? " (main)" : ` <a href="#" data-rm="${a.id}" title="Sign out of this account" style="margin-left:4px">✕</a>`}</span>`).join("") : '<span class="muted">none yet</span>'}
    <button class="btn secondary small" id="gAdd">${GLOGO} Sign in to another Google account</button>
    <span class="muted" style="font-size:12px">Add every account that has a Search Console property (as many as you need). Sites from all of them show below.</span></div>`;
  $("#gAdd").onclick = addAcct;
  $("#gacc").querySelectorAll("[data-rm]").forEach((x) => (x.onclick = async (e) => { e.preventDefault(); if (!confirm("Sign out of this Google account in RankScope?")) return;
    try { await api(`/api/google/gsc-accounts/${x.dataset.rm}`, { method: "DELETE" }); views.gsc(p); } catch (er) { toast(er.message, true); } }));
  if (p.added) toast("Google account added. Its Search Console sites are in the list now.");
  if (!g.connection && !accts.length) return needGoogle($("#out"), "your Search Console data");
  let sites;
  try { sites = (await api("/api/gsc/sites")).items; } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  if (!sites.length) { $("#out").innerHTML = `<div class="card empty">No Search Console properties on <b>${esc(accts.map((a) => a.email).join(", ") || (g.connection || {}).email || "this account")}</b>. Sign in to the Google account that owns your site above, or add your site at <a href="https://search.google.com/search-console" target="_blank" rel="noopener">search.google.com/search-console</a>, then come back.</div>`; return; }
  const site = p.site || store.get("gscSite", sites[0].site);
  const days = Number(p.days || 28);
  store.set("gscSite", site);
  $("#out").innerHTML = `<div class="filters"><select id="gs">${sites.map((s) => `<option value="${esc(s.site)}" ${s.site === site ? "selected" : ""}>${esc(s.site)}${s.account ? "  ·  " + esc(s.account) : ""}</option>`).join("")}</select>
    <select id="gd">${[7, 28, 90, 180, 365].map((d) => `<option value="${d}" ${d === days ? "selected" : ""}>Last ${d} days</option>`).join("")}</select><span id="gc" class="muted" style="font-size:12px"></span></div><div id="gr">${loading("Loading Search Console…")}</div>`;
  const go = (refresh) => (location.hash = `#/gsc?${qs({ site: $("#gs").value, days: $("#gd").value, ...(refresh ? { r: Date.now() } : {}) })}`);
  $("#gs").onchange = () => go(); $("#gd").onchange = () => go();
  let r;
  try { r = await api(`/api/gsc/report?${qs({ site, days, refresh: p.r ? "true" : "false" })}`); } catch (e) { $("#gr").innerHTML = errorBox(e); return; }
  $("#gc").innerHTML = `${r.start} → ${r.end} · updated ${ago(r.cached_at)} · <button class="link-btn" id="grf" style="font-size:12px">refresh</button>`;
  $("#grf").onclick = () => go(true);
  const t = r.totals, pv = r.previous;
  const delta = (a, b, inv) => { if (!b) return ""; const d = ((a - b) / b) * 100; const good = inv ? d < 0 : d > 0; return `<span class="${good ? "delta-up" : "delta-down"}">${d > 0 ? "▲" : "▼"} ${Math.abs(d).toFixed(0)}%</span>`; };
  $("#gr").innerHTML = `<div class="kpis">
      <div class="card kpi"><div class="label">Clicks</div><div class="value accent">${fmt(t.clicks)}</div><div class="note">${delta(t.clicks, pv.clicks)} vs previous</div></div>
      <div class="card kpi"><div class="label">Impressions</div><div class="value">${fmt(t.impressions)}</div><div class="note">${delta(t.impressions, pv.impressions)} vs previous</div></div>
      <div class="card kpi"><div class="label">Avg. CTR</div><div class="value">${t.ctr}%</div><div class="note">${delta(t.ctr, pv.ctr)}</div></div>
      <div class="card kpi"><div class="label">Avg. position</div><div class="value">${t.position}</div><div class="note">${pv.position ? (t.position < pv.position ? `<span class="delta-up">better</span> than ${pv.position}` : t.position > pv.position ? `<span class="delta-down">worse</span> than ${pv.position}` : "same as previous period") : ""}</div></div></div>
    <div class="card"><div class="card-head"><h2>Performance</h2><span class="muted" style="font-size:12px"><span class="legend-dot" style="background:#2f6fec"></span>Clicks <span class="legend-dot" style="background:#8b5cf6;margin-left:10px"></span>Impressions</span></div><div class="chart-box"><canvas id="gch"></canvas></div></div>
    <div class="card section"><div class="tabs"><button class="tab active" data-g="striking">Almost page 1 <span class="count">${r.striking.length}</span></button><button class="tab" data-g="queries">Queries <span class="count">${r.queries.length}</span></button>
      <button class="tab" data-g="pages">Pages <span class="count">${r.pages.length}</span></button><button class="tab" data-g="low_ctr">Low CTR <span class="count">${r.low_ctr.length}</span></button>
      <button class="tab" data-g="countries">Countries</button><button class="tab" data-g="devices">Devices</button></div><p class="muted" id="ghelp" style="margin:-4px 0 10px"></p><div id="gt"></div></div>`;
  charts.push(new Chart($("#gch"), { type: "line", data: { labels: r.daily.map((d) => d.date), datasets: [
    { label: "Clicks", data: r.daily.map((d) => d.clicks), borderColor: "#2f6fec", backgroundColor: "#2f6fec18", fill: true, tension: .3, pointRadius: 0, yAxisID: "y" },
    { label: "Impressions", data: r.daily.map((d) => d.impressions), borderColor: "#8b5cf6", tension: .3, pointRadius: 0, yAxisID: "y1" }] },
    options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { display: false } },
      scales: { y: { grid: { color: "#eef0f3" }, ticks: { callback: (v) => fmt(v) } }, y1: { position: "right", grid: { display: false }, ticks: { callback: (v) => fmt(v) } }, x: { grid: { display: false }, ticks: { maxTicksLimit: 10 } } } } }));
  const m = [{ key: "clicks", label: "Clicks", num: true, render: (x) => num(x.clicks) }, { key: "impressions", label: "Impressions", num: true, render: (x) => num(x.impressions) },
    { key: "ctr", label: "CTR", num: true, render: (x) => x.ctr + "%" }, { key: "position", label: "Position", num: true, render: (x) => `<span class="pos">${x.position}</span>` }];
  const qcols = [{ key: "query", label: "Query", render: (x) => kwLink(x.query), cls: "kw" }, ...m,
    { key: "change", label: "Change", num: true, render: (x) => (x.change ? `<span class="${x.change > 0 ? "up" : "down"}">${x.change > 0 ? "▲" : "▼"} ${Math.abs(x.change)}</span>` : '<span class="muted">—</span>') }];
  const defs = {
    striking: { rows: r.striking, columns: qcols, help: "Keywords ranking 4–20 with real impressions. A small push (better title, more content, a few links) can move these onto page 1." },
    queries: { rows: r.queries, columns: qcols, help: "Every search query your site appeared for." },
    pages: { rows: r.pages, columns: [{ key: "page", label: "Page", render: (x) => urlCell(x.page), cls: "url" }, ...m], help: "Your pages by Google search clicks." },
    low_ctr: { rows: r.low_ctr, columns: qcols, help: "You rank in the top 5 but few people click. Rewrite the title and meta description to be more compelling." },
    countries: { rows: r.countries, columns: [{ key: "country", label: "Country", render: (x) => esc((x.country || "").toUpperCase()) }, ...m], help: "" },
    devices: { rows: r.devices, columns: [{ key: "device", label: "Device", render: (x) => esc(x.device) }, ...m], help: "" },
  };
  let tbl;
  const show = (k) => {
    $("#ghelp").textContent = defs[k].help;
    tbl = makeTable($("#gt"), { csv: `gsc-${k}`, rows: defs[k].rows, columns: defs[k].columns, selectable: ["striking", "queries", "low_ctr"].includes(k), empty: "No data for this period" });
    if (["striking", "queries", "low_ctr"].includes(k)) addTrackButton($("#gt"), { selected: () => tbl.selected().map((x) => ({ keyword: x.query })) });
  };
  show("striking");
  $("#gr").querySelectorAll("[data-g]").forEach((b) => (b.onclick = () => { $("#gr").querySelectorAll("[data-g]").forEach((x) => x.classList.toggle("active", x === b)); show(b.dataset.g); }));
};

// ---------- Analytics ----------
views.ga = async (p) => {
  view.innerHTML = `<h1>Analytics</h1><p class="sub">Your Google Analytics 4 traffic: how much comes from organic search and which pages people land on.</p><div id="out">${loading()}</div>`;
  const g = await gstatus(true);
  if (!g.connection) return needGoogle($("#out"), "your Analytics data");
  let props;
  try { props = (await api("/api/ga/properties")).items; } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  if (!props.length) { $("#out").innerHTML = `<div class="card empty">No Google Analytics 4 properties on <b>${esc(g.connection.email)}</b>.</div>`; return; }
  const prop = p.prop || store.get("gaProp", props[0].property);
  const days = Number(p.days || 28);
  store.set("gaProp", prop);
  $("#out").innerHTML = `<div class="filters"><select id="gp">${props.map((x) => `<option value="${esc(x.property)}" ${x.property === prop ? "selected" : ""}>${esc(x.name)} (${esc(x.account)})</option>`).join("")}</select>
    <select id="gd">${[7, 28, 90, 180, 365].map((d) => `<option value="${d}" ${d === days ? "selected" : ""}>Last ${d} days</option>`).join("")}</select><span id="gc" class="muted" style="font-size:12px"></span></div><div id="gr">${loading("Loading Analytics…")}</div>`;
  const go = (refresh) => (location.hash = `#/ga?${qs({ prop: $("#gp").value, days: $("#gd").value, ...(refresh ? { r: Date.now() } : {}) })}`);
  $("#gp").onchange = () => go(); $("#gd").onchange = () => go();
  let r;
  try { r = await api(`/api/ga/report?${qs({ prop, days, refresh: p.r ? "true" : "false" })}`); } catch (e) { $("#gr").innerHTML = errorBox(e); return; }
  $("#gc").innerHTML = `updated ${ago(r.cached_at)} · <button class="link-btn" id="grf" style="font-size:12px">refresh</button>`;
  $("#grf").onclick = () => go(true);
  const o = r.organic || {};
  $("#gr").innerHTML = `<div class="kpis">${kpi("Organic sessions", fmt(o.sessions || 0), `last ${r.days} days`, true)}${kpi("Organic users", fmt(o.totalUsers || 0))}${kpi("Share of all traffic", r.organic_share + "%", `of ${fmt(r.total_sessions)} sessions`)}
      ${kpi("Engagement rate", ((o.engagementRate || 0) * 100).toFixed(0) + "%", "organic visitors")}${kpi("Key events", fmt(o.keyEvents || 0), "from organic")}</div>
    <div class="card"><div class="card-head"><h2>Sessions per day</h2><span class="muted" style="font-size:12px"><span class="legend-dot" style="background:#1a9e5c"></span>Organic search <span class="legend-dot" style="background:#c4c8d0;margin-left:10px"></span>All traffic</span></div><div class="chart-box"><canvas id="gach"></canvas></div></div>
    <div class="grid g2 section" style="grid-template-columns:1fr 2fr"><div class="card"><h2>Channels</h2><div id="gch2"></div></div><div class="card"><h2>Top organic landing pages</h2><div id="glp"></div></div></div>`;
  charts.push(new Chart($("#gach"), { type: "line", data: { labels: r.daily.map((d) => d.date), datasets: [
    { label: "Organic", data: r.daily.map((d) => d.organic), borderColor: "#1a9e5c", backgroundColor: "#1a9e5c22", fill: true, tension: .3, pointRadius: 0 },
    { label: "All", data: r.daily.map((d) => d.total), borderColor: "#c4c8d0", tension: .3, pointRadius: 0 }] },
    options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { display: false } }, scales: { y: { grid: { color: "#eef0f3" } }, x: { grid: { display: false }, ticks: { maxTicksLimit: 10 } } } } }));
  makeTable($("#gch2"), { csv: "ga-channels", pageSize: 15, rows: r.channels, columns: [
    { key: "sessionDefaultChannelGroup", label: "Channel" }, { key: "sessions", label: "Sessions", num: true, render: (x) => num(x.sessions) },
    { key: "keyEvents", label: "Key events", num: true, render: (x) => num(x.keyEvents) }] });
  makeTable($("#glp"), { csv: "ga-organic-landing-pages", pageSize: 15, rows: r.landing, columns: [
    { key: "landingPage", label: "Landing page", render: (x) => esc(x.landingPage), cls: "url" }, { key: "sessions", label: "Sessions", num: true, render: (x) => num(x.sessions) },
    { key: "engagementRate", label: "Engaged", num: true, render: (x) => (x.engagementRate * 100).toFixed(0) + "%" }, { key: "keyEvents", label: "Key events", num: true, render: (x) => num(x.keyEvents) }] });
};

// ---------- Business Profile link + performance ----------
async function gbpLinkBox(b) {
  const g = await gstatus(true);
  const box = document.createElement("div");
  box.className = "card";
  box.style.marginBottom = "16px";
  if (b.gbp) {
    box.innerHTML = `<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">${GLOGO}<b>Linked to Google Business Profile</b><span class="muted">${esc(b.gbp.title || b.gbp.location)}</span>
      <span class="spacer" style="flex:1"></span><button class="link-btn" id="unl" style="font-size:12px">Unlink</button></div>`;
    box.querySelector("#unl").onclick = async () => { await api(`/api/local/businesses/${b.id}/gbp`, { method: "POST", body: {} }); route(); };
    return box;
  }
  box.innerHTML = `<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">${GLOGO}<div style="flex:1;min-width:240px"><b>Manage this business on Google from RankScope</b>
    <div class="muted" style="font-size:12px">Link your Google Business Profile to post review replies, edit your description and see calls, directions and website clicks.</div></div>
    <button class="btn secondary small" id="lnk">${g.connection ? "Link Business Profile" : "Connect Google"}</button></div><div id="lnkOut"></div>`;
  box.querySelector("#lnk").onclick = async () => {
    if (!g.connection) { if (!g.configured) return toast(STATUS.user.is_admin ? "Finish the Google setup in Settings → Admin first." : "Ask your admin to set up Google first.", true); return connectGoogle(); }
    const out = box.querySelector("#lnkOut");
    out.innerHTML = loading("Loading your Business Profiles…");
    try {
      const locs = (await api("/api/gbp/locations")).items;
      if (!locs.length) { out.innerHTML = `<p class="muted">No Business Profiles found on ${esc(g.connection.email)}.</p>`; return; }
      out.innerHTML = `<p class="muted" style="margin-top:12px">Which profile is <b>${esc(b.title)}</b>?</p>` + locs.map((l, i) => `<div class="place-row"><div class="grow"><b>${esc(l.title)}</b><div class="muted" style="font-size:12px">${esc(l.address)} · ${esc(l.category)}</div></div><button class="btn small" data-l="${i}">Link</button></div>`).join("");
      out.querySelectorAll("[data-l]").forEach((x) => (x.onclick = async () => {
        const l = locs[Number(x.dataset.l)];
        await api(`/api/local/businesses/${b.id}/gbp`, { method: "POST", body: { account: l.account, location: l.location, title: l.title, description: l.description || "", place_id: l.place_id || null } });
        toast("Linked to Google Business Profile."); route();
      }));
    } catch (e) { out.innerHTML = errorBox(e); }
  };
  return box;
}

async function performanceTab(b, el, p) {
  if (!b.gbp) { el.innerHTML = ""; el.appendChild(await gbpLinkBox(b)); return; }
  const days = Number(p.days || 90);
  el.innerHTML = loading("Loading Business Profile performance…");
  let r;
  try { r = await api(`/api/local/businesses/${b.id}/performance?days=${days}${p.r ? "&refresh=true" : ""}`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const t = r.totals;
  el.innerHTML = `<div class="filters"><select id="pd">${[30, 90, 180, 365].map((d) => `<option value="${d}" ${d === days ? "selected" : ""}>Last ${d} days</option>`).join("")}</select><span class="muted" style="font-size:12px">${r.start} → ${r.end} · from Google</span></div>
    <div class="kpis">${kpi("Profile views", fmt(t.views_maps + t.views_search), `${fmt(t.views_search)} Search · ${fmt(t.views_maps)} Maps`, true)}${kpi("Calls", fmt(t.calls))}${kpi("Website clicks", fmt(t.website))}${kpi("Direction requests", fmt(t.directions))}</div>
    <div class="card"><h2>Views per day</h2><div class="chart-box"><canvas id="pv"></canvas></div></div>
    <div class="card section"><h2>Actions per day</h2><div class="chart-box"><canvas id="pa"></canvas></div></div>`;
  $("#pd").onchange = () => (location.hash = `#/local?id=${b.id}&tab=performance&days=${$("#pd").value}`);
  const L = r.daily.map((d) => d.date);
  const opt = { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { position: "bottom" } }, scales: { y: { grid: { color: "#eef0f3" } }, x: { grid: { display: false }, ticks: { maxTicksLimit: 10 } } } };
  charts.push(new Chart($("#pv"), { type: "bar", data: { labels: L, datasets: [{ label: "Google Search", data: r.daily.map((d) => d.views_search), backgroundColor: "#2f6fec" }, { label: "Google Maps", data: r.daily.map((d) => d.views_maps), backgroundColor: "#1a9e5c" }] }, options: { ...opt, scales: { ...opt.scales, x: { ...opt.scales.x, stacked: true }, y: { ...opt.scales.y, stacked: true } } } }));
  charts.push(new Chart($("#pa"), { type: "line", data: { labels: L, datasets: [
    { label: "Calls", data: r.daily.map((d) => d.calls), borderColor: "#ff642d", tension: .3, pointRadius: 0 },
    { label: "Website", data: r.daily.map((d) => d.website), borderColor: "#2f6fec", tension: .3, pointRadius: 0 },
    { label: "Directions", data: r.daily.map((d) => d.directions), borderColor: "#8b5cf6", tension: .3, pointRadius: 0 }] }, options: opt }));
}

// ---------- Settings: Google + Admin ----------
async function googleSettingsCards(container) {
  const g = await gstatus(true);
  const p = hashParams();
  const card = document.createElement("div");
  card.className = "card";
  const c = g.connection;
  card.innerHTML = `<h2>${GLOGO} Google</h2>
    ${p.google === "error" ? errorBox(decodeURIComponent(p.msg || "Google sign-in failed")) : ""}
    ${c ? `<p>Connected as <b>${esc(c.email || "your Google account")}</b> · ${ago(c.connected)}</p>
      <table><tr><td>${c.search_console ? "✅" : "⚠️"} Search Console</td></tr><tr><td>${c.analytics ? "✅" : "⚠️"} Google Analytics</td></tr><tr><td>${c.business_profile ? "✅" : "⚠️"} Business Profile</td></tr></table>
      <div style="display:flex;gap:8px;margin-top:12px"><a class="btn secondary small" href="#/gsc">Open Search Console</a><button class="btn secondary small" id="gre">Reconnect</button><button class="btn danger small" id="gdis">Disconnect</button></div>`
    : g.configured ? `<p class="muted" style="margin-top:0">Connect your website (Search Console + Analytics) and your Google Business Profile.</p><button class="btn" id="gcon">${GLOGO} Connect Google</button>`
    : `<p class="muted">${STATUS.user.is_admin ? "Finish the one-time Google setup in the Admin section below, then connect here." : "Your admin hasn't set up Google yet."}</p>`}`;
  container.appendChild(card);
  if ($("#gcon")) $("#gcon").onclick = connectGoogle;
  if ($("#gre")) $("#gre").onclick = connectGoogle;
  if ($("#gdis")) $("#gdis").onclick = async () => { if (confirm("Disconnect Google?")) { await api("/api/google/disconnect", { method: "POST" }); views.settings(); } };
  if (!g.admin) return;
  const a = g.admin;
  const adm = document.createElement("div");
  adm.className = "card section";
  adm.innerHTML = `<h2>${g.configured ? "✅ " : ""}One-time Google setup (free, about 10 minutes)</h2>
    <p class="muted" style="margin-top:0">Google needs a small “app” in your own Google account so RankScope can read your data. It's free, needs no credit card, and only you will use it.</p>
    <div class="grid g2">
      <div class="setup"><ol style="padding-left:18px;margin:0;font-size:13px">
        <li>Open <a href="https://console.cloud.google.com/projectcreate" target="_blank" rel="noopener">Google Cloud → New project</a>, name it “RankScope”, click <b>Create</b>. (If it asks for billing, skip it — nothing here needs billing.)</li>
        <li>Turn on these APIs — open each link and click <b>Enable</b>:<br>
          <a href="https://console.cloud.google.com/apis/library/searchconsole.googleapis.com" target="_blank" rel="noopener">Search Console</a> ·
          <a href="https://console.cloud.google.com/apis/library/analyticsdata.googleapis.com" target="_blank" rel="noopener">Analytics Data</a> ·
          <a href="https://console.cloud.google.com/apis/library/analyticsadmin.googleapis.com" target="_blank" rel="noopener">Analytics Admin</a> ·
          <a href="https://console.cloud.google.com/apis/library/mybusinessaccountmanagement.googleapis.com" target="_blank" rel="noopener">My Business Account Management</a> ·
          <a href="https://console.cloud.google.com/apis/library/mybusinessbusinessinformation.googleapis.com" target="_blank" rel="noopener">My Business Business Information</a> ·
          <a href="https://console.cloud.google.com/apis/library/businessprofileperformance.googleapis.com" target="_blank" rel="noopener">Business Profile Performance</a> ·
          <a href="https://console.cloud.google.com/apis/library/mybusiness.googleapis.com" target="_blank" rel="noopener">Google My Business</a></li>
        <li>Open <a href="https://console.cloud.google.com/auth/branding" target="_blank" rel="noopener">Google Auth Platform → Branding</a>: app name “RankScope”, your email as support and developer contact. Audience: <b>External</b>.</li>
        <li>Under <a href="https://console.cloud.google.com/auth/audience" target="_blank" rel="noopener">Audience</a> click <b>Publish app</b> → Confirm. (This keeps you signed in permanently. You don't need to submit it for verification — it's only for you.)</li>
        <li>Open <a href="https://console.cloud.google.com/auth/clients/create" target="_blank" rel="noopener">Clients → Create client</a> → type <b>Web application</b> → under <b>Authorized redirect URIs</b> add:
          <div class="copy-field" style="margin:6px 0"><input type="text" readonly value="${esc(a.redirect_uri)}"><button type="button" class="btn secondary small" data-copy="${esc(a.redirect_uri)}">Copy</button></div>
          Click <b>Create</b>.</li>
        <li>Copy the <b>Client ID</b> and <b>Client secret</b> into the boxes on the right and save. Then press <b>Connect Google</b> above.</li>
        <li>When Google says “Google hasn't verified this app”, click <b>Advanced → Go to RankScope (unsafe)</b>. That's expected: it's your own app.</li>
        <li><b>Business Profile only:</b> Google also asks every app to request access once — fill in <a href="https://support.google.com/business/contact/api_default" target="_blank" rel="noopener">this free form</a> with your Google Cloud project number. Approval usually takes a few days; Search Console and Analytics work right away.</li></ol></div>
      <form id="gaf" class="form-grid" style="max-width:none">
        <label>Client ID<input type="text" id="gcid" value="${esc(a.client_id)}" placeholder="…apps.googleusercontent.com"></label>
        <label>Client secret<input type="password" id="gsec" placeholder="${a.has_secret ? "•••••••• (saved)" : "GOCSPX-…"}" autocomplete="new-password"></label>
        <div><button class="btn">Save</button></div>
        <p class="muted" style="font-size:12px;margin:0">Stored only in RankScope's database on this computer.</p>
      </form></div>`;
  container.appendChild(adm);
  adm.querySelectorAll("[data-copy]").forEach((x) => (x.onclick = () => copyText(x.dataset.copy)));
  adm.querySelector("#gaf").onsubmit = async (e) => {
    e.preventDefault();
    const body = { client_id: $("#gcid").value };
    if ($("#gsec").value) body.client_secret = $("#gsec").value;
    try { await api("/api/admin/settings", { method: "POST", body }); toast("Saved. Now press Connect Google."); views.settings(); }
    catch (err) { toast(err.message, true); }
  };
}


// ================= Free research tools =================
const yesno = (v) => (v ? '<span class="up">✓</span>' : '<span class="down">✕</span>');
const rankText = (r) => (r ? `#${num(r)}` : "Not in top 1M");
const sinceText = (w) => (w && w.first_seen ? w.first_seen.slice(0, 4) : "—");
const mapsLink = (id, label) => `<a href="https://www.google.com/maps/place/?q=place_id:${encodeURIComponent(id)}" target="_blank" rel="noopener">${esc(label)}</a>`;
const srcNote = (html) => `<p class="muted" style="font-size:12px;margin:8px 0 0">${html}</p>`;

views.overview = async (p) => {
  view.innerHTML = `<h1>Domain Overview</h1><p class="sub">A live look at any website. Your own sites also show your real Google numbers.</p>
    ${searchForm("Enter a domain, e.g. example.com", p.d)}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/overview?d=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.d) return emptyState("Type a domain to analyse it.");
  const out = $("#out");
  out.innerHTML = loading(`Analysing ${p.d} live… (about 10–20 seconds the first time)`);
  let r;
  try { r = await api(`/api/domain/overview?${qs({ domain: p.d, ...loc() })}`); } catch (e) { out.innerHTML = errorBox(e); return; }
  const pr = r.profile, g = r.gsc && !r.gsc.error ? r.gsc : null;
  const cf = (r.card && r.card.fields) || {};
  const saved = (!r.market || r.market.error) ? [["traffic", "Est. organic traffic", (v) => fmt(v) + "/mo"], ["keywords", "Keywords", fmt], ["dr", "Domain Rating (DR)", (v) => v],
    ["backlinks", "Backlinks", fmt], ["health", "Site health", (v) => v + "/100"], ["speed", "Phone speed", (v) => v + "/100"]]
    .filter(([k]) => cf[k] && cf[k].value != null)
    .map(([k, label, f]) => kpi(label, f(cf[k].value), `saved ${ago(cf[k].ts)} · ${cf[k].source}`)).join("") : "";
  out.innerHTML = `
    ${g ? `<div class="card" style="margin-bottom:16px"><div class="card-head"><h2>${GLOGO} Your Google search performance (last 28 days)</h2><a href="#/gsc?site=${encodeURIComponent(g.site)}">Open Search Console →</a></div>
      <div class="kpis">${kpi("Clicks", fmt(g.totals.clicks), "", true)}${kpi("Impressions", fmt(g.totals.impressions))}${kpi("Avg. position", g.totals.position)}${kpi("Keywords", num(g.queries.length) + (g.queries.length >= 50 ? "+" : ""), `${g.striking.length} almost on page 1`)}</div>
      <div class="chart-box" style="height:200px"><canvas id="oc"></canvas></div></div>`
      : r.gsc && r.gsc.error ? errorBox(r.gsc.error) : ""}
    ${saved ? `<div class="card" style="margin-bottom:16px"><h2>Saved numbers</h2><div class="kpis">${saved}</div></div>` : ""}
    ${r.market && !r.market.error ? marketBlock(r) : r.market && r.market.error ? `<div class="card vol-note">${esc(r.market.error)}</div>` : ""}
    <div class="kpis">
      ${kpi("Authority score", r.authority ?? "—", `0–100 · ${r.authority_source}`, true)}
      ${r.market && !r.market.error ? "" : kpi("Est. organic traffic", r.estimate && r.estimate.status === "done" ? (r.estimate.traffic != null ? fmt(r.estimate.traffic) + "/mo" : num(r.estimate.keywords) + " keywords") : r.estimate && r.estimate.status === "running" ? "Estimating… " + (r.estimate.progress || 0) + "%" : `<button class="btn small" id="estGo">Estimate</button>`,
        r.estimate && r.estimate.status === "done" ? `<a href="#/estimate?id=${r.estimate.id}">${num(r.estimate.keywords)} ranking keywords →</a>` : "keywords & traffic from live rankings")}
      ${kpi("Popularity rank", rankText(r.rank), "among the world's top 1M sites")}
      ${kpi("Pages", num(r.page_count), `${num(r.recent_pages)} updated in last 90 days`)}
      ${kpi("Online since", sinceText(r.wayback), r.wayback?.years?.length ? `archived in ${r.wayback.years.length} years` : "")}
      ${kpi("Homepage speed", pr.load_time + "s", `${num(pr.size_kb)} KB`)}
      ${kpi("Runs ads on", pr.ads.length ? pr.ads.length + " platform" + (pr.ads.length > 1 ? "s" : "") : "none found", pr.ads.slice(0, 2).join(", "))}
    </div>
    <div class="grid g2">
      <div class="card"><h2>SEO basics (homepage)</h2><table>
        <tr><td>Title</td><td>${esc(pr.title) || '<span class="down">missing</span>'}</td></tr>
        <tr><td>Meta description</td><td>${esc(pr.meta_description.slice(0, 160)) || '<span class="down">missing</span>'}</td></tr>
        <tr><td>H1</td><td>${pr.h1.map(esc).join(" · ") || '<span class="down">missing</span>'}</td></tr>
        <tr><td>HTTPS</td><td>${yesno(pr.https)}</td></tr><tr><td>Mobile viewport</td><td>${yesno(pr.viewport)}</td></tr>
        <tr><td>Structured data</td><td>${pr.schema.map(esc).join(", ") || '<span class="muted">none</span>'}</td></tr>
        <tr><td>Language</td><td>${esc(pr.lang) || "—"}</td></tr><tr><td>Words on homepage</td><td>${num(pr.words)}</td></tr></table>
        <p style="margin-bottom:0"><a href="#/audit">Run a full Site Audit →</a></p></div>
      <div class="card"><h2>Built with</h2><div class="recent">${pr.tech.map((t) => `<a href="javascript:void 0">${esc(t)}</a>`).join("") || '<span class="muted">Nothing recognised</span>'}</div>
        <h2 style="margin-top:16px">Ad platforms</h2><div class="recent">${pr.ads.map((t) => `<a href="#/ads?d=${encodeURIComponent(r.domain)}">${esc(t)}</a>`).join("") || '<span class="muted">No ad tracking found on the homepage</span>'}</div>
        <h2 style="margin-top:16px">Social profiles</h2><div class="recent">${pr.socials.map((s) => `<a href="https://${esc(s)}" target="_blank" rel="noopener">${esc(s)}</a>`).join("") || '<span class="muted">None linked</span>'}</div></div>
    </div>
    <div class="grid g2 section">
      <div class="card"><div class="card-head"><h2>Sites competing for the same searches</h2>${r.competitors.length ? `<a href="#/compare?d=${[r.domain, ...r.competitors.slice(0, 3).map((c) => c.domain)].map(encodeURIComponent).join(",")}">Compare →</a>` : ""}</div><div id="compT"></div>
        ${srcNote(r.market && !r.market.error ? "Sites ranking for the most of the same Google keywords (DataForSEO)." : `Found by searching ${r.competitor_queries.map((q) => `“${esc(q)}”`).join(", ")} live (DuckDuckGo / Bing results).`)}</div>
      ${g ? `<div class="card"><div class="card-head"><h2>Your top keywords</h2><a href="#/gsc">All →</a></div><div id="kwT"></div></div>`
          : `<div class="card"><h2>Top pages</h2><p class="muted">See every page ${esc(r.domain)} publishes.</p><a class="btn secondary small" href="#/pages?d=${encodeURIComponent(r.domain)}">Open Top Pages →</a>
             ${!r.own ? `<p class="muted" style="font-size:12px;margin-top:14px">Is this your site? Add it to Google Search Console and <a href="#/settings">connect Google</a> to see its real clicks, keywords and positions here.</p>` : ""}</div>`}
    </div>`;
  destroyCharts();
  if (g) {
    charts.push(new Chart($("#oc"), { type: "line", data: { labels: g.daily.map((d) => d.date), datasets: [{ data: g.daily.map((d) => d.clicks), borderColor: "#2f6fec", backgroundColor: "#2f6fec18", fill: true, tension: .3, pointRadius: 0 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { grid: { color: "#eef0f3" } }, x: { grid: { display: false }, ticks: { maxTicksLimit: 8 } } } } }));
    makeTable($("#kwT"), { csv: `${r.domain}-keywords`, pageSize: 10, rows: g.queries, columns: [
      { key: "query", label: "Keyword", render: (x) => kwLink(x.query), cls: "kw" }, { key: "clicks", label: "Clicks", num: true }, { key: "impressions", label: "Impr.", num: true, render: (x) => num(x.impressions) },
      { key: "position", label: "Pos.", num: true, render: (x) => `<span class="pos">${x.position}</span>` }] });
  }
  makeTable($("#compT"), { csv: `${r.domain}-competitors`, pageSize: 10, rows: r.competitors, empty: "None found", columns: [
    { key: "domain", label: "Domain", render: (c) => domainLink(c.domain) }, { key: "authority", label: "Authority", num: true, render: (c) => c.authority ?? "—" }, { key: "shared", label: r.market && !r.market.error ? "Common keywords" : "Shared searches", num: true },
    ...(r.market && !r.market.error ? [{ key: "traffic", label: "Est. traffic", num: true, render: (c) => fmt(c.traffic) }] : [])] });
  if (r.market && !r.market.error) marketCharts(r);
  if ($("#estGo")) $("#estGo").onclick = async () => { const e = await api("/api/estimates", { method: "POST", body: { domain: r.domain, ...loc() } }); location.hash = `#/estimate?id=${e.id}`; };
};

views.compare = async (p) => {
  const ds = (p.d || "").split(",").filter(Boolean);
  while (ds.length < 3) ds.push("");
  view.innerHTML = `<h1>Compare Domains</h1><p class="sub">Up to five sites side by side, analysed live.</p>
    <form class="searchbar" id="cf">${ds.slice(0, 5).map((d, i) => `<input type="text" class="cd" placeholder="Domain ${i + 1}" value="${esc(d)}" style="min-width:150px;flex:1">`).join("")}
    <button type="button" class="btn secondary" id="addC">+</button><button class="btn">Compare</button></form><div id="out"></div>`;
  $("#addC").onclick = () => { if (view.querySelectorAll(".cd").length < 5) $("#addC").insertAdjacentHTML("beforebegin", `<input type="text" class="cd" placeholder="Domain ${view.querySelectorAll(".cd").length + 1}" style="min-width:150px;flex:1">`); };
  $("#cf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/compare?d=${[...view.querySelectorAll(".cd")].map((i) => i.value.trim()).filter(Boolean).map(encodeURIComponent).join(",")}`; };
  const domains = ds.filter(Boolean);
  if (domains.length < 2) return emptyState("Enter at least two domains to compare.");
  $("#out").innerHTML = loading("Analysing all sites live…");
  let r;
  try { r = await api("/api/compare", { method: "POST", body: { domains, ...loc() } }); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const P = (x) => x.profile && !x.profile.error ? x.profile : null;
  const rows = [
    ["Popularity rank (lower = more popular)", (x) => x.rank, (v) => (v ? "#" + num(v) : "Not in top 1M"), "min"],
    ["Pages in sitemap", (x) => x.page_count, num, "max"],
    ["Pages updated in last 90 days", (x) => x.recent_pages, num, "max"],
    ["Online since", (x) => (x.wayback?.first_seen ? Number(x.wayback.first_seen.slice(0, 4)) : null), (v) => v ?? "—", "min"],
    ["Homepage load time (s)", (x) => P(x)?.load_time, (v) => v ?? "—", "min"],
    ["Homepage size (KB)", (x) => P(x)?.size_kb, (v) => (v == null ? "—" : num(v)), "min"],
    ["Words on homepage", (x) => P(x)?.words, num, "max"],
    ["Internal links on homepage", (x) => P(x)?.internal_links, num, "max"],
    ["Structured data types", (x) => P(x)?.schema.length, num, "max"],
    ["HTTPS", (x) => (P(x) ? (P(x).https ? 1 : 0) : null), (v) => (v == null ? "—" : yesno(v)), "max"],
    ["Ad platforms", (x) => P(x)?.ads.length, (v, x) => (P(x)?.ads.join(", ") || "none"), null],
    ["Built with", () => null, (v, x) => (P(x)?.tech.slice(0, 4).join(", ") || "—"), null],
  ];
  $("#out").innerHTML = `<div class="card"><div class="table-wrap"><table><thead><tr><th>Metric</th>${r.items.map((x, i) => `<th class="num"><span class="legend-dot" style="background:${PALETTE[i]}"></span>${domainLink(x.domain)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(([label, get, f, best]) => {
      const vals = r.items.map(get);
      const nums = vals.filter((v) => v != null);
      const b = best === "max" ? Math.max(...nums) : best === "min" ? Math.min(...nums) : null;
      return `<tr><td>${label}</td>${vals.map((v, i) => `<td class="num" style="${best && v === b && nums.length > 1 && new Set(nums).size > 1 ? "font-weight:700;color:var(--good)" : ""}">${f(v, r.items[i])}</td>`).join("")}</tr>`;
    }).join("")}</tbody></table></div>
    ${srcNote("Popularity: Tranco top-1M list · Online since: Internet Archive · Pages: each site's sitemap · Everything else measured live.")}</div>`;
};

views.pages = async (p) => {
  view.innerHTML = `<h1>Top Pages</h1><p class="sub">Your sites: pages ranked by real Google clicks. Other sites: every page they publish, newest first.</p>${domainForm("pf", p.d)}<div id="out"></div>`;
  $("#pf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/pages?d=${encodeURIComponent($("#pfq").value.trim())}`; };
  if (!p.d) return emptyState("Type a domain.");
  $("#out").innerHTML = loading("Reading pages…");
  let r;
  try { r = await api(`/api/domain/pages?${qs({ domain: p.d, ...loc() })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  $("#out").innerHTML = `<div class="card">${r.source === "gsc" ? `<p style="margin-top:0">${GLOGO} Real clicks from your Google Search Console (last 28 days).</p>` : `<p class="muted" style="margin-top:0">${num(r.items.length)} pages from ${esc(r.domain)}'s sitemap. Use <a href="#/gap?d=${encodeURIComponent(r.domain)}">Content Gap</a> to see which of their topics you're missing.</p>`}<div id="t"></div></div>`;
  if (r.source === "google") {
    $("#out .card p").innerHTML = `${GLOGO} Pages ranked by estimated Google traffic (DataForSEO).`;
    makeTable($("#t"), { csv: `${r.domain}-pages`, rows: r.items, columns: [{ key: "url", label: "Page", render: (x) => urlCell(x.url), cls: "url" }, { key: "traffic", label: "Est. traffic", num: true, render: (x) => num(x.traffic) }, { key: "keywords", label: "Keywords", num: true, render: (x) => num(x.keywords) }] });
    return;
  }
  makeTable($("#t"), { csv: `${r.domain}-pages`, rows: r.items, columns: r.source === "gsc"
    ? [{ key: "page", label: "Page", render: (x) => urlCell(x.page), cls: "url" }, { key: "clicks", label: "Clicks", num: true, render: (x) => num(x.clicks) },
       { key: "impressions", label: "Impressions", num: true, render: (x) => num(x.impressions) }, { key: "ctr", label: "CTR", num: true, render: (x) => x.ctr + "%" },
       { key: "position", label: "Avg. position", num: true }]
    : [{ key: "url", label: "Page", render: (x) => urlCell(x.url), cls: "url" }, { key: "topic", label: "Topic (from URL)", render: (x) => esc(x.topic) || '<span class="muted">—</span>' },
       { key: "lastmod", label: "Last updated", render: (x) => esc(x.lastmod || "—") }] });
};

views.gap = async (p) => {
  const ds = (p.d || "").split(",").filter(Boolean);
  while (ds.length < 3) ds.push("");
  view.innerHTML = `<h1>Content Gap</h1><p class="sub">Topics your competitors have pages about that you don't — your next articles and pages.</p>
    <form class="searchbar" id="gf">${ds.slice(0, 4).map((d, i) => `<input type="text" class="gd" placeholder="${i ? "Competitor " + i : "Your domain"}" value="${esc(d)}" style="min-width:170px;flex:1">`).join("")}
    <button type="button" class="btn secondary" id="addD">+</button><button class="btn">Find gaps</button></form><div id="out"></div>`;
  $("#addD").onclick = () => { if (view.querySelectorAll(".gd").length < 4) $("#addD").insertAdjacentHTML("beforebegin", `<input type="text" class="gd" placeholder="Competitor ${view.querySelectorAll(".gd").length}" style="min-width:170px;flex:1">`); };
  $("#gf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/gap?d=${[...view.querySelectorAll(".gd")].map((i) => i.value.trim()).filter(Boolean).map(encodeURIComponent).join(",")}`; };
  const domains = ds.filter(Boolean);
  if (domains.length < 2) return emptyState("Enter your domain and at least one competitor.");
  $("#out").innerHTML = loading("Reading every page of each site…");
  let r;
  try { r = await api("/api/content-gap", { method: "POST", body: { domains } }); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  $("#out").innerHTML = `<div class="kpis">${r.domains.map((d, i) => kpi(i ? d : d + " (you)", num(r.page_counts[d]), "pages")).join("")}${kpi("Topics you're missing", num(r.items.length), "", true)}</div>
    ${r.no_sitemap.length ? `<div class="error-box">No readable sitemap for: ${r.no_sitemap.map(esc).join(", ")} — results for them are empty.</div>` : ""}
    ${r.themes.length ? `<div class="card" style="margin-bottom:16px"><h2>Recurring themes you don't cover</h2><div class="recent">${r.themes.map((t) => `<a href="#/keywords?q=${encodeURIComponent(t.word)}"><small>${t.pages}</small>${esc(t.word)}</a>`).join("")}</div></div>` : ""}
    <div class="card"><h2>Missing topics</h2><div id="t"></div>${srcNote(`Compared using page addresses in each sitemap${r.own_gsc ? " plus the searches you already get Google traffic for" : ""}.`)}</div>`;
  const t = makeTable($("#t"), { csv: `content-gap-${r.you}`, rows: r.items, selectable: true, empty: "No gaps found — you cover everything they do.", columns: [
    { key: "topic", label: "Topic", render: (x) => kwLink(x.topic), cls: "kw" },
    { key: "n", label: "Competitors", num: true, value: (x) => Object.keys(x.competitors).length, render: (x) => Object.keys(x.competitors).length },
    { key: "pages", label: "Their pages", render: (x) => Object.entries(x.competitors).map(([d, u]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(d)}</a>`).join(" · "), csv: (x) => Object.values(x.competitors).join(" | ") }] });
  addTrackButton($("#t").parentElement, { selected: () => t.selected().map((x) => ({ keyword: x.topic })) });
};

views.ads = async (p) => {
  view.innerHTML = `<h1>Advertising Research</h1><p class="sub">Which ad platforms a site uses, and one click to see their live ads in the official public ad libraries.</p>${domainForm("af2", p.d)}<div id="out"></div>`;
  $("#af2").onsubmit = (e) => { e.preventDefault(); location.hash = `#/ads?d=${encodeURIComponent($("#af2q").value.trim())}`; };
  if (!p.d) return emptyState("Type a competitor's domain.");
  $("#out").innerHTML = loading();
  let r;
  try { r = await api(`/api/domain/ads?${qs({ domain: p.d, ...loc() })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const lib = [["Google Ads Transparency Center", "Search, YouTube & Display ads", r.links.google], ["Meta Ad Library", "Facebook & Instagram ads", r.links.meta],
    ["LinkedIn Ad Library", "LinkedIn ads", r.links.linkedin], ["TikTok Ad Library", "TikTok ads (EU)", r.links.tiktok]];
  $("#out").innerHTML = `<div class="grid g2"><div class="card"><h2>Ad tracking found on ${esc(r.domain)}</h2>
      ${r.platforms.length ? `<p class="muted" style="margin-top:0">These pixels mean the site is (or recently was) advertising on:</p>${r.platforms.map((x) => `<div class="check-row"><span class="check-icon pass">✓</span><b>${esc(x)}</b></div>`).join("")}`
        : `<p class="muted">No ad pixels found on the homepage — they probably don't run paid ads (or only on landing pages).</p>`}</div>
    <div class="card"><h2>See their live ads</h2>${lib.map(([n, d, u]) => `<div class="list-row"><div class="grow"><b>${n}</b><div class="muted" style="font-size:12px">${d}</div></div><a class="btn secondary small" href="${esc(u)}" target="_blank" rel="noopener">Open ↗</a></div>`).join("")}
      ${srcNote("These are free, official libraries run by Google, Meta, LinkedIn and TikTok showing every active ad.")}</div></div>`;
};

views.serp = async (p) => {
  view.innerHTML = `<h1>SERP Checker</h1><p class="sub">Live search results for any keyword in the selected country.</p>${searchForm("Enter a keyword", p.q, "Check")}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/serp?${qs({ q: $("#q").value.trim() })}`; };
  if (!p.q) return emptyState("Type a keyword to see who ranks for it.");
  $("#out").innerHTML = loading("Searching…");
  try {
    const r = await api(`/api/serp?${qs({ keyword: p.q, ...loc() })}`);
    $("#out").innerHTML = `${areaChip(r.area)}${r.ai_overview ? `<div class="card aio-card"><h2>✨ Google AI Overview</h2><div id="aioT" class="aio-text"></div>${r.ai_overview.references.length ? `<p class="muted" style="font-size:12px;margin-bottom:4px">Sources Google's AI cites:</p><div class="recent">${r.ai_overview.references.map((x) => `<a href="${esc(x.url || "#")}" target="_blank" rel="noopener">${esc(x.domain || x.title)}</a>`).join("")}</div>` : ""}</div>` : ""}
      ${r.features && r.features.length ? `<div class="card" style="font-size:13px;margin-bottom:16px"><b>On this results page:</b> ${r.features.filter((f) => f !== "organic").map((f) => `<span class="chip">${esc(f.replace(/_/g, " "))}</span>`).join(" ")}</div>` : ""}
      <div class="card"><div id="t"></div>${srcNote(r.source.startsWith("Google") ? `Real Google results via DataForSEO (${r.total ? num(r.total) + " results in total" : "top 100"}).` : `Results from ${esc(r.source)}. Google doesn't offer free search results, so positions can differ a little from Google. For your own site's real Google positions use <a href="#/gsc">Search Console</a>.`)}</div>`;
    if (r.ai_overview && $("#aioT")) mdInto($("#aioT"), r.ai_overview.text || "");
    makeTable($("#t"), { csv: `serp-${p.q}`, pageSize: 50, rows: r.items, columns: [
      { key: "position", label: "#", num: true, render: (x) => `<span class="pos">${x.position}</span>` },
      { key: "domain", label: "Domain", render: (x) => domainLink(x.domain) },
      { key: "title", label: "Result", render: (x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a><div class="muted" style="font-size:12px">${esc(x.snippet.slice(0, 160))}</div>` }] });
  } catch (e) { $("#out").innerHTML = errorBox(e); }
};

const drChip = (v) => (v == null ? '<span class="muted">—</span>' : `<span class="chip" title="Domain rating 0-100 (DataForSEO domain rank ÷ 10). Similar to Ahrefs DR, not the same number." style="font-weight:700;background:${v >= 60 ? "#dcfce7" : v >= 30 ? "#fef9c3" : "#f1f5f9"};color:${v >= 60 ? "#166534" : v >= 30 ? "#854d0e" : "#475569"}">${v}</span>`);
const drCol = { key: "dr", label: "DR", num: true, value: (x) => (x.dr == null ? -1 : x.dr), render: (x) => drChip(x.dr), csv: (x) => (x.dr ?? "") };

views.organic = async (p) => {
  view.innerHTML = `<h1>Organic Rankings</h1><p class="sub">Every Google search a site ranks for, with its position change: new, improved and declined keywords, and the pages that rank.</p>${searchForm("Enter a domain", p.d, "Analyze")}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/organic?d=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.d) return emptyState("Type a domain to see its organic keywords and position changes.");
  $("#out").innerHTML = loading("Loading organic rankings…");
  let r; try { r = await api(`/api/tools/organic?${qs({ d: p.d, ...loc() })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const s = r.summary;
  $("#out").innerHTML = `${s.shown && s.shown < s.total ? `<p class="muted">The site ranks for ${fmt(s.total)} keywords; the numbers and table below cover the top ${fmt(s.shown)} by traffic.</p>` : ""}<div class="kpis">${kpi("Keywords", fmt(s.total), "ranking in top 100", true)}${kpi("Traffic", fmt(s.traffic), "est. visits / month")}${kpi("Top 3", fmt(s.top3))}${kpi("Top 10", fmt(s.top10))}${kpi("New", fmt(s.new), "since last month")}${kpi("Improved", fmt(s.up))}${kpi("Declined", fmt(s.down))}</div>
    <div class="card"><div class="tabs"><button class="tab active" data-f="all">All</button><button class="tab" data-f="new">New</button><button class="tab" data-f="up">Improved</button><button class="tab" data-f="down">Declined</button></div><div id="ot"></div></div>`;
  const t = makeTable($("#ot"), { csv: `${r.target}-organic`, rows: r.items, pageSize: 100, columns: [
    { key: "keyword", label: "Keyword", render: (x) => `<a href="#/kwoverview?q=${encodeURIComponent(x.keyword)}">${esc(x.keyword)}</a>` },
    { key: "position", label: "Pos.", num: true },
    { key: "change", label: "Change", num: true, render: (x) => x.is_new ? '<span class="chip">new</span>' : x.change ? `<span style="color:${x.change > 0 ? "var(--good)" : "var(--bad)"}">${x.change > 0 ? "▲" : "▼"}${Math.abs(x.change)}</span>` : "—" },
    { key: "volume", label: "Volume", num: true, render: (x) => num(x.volume) },
    { key: "kd", label: "KD %", num: true, render: (x) => kd(x.kd) },
    { key: "intent", label: "Intent", render: (x) => intent(x.intent) },
    { key: "traffic", label: "Traffic", num: true, render: (x) => num(x.traffic) },
    { key: "cpc", label: "CPC", num: true, render: (x) => (x.cpc == null ? "—" : "$" + x.cpc) },
    { key: "url", label: "URL", render: (x) => `<a href="${esc(x.url || "")}" target="_blank" rel="noopener" class="muted" style="font-size:12px">${esc((x.url || "").replace(/^https?:\/\/[^/]+/, "") || "/")}</a>` },
  ] });
  document.querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => {
    document.querySelectorAll("[data-f]").forEach((x) => x.classList.toggle("active", x === b));
    const f = b.dataset.f; t.setRows(r.items.filter((x) => f === "all" || (f === "new" && x.is_new) || (f === "up" && x.is_up && !x.is_new) || (f === "down" && x.is_down)));
  }));
};

views.kwoverview = async (p) => {
  view.innerHTML = `<h1>Keyword Overview</h1><p class="sub">Everything about one keyword: searches, difficulty, cost per click, intent, 12-month trend, who ranks on Google, and related keywords and questions.</p>${searchForm("Enter a keyword", p.q, "Analyze")}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/kwoverview?q=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.q) return emptyState("Type a keyword.");
  $("#out").innerHTML = loading("Analyzing the keyword…");
  let r; try { r = await api(`/api/tools/keyword?${qs({ q: p.q, ...loc() })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const tr = r.trend || [];
  const kdTxt = r.kd == null ? "" : r.kd < 15 ? "Very easy" : r.kd < 30 ? "Easy" : r.kd < 50 ? "Possible" : r.kd < 70 ? "Difficult" : "Very hard";
  $("#out").innerHTML = `${areaChip(r.area)}${r.local_error ? `<p class="muted">Local searches unavailable: ${esc(r.local_error)}</p>` : ""}<div class="kpis">${kpi("Volume", fmt(r.volume), "searches / month, whole country", true)}${r.area ? kpi("Local searches", r.local_volume == null ? "—" : fmt(r.local_volume), `/ month from ${esc(r.area)}`, true) : ""}${kpi("Keyword difficulty", r.kd ?? "—", kdTxt)}${kpi("CPC", r.cpc == null ? "—" : "$" + r.cpc, "cost per click on Google Ads")}${kpi("Competition", r.competition || "—", "for ads")}${kpi("Intent", r.intent || "—")}${kpi("Results", fmt(r.results), "pages on Google")}</div>
    <div class="grid g2"><div class="card"><h2>Trend (12 months)</h2><div style="height:160px"><canvas id="kwTr"></canvas></div>
      <p class="muted" style="font-size:12px">SERP features: ${(r.serp_features || r.features_live || []).map((f) => `<span class="chip">${esc(f.replace(/_/g, " "))}</span>`).join(" ") || "—"}</p></div>
    <div class="card"><h2>Top 10 on Google${r.area ? ` <span class="muted" style="font-size:12px;font-weight:500">from ${esc(r.area)}</span>` : ""}</h2>${r.local_pack && r.local_pack.length ? `<p class="muted" style="font-size:12px">Map pack: ${r.local_pack.map((x) => esc(x.title)).join(" · ")}</p>` : ""}
      <ol style="margin:0;padding-left:18px">${r.serp.map((x) => `<li style="margin:4px 0"><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title || x.domain)}</a><div class="muted" style="font-size:11px">${esc(x.domain)}</div></li>`).join("")}</ol></div></div>
    <div class="grid g2"><div class="card"><h2>Keyword variations</h2><div id="kwV"></div></div><div class="card"><h2>Questions</h2><div id="kwQ"></div></div></div>`;
  if (window.Chart && tr.length) charts.push(new Chart($("#kwTr"), { type: "bar", data: { labels: tr.map((_, i) => i + 1), datasets: [{ data: tr, backgroundColor: "#ff642d" }] }, options: { plugins: { legend: { display: false } }, scales: { x: { display: false } }, maintainAspectRatio: false } }));
  const cols = [{ key: "keyword", label: "Keyword", render: (x) => `<a href="#/kwoverview?q=${encodeURIComponent(x.keyword)}">${esc(x.keyword)}</a>` }, { key: "volume", label: "Volume", num: true, render: (x) => num(x.volume) },
    ...(r.area ? [{ key: "local_volume", label: "Local", num: true, render: (x) => num(x.local_volume) }] : []), { key: "kd", label: "KD %", num: true, render: (x) => kd(x.kd) }];
  makeTable($("#kwV"), { csv: `${r.keyword}-variations`, rows: r.variations, pageSize: 15, empty: "None found", columns: cols });
  makeTable($("#kwQ"), { csv: `${r.keyword}-questions`, rows: r.questions, pageSize: 15, empty: "No questions found", columns: cols });
};

views.strategy = async (p) => {
  view.innerHTML = `<h1>Keyword Strategy Builder</h1><p class="sub">Type one topic. RankScope gathers up to 1,000 related searches and groups them into topics: one pillar page plus the supporting pages to write, each with its keywords, total searches and difficulty.</p>${searchForm("Enter a topic, e.g. roof repair", p.q, "Build strategy")}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/strategy?q=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.q) return emptyState("Type a topic.");
  $("#out").innerHTML = loading("Collecting and grouping keywords…");
  let r; try { r = await api(`/api/tools/strategy?${qs({ q: p.q, ...loc() })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  $("#out").innerHTML = `<div class="kpis">${kpi("Keywords", fmt(r.keywords), "found for this topic", true)}${kpi("Total searches", fmt(r.volume), "per month")}${kpi("Topics", r.topics.length, "pages to plan")}${kpi("Pillar page", esc(r.pillar || "—"), "the main page")}</div>
    <div class="grid g2">${r.topics.map((t, i) => `<div class="card"><div style="display:flex;justify-content:space-between;gap:8px;align-items:baseline"><h2 style="margin:0">${i === 0 ? "🏛 Pillar: " : ""}${esc(t.name)}</h2><span class="muted" style="font-size:12px">${num(t.volume)} searches · KD ${t.kd ?? "—"} · ${esc(t.intent)}</span></div>
      <p class="muted" style="font-size:12px;margin:4px 0 8px">${t.keywords} keywords</p>
      <table style="font-size:12px"><tbody>${t.top.slice(0, 8).map((k) => `<tr><td><a href="#/kwoverview?q=${encodeURIComponent(k.keyword)}">${esc(k.keyword)}</a></td><td class="num">${num(k.volume)}</td><td class="num">${kd(k.kd)}</td></tr>`).join("")}</tbody></table></div>`).join("")}</div>
    <p><button class="btn secondary small" id="stX">Export all as CSV</button></p>`;
  $("#stX").onclick = () => exportCsv(`strategy-${r.seed}`, [{ key: "topic", label: "Topic" }, { key: "keyword", label: "Keyword" }, { key: "volume", label: "Volume" }, { key: "kd", label: "KD" }, { key: "intent", label: "Intent" }],
    r.topics.flatMap((t) => t.top.map((k) => ({ topic: t.name, ...k }))));
};

views.topics = async (p) => {
  view.innerHTML = `<h1>Topic Research</h1><p class="sub">Content ideas for a topic: subtopics people search, the questions they ask, and the headlines already ranking on Google.</p>${searchForm("Enter a topic, e.g. siding", p.q, "Get ideas")}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/topics?q=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.q) return emptyState("Type a topic.");
  $("#out").innerHTML = loading("Finding subtopics, questions and headlines…");
  let r; try { r = await api(`/api/tools/topics?${qs({ q: p.q, ...loc() })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  $("#out").innerHTML = `<div class="grid g2">${r.cards.map((c) => `<div class="card"><h2 style="margin:0 0 4px">${esc(c.name)}</h2><p class="muted" style="font-size:12px;margin:0 0 8px">${num(c.volume)} searches / month · difficulty ${c.kd ?? "—"}</p>
      ${c.headlines && c.headlines.length ? `<b style="font-size:12px">Headlines ranking now</b><ul style="font-size:12px;margin:4px 0 8px;padding-left:18px">${c.headlines.map((h) => `<li><a href="${esc(h.url)}" target="_blank" rel="noopener">${esc(h.title)}</a> <span class="muted">${esc(h.domain)}</span></li>`).join("")}</ul>` : ""}
      ${c.questions.length ? `<b style="font-size:12px">Questions</b><ul style="font-size:12px;margin:4px 0 8px;padding-left:18px">${c.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : ""}
      <b style="font-size:12px">Related searches</b><div style="margin-top:4px">${c.top.slice(0, 8).map((k) => `<a class="chip" href="#/kwoverview?q=${encodeURIComponent(k.keyword)}">${esc(k.keyword)}</a>`).join(" ")}</div></div>`).join("")}</div>`;
};

views.blaudit = async (p) => {
  view.innerHTML = `<h1>Backlink Audit</h1><p class="sub">Checks every site linking to you for spam signals. Toxic links can hurt rankings; download a disavow file for Google if you have many.</p>${searchForm("Enter your domain", p.d, "Audit")}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/blaudit?d=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.d) return emptyState("Type your domain.");
  $("#out").innerHTML = loading("Checking every linking site…");
  let r; try { r = await api(`/api/tools/backlink-audit?${qs({ d: p.d })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const lv = { toxic: "var(--bad)", suspicious: "#d97706", ok: "var(--good)" };
  $("#out").innerHTML = `<div class="kpis">${kpi("Overall toxicity", r.toxicity + "%", r.toxicity >= 30 ? "high: review and disavow" : r.toxicity >= 10 ? "medium" : "low: healthy", true)}${kpi("Linking sites", fmt(r.domains))}${kpi("Toxic", fmt(r.toxic), "spam score 60+")}${kpi("Suspicious", fmt(r.suspicious), "spam score 30–59")}${kpi("Healthy", fmt(r.ok))}</div>
    <div class="card"><p style="margin:0 0 8px"><button class="btn secondary small" id="dvX" ${r.toxic ? "" : "disabled"}>Download disavow file (${r.toxic} toxic)</button> <span class="muted" style="font-size:12px">Upload it in Google's Disavow Links tool only after reviewing the list. Most small sites never need to.</span></p><div id="bt"></div></div>`;
  makeTable($("#bt"), { csv: `${r.target}-backlink-audit`, rows: r.items, pageSize: 100, columns: [
    { key: "domain", label: "Linking site", render: (x) => `<a href="https://${esc(x.domain)}" target="_blank" rel="noopener">${esc(x.domain)}</a>` },
    { key: "level", label: "Status", render: (x) => `<b style="color:${lv[x.level]}">${x.level}</b>` },
    { key: "spam", label: "Spam score", num: true, render: (x) => x.spam ?? "—" },
    { key: "dr", label: "DR", num: true, render: (x) => x.dr ?? "—" },
    { key: "backlinks", label: "Links to you", num: true, render: (x) => num(x.backlinks) },
    { key: "first_seen", label: "First seen" },
  ] });
  $("#dvX").onclick = () => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([r.disavow], { type: "text/plain" })); a.download = `disavow-${r.target}.txt`; a.click(); };
};

views.sensor = async () => {
  view.innerHTML = `<h1>Sensor</h1><p class="sub">How much Google rankings are moving, measured on every keyword you track. A spike on many sites at once usually means a Google update; a spike on one site means something changed there.</p><div id="out">${loading("Measuring…")}</div>`;
  let r; try { r = await api("/api/tools/sensor?days=30"); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  if (!r.days.length) { $("#out").innerHTML = `<div class="card muted">Not enough ranking history yet. Sensor needs at least two ranking checks.</div>`; return; }
  const col = (v) => (v >= 8 ? "#d93f3f" : v >= 6 ? "#ff642d" : v >= 3 ? "#f5a623" : "#1a9e5c");
  $("#out").innerHTML = `<div class="kpis">${kpi("Volatility, last check", `<span style="color:${col(r.today)}">${r.today}/10</span>`, r.label, true)}${kpi("Keywords measured", fmt(r.keywords), "across your projects")}${kpi("Moved 3+ places, last check", fmt(r.days.at(-1).moved))}</div>
    <div class="card"><h2>Last 30 days</h2><div style="height:220px"><canvas id="snC"></canvas></div><p class="muted" style="font-size:12px">0–3 low · 3–6 normal · 6–8 high · 8–10 very high</p></div>`;
  if (window.Chart) charts.push(new Chart($("#snC"), { type: "bar", data: { labels: r.days.map((d) => d.date.slice(5)), datasets: [{ data: r.days.map((d) => d.score), backgroundColor: r.days.map((d) => col(d.score)) }] },
    options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${c.raw}/10 · avg move ${r.days[c.dataIndex].avg_change} places · ${r.days[c.dataIndex].keywords} keywords` } } }, scales: { y: { min: 0, max: 10 } }, maintainAspectRatio: false } }));
};

views.sitehealth = async () => {
  view.innerHTML = `<h1>All sites health</h1><p class="sub">Every project's automatic site check in one place: site health, Google indexing, mobile speed and Google clicks, with the change since the check before.</p>
    <div class="card"><div id="shT">${loading("Loading…")}</div></div>`;
  let r;
  try { r = await api("/api/health"); } catch (e) { $("#shT").innerHTML = errorBox(e); return; }
  const delta = (a, b, up = true) => { if (a == null || b == null || a === b) return ""; const d = a - b, good = (d > 0) === up; return ` <span style="font-size:11px;color:${good ? "var(--good)" : "var(--bad)"}">${d > 0 ? "▲" : "▼"}${Math.abs(Math.round(d * 10) / 10)}</span>`; };
  const hc = (h) => (h == null ? "var(--muted)" : h >= 80 ? "var(--good)" : h >= 50 ? "#d97706" : "var(--bad)");
  makeTable($("#shT"), { csv: "all-sites-health", rows: r.items, pageSize: 100, empty: "No projects yet.", columns: [
    { key: "domain", label: "Site", nofilter: true, render: (x) => `<a href="#/project?id=${x.id}"><b>${esc(x.domain)}</b></a><div class="muted" style="font-size:11px">${esc(x.name)}</div>` },
    { key: "health", label: "Site health", num: true, value: (x) => x.last?.health ?? -1, render: (x) => x.last?.health == null ? "—" : `<a href="#/audit?id=${x.last.audit_id}" style="color:${hc(x.last.health)};font-weight:700">${x.last.health}</a>${delta(x.last.health, x.prev?.health)}<div class="muted" style="font-size:11px">${x.last.audit_errors ?? 0} errors</div>` },
    { key: "indexed", label: "Indexed in Google", num: true, value: (x) => (x.last?.checked ? x.last.indexed / x.last.checked : -1), render: (x) => x.last?.checked ? `<b>${x.last.indexed}</b> of ${x.last.checked}${delta(x.last.indexed, x.prev?.indexed)}<div class="muted" style="font-size:11px">${Math.round((100 * x.last.indexed) / x.last.checked)}%</div>` : `<span class="muted" style="font-size:12px">${x.last ? "Not in Search Console" : "—"}</span>` },
    { key: "speed", label: "Mobile speed", num: true, value: (x) => x.last?.speed ?? -1, render: (x) => x.last?.speed == null ? '<span class="muted">—</span>' : `<span style="color:${hc(x.last.speed)};font-weight:600">${x.last.speed}</span>${delta(x.last.speed, x.prev?.speed)}` },
    { key: "clicks", label: "Google clicks (28d)", num: true, value: (x) => x.last?.clicks ?? -1, render: (x) => x.last?.clicks == null ? "—" : `${num(x.last.clicks)}${delta(x.last.clicks, x.last.clicks_prev)}<div class="muted" style="font-size:11px">${num(x.last.impressions || 0)} impressions</div>` },
    { key: "when", label: "Checked", value: (x) => x.last?.ts || 0, render: (x) => x.last ? `${ago(x.last.ts)}<div class="muted" style="font-size:11px">${x.next ? "next " + new Date(x.next * 1000).toLocaleDateString() : "automatic check off"}</div>` : '<span class="muted">not yet</span>' },
    { key: "act", label: "", nofilter: true, render: (x) => `<button class="btn secondary small" data-now="${x.id}">Check now</button>` },
  ] });
  if (r.items.some((x) => x.last && x.last.speed == null)) $("#shT").insertAdjacentHTML("beforeend", '<p class="muted" style="font-size:12px;margin-top:8px">Mobile speed needs a free Google API key in Settings → Page Speed.</p>');
  document.querySelectorAll("[data-now]").forEach((b) => (b.onclick = async () => { b.disabled = true; try { await api(`/api/projects/${b.dataset.now}/health-now`, { method: "POST", body: {} }); b.textContent = "Running…"; toast("Check started. Results in 5–30 minutes."); } catch (e) { toast(e.message, true); b.disabled = false; } }));
};

const CARD_LABELS = { traffic: "traffic", keywords: "keywords", dr: "DR", backlinks: "backlinks", referring_domains: "linking websites", health: "site health", speed: "phone speed", authority: "authority" };
// One line per number, oldest first: "backlinks: 90 d ago (My domains)"
const datesTip = (x) => Object.entries(x.card_dates || {}).filter(([k]) => CARD_LABELS[k]).sort((a, b) => a[1] - b[1])
  .map(([k, ts]) => `${CARD_LABELS[k]}: ${ago(ts)} (${x.card_sources[k]})`).join("\n");
const dash = (v, f = num) => (v == null ? "—" : f(v));
views.mydomains = async () => {
  view.innerHTML = `<h1>My domains</h1><p class="sub">Every site you own in one list, with how many backlinks and linking websites each has. Links between your own sites are counted apart, because Google doesn't treat them as votes.</p>
    <div class="card"><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px">
      <button class="btn" id="mdR">↻ Update backlink counts</button>
      <button class="btn secondary" id="mdF">Fill missing data</button>
      <form id="mdA" style="display:flex;gap:6px"><input type="text" id="mdD" placeholder="Add a domain, e.g. mysite.com" style="width:240px"><button class="btn secondary small">Add</button></form>
      <span class="muted" style="font-size:12px">Domains come from Search Console, your projects and Local SEO automatically. Updating costs a few cents in DataForSEO.</span></div>
      <div id="mdT">${loading("Loading your domains…")}</div><div id="mdH"></div></div>`;
  const draw = (r) => {
    const anyData = r.items.some((x) => ["traffic", "keywords", "health", "speed", "dr", "backlinks", "referring_domains"].some((k) => x[k] != null));
    makeTable($("#mdT"), { csv: "my-domains", rows: r.items, pageSize: 100, empty: "No domains yet. Connect Search Console or add one above.", columns: [
      { key: "domain", label: "Domain", render: (x) => `<b>${esc(x.domain)}</b><div class="muted" style="font-size:11px">${x.sources.map(esc).join(" · ")}</div>`, nofilter: true },
      { key: "traffic", label: "Traffic", num: true, render: (x) => (x.traffic == null ? "—" : `<span title="${esc(locName(x.location))}">${fmt(x.traffic)}</span><div class="muted" style="font-size:11px">${esc(locName(x.location))}</div>`) },
      { key: "keywords", label: "Keywords", num: true, render: (x) => dash(x.keywords, fmt) },
      { key: "health", label: "Health", num: true, render: (x) => (x.health == null ? "—" : `<span style="color:${scoreColor(x.health)};font-weight:600">${x.health}</span>`) },
      { key: "speed", label: "Phone speed", num: true, render: (x) => (x.speed == null ? "—" : `<span style="color:${scoreColor(x.speed)};font-weight:600">${x.speed}</span>`) },
      { key: "dr", label: "DR", num: true, render: (x) => (x.dr ?? "—") },
      { key: "referring_domains", label: "Linking websites", num: true, render: (x) => (x.referring_domains == null ? "—" : num(x.referring_domains)) },
      { key: "backlinks", label: "Backlinks", num: true, render: (x) => (x.backlinks == null ? "—" : num(x.backlinks)) },
      { key: "outside_domains", label: "Outside sites", num: true, render: (x) => (x.outside_domains == null ? "—" : `<b>${num(x.outside_domains)}</b>`) },
      { key: "own_links", label: "From your own sites", num: true, render: (x) => (x.own_sites && x.own_sites.length ? `<span style="color:#b45309" title="${esc(x.own_sites.join(", "))}">${num(x.own_links)} links from ${x.own_sites.length} of your sites</span>` : x.outside_domains != null ? "0" : "—") },
      { key: "top", label: "Top linking sites", nofilter: true, value: (x) => (x.top || []).length, render: (x) => (x.top || []).slice(0, 4).map((t) => `<span class="chip" style="${t.own ? "opacity:.6" : ""}">${esc(t.domain)}</span>`).join(" ") || '<span class="muted">—</span>' },
      { key: "updated", label: "Oldest number", num: true, render: (x) => (x.updated ? `<span class="muted" style="white-space:nowrap" title="${esc(datesTip(x))}">${ago(x.updated)}</span>` : "—") },
      { key: "act", label: "", nofilter: true, render: (x) => `<a class="btn secondary small" href="#/backlinks?d=${encodeURIComponent(x.domain)}">Details</a> <button class="link-btn" data-hide="${esc(x.domain)}">Hide</button>` },
    ] });
    if (!anyData && r.items.length) $("#mdT").insertAdjacentHTML("afterbegin", '<p class="muted" style="font-size:13px">Click <b>Fill missing data</b> to fill in the numbers.</p>');
    $("#mdH").innerHTML = r.hidden.length ? `<details style="margin-top:10px"><summary class="muted" style="cursor:pointer;font-size:13px">${r.hidden.length} hidden</summary>${r.hidden.map((d) => `<div class="place-row"><div class="grow muted">${esc(d)}</div><button class="link-btn" data-unhide="${esc(d)}">Show</button></div>`).join("")}</details>` : "";
    document.querySelectorAll("[data-hide]").forEach((b) => (b.onclick = () => setH(b.dataset.hide, true)));
    document.querySelectorAll("[data-unhide]").forEach((b) => (b.onclick = () => setH(b.dataset.unhide, false)));
  };
  const load = async () => { try { draw(await api("/api/mydomains")); } catch (e) { $("#mdT").innerHTML = errorBox(e); } };
  const setH = async (d, h) => { try { await api("/api/mydomains/hide", { method: "POST", body: { domain: d, hidden: h } }); load(); } catch (e) { toast(e.message, true); } };
  $("#mdR").onclick = async () => {
    const b = $("#mdR"); b.disabled = true; b.textContent = "Counting backlinks…";
    try { draw(await api("/api/mydomains/refresh", { method: "POST", body: {} })); toast("Backlink counts updated."); } catch (e) { toast(e.message, true); }
    b.disabled = false; b.textContent = "↻ Update backlink counts";
  };
  $("#mdF").onclick = async () => {
    const b = $("#mdF");
    let plan;
    try { plan = await api("/api/domain-cards/fill-plan"); } catch (e) { toast(e.message, true); return; }
    if (!plan.dfs) return toast("Filling data needs DataForSEO. Connect it in Settings.", true);
    if (!plan.domains) return toast("Everything is up to date.");
    const usd = (n) => "$" + Number(n || 0).toFixed(2);
    if (!confirm(`Fill ${plan.domains} domain${plan.domains === 1 ? "" : "s"}: ${plan.calls} report${plan.calls === 1 ? "" : "s"}, about ${usd(plan.cost)} (this month ${usd(plan.month)}${plan.limit ? " of " + usd(plan.limit) : ""}). Continue?`)) return;
    b.disabled = true; b.textContent = "Filling…";
    try {
      const r = await api("/api/domain-cards/fill", { method: "POST", body: { location: null } });
      const n = (r.filled || []).length, errs = r.errors || [];
      toast(`Filled ${n} domain${n === 1 ? "" : "s"}.${r.stopped ? " Stopped at the monthly limit." : ""}${errs.length ? " " + errs[0] : ""}`, !!(r.stopped || errs.length));
    } catch (e) { toast(e.message, true); }
    b.disabled = false; b.textContent = "Fill missing data";
    load();
  };
  $("#mdA").onsubmit = async (e) => { e.preventDefault(); try { await api("/api/mydomains/add", { method: "POST", body: { domain: $("#mdD").value } }); $("#mdD").value = ""; load(); } catch (er) { toast(er.message, true); } };
  load();
};

views.backlinks = async (p) => {
  view.innerHTML = `<h1>Backlinks</h1><p class="sub">Your sites: real backlinks from Bing Webmaster Tools. Any site: web pages that mention it — great link prospects.</p>${searchForm("Enter a domain", p.d)}<div id="out"></div>`;
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/backlinks?d=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.d) return emptyState("Type a domain.");
  $("#out").innerHTML = loading("Collecting links and mentions…");
  let r;
  try { r = await api(`/api/backlinks?${qs({ domain: p.d, ...loc() })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const own = r.own && !r.own.error ? r.own : null;
  const total = own ? own.targets.reduce((a, t) => a + t.count, 0) : null;
  const dl = r.dfs && !r.dfs.error ? r.dfs : null;
  $("#out").innerHTML = `
    ${dl ? `<div class="kpis">${kpi("Backlinks", fmt(dl.summary.backlinks), "Google-scale link index (DataForSEO)", true)}${kpi("Referring domains", fmt(dl.summary.referring_domains))}${kpi("Domain Rating (DR)", dl.summary.dr ?? "—", "0–100, your site's authority")}${kpi("Broken backlinks", fmt(dl.summary.broken))}${dl.summary.spam_score != null ? kpi("Spam score", dl.summary.spam_score) : ""}</div>
      <div class="card" style="margin-bottom:16px"><div class="tabs"><button class="tab active" data-dl="links">Backlinks</button><button class="tab" data-dl="rd">Referring domains</button><button class="tab" data-dl="new">🟢 New</button><button class="tab" data-dl="lost">🔴 Lost</button></div><div id="dlt"></div></div>`
      : r.dfs && r.dfs.error ? `<div class="card vol-note">${esc(r.dfs.error)}</div>` : ""}
    ${own ? `<div class="kpis">${kpi("Backlinks", num(total), "from Bing Webmaster Tools", true)}${kpi("Referring domains", num(r.referring_domains.length), "in the links listed")}${kpi("Linked pages", num(own.targets.length))}</div>
      <div class="grid g2" style="grid-template-columns:2fr 1fr"><div class="card"><div class="tabs"><button class="tab active" data-b="links">Backlinks</button><button class="tab" data-b="rd">Referring domains</button><button class="tab" data-b="pg">Your linked pages</button><button class="tab" data-b="an">Anchors</button></div><div id="bt"></div></div>
      <div class="card"><h2>Top referring domains</h2>${r.referring_domains.slice(0, 10).map((d) => `<div class="bar-row" style="grid-template-columns:1fr 40px"><span>${esc(d.domain)} ${d.dr != null ? drChip(d.dr) : ""}</span><span class="num">${d.links}</span></div>`).join("")}</div></div>`
    : r.own && r.own.error ? errorBox(r.own.error)
    : `<div class="card" style="margin-bottom:16px;font-size:13px">${r.bing_key ? `<b>${esc(r.domain)}</b> isn't verified in your Bing Webmaster Tools, so only mentions are shown. If it's your site, add it at <a href="https://www.bing.com/webmasters" target="_blank" rel="noopener">bing.com/webmasters</a> (you can import it from Google Search Console in one click).`
        : `Is <b>${esc(r.domain)}</b> your site? Add your free Bing Webmaster Tools key in <a href="#/settings">Settings</a> to see its real backlinks.`}</div>`}
    <div class="card section"><h2>Pages mentioning ${esc(r.domain)}</h2><div id="mt"></div>${srcNote("Live web search for the domain and brand name, excluding the site itself.")}</div>`;
  if (Array.isArray(r.mentions)) makeTable($("#mt"), { csv: `${r.domain}-mentions`, rows: r.mentions, empty: "No mentions found", columns: [
    { key: "domain", label: "Site", render: (x) => esc(x.domain) }, { key: "title", label: "Page", render: (x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a><div class="muted" style="font-size:12px">${esc(x.snippet.slice(0, 140))}</div>` }] });
  else $("#mt").innerHTML = errorBox(r.mentions.error);
  if (dl) {
    const dd = {
      links: { rows: dl.links.slice().sort((a, b) => (b.dr ?? -1) - (a.dr ?? -1)), columns: [{ key: "url_from", label: "Linking page", render: (x) => urlCell(x.url_from), cls: "url" }, drCol, { key: "rank", label: "Page rank", num: true },
        { key: "anchor", label: "Anchor", render: (x) => esc(x.anchor) || '<span class="muted">(empty)</span>' }, { key: "dofollow", label: "Follow", render: (x) => (x.dofollow ? "dofollow" : '<span class="muted">nofollow</span>') },
        { key: "url_to", label: "Target page", render: (x) => urlCell(x.url_to), cls: "url" }, { key: "first_seen", label: "First seen" }] },
      rd: { rows: dl.referring_domains, columns: [{ key: "domain", label: "Domain", render: (x) => domainLink(x.domain) }, drCol, { key: "backlinks", label: "Backlinks", num: true }, { key: "first_seen", label: "First seen" }] } };
    let changes = null;
    const seq = navSeq;
    const showChanges = async (k) => {
      const box = $("#dlt");
      if (!changes) {
        box.innerHTML = loading("Loading links won and lost in the last 90 days…");
        try { changes = await api(`/api/backlinks/changes?${qs({ domain: r.domain })}`); } catch (e) { if (seq === navSeq) box.innerHTML = errorBox(e); return; }
        if (seq !== navSeq || !$("#dlt")) return;
      }
      if (!$(`[data-dl="${k}"]`).classList.contains("active")) return;  // user switched tabs while loading
      const c = changes, t = c.timeline;
      const nd = t.reduce((a, x) => a + x.new_domains, 0), ld = t.reduce((a, x) => a + x.lost_domains, 0);
      box.innerHTML = `<div class="kpis" style="margin-top:10px">${kpi("New linking sites", fmt(nd), "last 90 days", true)}${kpi("Lost linking sites", fmt(ld), "last 90 days")}${kpi("Net change", (nd - ld > 0 ? "+" : "") + fmt(nd - ld), "linking sites")}
          ${kpi("New links", fmt(t.reduce((a, x) => a + x.new_links, 0)))}${kpi("Lost links", fmt(t.reduce((a, x) => a + x.lost_links, 0)))}</div>
        ${t.length ? '<div class="chart-box" style="height:180px;margin-bottom:12px"><canvas id="nlC"></canvas></div>' : ""}
        <p class="muted" style="font-size:12px;margin:0 0 8px">${k === "new" ? "Sites that started linking since " + esc(c.since) + ", strongest first. Thank the good ones: a relationship keeps the link." : "Sites whose link disappeared since " + esc(c.since) + ", strongest first. A strong lost link is worth an email: often the page moved or was edited by mistake."}</p><div id="nlT"></div>`;
      if (t.length && window.Chart) charts.push(new Chart($("#nlC"), { type: "bar", data: { labels: t.map((x) => x.date.slice(5)),
        datasets: [{ label: "New linking sites", data: t.map((x) => x.new_domains), backgroundColor: "#22a06b" }, { label: "Lost linking sites", data: t.map((x) => -x.lost_domains), backgroundColor: "#e5484d" }] },
        options: { maintainAspectRatio: false, plugins: { tooltip: { callbacks: { label: (q) => `${q.dataset.label}: ${Math.abs(q.raw)}` } } }, scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, ticks: { callback: (v) => Math.abs(v) } } } } }));
      makeTable($("#nlT"), { csv: `${r.domain}-${k}-backlinks`, pageSize: 25, rows: c[k], empty: k === "new" ? "No new links found in this period" : "No lost links in this period 🎉", columns: [
        { key: "domain_from", label: "Site", render: (x) => domainLink(x.domain_from) }, drCol,
        { key: "url_from", label: "Linking page", render: (x) => urlCell(x.url_from), cls: "url" },
        { key: "anchor", label: "Anchor", render: (x) => esc(x.anchor) || '<span class="muted">(empty)</span>' },
        { key: "dofollow", label: "Follow", render: (x) => (x.dofollow ? "dofollow" : '<span class="muted">nofollow</span>') },
        { key: "url_to", label: "Your page", render: (x) => urlCell(x.url_to), cls: "url" },
        k === "new" ? { key: "first_seen", label: "Found" } : { key: "lost", label: "Lost" }] });
    };
    const sh = (k) => (k === "new" || k === "lost" ? showChanges(k) : makeTable($("#dlt"), { csv: `${r.domain}-${k}`, pageSize: 25, ...dd[k] }));
    sh("links");
    $("#out").querySelectorAll("[data-dl]").forEach((b) => (b.onclick = () => { $("#out").querySelectorAll("[data-dl]").forEach((x) => x.classList.toggle("active", x === b)); sh(b.dataset.dl); }));
  }
  if (!own) return;
  const defs = {
    links: { rows: own.links, columns: [{ key: "url_from", label: "Linking page", render: (x) => urlCell(x.url_from), cls: "url" }, drCol, { key: "anchor", label: "Anchor", render: (x) => esc(x.anchor) || '<span class="muted">(empty)</span>' }, { key: "url_to", label: "Your page", render: (x) => urlCell(x.url_to), cls: "url" }] },
    rd: { rows: r.referring_domains, columns: [{ key: "domain", label: "Domain" }, drCol, { key: "links", label: "Links", num: true }] },
    pg: { rows: own.targets, columns: [{ key: "url", label: "Your page", render: (x) => urlCell(x.url), cls: "url" }, { key: "count", label: "Backlinks", num: true }] },
    an: { rows: r.anchors, columns: [{ key: "anchor", label: "Anchor text" }, { key: "links", label: "Links", num: true }] },
  };
  const show = (k) => makeTable($("#bt"), { csv: `${r.domain}-${k}`, pageSize: 25, ...defs[k] });
  show("links");
  $("#out").querySelectorAll("[data-b]").forEach((b) => (b.onclick = () => { $("#out").querySelectorAll("[data-b]").forEach((x) => x.classList.toggle("active", x === b)); show(b.dataset.b); }));
};

views.linkgap = async (p) => {
  const ds = (p.d || "").split(",").filter(Boolean);
  while (ds.length < 3) ds.push("");
  view.innerHTML = `<h1>Backlink Gap</h1><p class="sub">Websites that mention your competitors but not you — ask them to feature you too.</p>
    <form class="searchbar" id="lf">${ds.slice(0, 5).map((d, i) => `<input type="text" class="ld" placeholder="${i ? "Competitor " + i : "Your domain"}" value="${esc(d)}" style="min-width:150px;flex:1">`).join("")}
    <button type="button" class="btn secondary" id="addL">+</button><button class="btn">Find prospects</button></form><div id="out"></div>`;
  $("#addL").onclick = () => { if (view.querySelectorAll(".ld").length < 5) $("#addL").insertAdjacentHTML("beforebegin", `<input type="text" class="ld" placeholder="Competitor ${view.querySelectorAll(".ld").length}" style="min-width:150px;flex:1">`); };
  $("#lf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/linkgap?d=${[...view.querySelectorAll(".ld")].map((i) => i.value.trim()).filter(Boolean).map(encodeURIComponent).join(",")}`; };
  const domains = ds.filter(Boolean);
  if (domains.length < 2) return emptyState("Enter your domain and at least one competitor.");
  $("#out").innerHTML = loading("Searching the web for mentions… (about 15 seconds per site)");
  let r;
  try { r = await api("/api/backlink-gap", { method: "POST", body: { domain: domains[0], competitors: domains.slice(1), ...loc() } }); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  $("#out").innerHTML = `<div class="card"><p class="muted" style="margin-top:0">${num(r.items.length)} sites mention ${r.competitors.map(esc).join(" / ")} but not <b>${esc(r.domain)}</b>.</p><div id="t"></div>${srcNote("Live web search. Sites mentioning several competitors are listed first.")}</div>`;
  makeTable($("#t"), { csv: `backlink-gap-${r.domain}`, rows: r.items, empty: "No gaps found.", columns: [
    { key: "domain", label: "Site", render: (x) => `<b>${esc(x.domain)}</b>` },
    { key: "title", label: "Page", render: (x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>` },
    ...r.competitors.map((c, i) => ({ key: "c" + i, label: c, value: (x) => (x.pages[c] ? 1 : 0), csv: (x) => x.pages[c] || "", render: (x) => (x.pages[c] ? `<a href="${esc(x.pages[c])}" target="_blank" rel="noopener">✓</a>` : '<span class="muted">—</span>') }))] });
};

// ---------- Keyword Magic (free) ----------
views.keywords = async (p) => {
  const bulk = p.mode === "bulk";
  view.innerHTML = `<h1>Keyword Magic</h1><p class="sub">Real keyword ideas from what people type into Google, plus your own Search Console numbers.</p>
    <div class="tabs"><button class="tab ${bulk ? "" : "active"}" data-m="">Keyword ideas</button><button class="tab ${bulk ? "active" : ""}" data-m="bulk">Check a list</button></div>
    ${bulk ? `<form id="bf"><textarea id="bulk" placeholder="One keyword per line">${esc(store.get("bulk", ""))}</textarea><div style="margin-top:10px"><button class="btn">Check</button></div></form>`
           : searchForm("Enter a seed keyword, e.g. coffee beans", p.q)}
    <div id="out" class="section"></div>`;
  view.querySelectorAll("[data-m]").forEach((b) => (b.onclick = () => (location.hash = b.dataset.m ? "#/keywords?mode=bulk" : "#/keywords")));
  const cols = [
    { key: "keyword", label: "Keyword", render: (r) => kwLink(r.keyword), cls: "kw" },
    { key: "intent", label: "Intent", render: (r) => intent(r.intent) },
    { key: "volume", label: "Volume", num: true, render: (r) => (r.volume != null ? num(r.volume) : '<span class="muted">—</span>') },
    { key: "trend", label: "Trend", render: (r) => (r.trend && r.trend.length ? spark(r.trend) : "") },
    { key: "kd", label: "KD %", num: true, render: (r) => (r.kd != null ? kd(r.kd) : `<button class="link-btn" data-kd="${esc(r.keyword)}">check</button>`) },
    { key: "cpc", label: "CPC", num: true, render: (r) => (r.cpc != null ? "$" + r.cpc.toFixed(2) : '<span class="muted">—</span>') },
    { key: "competition", label: "Ads comp.", render: (r) => (r.competition ? `<span class="muted">${esc(r.competition)}</span>` : "") },
    { key: "popularity", label: "Popularity", num: true, render: (r) => (r.popularity ? `<span class="bar" style="display:inline-block;width:60px;vertical-align:middle"><span style="width:${Math.min(100, r.popularity)}%"></span></span>` : '<span class="muted">—</span>') },
    { key: "gsc_impressions", label: "Your impressions", num: true, render: (r) => (r.gsc_impressions != null ? num(r.gsc_impressions) : '<span class="muted">—</span>') },
    { key: "gsc_clicks", label: "Your clicks", num: true, render: (r) => (r.gsc_clicks != null ? num(r.gsc_clicks) : '<span class="muted">—</span>') },
    { key: "gsc_position", label: "Your position", num: true, render: (r) => (r.gsc_position != null ? `<span class="pos">${r.gsc_position}</span>` : '<span class="muted">—</span>') },
  ];
  if (bulk) {
    $("#bf").onsubmit = async (e) => {
      e.preventDefault();
      const kws = $("#bulk").value.split(/\n|,/).map((s) => s.trim()).filter(Boolean);
      store.set("bulk", $("#bulk").value);
      if (!kws.length) return;
      $("#out").innerHTML = loading();
      try {
        const r = await api("/api/keywords/overview", { method: "POST", body: { keywords: kws, ...loc() } });
        $("#out").innerHTML = `<div class="card">${r.volumes ? "" : volNote()}${r.gsc_connected ? "" : `<p class="muted" style="margin-top:0"><a href="#/settings">Connect Google</a> to see your impressions, clicks and positions for these keywords.</p>`}<div id="t"></div></div>`;
        const t = makeTable($("#t"), { csv: "keywords-check", rows: r.items, columns: cols.filter((c) => c.key !== "popularity" && (r.volumes || !["volume", "trend", "cpc", "competition"].includes(c.key))), selectable: true });
        addTrackButton($("#out .card"), t);
        kdButtons($("#out"), r.items, t);
      } catch (err) { $("#out").innerHTML = errorBox(err); }
    };
    return;
  }
  $("#sf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/keywords?q=${encodeURIComponent($("#q").value.trim())}`; };
  if (!p.q) return emptyState("Type a seed keyword to get hundreds of real ideas.");
  const out = $("#out");
  out.innerHTML = loading(`Collecting ideas for “${p.q}”…`);
  let r;
  try { r = await api(`/api/keywords/research?${qs({ seed: p.q, ...loc() })}`); } catch (e) { out.innerHTML = errorBox(e); return; }
  const s = r.seed;
  const lists = { suggestions: r.suggestions, related: r.related, questions: r.questions };
  if (r.volumes) cols.splice(cols.findIndex((c) => c.key === "popularity"), 1);
  if (r.area) cols.splice(cols.findIndex((c) => c.key === "volume") + 1, 0, { key: "local_volume", label: "Local", num: true, render: (x) => num(x.local_volume), title: `Monthly searches from ${r.area}` });
  const seedLocal = r.area ? (r.suggestions.find((i) => i.keyword === s.keyword) || {}).local_volume : null;
  out.innerHTML = `${areaChip(r.area)}${r.local_error ? `<p class="muted">Local searches unavailable: ${esc(r.local_error)}</p>` : ""}
    ${r.area ? `<div class="kpis">${kpi(`Searches from ${esc(r.area)}`, seedLocal == null ? "—" : num(seedLocal), "per month · Google Ads data for this place", true)}</div>` : ""}
    ${r.volumes && s.volume != null ? `<div class="kpis">${kpi("Search volume", num(s.volume), "per month · Google Keyword Planner", true)}${kpi("Keyword difficulty", `<span id="seedKd">…</span>`, "authority of page-1 sites")}${kpi("CPC", s.cpc != null ? "$" + s.cpc.toFixed(2) : "—", s.competition ? s.competition + " ad competition" : "")}${kpi("12-month trend", s.trend && s.trend.length ? spark(s.trend, 120, 32) : "—", "")}</div>` : ""}
    ${r.volumes ? "" : volNote()}${r.kp_error ? errorBox(r.kp_error) : ""}
    <div class="card" style="margin-bottom:16px;font-size:13px">Real searches people type on Google, ${r.volumes ? "with Google's own search volumes" : "most popular first"}. ${r.gsc_connected
      ? (s.gsc_impressions ? `You already appear for “${esc(s.keyword)}”: <b>${num(s.gsc_impressions)}</b> impressions, average position <b>${s.gsc_position}</b> (last 90 days).` : "Keywords you already appear for show your real impressions and position.")
      : `<a href="#/settings">Connect Google</a> to see your own impressions and positions next to each keyword.`}</div>
    <div class="card"><div class="tabs"><button class="tab active" data-l="suggestions">All ideas<span class="count">${lists.suggestions.length}</span></button><button class="tab" data-l="related">You already appear<span class="count">${lists.related.length}</span></button><button class="tab" data-l="questions">Questions<span class="count">${lists.questions.length}</span></button>
      <span class="spacer" style="flex:1"></span><a class="tab" href="#/serp?q=${encodeURIComponent(p.q)}">Results for “${esc(p.q)}” →</a></div>
      <div class="side-layout"><div class="card" style="padding:10px"><div class="muted" style="font-size:12px;font-weight:600;padding:4px 8px 8px">WORD GROUPS</div><div class="groups">
        <div class="group-item active" data-g="">All keywords<span>${lists.suggestions.length}</span></div>
        ${(r.groups || []).map((g) => `<div class="group-item" data-g="${esc(g.word)}">${esc(g.word)}<span>${g.count}</span></div>`).join("")}</div></div><div>
      <div class="filters"><input type="text" class="wide" id="fInc" placeholder="Include words"><select id="fInt"><option value="">Any intent</option><option>informational</option><option>commercial</option><option>transactional</option></select></div>
      <div id="t"></div></div></div></div>`;
  let current = "suggestions", group = "";
  const vcols = r.volumes ? cols : cols.filter((c) => !["volume", "trend", "cpc", "competition"].includes(c.key));
  const t = makeTable($("#t"), { csv: `${p.q}-keywords`, rows: lists[current], columns: vcols, selectable: true });
  addTrackButton($("#t").parentElement, t);
  kdButtons(out, r.suggestions, t);
  if ($("#seedKd")) api(`/api/keywords/difficulty/${encodeURIComponent(s.keyword)}?location=${loc().location}`).then((d) => { if ($("#seedKd")) $("#seedKd").innerHTML = d.kd != null ? `${d.kd} <small class="muted" style="font-size:12px">${kdLabel(d.kd)}</small>` : "—"; }).catch(() => {});
  const apply = () => {
    const inc = $("#fInc").value.toLowerCase().split(/\s+/).filter(Boolean).concat(group ? [group] : []), it = $("#fInt").value;
    t.setRows(lists[current].filter((k) => (!it || k.intent === it) && inc.every((w) => k.keyword.includes(w))));
  };
  $("#fInc").oninput = apply; $("#fInt").onchange = apply;
  out.querySelectorAll("[data-g]").forEach((g) => (g.onclick = () => { out.querySelectorAll("[data-g]").forEach((x) => x.classList.toggle("active", x === g)); group = g.dataset.g; apply(); }));
  out.querySelectorAll("[data-l]").forEach((b) => (b.onclick = () => { out.querySelectorAll("[data-l]").forEach((x) => x.classList.toggle("active", x === b)); current = b.dataset.l; apply(); }));
};

const volNote = () => `<div class="card vol-note">📊 <b>Want real Google search volumes, CPC and trends?</b> Connect Google's free Keyword Planner in <a href="#/settings?kp=1">Settings → Keyword data</a>. Until then RankScope shows popularity from Google's suggestions.</div>`;
function kdButtons(root, rows, table) {
  root.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-kd]");
    if (!b) return;
    const kw = b.dataset.kd;
    const vis = [...root.querySelectorAll("[data-kd]")].map((x) => x.dataset.kd).slice(0, 15);
    root.querySelectorAll("[data-kd]").forEach((x) => { if (vis.includes(x.dataset.kd)) x.outerHTML = '<span class="muted">…</span>'; });
    try {
      const r = await api("/api/keywords/difficulty", { method: "POST", body: { keywords: [kw, ...vis.filter((x) => x !== kw)].slice(0, 15), location: loc().location } });
      rows.forEach((x) => { if (x.keyword in r.items) x.kd = r.items[x.keyword]; });
    } catch (err) { toast(err.message, true); }
    table.refresh();
  });
}

// ---------- Local SEO (free) ----------
views.local = async (p) => {
  if (p.id) { store.set("lastBiz", Number(p.id)); return bizView(Number(p.id), p.tab || "map", p); }
  const r = await api("/api/local/businesses");
  if (p.tab) {
    const last = store.get("lastBiz", null);
    const pick = r.items.find((b) => b.id === last) || r.items[0];
    if (pick) { location.replace(`#/local?id=${pick.id}&tab=${p.tab}`); return; }
  }
  view.innerHTML = `<h1>Local SEO</h1><p class="sub">Your Google Maps rankings, reviews, Business Profile and directory listings.</p>
    ${r.items.length ? `<div class="card" style="margin-bottom:16px"><h2>Your businesses</h2>${r.items.map((b) => `<div class="place-row"><div class="grow"><a href="#/local?id=${b.id}"><b>${esc(b.title)}</b></a>
      <div class="muted" style="font-size:12px">${esc(b.address || "")}${b.gbp ? " · " + GLOGO.replace(/18/g, "12") + " linked" : ""}</div></div>
      ${b.last_scan ? `<div style="text-align:right"><b style="color:${rankColor(Math.round(b.last_scan.avg_rank))}">${b.last_scan.avg_rank}</b><div class="muted" style="font-size:11px">avg. map rank · “${esc(b.last_scan.keyword)}”</div></div>` : ""}
      <a class="btn secondary small" href="#/local?id=${b.id}">Open</a> <button class="link-btn" data-del="${b.id}" data-name="${esc(b.title)} · ${esc(b.address || "")}" title="Remove from RankScope" style="color:var(--bad)">Remove</button></div>`).join("")}</div>` : ""}
    <div class="grid g2"><div class="card"><h2>${GLOGO} From your Google Business Profile</h2><div id="gbpList">${loading()}</div></div>
      <div class="card"><h2>Or add a business by hand</h2><form id="mf" class="form-grid" style="max-width:none">
        <label>Business name<input type="text" id="mn" required></label><label>Full address<input type="text" id="ma" placeholder="Street, number, city" required></label>
        <label>Phone<input type="text" id="mp"></label><label>Website<input type="text" id="mw" placeholder="example.com"></label><div><button class="btn secondary">Add business</button></div></form></div></div>`;
  $("#mf").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const x = await api("/api/local/businesses", { method: "POST", body: { place: { title: $("#mn").value, address: $("#ma").value, phone: $("#mp").value, website: $("#mw").value }, ...loc() } });
      location.hash = `#/local?id=${x.id}`;
    } catch (err) { toast(err.message, true); }
  };
  document.querySelectorAll("[data-del]").forEach((x) => (x.onclick = async () => {
    if (!confirm(`Remove ${x.dataset.name} from RankScope?\n\nThis deletes its map scans, keyword tracking and saved data here. Nothing changes on Google. You can import it again any time.`)) return;
    try { await api(`/api/local/businesses/${x.dataset.del}`, { method: "DELETE" }); toast("Business removed."); views.local({}); } catch (e) { toast(e.message, true); }
  }));
  const loadGbp = async () => {
    const box = $("#gbpList");
    box.innerHTML = loading("Loading your Business Profiles from Google…");
    const signIn = async () => { try { location.href = (await api("/api/google/connect?purpose=gbp")).url; } catch (e) { toast(e.message, true); } };
    let r;
    try { r = await api("/api/local/find"); } catch (e) { box.innerHTML = errorBox(e) + `<button class="btn secondary small" id="gbIn">${GLOGO} Sign in with Google</button>`; $("#gbIn").onclick = signIn; return; }
    const shown = r.items.filter((l) => !l.hidden), hid = r.items.filter((l) => l.hidden);
    const todo = shown.filter((l) => !l.added);
    const unv = shown.filter((l) => !l.verified);
    box.innerHTML = `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px">
        ${r.accounts.length ? r.accounts.map((a) => `<span class="chip">${esc(a.email || "Google account")}${a.main ? " (main)" : ` <a href="#" data-rm="${a.id}" title="Sign out of this account">✕</a>`}</span>`).join("") : '<span class="muted">No Google account signed in yet.</span>'}
        <button class="btn secondary small" id="gbIn">${GLOGO} ${r.accounts.length ? "Sign in to another Google account" : "Sign in with Google"}</button></div>
      <p class="muted" style="font-size:12px;margin:0 0 10px">Sign in to every Google account that manages a Business Profile, as many as you need. All their profiles show here with reviews, posts and stats.</p>
      ${r.errors.map((e) => `<div class="muted" style="color:var(--bad);font-size:12px">${esc(e)}</div>`).join("")}
      ${todo.length > 1 ? `<button class="btn" id="gbAll" style="margin-bottom:10px">Import all ${todo.length} profiles</button>` : ""}
      ${unv.length ? `<div style="background:#fff4e5;border:1px solid #f5c77e;border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:13px"><b>${unv.length} not verified on Google</b> — they don't show on Google Maps until verified. Open them in <a href="https://business.google.com/locations" target="_blank" rel="noopener">Business Profile</a> to finish.</div>` : ""}
      ${shown.length ? shown.map((l) => { const i = r.items.indexOf(l); return `<div class="place-row"><div class="grow"><b>${esc(l.title)}</b> ${l.verified ? '<span style="color:var(--good);font-size:12px">✓ Verified</span>' : '<span style="background:#fde2e1;color:#b42318;border-radius:10px;padding:1px 8px;font-size:11px;font-weight:600">Not verified</span>'}
          <div class="muted" style="font-size:12px">${esc(l.address || "Service area")} · ${esc(l.category)} · ${esc(l.email || "")}</div>
          ${!l.verified && l.status ? `<div style="font-size:12px;color:#b42318">${esc(l.status)}</div>` : ""}</div>
        ${l.added ? '<span class="muted" style="font-size:12px">✓ added</span>' : `<button class="btn small" data-a="${i}">Add</button>`}
        <button class="link-btn" data-hide="${esc(l.location)}" title="Hide from this list">Hide</button></div>`; }).join("")
        : r.accounts.length && !hid.length ? '<p class="muted">No Business Profiles on these accounts. Sign in to the Google account that manages them.</p>' : ""}
      ${hid.length ? `<details style="margin-top:10px"><summary class="muted" style="cursor:pointer;font-size:13px">${hid.length} hidden</summary>${hid.map((l) => `<div class="place-row"><div class="grow muted">${esc(l.title)} · ${esc(l.address || "Service area")}</div><button class="link-btn" data-unhide="${esc(l.location)}">Show</button></div>`).join("")}</details>` : ""}`;
    const setHide = async (loc_, h) => { try { await api("/api/local/gbp-hide", { method: "POST", body: { location: loc_, hidden: h } }); loadGbp(); } catch (e) { toast(e.message, true); } };
    box.querySelectorAll("[data-hide]").forEach((x) => (x.onclick = () => setHide(x.dataset.hide, true)));
    box.querySelectorAll("[data-unhide]").forEach((x) => (x.onclick = () => setHide(x.dataset.unhide, false)));
    $("#gbIn").onclick = signIn;
    box.querySelectorAll("[data-rm]").forEach((x) => (x.onclick = async (e) => { e.preventDefault(); if (!confirm("Sign out of this Google account in RankScope?")) return;
      try { await api(`/api/local/google-accounts/${x.dataset.rm}`, { method: "DELETE" }); loadGbp(); } catch (er) { toast(er.message, true); } }));
    box.querySelectorAll("[data-a]").forEach((bt) => (bt.onclick = async () => {
      try { const x = await api("/api/local/businesses", { method: "POST", body: { place: r.items[Number(bt.dataset.a)], ...loc() } }); location.hash = `#/local?id=${x.id}`; }
      catch (e) { toast(e.message, true); }
    }));
    const all = $("#gbAll");
    if (all) all.onclick = async () => {
      all.disabled = true; all.textContent = "Importing…";
      try { const x = await api("/api/local/import-all", { method: "POST", body: {} }); toast(`Imported ${x.added} profiles.`); views.local({}); }
      catch (e) { toast(e.message, true); all.disabled = false; all.textContent = "Import all"; }
    };
  };
  if (p && p.gadded) toast("Google account added. Its Business Profiles are listed below.");
  loadGbp();
};


async function trackCard(b) {
  const box = $("#trackBox");
  if (!box) return;
  let t;
  try { t = await api(`/api/local/businesses/${b.id}/track`); } catch (e) { box.innerHTML = errorBox(e); return; }
  const arrow = (x) => { if (!x.last || !x.prev) return ""; const d = Math.round((x.prev.avg_rank - x.last.avg_rank) * 10) / 10;
    return d > 0 ? `<span style="color:var(--good)">▲ ${d}</span>` : d < 0 ? `<span style="color:var(--bad)">▼ ${-d}</span>` : '<span class="muted">=</span>'; };
  const edit = () => {
    const cur = t.items.map((x) => x.keyword);
    box.innerHTML = `<h2 style="margin-top:0">Keywords tracked every week</h2><p class="muted" style="font-size:13px;margin-top:0">One per line, up to ${t.max}. Each is scanned on a 5 × 5 grid, 5 km around this office, once a week. Nothing is emailed; results wait here.</p>
      <textarea id="tkK" rows="10" style="width:100%">${esc((cur.length ? cur : t.defaults).join("\n"))}</textarea>
      <div class="task-actions"><button class="btn small" id="tkSave">Save and track</button> <button class="btn small secondary" id="tkFind">✨ Find better keywords</button> ${cur.length ? '<button class="link-btn" id="tkCancel">Cancel</button>' : ""}</div><div id="tkSug"></div>`;
    $("#tkFind").onclick = async () => {
      const bt = $("#tkFind"); bt.disabled = true; bt.textContent = "Checking Google searches…";
      try {
        const s = await api(`/api/local/businesses/${b.id}/track/suggest`);
        $("#tkK").value = s.items.map((x) => x.keyword).join("\n");
        $("#tkSug").innerHTML = `<p class="muted" style="font-size:12px;margin:10px 0 4px">Monthly searches by people in ${esc(s.town)}. ${esc(s.note)} Check the list above, then press Save.</p>
          <table><thead><tr><th>Keyword</th><th>Kind</th><th class="num">Searches / month</th></tr></thead><tbody>${s.items.map((x) => `<tr><td>${esc(x.keyword)}</td><td>${esc(x.type)}</td><td class="num">${x.volume}</td></tr>`).join("")}</tbody></table>
          ${s.dropped.length ? `<p class="muted" style="font-size:12px">Leaving out (few or no searches here): ${s.dropped.map(esc).join(", ")}</p>` : ""}`;
      } catch (e) { toast(e.message, true); }
      bt.disabled = false; bt.textContent = "✨ Find better keywords";
    };
    $("#tkSave").onclick = async () => {
      try { t = { ...t, ...(await api(`/api/local/businesses/${b.id}/track`, { method: "POST", body: { keywords: $("#tkK").value.split("\n"), grid: 5, radius_km: 5 } })) }; show(); toast("Tracking every week. First scans start within the hour."); }
      catch (e) { toast(e.message, true); }
    };
    const c = $("#tkCancel"); if (c) c.onclick = show;
  };
  const show = () => {
    if (!t.items.length) {
      box.innerHTML = `<div class="card-head"><h2 style="margin:0">Weekly map tracking</h2></div><p class="muted" style="margin:6px 0 10px">Pick up to ${t.max} keywords and RankScope re-scans them every week by itself, so you can see this office move up the map over time.</p><button class="btn small" id="tkStart">Choose keywords</button>`;
      $("#tkStart").onclick = edit; return;
    }
    box.innerHTML = `<div class="card-head"><h2 style="margin:0">Weekly map tracking · ${t.items.length} keywords</h2><button class="link-btn" id="tkEdit">Edit keywords</button></div>
      <table><thead><tr><th>Keyword</th><th class="num">Avg rank</th><th class="num">Top 3</th><th class="num">vs last week</th><th>Next step</th></tr></thead><tbody>
      ${t.items.map((x) => `<tr><td>${x.last ? `<a href="#/local?id=${b.id}&tab=map&scan=${x.last.id}">${esc(x.keyword)}</a>` : esc(x.keyword)}${x.running ? ' <span class="chip warning">scanning</span>' : ""}</td>
        <td class="num">${x.last ? `<b style="color:${rankColor(Math.round(x.last.avg_rank))}">${x.last.avg_rank}</b>` : "–"}</td><td class="num">${x.last ? x.last.top3_share + "%" : "–"}</td>
        <td class="num">${arrow(x)}</td><td style="font-size:12px">${esc(x.tip)}</td></tr>`).join("")}</tbody></table>`;
    $("#tkEdit").onclick = edit;
  };
  show();
}

async function mapTab(b, el, p) {
  if (!STATUS.places_key && !STATUS.dfs) {
    el.innerHTML = `<div class="card" style="text-align:center;padding:36px"><h2>Map Rank Tracker needs one free Google key (or DataForSEO)</h2>
      <p class="muted">It uses Google's own Places search. RankScope only asks Google for place IDs, which Google doesn't charge for — but Google requires billing to be turned on for the project before it allows any Places search.</p>
      <a class="btn" href="#/settings">Set it up in Settings →</a></div>`;
    return;
  }
  const sid = p.scan ? Number(p.scan) : b.scans[0]?.id;
  el.innerHTML = `<div id="trackBox" class="card" style="margin-bottom:14px">${loading()}</div><div class="grid" style="grid-template-columns:300px minmax(0,1fr)">
    <div><div class="card"><h2>New scan</h2><form id="sf2" class="form-grid">
      <label>Keyword customers search<input type="text" id="sk" placeholder="e.g. coffee shop" value="${esc(b.scans[0]?.keyword || b.category || "")}"></label>
      <label>Grid<select id="sg"><option value="3">3 × 3 (9 points)</option><option value="5" selected>5 × 5 (25 points)</option><option value="7">7 × 7 (49 points)</option><option value="9">9 × 9 (81 points)</option></select></label>
      <label>Radius around the business<select id="sr"><option value="0.5">0.5 km</option><option value="1">1 km</option><option value="2" selected>2 km</option><option value="3">3 km</option><option value="5">5 km</option><option value="10">10 km</option><option value="20">20 km</option></select></label>
      <button class="btn">Run scan</button></form>
      <p class="muted" style="font-size:12px">Each point is a Google Maps search centred on that spot.</p></div>
      <div class="card section"><h2>Scans</h2>${b.scans.length ? b.scans.map((s) => `<div class="scan-item ${s.id === sid ? "active" : ""}" data-s="${s.id}">
        <b>${esc(s.keyword)}</b> <span class="muted" style="font-size:12px">${s.grid}×${s.grid} · ${s.radius_km} km</span>
        <div style="font-size:12px">${s.status === "done" ? `avg rank <b style="color:${rankColor(Math.round(s.avg_rank))}">${s.avg_rank}</b> · top 3 in ${s.top3_share}%` : s.status === "running" ? `running… ${s.done_points}/${s.grid * s.grid}` : `<span style="color:var(--bad)">failed</span>`} · ${ago(s.created)}</div></div>`).join("") : '<p class="muted">No scans yet.</p>'}</div></div>
    <div id="scanOut">${sid ? loading() : `<div class="card empty">Run your first scan to see your Google Maps ranking across your area.</div>`}</div></div>`;
  $("#sf2").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await api(`/api/local/businesses/${b.id}/scans`, { method: "POST", body: { keyword: $("#sk").value, grid: Number($("#sg").value), radius_km: Number($("#sr").value) } });
      location.hash = `#/local?id=${b.id}&tab=map&scan=${r.id}`;
    } catch (err) { toast(err.message, true); }
  };
  el.querySelectorAll("[data-s]").forEach((x) => (x.onclick = () => (location.hash = `#/local?id=${b.id}&tab=map&scan=${x.dataset.s}`)));
  trackCard(b);
  if (!sid) return;
  const s = await api(`/api/local/businesses/${b.id}/scans/${sid}`);
  const out = $("#scanOut");
  if (s.status === "running") {
    out.innerHTML = `<div class="card"><b>Scanning “${esc(s.keyword)}”…</b> ${s.done_points} of ${s.grid * s.grid} points<div class="progress"><span style="width:${(s.done_points / (s.grid * s.grid)) * 100}%"></span></div></div>`;
    clearTimeout(pollTimer);
    pollTimer = setTimeout(() => hashParams().id == b.id && (hashParams().tab || "map") === "map" && bizView(b.id, "map", hashParams()), 1500);
    return;
  }
  if (s.status === "failed") { out.innerHTML = errorBox("Scan failed: " + s.error); return; }
  const found = s.points.filter((x) => x.rank).length;
  const best = Math.min(...s.points.map((x) => x.rank || 99));
  out.innerHTML = `<div class="kpis" style="grid-template-columns:repeat(4,1fr)">
      ${kpi("Average rank", s.avg_rank, "lower is better (20+ counted as 21)", true)}${kpi("Top 3 (map pack)", s.top3_share + "%", "of points")}
      ${kpi("Found in top 20", `${found}/${s.points.length}`, "points")}${kpi("Best rank", best === 99 ? "—" : best, "")}</div>
    <div class="card"><div class="card-head"><h2>“${esc(s.keyword)}” · ${s.grid}×${s.grid} grid · ${s.radius_km} km</h2><button class="link-btn" id="delS" style="font-size:12px">Delete scan</button></div>
      <div id="map" class="map-box"></div>
      <div class="legend"><span style="--c:#1a9e5c">1–3 (map pack)</span><span style="--c:#e8a400">4–10</span><span style="--c:#f07a1a">11–15</span><span style="--c:#d93f3f">16–20</span><span style="--c:#9aa1ad">not in top 20</span><span style="--c:#14171f">your business</span></div></div>
    <div class="card section"><h2>Who outranks you most often</h2>${s.competitors.length ? `<table>${s.competitors.map(([id, c], i) => `<tr><td>${mapsLink(id, "Competitor " + (i + 1) + " — open on Google Maps ↗")}</td><td class="num">in the top 3 at <b>${c}</b> of ${s.points.length} points</td></tr>`).join("")}</table>` : '<p class="muted">No data</p>'}</div>`;
  $("#delS").onclick = async () => { await api(`/api/local/businesses/${b.id}/scans/${sid}`, { method: "DELETE" }); location.hash = `#/local?id=${b.id}&tab=map`; };
  if (leafletMap) { leafletMap.remove(); leafletMap = null; }
  if (!window.L) { $("#map").innerHTML = `<div class="empty">Map library didn't load.</div>`; return; }
  leafletMap = L.map("map", { scrollWheelZoom: false });
  // OpenStreetMap refuses tile requests without a Referer, and RankScope's pages send none by default
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, referrerPolicy: "strict-origin-when-cross-origin",
    attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(leafletMap);
  const bounds = [];
  s.points.forEach((pt) => {
    const icon = L.divIcon({ className: "", html: `<div class="gp" style="background:${rankColor(pt.rank)}">${pt.rank ?? "20+"}</div>`, iconSize: [34, 34], iconAnchor: [17, 17] });
    L.marker([pt.lat, pt.lng], { icon }).addTo(leafletMap).bindPopup(`<b>Your rank here: ${pt.rank ?? "not in top 20"}</b><br><small>Top 3 here:</small><br>${pt.top.map((t, i) => (t === b.place_id ? `${i + 1}. <b>You</b>` : `${i + 1}. ${mapsLink(t, (pt.names || {})[t] || "open on Maps")}`)).join("<br>")}`);
    bounds.push([pt.lat, pt.lng]);
  });
  L.marker([b.lat, b.lng], { icon: L.divIcon({ className: "", html: `<div class="gp biz">★</div>`, iconSize: [34, 34], iconAnchor: [17, 17] }), zIndexOffset: 1000 }).addTo(leafletMap).bindPopup(`<b>${esc(b.title)}</b>`);
  leafletMap.fitBounds(bounds, { padding: [30, 30] });
}

async function profileTab(b, el, p) {
  const linkBox = await gbpLinkBox(b);
  if (!b.gbp && !STATUS.dfs) { el.innerHTML = ""; el.appendChild(linkBox); return; }
  el.innerHTML = loading("Auditing your Google Business Profile…");
  let r;
  try { r = await api(`/api/local/businesses/${b.id}/profile${p.refresh ? "?refresh=1" : ""}`); } catch (e) { el.innerHTML = ""; el.appendChild(linkBox); el.insertAdjacentHTML("beforeend", errorBox(e)); return; }
  const i = r.info, icon = { pass: "✓", warn: "!", fail: "✕" };
  const dayOrder = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
  el.innerHTML = `<div class="grid" style="grid-template-columns:280px minmax(0,1fr)">
    <div><div class="card" style="text-align:center"><div class="muted" style="font-size:12px">Profile strength</div>
      <div class="gauge" style="--v:${r.score};--gc:${scoreColor(r.score)}"><div><div><b>${r.score}</b><span class="muted">/ 100</span></div></div></div>
      <p class="muted" style="font-size:12px">Checked ${ago(r.fetched)} · <a href="#/local?id=${b.id}&tab=profile&refresh=1">re-check</a></p>
      <a class="btn secondary small" href="https://business.google.com/" target="_blank" rel="noopener">Open in Google ↗</a></div>
      <div class="card section" style="font-size:13px"><h2>Profile details</h2>
        <p><b>Category:</b> ${esc(i.category || "—")}${i.additional_categories?.length ? `<br><span class="muted">+ ${i.additional_categories.map(esc).join(", ")}</span>` : ""}</p>
        <p><b>Phone:</b> ${esc(i.phone || "—")}<br><b>Website:</b> ${i.url ? urlCell(i.url) : "—"}</p>
        ${Object.keys(i.hours || {}).length ? `<p><b>Hours</b><br>${dayOrder.filter((d) => i.hours[d]).map((d) => `<span style="text-transform:capitalize">${d.slice(0, 3)}</span> ${esc(i.hours[d])}`).join("<br>")}</p>` : ""}
        ${i.attributes?.length ? `<p><b>Attributes</b><br><span class="muted">${i.attributes.map(esc).join(" · ")}</span></p>` : ""}
        <p><b>Description on Google</b> <span class="muted" style="font-size:11px">(<span id="dcount">${(i.description || "").length}</span>/750)</span></p>
        <textarea id="gdesc" style="width:100%;min-height:150px;font-size:13px" maxlength="750">${esc(i.description || "")}</textarea>
        ${b.gbp ? `<button class="btn small" id="gdsave" style="margin-top:6px">${GLOGO} Save to Google</button>` : `<p class="muted" style="font-size:12px;margin:6px 0 0">Read from your public Google listing. Link your Business Profile to edit it from here.</p>`}</div></div>
    <div class="card"><h2>Checklist</h2>${r.checks.slice().sort((a, c) => ({ fail: 0, warn: 1, pass: 2 }[a.status] - { fail: 0, warn: 1, pass: 2 }[c.status])).map((c) => `<div class="check-row"><span class="check-icon ${c.status}">${icon[c.status]}</span><div><b>${esc(c.title)}</b><div class="d">${esc(c.detail)}</div>${c.fix ? `<div style="font-size:12px;margin-top:3px">👉 ${esc(c.fix)}</div>` : ""}</div></div>`).join("")}</div></div>`;
  el.prepend(linkBox);
  $("#gdesc").oninput = () => ($("#dcount").textContent = $("#gdesc").value.length);
  if ($("#gdsave")) $("#gdsave").onclick = async () => {
    $("#gdsave").disabled = true;
    try { await api(`/api/local/businesses/${b.id}/gbp/description`, { method: "POST", body: { description: $("#gdesc").value } }); toast("Saved on Google (it can take a few minutes to show)."); }
    catch (e) { toast(e.message, true); }
    $("#gdsave").disabled = false;
  };
}

async function listingsTab(b, el, p) {
  el.innerHTML = loading("Searching directories and checking your website… (about 20 seconds)");
  let r;
  try { r = await api(`/api/local/businesses/${b.id}/listings${p.refresh ? "?refresh=1" : ""}`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const w = r.website;
  const statusChip = { listed: '<span class="chip transactional">Listed</span>', check: '<span class="chip warning">Check details</span>', not_found: '<span class="chip error">Not found</span>' };
  el.innerHTML = `<div class="kpis">${kpi("Found on", `${r.listed} / ${r.total}`, "directories checked", true)}${kpi("Needs attention", r.rows.filter((x) => x.status !== "listed").length, "missing or mismatched")}</div>
    <div class="grid g2"><div class="card"><h2>Your official NAP</h2><p class="muted" style="margin-top:0;font-size:12px">Name, Address, Phone — use exactly this everywhere.</p>
      <table><tr><td>Name</td><td><b>${esc(r.nap.name)}</b></td></tr><tr><td>Address</td><td>${esc(r.nap.address || "—")}</td></tr><tr><td>Phone</td><td>${esc(r.nap.phone || "—")}</td></tr><tr><td>Website</td><td>${esc(r.nap.website || "—")}</td></tr></table>
      <button class="btn secondary small" style="margin-top:10px" data-copy="${esc([r.nap.name, r.nap.address, r.nap.phone, r.nap.website].filter(Boolean).join("\n"))}">Copy NAP</button></div>
    <div class="card"><h2>Your website</h2>${w.checked ? `<table><tr><td>${yesno(w.name)} Business name shown</td></tr><tr><td>${yesno(w.address)} Same address as Google</td></tr><tr><td>${yesno(w.phone)} Same phone as Google</td></tr><tr><td>${yesno(w.schema)} LocalBusiness schema markup</td></tr></table>
      <p class="muted" style="font-size:12px">Checked: ${w.pages.map((u) => esc(u)).join(", ")}</p>` : `<p class="muted">${esc(w.note)}</p>`}</div></div>
    <div class="card section"><div class="card-head"><h2>Directories</h2><span class="muted" style="font-size:12px">Checked ${ago(r.fetched)} · <a href="#/local?id=${b.id}&tab=listings&refresh=1">re-check</a></span></div><div id="lt2"></div>
      ${srcNote("Found with a live web search for your name and phone. “Not found” may still mean you're listed but not indexed — click Search to check, then claim or create the listing using the NAP above.")}</div>`;
  el.querySelectorAll("[data-copy]").forEach((x) => (x.onclick = () => copyText(x.dataset.copy)));
  makeTable($("#lt2"), { csv: `${b.title}-listings`, pageSize: 50, rows: r.rows, columns: [
    { key: "directory", label: "Directory", render: (x) => `<b>${esc(x.directory)}</b>` },
    { key: "status", label: "Status", render: (x) => statusChip[x.status] || x.status },
    { key: "note", label: "Details", render: (x) => `<span class="muted">${esc(x.note)}</span>` },
    { key: "url", label: "", render: (x) => (x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">View ↗</a>` : `<a href="https://www.google.com/search?q=${encodeURIComponent(`site:${x.domain} "${b.title}"`)}" target="_blank" rel="noopener">Search ↗</a>`) }] });
  syncCenter(b, el);
}

// ---------- Settings (free) ----------
views.settings = async () => {
  STATUS = await api("/api/status");
  const u = STATUS.user;
  const g = await gstatus(true);
  const a = g.admin || {};
  view.innerHTML = `<h1>Settings</h1><p class="sub">Connections and your account. Everything here is free.</p>
    <div id="gset" style="margin-bottom:16px"></div>
    <div class="grid g2">
      <div class="card setup"><h2>Bing Webmaster Tools — your backlinks ${STATUS.bing_key ? '<span class="chip transactional">Connected</span>' : ""}</h2>
        <ol style="padding-left:18px;margin:0 0 10px;font-size:13px"><li>Sign in at <a href="https://www.bing.com/webmasters" target="_blank" rel="noopener">bing.com/webmasters</a> and add your site (choose <b>Import from Google Search Console</b> — one click).</li>
        <li>Click the ⚙ <b>Settings</b> icon → <b>API access</b> → <b>API Key</b> → Generate, and copy it.</li><li>Paste it here.</li></ol>
        <form id="bk" class="form-grid"><label>Bing API key<input type="password" id="bki" placeholder="${STATUS.bing_key ? "•••••••• (saved)" : "Paste key"}" autocomplete="off"></label>
          <div style="display:flex;gap:8px"><button class="btn">Save</button>${STATUS.bing_key ? '<button type="button" class="btn danger" id="bkd">Remove</button>' : ""}</div></form></div>
      <div class="card setup"><h2>Google Places — Map Rank Tracker ${STATUS.places_key ? '<span class="chip transactional">Connected</span>' : ""}</h2>
        <p class="muted" style="margin-top:0;font-size:13px">RankScope only asks Google for place IDs, which Google doesn't charge for, with no monthly limit. Google still requires billing to be turned on for the project before it allows any Places search.</p>
        <ol style="padding-left:18px;margin:0 0 10px;font-size:13px"><li>In the same Google Cloud project as above, enable <a href="https://console.cloud.google.com/apis/library/places.googleapis.com" target="_blank" rel="noopener">Places API (New)</a> (it will ask you to link a billing account).</li>
        <li>Optional safety net: <a href="https://console.cloud.google.com/billing/budgets" target="_blank" rel="noopener">create a $1 budget alert</a>.</li>
        <li>Open <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener">Credentials</a> → <b>Create credentials → API key</b> → restrict it to <b>Places API (New)</b>, copy it.</li><li>Paste it here.</li></ol>
        <form id="pk" class="form-grid"><label>Places API key<input type="password" id="pki" placeholder="${STATUS.places_key ? "•••••••• (saved)" : "AIza…"}" autocomplete="off"></label>
          <div style="display:flex;gap:8px"><button class="btn">Save &amp; test</button>${STATUS.places_key ? '<button type="button" class="btn danger" id="pkd">Remove</button>' : ""}</div></form></div>
    </div>
    <div class="grid g2 section">
      <div class="card"><h2>Your account</h2><form id="af" class="form-grid">
        <label>Name<input type="text" id="an" value="${esc(u.name)}"></label><label>Email<input type="text" value="${esc(u.email)}" disabled></label>
        <label>Default country<select id="adl">${STATUS.locations.map((l) => `<option value="${l.code}" ${l.code === STATUS.default_location ? "selected" : ""}>${esc(l.name)}</option>`).join("")}</select></label>
        <label>Current password<input type="password" id="acp" autocomplete="current-password" placeholder="Only to change your password"></label>
        <label>New password<input type="password" id="anp" autocomplete="new-password" placeholder="8+ characters"></label>
        <div><button class="btn">Save changes</button></div></form></div>
      <div class="card"><h2>Storage</h2><p class="muted" style="margin-top:0">Results are saved for a while so repeat lookups are instant.</p><button class="btn secondary small" id="clr">Clear saved results</button></div>
    </div>`;
  googleSettingsCards($("#gset"));
  extraSettingsCards(view.querySelector(".grid.g2"));
  const saveKey = (form, input, field, del) => {
    $(form).onsubmit = async (e) => {
      e.preventDefault();
      const v = $(input).value.trim();
      if (!v) return toast("Paste the key first.", true);
      try { await api("/api/admin/settings", { method: "POST", body: { [field]: v } }); toast("Saved and tested."); views.settings(); } catch (err) { toast(err.message, true); }
    };
    if ($(del)) $(del).onclick = async () => { await api("/api/admin/settings", { method: "POST", body: { [field]: "" } }); views.settings(); };
  };
  saveKey("#bk", "#bki", "bing_api_key", "#bkd");
  saveKey("#pk", "#pki", "places_api_key", "#pkd");
  $("#clr").onclick = async () => { await api("/api/cache/clear", { method: "POST" }); toast("Cleared."); };
  $("#af").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api("/api/account", { method: "POST", body: { name: $("#an").value, default_location: Number($("#adl").value), current_password: $("#acp").value || null, new_password: $("#anp").value || null } });
      store.set("loc", Number($("#adl").value)); toast("Saved."); await start(); location.hash = "#/settings";
    } catch (err) { toast(err.message, true); }
  };
};


// ================= Projects, alerts, monitor, index, speed, content =================
const ALERT_ICON = { rank_drop: "📉", rank_gain: "📈", monitor: "👁", audit: "🩺", index: "🗂", report: "📄", autopilot: "🤖", ai_visibility: "💬", links: "🔗", data: "📦" };
async function refreshBell() {
  try {
    const s = await api("/api/alerts");
    const b = $("#bellCount");
    if (b) { b.textContent = s.unread; b.classList.toggle("hidden", !s.unread); }
  } catch {}
}
const delta = (a, b, inv) => { if (!b && b !== 0) return ""; if (!b) return ""; const d = ((a - b) / b) * 100; const good = inv ? d < 0 : d > 0; return `<span class="${good ? "delta-up" : "delta-down"}">${d > 0 ? "▲" : "▼"} ${Math.abs(d).toFixed(0)}%</span>`; };
const gauge = (v, label, size = 110) => `<div style="text-align:center"><div class="gauge" style="--v:${v ?? 0};--gc:${scoreColor(v)};width:${size}px;height:${size}px"><div style="width:${size - 26}px;height:${size - 26}px"><b style="font-size:${size / 4}px">${v ?? "—"}</b></div></div><div class="muted" style="font-size:12px;margin-top:4px">${esc(label)}</div></div>`;

// ---------- Projects ----------
views.tracking = (p) => (p.id ? (location.replace(`#/project?id=${p.id}&tab=rankings`), null) : views.projects(p));
function areaPicker(kindSel, input, list) {
  let tmr;
  const fill = () => {
    clearTimeout(tmr);
    if (kindSel.value === "country") { input.value = ""; input.disabled = true; input.placeholder = "Whole country"; return; }
    input.disabled = false; input.placeholder = { city: "Start typing, e.g. Philadelphia", zip: "e.g. 19103", county: "e.g. Bucks County", state: "e.g. Pennsylvania" }[kindSel.value] || "";
    const q = input.value.split(",")[0].trim();
    if (q.length < 2) return;
    tmr = setTimeout(async () => {
      try { const r = await api(`/api/areas?q=${encodeURIComponent(q)}&kind=${kindSel.value}&location=${loc().location}`); list.innerHTML = r.items.map((x) => `<option value="${esc(x.name)}">${esc(x.type)}</option>`).join(""); }
      catch (e) { /* typing still works without suggestions */ }
    }, 250);
  };
  input.addEventListener("input", fill); kindSel.addEventListener("change", () => { input.value = ""; list.innerHTML = ""; fill(); });
}

views.projects = async (p = {}) => {
  setTimeout(() => { if (p.new && $("#pdomain") && !$("#pdomain").value) { $("#pdomain").value = p.new; $("#pdomain").scrollIntoView({ block: "center" }); } }, 0);
  view.innerHTML = `<h1>Projects</h1><p class="sub">One project per website: rankings vs competitors, Google data, site health, speed, alerts and a weekly report.</p>
    <div class="grid g2" style="grid-template-columns:1.4fr 1fr"><div class="card"><h2>Your projects</h2><div id="plist">${loading()}</div></div>
    <div class="card"><h2>New project</h2><form id="pf" class="form-grid" style="max-width:none">
      <label>Website<input type="text" id="pdomain" placeholder="example.com" required></label>
      <label>Project name<input type="text" id="pname" placeholder="optional"></label>
      <label>Competitors (up to 5, one per line)<textarea id="pcomp" style="min-height:80px" placeholder="competitor1.com&#10;competitor2.co.il"></textarea></label>
      <label>Main area (for local businesses)<span style="display:flex;gap:6px"><select id="pareaK" style="width:auto"><option value="city">City</option><option value="zip">ZIP code</option><option value="county">County</option><option value="state">State</option><option value="country">Whole country</option></select>
        <input type="text" id="parea" list="pareaL" placeholder="Start typing, e.g. Philadelphia" autocomplete="off" style="flex:1"></span><datalist id="pareaL"></datalist>
        <span class="muted" style="font-size:12px;font-weight:400">Optional. Rankings, competitors and keyword ideas use searches from this place.</span></label>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="btn secondary small" id="pFindC">🔍 Find my competitors</button>
        <button type="button" class="btn small" id="pRec">✨ Recommend keywords</button></div>
      <div id="pRecOut"></div>
      <label>Keywords to track (one per line)<textarea id="pkws" placeholder="coffee beans tel aviv&#10;specialty coffee"></textarea></label>
      <label>Device<select id="pdev"><option value="desktop">Desktop</option><option value="mobile">Mobile</option></select></label>
      <div><button class="btn">Create project</button></div>
      <p class="muted" style="font-size:12px;margin:0">Country: ${esc($("#locSelect").selectedOptions[0]?.text || "")} (change it at the top right).</p></form></div></div>`;
  const recBody = () => ({ ...loc(), domain: $("#pdomain").value.trim(), area: areaName($("#parea").value), competitors: $("#pcomp").value.split(/\n|,/).map((x) => x.trim()).filter(Boolean) });
  const ST = { AL: "Alabama", AK: "Alaska", AZ: "Arizona", AR: "Arkansas", CA: "California", CO: "Colorado", CT: "Connecticut", DE: "Delaware", FL: "Florida", GA: "Georgia", HI: "Hawaii", ID: "Idaho", IL: "Illinois", IN: "Indiana", IA: "Iowa", KS: "Kansas", KY: "Kentucky", LA: "Louisiana", ME: "Maine", MD: "Maryland", MA: "Massachusetts", MI: "Michigan", MN: "Minnesota", MS: "Mississippi", MO: "Missouri", MT: "Montana", NE: "Nebraska", NV: "Nevada", NH: "New Hampshire", NJ: "New Jersey", NM: "New Mexico", NY: "New York", NC: "North Carolina", ND: "North Dakota", OH: "Ohio", OK: "Oklahoma", OR: "Oregon", PA: "Pennsylvania", RI: "Rhode Island", SC: "South Carolina", SD: "South Dakota", TN: "Tennessee", TX: "Texas", UT: "Utah", VT: "Vermont", VA: "Virginia", WA: "Washington", WV: "West Virginia", WI: "Wisconsin", WY: "Wyoming" };
  areaPicker($("#pareaK"), $("#parea"), $("#pareaL")); prefillArea($("#pareaK"), $("#parea"));
  const areaName = (v) => { const m = (v || "").trim().match(/^(.+?),\s*([A-Za-z]{2})$/); return m && ST[m[2].toUpperCase()] ? `${m[1].trim()},${ST[m[2].toUpperCase()]},United States` : (v || "").trim(); };
  $("#pFindC").onclick = async () => {
    if (!$("#pdomain").value.trim()) return toast("Enter the website first", true);
    const bt = $("#pFindC"); bt.disabled = true; bt.textContent = "Looking…";
    try {
      const r = await api("/api/projects/find-competitors", { method: "POST", body: recBody() });
      if (!r.items.length) toast("No competitors found for this site yet.", true);
      else { const cur = recBody().competitors; $("#pcomp").value = [...new Set([...cur, ...r.items.map((x) => x.domain)])].slice(0, 5).join("\n"); toast(`Added ${r.items.length} competitors. Edit the list if needed.`); }
    } catch (e) { toast(e.message, true); }
    bt.disabled = false; bt.textContent = "🔍 Find my competitors";
  };
  $("#pRec").onclick = async () => {
    if (!$("#pdomain").value.trim()) return toast("Enter the website first", true);
    const bt = $("#pRec"), out = $("#pRecOut"); bt.disabled = true; bt.textContent = "Scanning your site and competitors…";
    out.innerHTML = loading("Checking what you and your competitors rank for on Google. About 30 seconds…");
    try {
      const r = await api("/api/projects/recommend-keywords", { method: "POST", body: recBody() });
      if (!r.items.length) { out.innerHTML = `<p class="muted">No keyword data yet for these sites.${r.errors.length ? " " + esc(r.errors.join("; ")) : ""}</p>`; }
      else {
        const gc = { "Local search": "#0f766e", "Almost there": "var(--good)", "Competitor gap": "#c2410c", Protect: "#1d4ed8", "Deep in results": "var(--muted)", "Blog idea": "#7c3aed" };
        out.innerHTML = `<div class="card" style="padding:12px;margin:4px 0;max-height:420px;overflow:auto">
          <p class="muted" style="font-size:12px;margin:0 0 6px">Best ${r.items.length} keywords from ${esc(r.domain)}${r.competitors.length ? " and " + r.competitors.map(esc).join(", ") : ""}. Brand names left out. ${esc(r.note || "")}</p>
          <table style="font-size:12px"><thead><tr><th></th><th>Keyword</th><th class="num">Searches/mo</th><th class="num">Difficulty</th><th class="num">You</th><th>Why</th></tr></thead><tbody>
          ${r.items.map((x, i) => `<tr><td><input type="checkbox" data-k="${i}" ${i < 25 ? "checked" : ""}></td><td><b>${esc(x.keyword)}</b><div style="color:${gc[x.group] || "inherit"};font-size:11px">${esc(x.group)}</div></td>
            <td class="num">${num(x.volume)}</td><td class="num">${x.kd ?? "—"}</td><td class="num">${x.ours ? "#" + x.ours : "—"}</td><td class="muted">${esc(x.why)}</td></tr>`).join("")}</tbody></table>
          <button type="button" class="btn small" id="pUse" style="margin-top:8px">Use selected keywords</button></div>`;
        $("#pUse").onclick = () => {
          const pick = [...out.querySelectorAll("[data-k]:checked")].map((c) => r.items[Number(c.dataset.k)].keyword);
          const cur = $("#pkws").value.split("\n").map((x) => x.trim()).filter(Boolean);
          $("#pkws").value = [...new Set([...cur, ...pick])].join("\n"); toast(`${pick.length} keywords added below.`);
        };
      }
    } catch (e) { out.innerHTML = errorBox(e); }
    bt.disabled = false; bt.textContent = "✨ Recommend keywords";
  };
  $("#pf").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/projects", { method: "POST", body: { rank_area: $("#pareaK").value === "country" ? "" : areaName($("#parea").value), domain: $("#pdomain").value, name: $("#pname").value, device: $("#pdev").value,
        keywords: $("#pkws").value.split("\n"), competitors: $("#pcomp").value.split(/\n|,/), ...loc() } });
      location.hash = `#/project?id=${r.id}`;
    } catch (err) { toast(err.message, true); }
  };
  const r = await api("/api/projects");
  $("#plist").innerHTML = r.items.length ? r.items.map((x) => `<div class="list-row"><div class="grow"><a href="#/project?id=${x.id}"><b>${esc(x.name)}</b></a>${x.unread ? ` <span class="chip error">${x.unread} new</span>` : ""}
      <div class="muted" style="font-size:12px">${esc(x.domain)} · ${x.keyword_count} keywords · ${x.competitors.length} competitors · checked ${ago(x.last_checked)}</div></div>
      <div style="text-align:right"><b>${x.visibility}%</b><div class="muted" style="font-size:11px">visibility</div></div><div style="text-align:right;width:56px"><b>${x.top10}</b><div class="muted" style="font-size:11px">top 10</div></div>
      <a class="btn secondary small" href="#/project?id=${x.id}">Open</a></div>`).join("") : `<div class="empty">No projects yet — create one on the right.</div>`;
};

const PROJECT_TABS = [["overview", "Dashboard"], ["plan", "✨ Action Plan"], ["autopilot", "🤖 Autopilot"], ["aivis", "💬 AI Search & GEO"], ["links", "🔗 Link Building"], ["rankings", "Rankings"], ["data", "📦 Site data"], ["reports", "Reports"], ["settings", "Settings"]];
views.project = async (p) => {
  const id = Number(p.id), tab = p.tab || "overview";
  let pr;
  try { pr = await api(`/api/projects/${id}?days=90`); } catch (e) { view.innerHTML = errorBox(e); return; }
  view.innerHTML = `<p><a href="#/projects">← All projects</a></p>
    <div class="card-head"><div><h1>${esc(pr.name)} <a href="#/project?id=${pr.id}&tab=settings" style="font-size:14px;font-weight:500" title="Edit name, keywords, competitors and area">✏️ Edit</a></h1><p class="sub" style="margin:0">${esc(pr.domain)} · ${pr.device === "mobile" ? "phone" : "desktop"} · ${pr.rank_area ? esc(pr.rank_area.split(",").slice(0, -1).join(", ")) : locName(pr.location_code)}${pr.competitors.length ? " · vs " + pr.competitors.map(esc).join(", ") : ""}</p></div>
      <button class="btn" id="chk" ${pr.checking ? "disabled" : ""}>${pr.checking ? "Checking…" : "Check rankings now"}</button></div>
    <div class="tabs section">${PROJECT_TABS.map(([k, l]) => `<a class="tab ${k === tab ? "active" : ""}" href="#/project?id=${id}&tab=${k}">${l}</a>`).join("")}</div><div id="pt"></div>`;
  $("#chk").onclick = async () => { await api(`/api/projects/${id}/check`, { method: "POST" }); toast("Checking rankings — results appear in a minute."); pollProject(id); views.project(p); };
  if (pr.checking) pollProject(id);
  const el = $("#pt");
  if (tab === "plan") return projectPlan(pr, el);
  if (tab === "autopilot") return projectAutopilot(pr, el);
  if (tab === "aivis") return projectAISearch(pr, el, p);
  if (tab === "links") return projectLinks(pr, el, p);
  if (tab === "rankings") return projectRankings(pr, el);
  if (tab === "settings") return projectSettings(pr, el);
  if (tab === "reports") return projectReports(pr, el);
  if (tab === "data") return projectData(pr, el);
  return projectOverview(pr, el);
};

async function projectOverview(pr, el) {
  el.innerHTML = loading("Building your dashboard…");
  let d;
  try { d = await api(`/api/projects/${pr.id}/dashboard`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const st = d.rankings.stats, g = d.gsc && !d.gsc.error ? d.gsc : null, ga = d.ga && !d.ga.error ? d.ga : null;
  const comp = Object.entries(d.rankings.competitor_stats);
  const card = (title, body, link) => `<div class="card kpi"><div class="label">${title}</div>${body}${link ? `<div class="note" style="margin-top:6px">${link}</div>` : ""}</div>`;
  el.innerHTML = `<div class="kpis">
      ${card("Visibility", `<div class="value accent">${st.visibility}%</div><div class="note">${st.top10} of ${st.tracked} keywords in top 10</div>`)}
      ${card("Avg. position", `<div class="value">${st.avg_position ?? "—"}</div><div class="note">${st.top3} in top 3</div>`)}
      ${g ? card("Google clicks (28d)", `<div class="value">${fmt(g.totals.clicks)}</div><div class="note">${delta(g.totals.clicks, g.previous.clicks)} · ${fmt(g.totals.impressions)} impressions</div>`)
          : card("Google clicks", `<div class="value muted">—</div>`, `<a href="#/settings">Connect Search Console</a>`)}
      ${ga ? card("Organic visitors (28d)", `<div class="value">${fmt(ga.organic.sessions || 0)}</div><div class="note">${ga.organic_share}% of all traffic</div>`)
           : card("Organic visitors", `<div class="value muted">—</div>`, `<a href="#/project?id=${pr.id}&tab=settings">Pick Analytics property</a>`)}
      ${d.audit ? card("Site health", `<div class="value" style="color:${scoreColor(d.audit.health)}">${d.audit.health}</div><div class="note">${d.audit.errors} errors · ${ago(d.audit.finished)}</div>`, `<a href="#/audit?id=${d.audit.id}">Open audit</a>`)
                : card("Site health", `<div class="value muted">—</div>`, `<button class="link-btn" id="runAudit">Run first audit</button>`)}
      ${d.index ? card("Indexed pages", `<div class="value">${d.index.indexed}/${d.index.checked}</div><div class="note">checked ${ago(d.index.created)}</div>`, `<a href="#/index?id=${d.index.id}">Details</a>`)
                : card("Indexed pages", `<div class="value muted">—</div>`, `<a href="#/index">Check indexing</a>`)}
      ${d.speed ? card("Mobile speed", `<div class="value" style="color:${scoreColor(d.speed.scores.performance)}">${d.speed.scores.performance}</div><div class="note">${(d.speed.field || []).map((f) => `${f.label} ${f.value}`).slice(0, 2).join(" · ") || "lab score"}</div>`, `<a href="#/speed?url=${encodeURIComponent(d.speed.url)}">Details</a>`)
                : card("Mobile speed", `<div class="value muted">—</div>`, `<a href="#/speed?url=${encodeURIComponent("https://" + pr.domain + "/")}">Test now</a>`)}
    </div>
    <div class="grid g2"><div class="card"><div class="card-head"><h2>Visibility vs competitors</h2><a href="#/project?id=${pr.id}&tab=rankings">Rankings →</a></div>
        <table><tr><td><b>${esc(pr.domain)} (you)</b></td><td style="width:50%"><div class="bar"><span style="width:${st.visibility}%;background:var(--accent)"></span></div></td><td class="num"><b>${st.visibility}%</b></td></tr>
        ${comp.map(([c, s], i) => `<tr><td>${esc(c)}</td><td><div class="bar"><span style="width:${s.visibility}%;background:${PALETTE[i % 5]}"></span></div></td><td class="num">${s.visibility}%</td></tr>`).join("")}</table>
        ${comp.length ? "" : `<p class="muted">Add competitors in <a href="#/project?id=${pr.id}&tab=settings">Settings</a> to compare.</p>`}
        <div class="chart-box" style="height:170px;margin-top:10px"><canvas id="vch"></canvas></div></div>
      <div class="card"><div class="card-head"><h2>${g ? "Google clicks per day" : "Biggest moves this week"}</h2>${g ? '<a href="#/gsc">Search Console →</a>' : ""}</div>
        ${g ? `<div class="chart-box" style="height:250px"><canvas id="gch3"></canvas></div>` : d.rankings.movers.length ? d.rankings.movers.map((k) => `<div class="list-row"><div class="grow">${kwLink(k.keyword)}</div><span class="pos">${k.position ?? "—"}</span><span class="${k.week_change > 0 ? "up" : "down"}">${k.week_change > 0 ? "▲" : "▼"} ${Math.abs(k.week_change)}</span></div>`).join("") : '<p class="muted">No changes in the last week yet.</p>'}</div></div>
    <div class="grid g2 section"><div class="card"><div class="card-head"><h2>Recent alerts</h2><a href="#/alerts">All alerts →</a></div>
        ${d.alerts.length ? d.alerts.map((a) => `<div class="list-row"><span style="font-size:18px">${ALERT_ICON[a.kind] || "🔔"}</span><div class="grow"><a href="${esc(a.link || "#/alerts")}"><b>${esc(a.title)}</b></a><div class="muted" style="font-size:12px">${ago(a.ts)}</div></div></div>`).join("") : '<p class="muted">No alerts yet. You\'ll be told here when rankings drop, a watched page changes or site health falls.</p>'}</div>
      <div class="card"><h2>Quick actions</h2><div class="tool-grid">
        <a class="tool-tile" href="#/audit"><b>Run site audit</b><small>Weekly re-audit is ${pr.audit_weekly ? "on" : "off"}</small></a>
        <a class="tool-tile" href="#/index"><b>Check indexing</b><small>Which pages Google has</small></a>
        <a class="tool-tile" href="#/speed?url=${encodeURIComponent("https://" + pr.domain + "/")}"><b>Speed test</b><small>Core Web Vitals</small></a>
        <a class="tool-tile" href="#/monitor?add=${encodeURIComponent([pr.domain, ...pr.competitors].map((x) => "https://" + x + "/").join("\n"))}&project=${pr.id}"><b>Watch pages</b><small>${d.monitors.length} watched for this project</small></a>
        <a class="tool-tile" href="#/content"><b>Write content</b><small>Content Editor</small></a>
        <button class="tool-tile" id="sendRep" style="text-align:left;cursor:pointer;font:inherit"><b>Send report now</b><small>${STATUS.email ? "By email + saved" : "Saved under Reports"}</small></button></div></div></div>`;
  destroyCharts();
  if (d.rankings.trend.length) charts.push(new Chart($("#vch"), { type: "line", data: { labels: d.rankings.trend.map((t) => t.date), datasets: [{ data: d.rankings.trend.map((t) => t.visibility), borderColor: "#ff642d", backgroundColor: "#ff642d22", fill: true, tension: .3, pointRadius: 0 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { min: 0, ticks: { callback: (v) => v + "%" }, grid: { color: "#eef0f3" } }, x: { grid: { display: false }, ticks: { maxTicksLimit: 6 } } } } }));
  if (g) charts.push(new Chart($("#gch3"), { type: "bar", data: { labels: g.daily.map((x) => x.date), datasets: [{ data: g.daily.map((x) => x.clicks), backgroundColor: "#2f6fec", borderRadius: 2 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { grid: { color: "#eef0f3" } }, x: { grid: { display: false }, ticks: { maxTicksLimit: 8 } } } } }));
  if ($("#runAudit")) $("#runAudit").onclick = async () => { const r = await api("/api/audits", { method: "POST", body: { url: pr.site_url || `https://${pr.domain}/`, max_pages: 200 } }); location.hash = `#/audit?id=${r.id}`; };
  $("#sendRep").onclick = async () => { const r = await api(`/api/projects/${pr.id}/report`, { method: "POST" }); toast(r.emailed ? "Report emailed and saved." : "Report saved under Reports."); };
}

function projectRankings(pr, el) {
  const s = pr.stats;
  el.innerHTML = `<div class="card" style="font-size:13px;padding:12px 18px;margin-bottom:16px">${pr.source === "google" ? `${GLOGO} <b>Real Google positions (top 100)</b> for you and your competitors, checked ${rankEvery()}, plus whether Google shows an AI Overview and cites you — via DataForSEO.${STATUS.rank_paused ? `<br><b style="color:var(--bad)">Paused:</b> ${esc(STATUS.rank_paused)}` : ""}` : pr.source === "gsc" ? `${GLOGO} <b>Your positions are exact Google positions from Search Console</b> (Google's data runs ~2 days behind). Competitor positions come from a live web search.`
      : `Positions from a live web search (DuckDuckGo / Bing results, top 30). Add <b>${esc(pr.domain)}</b> to Google Search Console and <a href="#/settings">connect Google</a> for exact Google positions.`}</div>
    <div class="kpis">${kpi("Visibility", s.visibility + "%", "share of possible clicks", true)}${kpi("Share of voice", (pr.share_of_voice?.sites?.[pr.domain] ?? 0) + "%", pr.share_of_voice?.weighted ? "of all clicks, weighted by searches" : "of all clicks")}${kpi("Avg. position", s.avg_position ?? "—")}${kpi("Top 3", s.top3, `of ${s.tracked}`)}${kpi("Top 10", s.top10)}${kpi("Ranking", s.top100)}${pr.keywords.some((k) => k.features) ? kpi("SERP features", s.features_held, "you appear in") : ""}</div>
    <div class="grid g2"><div class="card"><h2>Average position over time</h2><div class="chart-box" style="height:200px"><canvas id="avgChart"></canvas></div></div>
      <div class="card"><h2>Share of voice</h2><p class="muted" style="margin:0 0 8px;font-size:12px">Of all the clicks these keywords get, roughly how many go to each site${pr.share_of_voice?.weighted ? ", weighted by monthly searches" : ""}.</p><div id="sovBars"></div></div></div>
    <div class="card section"><div class="card-head"><div class="tabs" style="margin:0;border:0" id="rkTabs">${[["kw", "Keywords"], ["feat", "SERP features"], ["pages", "Landing pages"], ["cann", "Cannibalization"]].map(([k, l], i) => `<button class="tab ${i ? "" : "active"}" data-rv="${k}">${l}</button>`).join("")}</div>
      <form id="akf" style="display:flex;gap:8px"><input type="text" id="ak" placeholder="Add keywords (comma separated)" style="width:280px"><button class="btn secondary">Add</button></form></div><div id="rkBody"></div></div>`;
  destroyCharts();
  charts.push(new Chart($("#avgChart"), { type: "line", data: { labels: pr.trend.map((t) => t.date), datasets: [{ data: pr.trend.map((t) => t.avg), borderColor: "#ff642d", backgroundColor: "#ff642d22", fill: true, tension: .3, pointRadius: 2 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { reverse: true, grid: { color: "#eef0f3" } }, x: { grid: { display: false } } } } }));
  const sov = Object.entries(pr.share_of_voice?.sites || {}).sort((a, b) => b[1] - a[1]);
  const sovMax = Math.max(1, ...sov.map((x) => x[1]));
  $("#sovBars").innerHTML = sov.length ? sov.map(([d, v]) => `<div style="display:flex;align-items:center;gap:8px;margin:6px 0;font-size:13px"><span style="width:150px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;${d === pr.domain ? "font-weight:700" : ""}">${esc(d)}</span>
    <span style="flex:1;background:var(--line,#eef0f3);border-radius:4px;height:10px"><span style="display:block;height:10px;border-radius:4px;width:${(v / sovMax) * 100}%;background:${d === pr.domain ? "#ff642d" : "#8a94a6"}"></span></span><b style="width:48px;text-align:right">${v}%</b></div>`).join("")
    : '<p class="muted">Add competitors in Settings to compare.</p>';
  $("#akf").onsubmit = async (e) => {
    e.preventDefault();
    const kws = $("#ak").value.split(",").map((x) => x.trim()).filter(Boolean);
    if (!kws.length) return;
    const r = await api(`/api/projects/${pr.id}/keywords`, { method: "POST", body: { keywords: kws } });
    toast(`${r.added} keyword(s) added — checking positions…`); pollProject(pr.id); route();
  };
  const seq = navSeq;
  const show = (v) => {
    document.querySelectorAll("#rkTabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.rv === v));
    const body = $("#rkBody");
    if (v === "feat") return rankFeatures(pr, body);
    if (v === "pages") return rankPages(pr, body);
    if (v === "cann") return rankCannibal(pr, body, seq);
    return rankKeywords(pr, body);
  };
  $("#rkTabs").onclick = (e) => { const b = e.target.closest("[data-rv]"); if (b) show(b.dataset.rv); };
  show("kw");
}

const SERP_FEATURES = { ai_overview: ["✨", "AI Overview"], featured_snippet: ["❝", "Featured snippet"], local_pack: ["📍", "Map pack"], people_also_ask: ["❓", "People also ask"],
  video: ["▶", "Videos"], images: ["🖼", "Images"], top_stories: ["📰", "Top stories"], knowledge_graph: ["ℹ", "Knowledge panel"], shopping: ["🛒", "Shopping"],
  discussions_and_forums: ["💬", "Discussions & forums"], perspectives: ["👥", "Perspectives"], twitter: ["𝕏", "X posts"], jobs: ["💼", "Jobs"], events: ["📅", "Events"] };
const featLabel = (f) => (SERP_FEATURES[f] || ["•", f.replace(/_/g, " ")])[1];

function featCell(k) {
  if (!k.features) return '<span class="muted" title="SERP features are recorded on Google checks (DataForSEO)">—</span>';
  if (!k.features.length) return '<span class="muted">none</span>';
  return k.features.map((f) => { const [ic, l] = SERP_FEATURES[f] || ["•", f]; const own = (k.held || []).includes(f);
    return `<span class="feat ${own ? "own" : ""}" title="${esc(l)}${own ? " — you appear in it" : " — shown, but you're not in it"}">${ic}</span>`; }).join("");
}

function rankKeywords(pr, el) {
  const tags = pr.tags || [];
  el.innerHTML = `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px">
      <input type="text" id="rkQ" placeholder="Filter keywords…" style="width:200px">
      <select id="rkTag" style="width:auto"><option value="">All tags</option>${tags.map((t) => `<option>${esc(t)}</option>`).join("")}<option value="__none">No tag</option></select>
      ${pr.keywords.some((k) => k.features) ? `<select id="rkF" style="width:auto"><option value="">Any SERP feature</option>${Object.keys(SERP_FEATURES).map((f) => `<option value="${f}">${featLabel(f)} shown</option><option value="own:${f}">${featLabel(f)}: you're in it</option>`).join("")}</select>` : ""}
      <span style="flex:1"></span>
      <input type="text" id="rkNewTag" list="rkTagL" placeholder="Tag name" style="width:140px"><datalist id="rkTagL">${tags.map((t) => `<option>${esc(t)}</option>`).join("")}</datalist>
      <button class="btn small secondary" id="rkTagBtn">Tag shown keywords</button></div><div id="t"></div>`;
  const filtered = () => {
    const q = $("#rkQ").value.trim().toLowerCase(), t = $("#rkTag").value, f = $("#rkF")?.value || "";
    return pr.keywords.filter((k) => (!q || k.keyword.toLowerCase().includes(q))
      && (!t || (t === "__none" ? !k.tags.length : k.tags.includes(t)))
      && (!f || (f.startsWith("own:") ? (k.held || []).includes(f.slice(4)) : (k.features || []).includes(f))));
  };
  const draw = () => {
    const rows = filtered();
    $("#rkTagBtn").textContent = `Tag ${rows.length} shown keyword${rows.length === 1 ? "" : "s"}`;
    makeTable($("#t"), { csv: `${pr.domain}-rankings`, rows, pageSize: 100, empty: pr.keywords.length ? "No keywords match" : "No keywords yet", columns: [
    { key: "keyword", label: "Keyword", csv: (k) => k.keyword + (k.tags.length ? " [" + k.tags.join("; ") + "]" : ""), render: (k) => kwLink(k.keyword) + (k.tags.length ? `<div style="margin-top:3px">${k.tags.map((t) => `<span class="chip tagchip">${esc(t)} <button class="link-btn" data-untag="${k.id}" data-tag="${esc(t)}" title="Remove tag">✕</button></span>`).join(" ")}</div>` : ""), cls: "kw" },
    { key: "volume", label: "Volume", num: true, render: (k) => (k.volume != null ? fmt(k.volume) : '<span class="muted">—</span>') },
    { key: "position", label: "You", num: true, render: (k) => (k.history.length ? `<span class="pos">${k.position ?? "—"}</span>` : '<span class="muted">pending</span>') },
    ...(pr.keywords.some((k) => k.gsc) ? [{ key: "gsc", label: "Google avg. (28 days)", num: true, value: (k) => k.gsc?.position ?? null, csv: (k) => k.gsc?.position ?? "", render: (k) => (k.gsc ? `<b>${k.gsc.position}</b><div class="muted" style="font-size:11px">${num(k.gsc.impressions)} views</div>` : '<span class="muted">—</span>') }] : []),
    { key: "change", label: "Δ last check", num: true, render: (k) => (k.change ? `<span class="${k.change > 0 ? "up" : "down"}">${k.change > 0 ? "▲" : "▼"}${Math.abs(k.change)}</span>` : '<span class="muted">—</span>') },
    { key: "week_change", label: "Δ week", num: true, render: (k) => (k.week_change ? `<span class="${k.week_change > 0 ? "up" : "down"}">${k.week_change > 0 ? "▲" : "▼"}${Math.abs(k.week_change)}</span>` : '<span class="muted">—</span>') },
    ...pr.competitors.map((c, i) => ({ key: "c" + i, label: c, num: true, value: (k) => k.competitors[c] ?? null, csv: (k) => k.competitors[c] ?? "", render: (k) => `<span class="pos" style="color:${(k.competitors[c] || 99) < (k.position || 99) ? "var(--bad)" : "inherit"}">${k.competitors[c] ?? "—"}</span>` })),
    ...(pr.keywords.some((k) => k.aio != null) ? [{ key: "pack", label: "Map pack", value: (k) => (k.pack ? 4 - k.pack : 0), csv: (k) => k.pack || "",
      render: (k) => (k.pack ? `<span class="chip transactional" title="You're in Google's top-3 map results at the top of the page">📍 #${k.pack}</span>` : '<span class="muted">—</span>') }] : []),
    ...(pr.keywords.some((k) => k.aio != null) ? [{ key: "aio", label: "AI Overview", value: (k) => (k.aio_cited ? 2 : k.aio ? 1 : 0), csv: (k) => (k.aio_cited ? "cited" : k.aio ? "shown" : ""),
      render: (k) => (k.aio_cited ? '<span class="chip transactional" title="Google shows an AI Overview and cites your site">✨ cited</span>' : k.aio ? '<span class="chip warning" title="Google shows an AI Overview, but doesn\'t cite you">✨ not cited</span>' : '<span class="muted">—</span>') }] : []),
    ...(pr.keywords.some((k) => k.features) ? [{ key: "features", label: "SERP features", value: (k) => (k.held || []).length * 100 + (k.features || []).length,
      csv: (k) => (k.features || []).map((f) => featLabel(f) + ((k.held || []).includes(f) ? " (you)" : "")).join("; "), render: featCell }] : []),
    { key: "hist", label: "History", render: (k) => posSpark(k.history), csv: (k) => k.history.map((h) => h.position ?? "").join(" ") },
    { key: "url", label: "Your page", render: (k) => urlCell(k.url), cls: "url" },
    { key: "del", label: "", render: (k) => `<button class="link-btn" data-del="${k.id}" title="Stop tracking">✕</button>`, csv: () => "" }] });
  };
  ["#rkQ", "#rkTag", "#rkF"].forEach((s) => $(s) && ($(s).oninput = draw));
  const setTags = async (ids, body) => {
    try {
      await api(`/api/projects/${pr.id}/tags`, { method: "POST", body: { keyword_ids: ids, ...body } });
      const fresh = await api(`/api/projects/${pr.id}`);
      Object.assign(pr, { keywords: fresh.keywords, tags: fresh.tags });
      rankKeywords(pr, el);
    } catch (er) { toast(er.message, true); }
  };
  $("#rkTagBtn").onclick = () => {
    const t = $("#rkNewTag").value.trim(), rows = filtered();
    if (!t) return toast("Type a tag name first, e.g. “services” or “brand”.", true);
    if (rows.length) setTags(rows.map((k) => k.id), { add: [t] });
  };
  el.onclick = async (e) => {
    const u = e.target.closest("[data-untag]");
    if (u) return setTags([Number(u.dataset.untag)], { remove: [u.dataset.tag] });
    const b = e.target.closest("[data-del]");
    if (!b) return;
    await api(`/api/projects/${pr.id}/keywords/${b.dataset.del}`, { method: "DELETE" });
    route();
  };
  draw();
}

function rankFeatures(pr, el) {
  const f = pr.serp_features || [];
  if (!pr.keywords.some((k) => k.features)) {
    el.innerHTML = `<div class="empty">SERP features are recorded on real Google checks. ${STATUS.dfs ? "They appear after the next ranking check." : 'Connect <a href="#/settings">DataForSEO</a> to get them.'}</div>`;
    return;
  }
  el.innerHTML = `<p class="muted" style="margin-top:0">The extra boxes Google shows for your keywords besides the 10 blue links. Getting into one usually brings more clicks than the same position without it.</p>
    <div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px">${f.map((x) => { const [ic, l] = SERP_FEATURES[x.feature] || ["•", x.feature];
      return `<div class="card" style="margin:0;padding:14px"><div style="font-size:20px">${ic}</div><b>${esc(l)}</b>
        <div class="muted" style="font-size:12px;margin:4px 0 8px">Shown for ${x.shown} of ${pr.keywords.length} keywords</div>
        <div style="font-size:13px">You're in it for <b class="${x.held ? "up" : ""}">${x.held}</b>${x.shown - x.held ? ` · <a href="#" data-gap="${x.feature}">${x.shown - x.held} to win</a>` : ""}</div></div>`; }).join("")}</div>
    <div id="featGap" style="margin-top:14px"></div>`;
  el.onclick = (e) => {
    const a = e.target.closest("[data-gap]");
    if (!a) return;
    e.preventDefault();
    const ft = a.dataset.gap, rows = pr.keywords.filter((k) => (k.features || []).includes(ft) && !(k.held || []).includes(ft));
    $("#featGap").innerHTML = `<h3 style="margin:0 0 8px">${esc(featLabel(ft))}: shown, but you're not in it</h3><div id="fgT"></div>`;
    makeTable($("#fgT"), { csv: `${pr.domain}-${ft}-gaps`, rows, columns: [
      { key: "keyword", label: "Keyword", render: (k) => kwLink(k.keyword), cls: "kw" },
      { key: "volume", label: "Volume", num: true, render: (k) => (k.volume != null ? fmt(k.volume) : "—") },
      { key: "position", label: "You", num: true, render: (k) => k.position ?? "—" },
      { key: "url", label: "Your page", render: (k) => urlCell(k.url), cls: "url" },
      { key: "serp", label: "", render: (k) => `<a href="#/serp?q=${encodeURIComponent(k.keyword)}">See who has it →</a>`, csv: () => "" }] });
  };
}

function rankPages(pr, el) {
  el.innerHTML = `<p class="muted" style="margin-top:0">Your pages that rank for the tracked keywords. A page ranking for many keywords is a hub worth strengthening; keywords with no page here have nothing ranking yet.</p><div id="lpT"></div>`;
  makeTable($("#lpT"), { csv: `${pr.domain}-landing-pages`, rows: pr.landing_pages || [], empty: "None of your pages rank for the tracked keywords yet", columns: [
    { key: "url", label: "Page", render: (p) => urlCell(p.url), cls: "url" },
    { key: "n", label: "Keywords", num: true, value: (p) => p.keywords.length, render: (p) => `<b>${p.keywords.length}</b>` },
    { key: "top10", label: "In top 10", num: true },
    { key: "best", label: "Best position", num: true },
    { key: "volume", label: "Searches / mo", num: true, render: (p) => (p.volume ? fmt(p.volume) : "—") },
    { key: "kws", label: "Ranks for", value: (p) => p.keywords.join(", "), render: (p) => `<span style="font-size:12px">${p.keywords.slice(0, 6).map(esc).join(", ")}${p.keywords.length > 6 ? ` +${p.keywords.length - 6}` : ""}</span>` }] });
}

async function rankCannibal(pr, el, seq) {
  el.innerHTML = loading("Looking for keywords where your own pages compete…");
  let r;
  try { r = await api(`/api/projects/${pr.id}/cannibalization`); } catch (er) { if (seq === navSeq) el.innerHTML = `<div class="empty">${esc(er.message)}</div>`; return; }
  if (seq !== navSeq || !el.isConnected) return;
  const note = `<p class="muted" style="margin-top:0">When two of your pages target the same search, Google splits its trust between them and often ranks both lower. Pick one page to own the keyword, merge or redirect the other, and link to the winner.${r.gsc ? "" : ' <a href="#/settings">Connect Search Console</a> to also catch pages that share impressions.'}</p>`;
  if (!r.items.length) { el.innerHTML = note + '<div class="empty">✅ No cannibalization found in the last 30 days.</div>'; return; }
  el.innerHTML = note + r.items.map((x) => `<div class="card" style="margin:0 0 10px;padding:12px 16px"><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">${kwLink(x.keyword)}
      <span class="chip warning">${x.source === "gsc" ? "Search Console" : x.source === "both" ? "Rankings + Search Console" : `Google swapped pages ${x.swaps}×`}</span></div>
    ${x.gsc_pages ? `<div class="table-wrap"><table style="margin-top:8px"><tr><th>Page</th><th class="num">Share of impressions</th><th class="num">Clicks</th><th class="num">Avg. position</th></tr>${x.gsc_pages.map((p) => `<tr><td class="url">${urlCell(p.url)}</td><td class="num">${p.share}%</td><td class="num">${p.clicks}</td><td class="num">${p.position}</td></tr>`).join("")}</table></div>`
      : `<div class="table-wrap"><table style="margin-top:8px"><tr><th>Page Google showed</th><th class="num">Times</th><th class="num">Best position</th></tr>${x.pages.map((p) => `<tr><td class="url">${urlCell(p.url)}</td><td class="num">${p.times}</td><td class="num">${p.best ?? "—"}</td></tr>`).join("")}</table></div>`}</div>`).join("");
}

async function projectSettings(pr, el) {
  el.innerHTML = `<div class="grid g2"><div class="card"><h2>Project</h2><form id="psf" class="form-grid" style="max-width:none">
      <label>Name<input type="text" id="sn" value="${esc(pr.name)}"></label>
      <label>Keywords to track (one per line)<textarea id="skw" style="min-height:160px">${esc((pr.keywords || []).map((k) => k.keyword).join("\n"))}</textarea>
        <span class="muted" style="font-size:12px;font-weight:400">Add or delete lines, then Save. Deleting a keyword also deletes its ranking history.</span></label>
      <label>Competitors (up to 5, one per line)<textarea id="sc" style="min-height:100px">${esc(pr.competitors.join("\n"))}</textarea></label>
      <label>Check rankings as someone in<span style="display:flex;gap:6px"><select id="sraK" style="width:auto"><option value="city">City</option><option value="zip">ZIP code</option><option value="county">County</option><option value="state">State</option><option value="country" ${pr.rank_area ? "" : "selected"}>Whole country</option></select>
        <input type="text" id="sra" list="sraL" value="${esc(pr.rank_area || "")}" autocomplete="off" style="flex:1" ${pr.rank_area ? "" : 'disabled placeholder="Whole country"'}></span>
        <datalist id="sraL"></datalist>
        <span class="muted" style="font-size:12px;font-weight:400">Pick a city, county or state. Local searches like “roofer near me” differ by place, so set this to your main service area. <a href="#/localsetup">Suggest one for me</a></span></label>
      <label>Check rankings on<select id="sdv"><option value="mobile" ${pr.device === "mobile" ? "selected" : ""}>Phone</option><option value="desktop" ${pr.device === "mobile" ? "" : "selected"}>Desktop</option></select></label>
      <label>Page to audit weekly<input type="text" id="su" value="${esc(pr.site_url || "https://" + pr.domain + "/")}"></label>
      <label>Google Analytics property<select id="sga"><option value="">— none —</option></select></label>
      <label>Automatic site check (site health, Google indexing, mobile speed, Search Console traffic)<select id="she">${[[14, "Every 2 weeks"], [7, "Every week"], [30, "Every month"], [0, "Off"]].map(([v, l]) => `<option value="${v}" ${Number(pr.health_every ?? 14) === v ? "selected" : ""}>${l}</option>`).join("")}</select>
        <span class="muted" style="font-size:12px;font-weight:400">${pr.last_health ? "Last check " + ago(pr.last_health) + ". " : ""}You get one alert with every number and what changed since the last check. <a href="#" id="sheNow">Run it now</a></span></label>
      <label style="flex-direction:row;display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" id="saw" ${pr.audit_weekly ? "checked" : ""}> Re-audit the site every week and alert me if health drops</label>
      <label style="flex-direction:row;display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" id="srw" ${pr.report_weekly ? "checked" : ""}> Create a weekly report${STATUS.email ? " and email it to me" : ""}</label>
      <div><button class="btn">Save</button></div></form></div>
    <div class="card"><h2>Danger zone</h2><p class="muted">Deleting removes the project's keywords and ranking history.</p><button class="btn danger" id="delP">Delete project</button></div></div>`;
  if (STATUS.google) {
    try {
      const props = (await api("/api/ga/properties")).items;
      $("#sga").innerHTML += props.map((x) => `<option value="${esc(x.property)}" ${x.property === pr.ga_property ? "selected" : ""}>${esc(x.name)} (${esc(x.account)})</option>`).join("");
    } catch {}
  } else $("#sga").insertAdjacentHTML("afterend", `<span class="muted" style="font-size:12px">Connect Google in Settings to choose.</span>`);
  $("#sheNow").onclick = async (e) => { e.preventDefault(); try { await api(`/api/projects/${pr.id}/health-now`, { method: "POST", body: {} }); toast("Site check started. It takes 5–30 minutes; the dashboard and an alert show the results."); } catch (er) { toast(er.message, true); } };
  areaPicker($("#sraK"), $("#sra"), $("#sraL"));
  if (pr.rank_area) $("#sraK").value = /county/i.test(pr.rank_area.split(",")[0]) ? "county" : pr.rank_area.split(",").length === 2 ? "state" : "city";
  $("#psf").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const want = [...new Set($("#skw").value.split("\n").map((x) => x.trim().toLowerCase()).filter(Boolean))];
      const have = new Map((pr.keywords || []).map((k) => [k.keyword.toLowerCase(), k.id]));
      const gone = [...have.keys()].filter((k) => !want.includes(k));
      if (gone.length && !confirm(`Delete ${gone.length} keyword${gone.length > 1 ? "s" : ""} and ${gone.length > 1 ? "their" : "its"} ranking history?\n\n${gone.slice(0, 10).join("\n")}${gone.length > 10 ? "\n…" : ""}`)) return;
      for (const k of gone) await api(`/api/projects/${pr.id}/keywords/${have.get(k)}`, { method: "DELETE" });
      const add = want.filter((k) => !have.has(k));
      if (add.length) await api(`/api/projects/${pr.id}/keywords`, { method: "POST", body: { keywords: add } });
      await api(`/api/projects/${pr.id}/settings`, { method: "POST", body: { name: $("#sn").value, competitors: $("#sc").value.split(/\n|,/), site_url: $("#su").value, rank_area: $("#sraK").value === "country" ? "" : $("#sra").value, device: $("#sdv").value, health_every: Number($("#she").value),
        ga_property: $("#sga").value, audit_weekly: $("#saw").checked, report_weekly: $("#srw").checked } });
      toast("Saved. New competitors get positions on the next check."); location.hash = `#/project?id=${pr.id}`;
    } catch (err) { toast(err.message, true); }
  };
  $("#delP").onclick = async () => { if (confirm(`Delete project “${pr.name}”?`)) { await api(`/api/projects/${pr.id}`, { method: "DELETE" }); location.hash = "#/projects"; } };
}

async function projectReports(pr, el) {
  const r = await api(`/api/projects/${pr.id}/reports`);
  el.innerHTML = `<div class="card"><div class="card-head"><h2>Reports</h2><button class="btn small" id="gen">Create report now</button></div>
    <p class="muted" style="margin-top:0">${pr.report_weekly ? "A report is created every week" + (STATUS.email ? " and emailed to you." : ". Set up email in Settings to receive it by email.") : "Weekly reports are off (Settings tab)."}</p>
    ${r.items.length ? `<div class="grid" style="grid-template-columns:220px 1fr"><div>${r.items.map((x, i) => `<div class="scan-item ${i === 0 ? "active" : ""}" data-r="${i}"><b>${new Date(x.created * 1000).toLocaleDateString()}</b><div class="muted" style="font-size:12px">${ago(x.created)}</div></div>`).join("")}</div>
      <iframe id="rf" sandbox="" style="width:100%;height:600px;border:1px solid var(--line);border-radius:8px;background:#fff"></iframe></div>` : '<div class="empty">No reports yet.</div>'}</div>`;
  const show = (i) => { $("#rf").srcdoc = r.items[i].html; el.querySelectorAll("[data-r]").forEach((x) => x.classList.toggle("active", Number(x.dataset.r) === i)); };
  if (r.items.length) { show(0); el.querySelectorAll("[data-r]").forEach((x) => (x.onclick = () => show(Number(x.dataset.r)))); }
  $("#gen").onclick = async () => { $("#gen").disabled = true; try { const x = await api(`/api/projects/${pr.id}/report`, { method: "POST" }); toast(x.emailed ? "Report created and emailed." : "Report created."); projectReports(pr, el); } catch (e) { toast(e.message, true); if ($("#gen")) $("#gen").disabled = false; } };
}

// ---------- Alerts ----------
views.alerts = async () => {
  const r = await api("/api/alerts");
  view.innerHTML = `<div class="card-head"><div><h1>Alerts</h1><p class="sub" style="margin:0">Ranking drops, page changes, index losses and site-health changes.${STATUS.email ? " Important alerts are also emailed to you." : ` <a href="#/settings">Get them by email too</a>.`}</p></div>
    ${r.items.length ? `<button class="btn secondary small" id="clrA">Clear all</button>` : ""}</div>
    <div class="card section">${r.items.length ? r.items.map((a) => `<div class="list-row" style="align-items:flex-start;${a.is_read ? "" : "background:var(--blue-2);border-radius:8px;padding-left:10px"}"><span style="font-size:20px">${ALERT_ICON[a.kind] || "🔔"}</span>
      <div class="grow"><a href="${esc(a.link || "#/alerts")}"><b>${esc(a.title)}</b></a><div style="font-size:13px;white-space:pre-line;color:var(--ink-2);margin-top:2px">${esc(a.body)}</div><div class="muted" style="font-size:11px;margin-top:4px">${new Date(a.ts * 1000).toLocaleString()}</div></div></div>`).join("")
      : `<div class="empty">No alerts yet. RankScope checks your rankings ${rankEvery()} and your watched pages on schedule, and tells you here when something changes.</div>`}</div>`;
  if ($("#clrA")) $("#clrA").onclick = async () => { if (confirm("Delete all alerts?")) { await api("/api/alerts", { method: "DELETE" }); views.alerts(); refreshBell(); } };
  if (r.unread) { await api("/api/alerts/read", { method: "POST" }); refreshBell(); }
};

// ---------- Change Monitor ----------
views.monitor = async (p) => {
  if (p.id) return monitorView(Number(p.id));
  const r = await api("/api/monitors");
  view.innerHTML = `<h1>Change Monitor</h1><p class="sub">Watch your pages and your competitors' pages. You'll get an alert when the title, description, content, noindex, canonical or status changes.</p>
    <div class="grid g2" style="grid-template-columns:1.5fr 1fr"><div class="card"><h2>Watched pages</h2>${r.items.length ? r.items.map((m) => `<div class="list-row"><div class="grow"><a href="#/monitor?id=${m.id}"><b>${esc(m.label || m.url)}</b></a>
        <div class="muted" style="font-size:12px">${esc(m.url)} · every ${m.interval_h >= 168 ? "week" : m.interval_h >= 24 ? "day" : m.interval_h + " h"} · checked ${ago(m.last_check)}${m.last_error ? ' · <span class="down">unreachable</span>' : ""}</div></div>
        <div style="text-align:right"><b>${m.changes_count}</b><div class="muted" style="font-size:11px">changes${m.last_change ? " · last " + ago(m.last_change) : ""}</div></div></div>`).join("") : '<div class="empty">Nothing watched yet.</div>'}</div>
      <div class="card"><h2>Watch pages</h2><form id="mf" class="form-grid" style="max-width:none">
        <label>Page addresses (one per line)<textarea id="mu" style="min-height:120px" placeholder="https://competitor.com/pricing">${esc(p.add || "")}</textarea></label>
        <label>Label (optional)<input type="text" id="ml" placeholder="e.g. Competitor pricing page"></label>
        <label>Check every<select id="mi"><option value="6">6 hours</option><option value="12">12 hours</option><option value="24" selected>day</option><option value="168">week</option></select></label>
        <div><button class="btn">Start watching</button></div></form></div></div>`;
  $("#mf").onsubmit = async (e) => {
    e.preventDefault();
    const urls = $("#mu").value.split("\n").map((x) => x.trim()).filter(Boolean);
    if (!urls.length) return toast("Add at least one page address.", true);
    const r2 = await api("/api/monitors", { method: "POST", body: { urls, label: $("#ml").value, interval_h: Number($("#mi").value), project_id: p.project ? Number(p.project) : null } });
    toast(`Watching ${r2.ids.length} page(s). The first snapshot is taken now; changes show from the next check.`);
    location.hash = "#/monitor";
  };
};

async function monitorView(id) {
  const m = await api(`/api/monitors/${id}`);
  const s = m.snapshot || {};
  view.innerHTML = `<p><a href="#/monitor">← All watched pages</a></p>
    <div class="card-head"><div><h1>${esc(m.label || m.url)}</h1><p class="sub" style="margin:0"><a href="${esc(m.url)}" target="_blank" rel="noopener">${esc(m.url)}</a> · checked ${ago(m.last_check)}</p></div>
      <div style="display:flex;gap:8px"><button class="btn" id="mc">Check now</button><button class="btn danger" id="md">Stop watching</button></div></div>
    <div class="grid section" style="grid-template-columns:1fr 1.4fr">
      <div class="card"><h2>Current snapshot</h2>${m.last_error ? errorBox("Last check failed: " + m.last_error) : ""}<table>
        ${[["Status", s.status], ["Title", s.title], ["Meta description", s.meta_description], ["H1", s.h1], ["Canonical", s.canonical], ["Robots", s.robots || "(none)"], ["Words", s.word_count], ["Links", s.links], ["Images", s.images], ["Structured data", s.schema || "(none)"], ["Redirects to", s.final_url || "(no redirect)"]]
          .map(([k, v]) => `<tr><td style="width:130px">${k}</td><td>${esc(v ?? "—")}</td></tr>`).join("")}</table></div>
      <div class="card"><h2>Change history</h2>${m.changes.length ? m.changes.map((c) => `<div style="border-bottom:1px solid var(--line-2);padding:10px 0"><b>${new Date(c.ts * 1000).toLocaleString()}</b>
          ${c.changes.map((x) => x.field === "content" ? `<div style="margin-top:6px"><span class="chip ${x.important ? "warning" : ""}">Content</span>
              ${x.added.slice(0, 5).map((t) => `<div style="font-size:12px;background:var(--good-2);padding:3px 8px;margin-top:3px;border-radius:4px">+ ${esc(t.slice(0, 200))}</div>`).join("")}
              ${x.removed.slice(0, 5).map((t) => `<div style="font-size:12px;background:var(--bad-2);padding:3px 8px;margin-top:3px;border-radius:4px;text-decoration:line-through">− ${esc(t.slice(0, 200))}</div>`).join("")}</div>`
            : `<div style="margin-top:6px;font-size:13px"><span class="chip ${x.important ? "warning" : ""}">${esc(x.label)}</span> <span style="text-decoration:line-through;color:var(--bad)">${esc(String(x.old ?? "—").slice(0, 160))}</span> → <span style="color:var(--good)">${esc(String(x.new ?? "—").slice(0, 160))}</span></div>`).join("")}</div>`).join("")
        : '<div class="empty">No changes yet. The page is checked on schedule; changes will show here.</div>'}</div></div>`;
  $("#mc").onclick = async () => { $("#mc").disabled = true; try { const r = await api(`/api/monitors/${id}/check`, { method: "POST" }); toast(r.changes.length ? `${r.changes.length} change(s) found.` : "No changes."); monitorView(id); } catch (e) { toast(e.message, true); if ($("#mc")) $("#mc").disabled = false; } };
  $("#md").onclick = async () => { if (confirm("Stop watching this page?")) { await api(`/api/monitors/${id}`, { method: "DELETE" }); location.hash = "#/monitor"; } };
}

// ---------- Index Checker ----------
views.index = async (p) => {
  if (p.id) return indexView(Number(p.id));
  view.innerHTML = `<h1>Index Checker</h1><p class="sub">Ask Google which of your pages are in its index, and why the others aren't. Uses Google's own URL Inspection (free, 2,000 pages/day).</p><div id="out">${loading()}</div>`;
  const g = await gstatus(true);
  if (!g.connection) return needGoogle($("#out"), "your index status");
  let sites, list;
  try { [sites, list] = await Promise.all([api("/api/gsc/sites"), api("/api/index-checks")]); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  $("#out").innerHTML = `<div class="grid g2" style="grid-template-columns:1fr 1.3fr"><div class="card"><h2>New check</h2><form id="xf" class="form-grid" style="max-width:none">
      <label>Site<select id="xs">${sites.items.map((s) => `<option>${esc(s.site)}</option>`).join("")}</select></label>
      <label>How many pages<select id="xl"><option value="50">50</option><option value="200" selected>200</option><option value="500">500</option><option value="2000">2,000</option></select></label>
      <label>Specific pages (optional, one per line)<textarea id="xu" placeholder="Leave empty to check the pages in your sitemap"></textarea></label>
      <div><button class="btn">Check indexing</button></div></form></div>
    <div class="card"><h2>Previous checks</h2>${list.items.length ? list.items.map((c) => `<div class="list-row"><div class="grow"><a href="#/index?id=${c.id}"><b>${esc(c.site)}</b></a><div class="muted" style="font-size:12px">${c.status === "running" ? `checking… ${c.done}/${c.total}` : c.status === "failed" ? `<span class="down">stopped: ${esc(c.error || "")}</span>` : `${c.total} pages`} · ${ago(c.created)}</div></div></div>`).join("") : '<div class="empty">None yet.</div>'}</div></div>`;
  if (!sites.items.length) $("#xf").innerHTML = `<p class="muted">No Search Console sites on your Google account yet.</p>`;
  else $("#xf").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/index-checks", { method: "POST", body: { site: $("#xs").value, limit: Number($("#xl").value), urls: $("#xu").value.split("\n") } });
      location.hash = `#/index?id=${r.id}`;
    } catch (err) { toast(err.message, true); }
  };
};

async function indexView(id, filter = "all") {
  const c = await api(`/api/index-checks/${id}`);
  const res = c.results;
  const ok = res.filter((r) => r.verdict === "PASS").length;
  const groups = {};
  res.filter((r) => r.verdict !== "PASS").forEach((r) => (groups[r.coverage || r.verdict] = (groups[r.coverage || r.verdict] || 0) + 1));
  view.innerHTML = `<p><a href="#/index">← Index Checker</a></p><h1>${esc(c.site)}</h1>
    ${c.status === "running" ? `<div class="card section"><b>Asking Google…</b> ${c.done} of ${c.total} pages<div class="progress"><span style="width:${(c.done / c.total) * 100}%"></span></div></div>` : ""}
    ${c.status === "failed" ? errorBox("Stopped: " + c.error) : ""}
    <div class="kpis section">${kpi("Indexed", `${ok} / ${res.length}`, `${res.length ? Math.round((ok / res.length) * 100) : 0}% of checked pages`, true)}${kpi("Not indexed", res.length - ok)}
      ${kpi("Canonical mismatch", res.filter((r) => r.google_canonical && r.user_canonical && r.google_canonical !== r.user_canonical).length, "Google picked a different URL")}</div>
    ${Object.keys(groups).length ? `<div class="card" style="margin-bottom:16px"><h2>Why pages aren't indexed</h2>${Object.entries(groups).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<div class="list-row"><div class="grow"><b>${esc(k)}</b><div class="muted" style="font-size:12px">${INDEX_HELP[k] || ""}</div></div><b>${v}</b></div>`).join("")}</div>` : ""}
    <div class="card"><div class="tabs">${[["all", "All"], ["no", "Not indexed"], ["yes", "Indexed"]].map(([k, l]) => `<button class="tab ${k === filter ? "active" : ""}" data-f="${k}">${l}</button>`).join("")}</div><div id="t"></div></div>`;
  const rows = res.filter((r) => filter === "all" || (filter === "yes" ? r.verdict === "PASS" : r.verdict !== "PASS"));
  makeTable($("#t"), { csv: `index-${c.site}`, rows, columns: [
    { key: "url", label: "Page", render: (r) => urlCell(r.url), cls: "url" },
    { key: "verdict", label: "Status", render: (r) => (r.verdict === "PASS" ? '<span class="chip transactional">Indexed</span>' : r.verdict === "ERROR" ? '<span class="chip error">Error</span>' : '<span class="chip warning">Not indexed</span>') },
    { key: "coverage", label: "Google says" }, { key: "last_crawl", label: "Last crawled" },
    { key: "crawled_as", label: "Crawler", render: (r) => esc((r.crawled_as || "").toLowerCase()) },
    { key: "link", label: "", render: (r) => (r.link ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">Open in Google ↗</a>` : ""), csv: (r) => r.link || "" }] });
  view.querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => indexView(id, b.dataset.f)));
  if (c.status === "running") { clearTimeout(pollTimer); pollTimer = setTimeout(() => hashParams().id == id && location.hash.startsWith("#/index") && indexView(id, filter), 2500); }
}
const INDEX_HELP = {
  "Crawled - currently not indexed": "Google saw the page but chose not to index it — usually thin or duplicate content. Improve and expand it.",
  "Discovered - currently not indexed": "Google knows the page exists but hasn't crawled it yet. Add internal links to it.",
  "Excluded by ‘noindex’ tag": "The page tells Google not to index it. Remove the noindex if that's a mistake.",
  "Page with redirect": "This address redirects elsewhere — normal for old URLs; remove it from your sitemap.",
  "Not found (404)": "The page doesn't exist. Fix links pointing to it or redirect it.",
  "Duplicate without user-selected canonical": "Google sees it as a copy of another page. Add a canonical tag.",
  "Alternate page with proper canonical tag": "A copy pointing to the main version — usually fine.",
  "Blocked by robots.txt": "robots.txt stops Google from crawling it.",
  "URL is unknown to Google": "Google has never seen it. Add it to your sitemap and link to it.",
};

// ---------- Page Speed ----------
views.speed = async (p) => {
  const strategy = p.s || "mobile";
  view.innerHTML = `<h1>Page Speed</h1><p class="sub">Google's Core Web Vitals and Lighthouse scores, with what to fix. Free, from Google PageSpeed Insights.</p>
    <form class="searchbar" id="spf"><input type="text" id="spu" placeholder="https://example.com/" value="${esc(p.url || "")}">
      <select id="sps"><option value="mobile" ${strategy === "mobile" ? "selected" : ""}>Mobile</option><option value="desktop" ${strategy === "desktop" ? "selected" : ""}>Desktop</option></select><button class="btn">Test</button></form><div id="out"></div>`;
  $("#spf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/speed?${qs({ url: $("#spu").value.trim(), s: $("#sps").value })}`; };
  if (!p.url) return emptyState("Enter a page address to test.");
  $("#out").innerHTML = loading("Google is loading the page and measuring it… (20–40 seconds)");
  let r;
  try { r = await api(`/api/pagespeed?${qs({ url: p.url, strategy })}`); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const cat = { FAST: ["Good", "var(--good)"], AVERAGE: ["Needs improvement", "var(--warn)"], SLOW: ["Poor", "var(--bad)"] };
  $("#out").innerHTML = `<div class="card"><div style="display:flex;justify-content:space-around;flex-wrap:wrap;gap:16px">${gauge(r.scores.performance, "Performance")}${gauge(r.scores.seo, "SEO")}${gauge(r.scores.accessibility, "Accessibility")}${gauge(r.scores["best-practices"], "Best practices")}</div></div>
    <div class="grid g2 section"><div class="card"><h2>Real-user data (Core Web Vitals)</h2>${r.field.length ? `<p style="margin-top:0">Overall: <b style="color:${(cat[r.field_overall] || [])[1] || "inherit"}">${(cat[r.field_overall] || ["—"])[0]}</b></p>
        ${r.field.map((f) => `<div class="list-row"><div class="grow"><b>${esc(f.label)}</b></div><b>${esc(f.value)}</b><span style="color:${(cat[f.category] || [])[1]};width:150px;text-align:right">${(cat[f.category] || [f.category])[0]}</span></div>`).join("")}`
        : '<p class="muted">Not enough real visitors in Chrome\'s data for this page yet — use the lab numbers.</p>'}</div>
      <div class="card"><h2>Lab measurements</h2>${r.lab.map((m) => `<div class="list-row"><span class="check-icon ${m.score >= .9 ? "pass" : m.score >= .5 ? "warn" : "fail"}">${m.score >= .9 ? "✓" : "!"}</span><div class="grow">${esc(m.label)}</div><b>${esc(m.value)}</b></div>`).join("")}</div></div>
    <div class="grid g2 section"><div class="card"><h2>What to fix first</h2>${r.opportunities.length ? r.opportunities.map((o) => `<div class="check-row"><span class="check-icon warn">!</span><div><b>${esc(o.title)}</b>${o.savings ? ` <span class="chip">saves ~${(o.savings / 1000).toFixed(1)} s</span>` : ""}<div class="d">${esc(o.description)}</div></div></div>`).join("") : '<p class="muted">No big opportunities — nice.</p>'}</div>
      <div class="card"><h2>SEO checks that failed</h2>${r.seo_fails.length ? r.seo_fails.map((t) => `<div class="check-row"><span class="check-icon fail">✕</span><div>${esc(t)}</div></div>`).join("") : '<p class="muted">All Lighthouse SEO checks passed.</p>'}
        <h2 style="margin-top:16px">History</h2><div class="chart-box" style="height:160px"><canvas id="sh"></canvas></div></div></div>`;
  const h = (await api(`/api/pagespeed/history?${qs({ url: p.url })}`)).items.filter((x) => x.strategy === strategy);
  destroyCharts();
  charts.push(new Chart($("#sh"), { type: "line", data: { labels: h.map((x) => new Date(x.created * 1000).toLocaleDateString()), datasets: [{ data: h.map((x) => x.scores.performance), borderColor: "#2f6fec", tension: .3 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { min: 0, max: 100 }, x: { grid: { display: false } } } } }));
};

// ---------- Content Editor ----------
views.content = async (p) => {
  if (p.id) return contentEditor(Number(p.id));
  const r = await api("/api/content/docs");
  view.innerHTML = `<h1>Content Editor</h1><p class="sub">Write content that can compete: RankScope reads the pages ranking on page 1 for your keyword and scores your text against them as you type.</p>
    <div class="grid g2" style="grid-template-columns:1fr 1.3fr"><div class="card"><h2>New document</h2><form id="cf2" class="form-grid" style="max-width:none">
      <label>Target keyword<input type="text" id="ck" placeholder="e.g. how to store coffee beans" value="${esc(p.q || "")}" required></label>
      <label>Start from an existing page (optional)<input type="text" id="cu" placeholder="https://yoursite.com/page-to-improve"></label>
      <div><button class="btn" id="cgo">Analyse top pages &amp; open editor</button></div>
      <p class="muted" style="font-size:12px;margin:0">Country: ${esc($("#locSelect").selectedOptions[0]?.text || "")}. Takes about 20–30 seconds.</p></form></div>
    <div class="card"><h2>Your documents</h2>${r.items.length ? r.items.map((d) => `<div class="list-row"><div class="score-dot" style="background:${scoreColor(d.score)}">${d.score ?? "—"}</div><div class="grow"><a href="#/content?id=${d.id}"><b>${esc(d.title || d.keyword)}</b></a><div class="muted" style="font-size:12px">“${esc(d.keyword)}” · edited ${ago(d.updated)}</div></div><button class="link-btn" data-del="${d.id}">Delete</button></div>`).join("") : '<div class="empty">No documents yet.</div>'}</div></div>`;
  view.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => { if (confirm("Delete this document?")) { await api(`/api/content/docs/${b.dataset.del}`, { method: "DELETE" }); views.content({}); } }));
  $("#cf2").onsubmit = async (e) => {
    e.preventDefault();
    const keyword = $("#ck").value.trim();
    $("#cgo").disabled = true; $("#cgo").textContent = "Reading the top-ranking pages…";
    try {
      const [brief, imp] = await Promise.all([
        api("/api/content/brief", { method: "POST", body: { keyword, ...loc() } }),
        $("#cu").value.trim() ? api("/api/content/import", { method: "POST", body: { url: $("#cu").value.trim() } }) : Promise.resolve(null)]);
      const d = await api("/api/content/docs", { method: "POST", body: { keyword, brief, location: loc().location, title: imp?.title || "", html: imp?.html || `<h1>${esc(keyword.charAt(0).toUpperCase() + keyword.slice(1))}</h1><p></p>` } });
      location.hash = `#/content?id=${d.id}`;
    } catch (err) { toast(err.message, true); $("#cgo").disabled = false; $("#cgo").textContent = "Analyse top pages & open editor"; }
  };
};

function scoreContent(brief, title, ed) {
  const text = ed.innerText || "";
  const lower = text.toLowerCase();
  const words = (text.match(/\S+/g) || []).length;
  const kw = brief.keyword.toLowerCase();
  const h1 = [...ed.querySelectorAll("h1")].map((x) => x.innerText.toLowerCase()).join(" ");
  const heads = ed.querySelectorAll("h2,h3").length;
  const first = lower.split(/\s+/).slice(0, 120).join(" ");
  const kwWords = kw.split(/\s+/).filter((w) => w.length > 2);
  const has = (s) => s.includes(kw) || (kwWords.length && kwWords.every((w) => s.includes(w)));
  const count = (term) => { const re = new RegExp(`(^|[^\\p{L}])${term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?=$|[^\\p{L}])`, "giu"); return (lower.match(re) || []).length; };
  let tw = 0, ts = 0;
  const terms = brief.terms.map((t) => {
    const n = count(t.term);
    const st = n === 0 ? "missing" : n < t.min ? "low" : n > t.max * 1.6 + 1 ? "over" : "good";
    tw += t.weight; ts += t.weight * { missing: 0, low: 0.55, good: 1, over: 0.75 }[st];
    return { ...t, n, st };
  });
  const checks = [
    ["Keyword in title", has(title.toLowerCase())], ["Keyword in H1", has(h1)], ["Keyword in the first paragraph", has(first)],
    [`At least ${brief.words.min} words`, words >= brief.words.min], [`${brief.headings_target}+ subheadings (H2/H3)`, heads >= brief.headings_target],
    ["Title 30–60 characters", title.length >= 30 && title.length <= 60]];
  const wordS = Math.min(1, words / Math.max(1, brief.words.target));
  const headS = Math.min(1, heads / Math.max(1, brief.headings_target));
  const checkS = checks.filter((c) => c[1]).length / checks.length;
  const score = Math.round(100 * (0.4 * (tw ? ts / tw : 0) + 0.25 * wordS + 0.15 * headS + 0.2 * checkS));
  return { score, words, heads, terms, checks };
}

async function contentEditor(id) {
  const d = await api(`/api/content/docs/${id}`);
  const b = d.brief;
  view.innerHTML = `<p><a href="#/content">← All documents</a></p>
    <div class="grid" style="grid-template-columns:minmax(0,1fr) 360px;align-items:start">
      <div class="card"><input type="text" id="ctitle" value="${esc(d.title)}" placeholder="SEO title (shown in Google)" style="width:100%;font-size:16px;font-weight:600;margin-bottom:10px">
        <div class="filters" id="tb">${[["h1", "H1"], ["h2", "H2"], ["h3", "H3"], ["p", "¶"]].map(([t, l]) => `<button type="button" class="btn secondary small" data-b="${t}">${l}</button>`).join("")}
          <button type="button" class="btn secondary small" data-c="bold"><b>B</b></button><button type="button" class="btn secondary small" data-c="insertUnorderedList">• List</button>
          <span class="ai-tools" id="aitb"></span><span class="spacer" style="flex:1"></span><span class="muted" id="saved" style="font-size:12px"></span><button type="button" class="btn secondary small" id="cpy">Copy HTML</button></div>
        <div id="ed" contenteditable="true" class="editor">${sanitizeHtml(d.html)}</div></div>
      <div style="position:sticky;top:70px"><div class="card"><div style="display:flex;align-items:center;gap:14px"><div id="sg"></div><div><b>“${esc(b.keyword)}”</b><div class="muted" style="font-size:12px" id="sw"></div></div></div>
        <div id="sch" style="margin-top:10px"></div></div>
        <div class="card section" style="padding:12px"><div class="tabs" style="margin-bottom:8px">${[["terms", "Terms"], ["heads", "Headings"], ["qs", "Questions"], ["comp", "Top pages"]].map(([k, l], i) => `<button class="tab ${i ? "" : "active"}" data-t="${k}">${l}</button>`).join("")}</div>
          <div id="side" style="max-height:52vh;overflow:auto"></div></div></div></div>`;
  const ed = $("#ed");
  let lastScore = d.score, dirty = false, side = "terms", sc;
  const render = () => {
    if (!ed.isConnected) return;  // left the page before the delayed re-score ran
    sc = scoreContent(b, $("#ctitle").value, ed);
    $("#sg").innerHTML = gauge(sc.score, "Content score", 96);
    $("#sw").innerHTML = `${num(sc.words)} words (aim ${num(b.words.min)}–${num(b.words.max)}) · ${sc.heads} headings`;
    $("#sch").innerHTML = sc.checks.map(([t, ok]) => `<div style="font-size:12px;padding:2px 0">${ok ? '<span class="up">✓</span>' : '<span class="down">✕</span>'} ${esc(t)}</div>`).join("");
    drawSide();
  };
  const drawSide = () => {
    const el = $("#side");
    if (side === "terms") el.innerHTML = `<p class="muted" style="font-size:12px;margin:0 0 8px">Words and phrases the top pages use. Aim for the range shown.</p>` + sc.terms.map((t) => `<div class="term ${t.st}" title="Used by ${t.pages} of ${b.pages.length} top pages">${esc(t.term)} <span>${t.n}/${t.min === t.max ? t.min : t.min + "–" + t.max}</span></div>`).join("");
    if (side === "heads") el.innerHTML = `<p class="muted" style="font-size:12px;margin:0 0 8px">Click to add a heading the top pages use.</p>` + b.headings.map((h, i) => `<div class="list-row" style="padding:6px 2px;cursor:pointer" data-h="${i}"><span class="chip">${h.level}</span><div class="grow" style="font-size:13px">${esc(h.text)}</div></div>`).join("");
    if (side === "qs") el.innerHTML = `<p class="muted" style="font-size:12px;margin:0 0 8px">Real questions people search. Answering them helps you rank and show in “People also ask”.</p>` + (b.questions.length ? b.questions.map((q, i) => `<div class="list-row" style="padding:6px 2px;cursor:pointer" data-q="${i}"><div class="grow" style="font-size:13px">${esc(q)}</div><span class="muted">+ H2</span></div>`).join("") : '<p class="muted">No questions found.</p>');
    if (side === "comp") el.innerHTML = b.pages.map((x) => `<div class="list-row" style="padding:8px 2px"><div class="grow" style="min-width:0"><a href="${esc(x.url)}" target="_blank" rel="noopener" style="font-size:13px">${esc(x.title || x.url)}</a><div class="muted" style="font-size:11px">${num(x.words)} words · ${x.headings} headings · ${x.images} images</div></div></div>`).join("");
    el.querySelectorAll("[data-h]").forEach((x) => (x.onclick = () => insertBlock(b.headings[Number(x.dataset.h)].level, b.headings[Number(x.dataset.h)].text)));
    el.querySelectorAll("[data-q]").forEach((x) => (x.onclick = () => insertBlock("h2", b.questions[Number(x.dataset.q)])));
  };
  const insertBlock = (tag, text) => { ed.insertAdjacentHTML("beforeend", `<${tag}>${esc(text.charAt(0).toUpperCase() + text.slice(1))}</${tag}><p><br></p>`); changed(); };
  const changed = () => { dirty = true; $("#saved").textContent = "Editing…"; clearTimeout(ed._r); ed._r = setTimeout(render, 250); };
  ed.addEventListener("input", changed);
  $("#ctitle").addEventListener("input", changed);
  view.querySelectorAll("[data-t]").forEach((x) => (x.onclick = () => { view.querySelectorAll("[data-t]").forEach((y) => y.classList.toggle("active", y === x)); side = x.dataset.t; drawSide(); }));
  $("#tb").querySelectorAll("[data-b]").forEach((x) => (x.onclick = () => { ed.focus(); document.execCommand("formatBlock", false, x.dataset.b); changed(); }));
  $("#tb").querySelectorAll("[data-c]").forEach((x) => (x.onclick = () => { ed.focus(); document.execCommand(x.dataset.c); changed(); }));
  $("#cpy").onclick = () => copyText(`<title>${$("#ctitle").value}</title>\n` + ed.innerHTML);
  render();
  aiEditorTools(b, ed, changed, $("#ctitle"), () => sc);
  clearInterval(pollTimer);
  const docBody = () => JSON.stringify({ title: $("#ctitle").value, html: ed.innerHTML, score: sc.score });
  pollTimer = setInterval(async () => {
    if (!location.hash.startsWith(`#/content?id=${id}`)) return clearInterval(pollTimer);
    if (!dirty) return;
    dirty = false;
    try { await api(`/api/content/docs/${id}`, { method: "POST", body: docBody() }); $("#saved").textContent = "Saved"; }
    catch (e) { if (e.message !== "__stale__") { dirty = true; $("#saved").textContent = "Not saved yet — retrying…"; } }
  }, 2500);
  // Leaving the page or closing the tab: send the last few seconds of typing right away.
  leaveHook = (closing) => {
    if (!dirty) return true;
    dirty = false;
    const body = docBody();
    const big = body.length > 60000;  // browsers only let small requests outlive a closing tab
    if (closing && big) { dirty = true; return false; }  // ask the browser to warn before closing
    fetch(`/api/content/docs/${id}`, { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: !big })
      .then((r) => { if (!r.ok) throw 0; }).catch(() => toast("Your last edits couldn't be saved. Open the document again to check it.", true));
    return true;
  };
}

// ---------- Settings additions: email + PageSpeed key ----------
async function extraSettingsCards(container) {
  const e = await api("/api/email");
  const div = document.createElement("div");
  div.className = "grid g2 section";
  div.innerHTML = `<div class="card setup"><h2>📧 Email alerts &amp; reports ${e.enabled ? '<span class="chip transactional">On</span>' : ""}</h2>
      <p class="muted" style="margin-top:0;font-size:13px">Free with your own Gmail. RankScope sends from your account to you.</p>
      <ol style="padding-left:18px;margin:0 0 10px;font-size:13px"><li>Turn on 2-Step Verification for your Google account (if it isn't already).</li>
        <li>Open <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">myaccount.google.com/apppasswords</a>, name it “RankScope”, click <b>Create</b>, and copy the 16-letter password.</li><li>Fill in below and press <b>Send test email</b>.</li></ol>
      <form id="emf" class="form-grid"><label>Your Gmail address<input type="text" id="emu" value="${esc(e.user)}" placeholder="you@gmail.com"></label>
        <label>App password<input type="password" id="emp" placeholder="${e.has_password ? "•••••••• (saved)" : "16 letters"}" autocomplete="new-password"></label>
        <label>Send to (optional)<input type="text" id="emt" value="${esc(e.to)}" placeholder="same address"></label>
        <label style="flex-direction:row;display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" id="ema" ${e.alerts ? "checked" : ""}> Email me important alerts and weekly reports</label>
        <div style="display:flex;gap:8px"><button class="btn">Save</button><button type="button" class="btn secondary" id="emtest">Send test email</button></div></form></div>
    <div class="card setup"><h2>⚡ Page Speed (optional key)</h2><p class="muted" style="margin-top:0;font-size:13px">Page Speed works without a key. If Google says its shared quota is busy, add your own free key for 25,000 tests a day:</p>
      <ol style="padding-left:18px;margin:0 0 10px;font-size:13px"><li>Enable <a href="https://console.cloud.google.com/apis/library/pagespeedonline.googleapis.com" target="_blank" rel="noopener">PageSpeed Insights API</a> in your Google Cloud project (no billing needed).</li>
        <li><a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener">Create credentials → API key</a>, restrict it to PageSpeed Insights API, copy it.</li></ol>
      <form id="gkf" class="form-grid"><label>Google API key<input type="password" id="gki" placeholder="AIza…" autocomplete="off"></label><div><button class="btn secondary">Save</button></div></form></div>`;
  container.after(div);
  $("#emf").onsubmit = async (ev) => {
    ev.preventDefault();
    const body = { user: $("#emu").value, to: $("#emt").value, alerts: $("#ema").checked };
    if ($("#emp").value) body.password = $("#emp").value;
    try { await api("/api/email", { method: "POST", body }); toast("Saved."); } catch (err) { toast(err.message, true); }
  };
  $("#emtest").onclick = async () => {
    const body = { user: $("#emu").value, to: $("#emt").value, alerts: $("#ema").checked };
    if ($("#emp").value) body.password = $("#emp").value;
    try { await api("/api/email", { method: "POST", body }); await api("/api/email/test", { method: "POST" }); toast("Test email sent — check your inbox."); STATUS.email = true; }
    catch (err) { toast(err.message, true); }
  };
  $("#gkf").onsubmit = async (ev) => { ev.preventDefault(); await api("/api/admin/settings", { method: "POST", body: { google_api_key: $("#gki").value } }); toast("Saved."); };
}

// ---------- router / boot ----------
async function route() {
  if (leaveHook) { try { leaveHook(false); } catch {} leaveHook = null; }
  navSeq++;
  clearInterval(pollTimer); clearTimeout(pollTimer);
  document.body.classList.remove("nav-open");
  const name = (location.hash.match(/^#\/(\w+)/) || [, "home"])[1];
  if (name === "tracking" && !hashParams().id) { location.replace("#/projects"); return; }
  const hp = hashParams();
  refreshBell();
  const navName = name === "project" ? "projects" : name;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === navName &&
    (name !== "local" || (a.dataset.tab || "") === (hp.id ? (hp.tab || "map") : (hp.tab || "")))));
  if (leafletMap) { leafletMap.remove(); leafletMap = null; }
  destroyCharts();
  const mine = navSeq;
  try { await (views[name] || views.home)(hashParams()); } catch (e) { if (mine === navSeq && e.message !== "Please log in" && e.message !== "__stale__") view.innerHTML = errorBox(e); }
  window.scrollTo(0, 0);
}

function showApp(show) {
  ["sidebar", "main"].forEach((id) => $("#" + id).classList.toggle("hidden", !show));
  $("#authScreen").classList.toggle("hidden", show);
}

async function showAuth(mode) {
  showApp(false);
  if (/^#\/invite/.test(location.hash)) return showInvite();
  let st = { signup_open: false, first_user: false };
  try { st = await (await fetch("/api/auth/state")).json(); } catch {}
  if (st.user) return start();
  if (st.first_user && mode === "restore") return showRestore(st);
  mode = mode || (st.first_user ? "signup" : "login");
  const signup = mode === "signup";
  const el = $("#authScreen");
  el.innerHTML = `<div class="auth-card"><div class="brand"><span class="logo">◎</span> RankScope</div>
    <p class="muted" style="margin:0">${st.first_user ? "Create the owner account to get started." : signup ? "Create your account" : "Log in to your account"}</p>
    <form id="authForm">
      ${signup ? `<input type="text" id="aName" placeholder="Your name" autocomplete="name">` : ""}
      <input type="email" id="aEmail" placeholder="Email" autocomplete="${signup ? "email" : "username"}" required>
      <input type="password" id="aPw" placeholder="Password${signup ? " (8+ characters)" : ""}" autocomplete="${signup ? "new-password" : "current-password"}" required>
      ${st.setup_locked ? `<input type="password" id="aCode" placeholder="Setup code (from your server settings)" autocomplete="off" required>` : ""}
      <div id="aErr" class="error-box hidden" style="margin:0"></div>
      <button class="btn">${signup ? "Create account" : "Log in"}</button>
    </form>
    ${st.first_user ? `<div class="auth-switch">Moving from your computer? <a href="#" data-m="restore">Restore a backup instead</a></div>`
      : `<div class="auth-switch">${signup ? `Have an account? <a href="#" data-m="login">Log in</a>` : st.signup_open ? `New here? <a href="#" data-m="signup">Create an account</a>` : "Need an account? Ask the account owner for an invite link."}</div>`}
  </div>`;
  el.querySelectorAll("[data-m]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); showAuth(a.dataset.m); }));
  $("#aEmail").focus();
  $("#authForm").onsubmit = async (e) => {
    e.preventDefault();
    const body = { email: $("#aEmail").value, password: $("#aPw").value };
    if (signup) body.name = $("#aName").value;
    if ($("#aCode")) body.setup_code = $("#aCode").value;
    try {
      await api(`/api/auth/${signup ? "signup" : "login"}`, { method: "POST", body });
      start();
    } catch (err) { $("#aErr").textContent = err.message; $("#aErr").classList.remove("hidden"); }
  };
}

function showRestore(st) {
  const el = $("#authScreen");
  el.innerHTML = `<div class="auth-card"><div class="brand"><span class="logo">◎</span> RankScope</div>
    <p class="muted" style="margin:0">Bring everything over from the RankScope on your computer: projects, history, settings and accounts.</p>
    <ol style="font-size:13px;padding-left:18px;margin:14px 0 0;color:var(--ink-2)"><li>On your computer open RankScope → <b>Settings → Team</b> → <b>Download backup</b>, and copy the <b>secret key</b> shown under it.</li><li>Choose that file here and paste the key.</li></ol>
    <form id="rsForm">
      <input type="file" id="rsFile" accept=".db,application/octet-stream" required>
      <input type="password" id="rsKey" placeholder="Secret key (from Settings → Team → Backup)" autocomplete="off">
      ${st.setup_locked ? `<input type="password" id="rsCode" placeholder="Setup code (from your server settings)" autocomplete="off" required>` : ""}
      <div id="aErr" class="error-box hidden" style="margin:0"></div>
      <button class="btn" id="rsBtn">Restore</button>
    </form>
    <div class="auth-switch"><a href="#" id="rsBack">← Create a new account instead</a></div></div>`;
  $("#rsBack").onclick = (e) => { e.preventDefault(); showAuth("signup"); };
  $("#rsForm").onsubmit = async (e) => {
    e.preventDefault();
    const f = $("#rsFile").files[0];
    if (!f) return;
    $("#rsBtn").disabled = true; $("#rsBtn").textContent = "Uploading…";
    try {
      const r = await fetch("/api/admin/restore", { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream", "X-Setup-Code": $("#rsCode") ? $("#rsCode").value : "", "X-Secret-Key": $("#rsKey").value.trim() } });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `Restore failed (${r.status})`);
      el.querySelector(".auth-card").insertAdjacentHTML("beforeend", `<div class="ok-box" style="margin-top:12px">✓ Restored. Log in with the same email and password you use on your computer.</div>`);
      setTimeout(() => showAuth("login"), 2200);
    } catch (err) { $("#aErr").textContent = err.message; $("#aErr").classList.remove("hidden"); $("#rsBtn").disabled = false; $("#rsBtn").textContent = "Restore"; }
  };
}

async function showInvite() {
  showApp(false);
  const t = new URLSearchParams(location.hash.split("?")[1] || "").get("t") || "";
  const el = $("#authScreen");
  let inv;
  try { inv = await api(`/api/invite/${encodeURIComponent(t)}`); }
  catch (err) {
    el.innerHTML = `<div class="auth-card"><div class="brand"><span class="logo">◎</span> RankScope</div><div class="error-box">${esc(err.message)}</div>
      <div class="auth-switch"><a href="#/" id="ivLogin">Go to log in</a></div></div>`;
    $("#ivLogin").onclick = () => { location.hash = "#/"; showAuth("login"); };
    return;
  }
  el.innerHTML = `<div class="auth-card"><div class="brand"><span class="logo">◎</span> RankScope</div>
    <p class="muted" style="margin:0"><b>${esc(inv.team)}</b> invited you to their RankScope. Create your login:</p>
    <form id="ivForm">
      <input type="text" id="ivName" placeholder="Your name" autocomplete="name">
      <input type="email" id="ivEmail" placeholder="Email" autocomplete="email" value="${esc(inv.email)}" ${inv.email ? "readonly" : ""} required>
      <input type="password" id="ivPw" placeholder="Choose a password (8+ characters)" autocomplete="new-password" required>
      <div id="aErr" class="error-box hidden" style="margin:0"></div>
      <button class="btn">Join</button>
    </form></div>`;
  $("#ivForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api(`/api/invite/${encodeURIComponent(t)}`, { method: "POST", body: { name: $("#ivName").value, email: $("#ivEmail").value, password: $("#ivPw").value } });
      location.hash = "#/home"; start();
    } catch (err) { $("#aErr").textContent = err.message; $("#aErr").classList.remove("hidden"); }
  };
}

let wired = false;
async function start() {
  if (/^#\/invite/.test(location.hash)) return showInvite();
  try { STATUS = await api("/api/status"); } catch (e) { if (e.message !== "Please log in") document.body.innerHTML = errorBox("Can't reach the RankScope server: " + e.message); return; }
  showApp(true);
  const u = STATUS.user;
  $("#userName").textContent = u.name || u.email;
  $("#avatar").textContent = (u.name || u.email)[0].toUpperCase();
  $("#providerPill").textContent = STATUS.google ? "Google connected" : "Connect Google";
  $("#printDate").textContent = new Date().toLocaleString();
  const sel = $("#locSelect");
  sel.innerHTML = STATUS.locations.map((l) => `<option value="${l.code}">${esc(l.name)}</option>`).join("");
  sel.value = store.get("loc", STATUS.default_location);
  if (!sel.value) sel.value = STATUS.default_location;

  if (!wired) {
    wired = true;
    sel.onchange = () => { store.set("loc", Number(sel.value)); route(); };
    $("#menuBtn").onclick = (e) => { e.stopPropagation(); document.body.classList.toggle("nav-open"); };
    // tap outside the open menu (on the backdrop) or press Escape to close it
    document.addEventListener("click", (e) => { if (document.body.classList.contains("nav-open") && !e.target.closest(".sidebar")) document.body.classList.remove("nav-open"); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") document.body.classList.remove("nav-open"); });
    $("#printBtn").onclick = () => window.print();
    $("#logoutBtn").onclick = async () => { await api("/api/auth/logout", { method: "POST" }); STATUS = null; showAuth("login"); };
    window.addEventListener("hashchange", () => STATUS && route());
  }
  route();
}
// Wait until every script has run: pages are defined in several files, and a fast server used to open Home instead
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
if ("serviceWorker" in navigator) window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));

// The top search bar (domain / URL / keyword) lives in explorer.js.
