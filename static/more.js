// ---------- Competitor traffic estimates, AI visibility, keyword data settings, listing sync ----------
"use strict";

// ===== Competitor keywords & traffic =====
views.estimate = async (p) => {
  if (p.id) return estimateView(Number(p.id));
  const r = await api("/api/estimates");
  view.innerHTML = `<h1>Competitor Traffic &amp; Keywords</h1><p class="sub">Estimate any site's Google keywords and organic traffic: RankScope checks where it ranks for hundreds of relevant searches, then multiplies by Google's search volumes.</p>
    <form class="searchbar" id="ef"><input type="text" id="ed" placeholder="Competitor domain, e.g. competitor.co.il" value="${esc(p.d || "")}"><select id="en"><option value="60">60 keywords (≈2 min)</option><option value="120">120 keywords (≈4 min)</option><option value="200">200 keywords (≈7 min)</option></select><button class="btn">Estimate</button></form>
    <div class="card section"><h2>Recent estimates</h2><div id="el"></div></div>`;
  $("#ef").onsubmit = async (e) => {
    e.preventDefault();
    try { const x = await api("/api/estimates", { method: "POST", body: { domain: $("#ed").value.trim(), max_keywords: Number($("#en").value), ...loc() } }); location.hash = `#/estimate?id=${x.id}`; }
    catch (err) { toast(err.message, true); }
  };
  makeTable($("#el"), { csv: "estimates", rows: r.items, empty: "No estimates yet.", columns: [
    { key: "domain", label: "Domain", render: (x) => `<a href="#/estimate?id=${x.id}"><b>${esc(x.domain)}</b></a>` },
    { key: "status", label: "Status", render: (x) => (x.status === "running" ? `Running ${x.progress || 0}%` : x.status === "error" ? '<span class="down">Failed</span>' : "Done") },
    { key: "traffic", label: "Est. traffic / mo", num: true, render: (x) => (x.traffic != null ? fmt(x.traffic) : "—") },
    { key: "keywords", label: "Keywords found", num: true }, { key: "top10", label: "In top 10", num: true },
    { key: "authority", label: "Authority", num: true, render: (x) => x.authority ?? "—" },
    { key: "created", label: "Date", render: (x) => ago(x.created) }] });
};

async function estimateView(id) {
  const r = await api(`/api/estimates/${id}`);
  const d = r.data;
  if (r.status === "running") {
    view.innerHTML = `<p><a href="#/estimate">← All estimates</a></p><h1>${esc(r.domain)}</h1><div class="card"><p>Checking live Google-style rankings for relevant keywords… <b>${d.progress || 0}%</b> (${d.checked || 0}/${d.total || "?"} keywords, found on ${d.found || 0}).</p><div class="progress"><span style="width:${d.progress || 0}%"></span></div><p class="muted" style="font-size:12px">You can leave this page — it keeps running.</p></div>`;
    pollTimer = setTimeout(() => location.hash.startsWith(`#/estimate?id=${id}`) && estimateView(id), 4000);
    return;
  }
  if (r.status === "error") { view.innerHTML = `<p><a href="#/estimate">← All estimates</a></p>${errorBox(d.error)}`; return; }
  view.innerHTML = `<p><a href="#/estimate">← All estimates</a></p><div class="card-head"><div><h1>${esc(r.domain)}</h1><p class="sub" style="margin:0">Estimated ${ago(r.created)} · ${locName(r.location)} · source: ${esc(d.source)}</p></div>
      <div style="display:flex;gap:8px"><a class="btn secondary" href="#/overview?d=${encodeURIComponent(r.domain)}">Domain Overview</a><button class="btn" id="reEst">Re-estimate</button></div></div>
    <div class="kpis">${kpi("Est. organic traffic", d.traffic != null ? fmt(d.traffic) + "/mo" : "—", d.traffic == null ? "connect Keyword Planner for volumes" : "from volume × CTR by position", true)}
      ${kpi("Ranking keywords", num(d.keywords.length), `of ${num(d.checked)} checked`)}${kpi("Top 3", num(d.top3))}${kpi("Top 10", num(d.top10))}
      ${kpi("Traffic value", d.traffic_value != null ? "$" + fmt(d.traffic_value) : "—", "what this traffic would cost in Google Ads")}${kpi("Authority", d.authority ?? "—")}</div>
    <div class="grid g2" style="grid-template-columns:1.4fr 1fr"><div class="card"><h2>Keywords</h2><div id="ek"></div></div><div class="card"><h2>Top pages</h2><div id="ep"></div></div></div>
    ${srcNote("Estimates — like Semrush and Ubersuggest, traffic is modeled from rankings × search volume × typical click-through rates. Positions come from live DuckDuckGo/Bing results, which are close to but not identical to Google.")}`;
  $("#reEst").onclick = async () => { const x = await api("/api/estimates", { method: "POST", body: { domain: r.domain, location: r.location, max_keywords: Math.max(60, d.checked || 60) } }); location.hash = `#/estimate?id=${x.id}`; };
  const t = makeTable($("#ek"), { csv: `${r.domain}-keywords`, rows: d.keywords, selectable: true, columns: [
    { key: "keyword", label: "Keyword", render: (x) => kwLink(x.keyword), cls: "kw" }, { key: "position", label: "Pos.", num: true, render: (x) => `<span class="pos">${x.position}</span>` },
    { key: "volume", label: "Volume", num: true, render: (x) => (x.volume != null ? num(x.volume) : "—") }, { key: "traffic", label: "Traffic", num: true, render: (x) => (x.traffic != null ? num(x.traffic) : "—") },
    { key: "url", label: "URL", render: (x) => urlCell(x.url) }] });
  addTrackButton($("#ek").parentElement, t);
  makeTable($("#ep"), { csv: `${r.domain}-pages`, rows: d.pages, columns: [{ key: "url", label: "Page", render: (x) => urlCell(x.url) }, { key: "keywords", label: "Keywords", num: true }, { key: "traffic", label: "Traffic", num: true, render: (x) => num(x.traffic) }] });
}

// ===== AI Visibility (project tab) =====
async function projectAIVis(pr, el) {
  el.innerHTML = loading();
  let s;
  try { s = await api(`/api/projects/${pr.id}/aivis`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const ENG = s.engines;
  const has = s.prompts.some((x) => Object.keys(x.results).length);
  el.innerHTML = `${s.ai ? "" : `<div class="card ai-setup-note" style="margin-bottom:16px"><b>AI Visibility uses the free AI.</b> <a href="#/settings?ai=1">Turn it on in Settings</a>.</div>`}
<div id="aiaBox"></div>
    ${s.provider === "ollama" ? `<div class="card vol-note">With Ollama, RankScope checks the AI's own knowledge only. Switch to Google Gemini in Settings to also check Google's AI answers with live search.</div>` : ""}
    <div class="kpis">${s.score != null ? `<div class="card kpi" title="Average over every AI answer: named at all (40), how high in the list (up to 30), links to your site (20), tone (±10). Not named = 0."><div class="label">AI visibility score</div>
        <div class="value accent">${s.score}<span style="font-size:14px;color:var(--ink-3)">/100</span></div><div class="note"><span class="chip ${s.score >= 50 ? "transactional" : s.score >= 25 ? "warning" : ""}">${esc(s.score_label)}</span>${s.trend.length > 1 && s.trend[s.trend.length - 2].score != null ? ` ${s.score - s.trend[s.trend.length - 2].score >= 0 ? "▲" : "▼"} ${Math.abs(s.score - s.trend[s.trend.length - 2].score)} vs last check` : ""}</div></div>` : ""}
      ${kpi("AI share of voice", s.share != null ? s.share + "%" : "—", "of AI answers mention you", true)}
      ${Object.entries(ENG).filter(([k]) => s.by_engine[k]).map(([k, l]) => kpi(l, s.by_engine[k].share + "%", `score ${s.by_engine[k].score} · ${s.by_engine[k].cited} link to your site`)).join("")}
      ${Object.entries(ENG).filter(([k]) => s.missing && s.missing[k]).map(([k, l]) => kpi(l, "No answer", "did not answer in the last check, so it is left out of the score")).join("")}
      ${s.sentiment && (s.sentiment.positive + s.sentiment.neutral + s.sentiment.negative) ? kpi("Tone when named", `${s.sentiment.positive}👍 ${s.sentiment.neutral}😐 ${s.sentiment.negative}👎`, "positive · neutral · negative") : ""}
      ${kpi("Last check", s.last_check ? ago(s.last_check) : "never", "re-checked every week")}</div>
    <div class="grid g2" style="grid-template-columns:1.5fr 1fr"><div class="card"><div class="card-head"><h2>Questions customers ask AI</h2><div style="display:flex;gap:6px"><button class="btn secondary small" id="avEdit">Edit questions</button><button class="btn small" id="avRun" ${s.ai ? "" : "disabled"}>Check now</button></div></div>
        <div id="avMsg"></div><div id="avList">${s.prompts.length ? "" : `<div class="empty">Press <b>Check now</b> — AI will suggest the questions your customers ask, then check every answer.</div>`}</div></div>
      <div><div class="card"><h2>Who AI recommends</h2>${s.brands.length ? s.brands.map((b) => `<div class="bar-row ${b.you ? "you" : ""}"><span>${esc(b.name)}${b.you ? " (you)" : ""}</span><span class="bar"><span style="width:${Math.round((b.count / s.brands[0].count) * 100)}%"></span></span><b>${b.count}</b></div>`).join("") : '<p class="muted">After the first check.</p>'}</div>
        <div class="card section"><h2>Sources AI cites</h2>${s.sources.length ? s.sources.map((x) => `<div class="bar-row"><span>${esc(x.domain)}</span><span class="bar"><span style="width:${Math.round((x.count / s.sources[0].count) * 100)}%"></span></span><b>${x.count}</b></div>`).join("") + '<p class="muted" style="font-size:12px">Getting mentioned on these sites is the fastest way into AI answers.</p>' : '<p class="muted">Only for Google AI (with search).</p>'}</div>
        ${s.trend.length > 1 ? `<div class="card section"><h2>Share of voice over time</h2><div class="chart-box" style="height:160px"><canvas id="avc"></canvas></div></div>` : ""}</div></div>`;
  aiAnswersCard(pr, $("#aiaBox"), s);
  const list = $("#avList");
  if (s.prompts.length) {
    list.innerHTML = s.prompts.map((x) => `<div class="av-row"><div class="grow"><div dir="auto"><b>${esc(x.prompt)}</b></div>
        <div class="av-res">${Object.entries(ENG).map(([k, l]) => { const c = x.results[k]; if (!c) return ""; return `<span class="av-chip ${c.mentioned ? "yes" : "no"}" title="${esc(l)}">${c.mentioned ? "✓" : "✕"} ${esc(l.split(" (")[0])}${c.rank ? ` · #${c.rank}` : ""}${c.cited ? " · cited" : ""}${c.sentiment ? ` · ${esc(c.sentiment)}` : ""}</span>`; }).join("")}</div>
        ${Object.values(x.results).length ? `<details><summary>See answers</summary>${Object.entries(x.results).map(([k, c]) => `<div class="av-ans"><div class="muted" style="font-size:12px">${esc(ENG[k])} · ${ago(c.ts)}${c.brands.length ? " · mentions: " + c.brands.slice(0, 6).map(esc).join(", ") : ""}</div><div class="av-text"></div></div>`).join("")}</details>` : ""}</div></div>`).join("");
    list.querySelectorAll(".av-row").forEach((row, i) => { const res = Object.values(s.prompts[i].results); row.querySelectorAll(".av-text").forEach((t, j) => mdInto(t, res[j].answer)); });
    list.insertAdjacentHTML("beforeend", has ? `<p class="muted" style="font-size:12px">✨ Tip: ask the Copilot “How do I get recommended by AI for these questions?” — it will build a plan from these results.</p>` : "");
  }
  if (s.trend.length > 1) charts.push(new Chart($("#avc"), { type: "line", data: { labels: s.trend.map((t) => t.week), datasets: [{ label: "Share of voice %", data: s.trend.map((t) => t.share), borderColor: "#8b5cf6", tension: .3, pointRadius: 2 },
    { label: "Score", data: s.trend.map((t) => t.score), borderColor: "#ff642d", tension: .3, pointRadius: 2 }] }, options: { maintainAspectRatio: false, plugins: { legend: { display: true, labels: { boxWidth: 10 } } }, scales: { y: { min: 0, max: 100 } } } }));
  $("#avRun").onclick = async () => {
    $("#avRun").disabled = true;
    $("#avMsg").innerHTML = aiThinking("Asking AI your customers' questions… (1–3 minutes)");
    try { const r = await api(`/api/projects/${pr.id}/aivis/check`, { method: "POST" }); if (r.errors.length) toast(r.errors[0], true); projectAIVis(pr, el); }
    catch (e) { $("#avMsg").innerHTML = errorBox(e); $("#avRun").disabled = false; }
  };
  $("#avEdit").onclick = () => {
    $("#avList").innerHTML = `<div class="form-grid" style="max-width:none"><label>Your brand name (as customers say it)<input type="text" id="avb" value="${esc(s.brand)}"></label>
      <label>Questions — one per line (max 15)<textarea id="avq" rows="10" dir="auto">${esc(s.prompts.map((x) => x.prompt).join("\n"))}</textarea></label>
      <div style="display:flex;gap:8px"><button class="btn" id="avSave">Save</button><button class="btn secondary" id="avSug">✨ Suggest questions</button></div></div>`;
    $("#avSug").onclick = async () => { if (!aiGuard()) return; $("#avSug").disabled = true; try { const r = await api(`/api/projects/${pr.id}/aivis/suggest`, { method: "POST" }); $("#avq").value = [...new Set([...$("#avq").value.split("\n").filter(Boolean), ...r.items])].join("\n"); } catch (e) { toast(e.message, true); } $("#avSug").disabled = false; };
    $("#avSave").onclick = async () => { await api(`/api/projects/${pr.id}/aivis/prompts`, { method: "POST", body: { prompts: $("#avq").value.split("\n"), brand: $("#avb").value } }); toast("Saved."); projectAIVis(pr, el); };
  };
}

// ===== Settings: keyword data card =====
const _settingsView2 = views.settings;
views.settings = async (p) => {
  await _settingsView2(p);
  const s = await api("/api/market/status");
  const card = document.createElement("div");
  card.className = "card setup section";
  card.id = "kpSettings";
  card.innerHTML = `<h2>📊 Keyword data: search volume, CPC, trends ${s.ready ? '<span class="chip transactional">On</span>' : '<span class="chip">Off</span>'}</h2>
    <p class="muted" style="margin-top:0;font-size:13px">Free from Google's own Keyword Planner — the same numbers Semrush and Ubersuggest start from. You need a Google Ads account (no ads or payment needed) and a free developer token.</p>
    <ol class="steps"><li>Create a Google Ads <b>manager account</b> at <a href="https://ads.google.com/home/tools/manager-accounts/" target="_blank" rel="noopener">ads.google.com/…/manager-accounts</a> (free). If it asks to create a campaign, choose “Switch to Expert mode” → “Create an account without a campaign”.</li>
      <li>In the manager account open <b>Admin → API Center</b>, accept the terms and copy the <b>Developer token</b>. Then press <b>Apply for Basic Access</b> (free; Google usually approves within a few days — until then volumes won't load).</li>
      <li>In your Google Cloud project, enable the <a href="https://console.cloud.google.com/apis/library/googleads.googleapis.com" target="_blank" rel="noopener">Google Ads API</a> (same project as your Google connection).</li>
      <li>Paste the token and your Ads account ID below, press <b>Save</b>, then <b>Reconnect Google</b> above and allow the Google Ads permission. Finally press <b>Test</b>.</li></ol>
    <form id="kpf" class="form-grid"><label>Developer token<input type="password" id="kpt" placeholder="${s.developer_token ? "•••••••• (saved)" : "22-character token"}" autocomplete="off"></label>
      <label>Google Ads account ID (customer ID)<input type="text" id="kpc" value="${esc(s.customer_id || "")}" placeholder="123-456-7890 (leave empty to detect)"></label>
      <label>Manager account ID (if the account above is under a manager)<input type="text" id="kpl" value="${esc(s.login_customer_id || "")}" placeholder="optional"></label>
      <div style="display:flex;gap:8px"><button class="btn">Save</button><button type="button" class="btn secondary" id="kptest">Test</button></div></form>
    <div id="kpmsg" style="margin-top:8px">${s.developer_token && !s.scope ? `<div class="vol-note card">Token saved. Now <b>Reconnect Google</b> (Google section above) and allow the Google Ads permission.</div>` : ""}</div>
    <h3 style="margin-top:18px">Authority scores (optional)</h3><p class="muted" style="margin-top:0;font-size:13px">For a Semrush-style Authority Score of any domain (used for keyword difficulty too), get a free key from <a href="https://www.domcop.com/openpagerank/" target="_blank" rel="noopener">Open PageRank</a>. Without it, RankScope uses site popularity.</p>
    <form id="oprf" class="form-grid"><label>Open PageRank API key<input type="password" id="oprk" placeholder="${s.opr ? "•••••••• (saved)" : "key"}" autocomplete="off"></label><div><button class="btn secondary">Save</button></div></form>`;
  const anchor = document.getElementById("aiSettings") || view.querySelector("p.sub");
  anchor.after(card);
  $("#kpf").onsubmit = async (e) => {
    e.preventDefault();
    const body = { customer_id: $("#kpc").value, login_customer_id: $("#kpl").value };
    if ($("#kpt").value.trim()) body.developer_token = $("#kpt").value.trim();
    try { const r = await api("/api/market/settings", { method: "POST", body }); toast("Saved."); if (!r.scope) $("#kpmsg").innerHTML = `<div class="vol-note card">Now <b>Reconnect Google</b> (Google section above) and allow the Google Ads permission, then press Test.</div>`; }
    catch (err) { toast(err.message, true); }
  };
  $("#kptest").onclick = async () => {
    $("#kpmsg").innerHTML = loading("Asking Keyword Planner…");
    try { const r = await api("/api/market/test", { method: "POST" }); $("#kpmsg").innerHTML = `<div class="ok-box">✓ Keyword Planner works: “coffee” has ${num(r.sample && r.sample.volume)} searches/month in the US (account ${esc(r.customer_id)}).</div>`; }
    catch (err) { $("#kpmsg").innerHTML = errorBox(err); }
  };
  $("#oprf").onsubmit = async (e) => { e.preventDefault(); try { await api("/api/market/settings", { method: "POST", body: { opr_api_key: $("#oprk").value } }); toast("Saved."); } catch (err) { toast(err.message, true); } };
  const bg = document.createElement("div");
  bg.className = "card setup section";
  bg.innerHTML = `<h2>🖥 Keep RankScope running in the background</h2><p class="muted" style="margin-top:0;font-size:13px">Autopilot, rank checks, AI visibility and reports run on a schedule — but only while RankScope is running. To keep it running without a window and start it with Windows:</p>
    <ol class="steps"><li>Close the black RankScope window.</li><li>In your RankScope folder, double-click <b>autostart-on.bat</b>.</li><li>Bookmark <b>http://localhost:8000</b> — that's where RankScope lives from now on.</li></ol>
    <p class="muted" style="font-size:12px">To stop it: <b>stop.bat</b>. To stop starting with Windows: <b>autostart-off.bat</b>. Your computer must be on (sleep pauses it).</p>`;
  card.after(bg);
  if (p && p.kp) card.scrollIntoView({ block: "start" });
};

// ===== Listing sync center (Local SEO → Listings) =====
const SYNC_ST = { todo: ["To do", ""], submitted: ["Submitted", "warning"], live: ["Live ✓", "transactional"], fix: ["Needs fixing", "error"], skip: ["Skip", ""] };
async function syncCenter(b, el) {
  const box = document.createElement("div");
  box.className = "card section";
  el.appendChild(box);
  const draw = async () => {
    const r = await api(`/api/local/businesses/${b.id}/sync`);
    const k = r.kit;
    const done = r.rows.filter((x) => x.status === "live").length;
    box.innerHTML = `<div class="card-head"><div><h2>🔄 Listing sync center</h2><p class="muted" style="margin:2px 0 0;font-size:13px">Get the same name, address and phone on every directory. ${done}/${r.rows.length} live.</p></div>
        <button class="btn ${k ? "secondary" : ""} small" id="kitGo">✨ ${k ? "Rewrite" : "Create"} listing kit with AI</button></div>
      <div class="progress" style="margin-bottom:12px"><span style="width:${Math.round((done / r.rows.length) * 100)}%"></span></div>
      ${k ? `<div class="kit"><div class="kit-item"><b>Short description</b><p dir="auto">${esc(k.short)}</p><button class="link-btn" data-c="${esc(k.short)}">Copy</button></div>
        <div class="kit-item"><b>Long description</b><p dir="auto">${esc(k.long)}</p><button class="link-btn" data-c="${esc(k.long)}">Copy</button></div>
        ${k.short_en ? `<div class="kit-item"><b>English (short)</b><p>${esc(k.short_en)}</p><button class="link-btn" data-c="${esc(k.short_en)}">Copy</button></div><div class="kit-item"><b>English (long)</b><p>${esc(k.long_en)}</p><button class="link-btn" data-c="${esc(k.long_en)}">Copy</button></div>` : ""}
        <div class="kit-item"><b>Categories</b><p dir="auto">${(k.categories || []).map(esc).join(", ")}</p><button class="link-btn" data-c="${esc((k.categories || []).join(", "))}">Copy</button></div>
        <div class="kit-item"><b>Services</b><p dir="auto">${(k.services || []).map(esc).join(", ")}</p><button class="link-btn" data-c="${esc((k.services || []).join(", "))}">Copy</button></div></div>` : ""}
      <div id="syncT"></div>
      ${srcNote("Directories don't offer a free way for apps to publish listings (paid services like Yext do this for $199+/year), so RankScope does everything else: tells you where you're missing, gives ready-to-paste text, and re-checks automatically. Bing Places can copy your Google profile and keep it in sync by itself.")}`;
    box.querySelectorAll("[data-c]").forEach((x) => (x.onclick = () => copyText(x.dataset.c)));
    $("#kitGo").onclick = async () => { if (!aiGuard()) return; $("#kitGo").disabled = true; $("#kitGo").textContent = "Writing…"; try { await api(`/api/local/businesses/${b.id}/kit`, { method: "POST" }); } catch (e) { toast(e.message, true); } draw(); };
    makeTable($("#syncT"), { csv: `${b.title}-sync`, pageSize: 30, rows: r.rows, columns: [
      { key: "directory", label: "Directory", render: (x) => `<b>${esc(x.directory)}</b>${x.tip ? `<div class="muted" style="font-size:11px;max-width:340px">${esc(x.tip)}</div>` : ""}` },
      { key: "status", label: "Status", render: (x) => `<select data-dir="${esc(x.directory)}" class="sync-sel ${SYNC_ST[x.status][1]}">${Object.entries(SYNC_ST).map(([v, [l]]) => `<option value="${v}" ${v === x.status ? "selected" : ""}>${l}</option>`).join("")}</select>` },
      { key: "listing_url", label: "Your listing", render: (x) => (x.listing_url ? `<a href="${esc(x.listing_url)}" target="_blank" rel="noopener">View ↗</a>` : '<span class="muted">—</span>') },
      { key: "add_url", label: "", render: (x) => (x.status === "live" ? "" : `<a class="btn secondary small" href="${esc(x.add_url)}" target="_blank" rel="noopener">${x.status === "fix" ? "Fix listing" : "Add / claim"} ↗</a>`) }] });
    box.querySelectorAll("[data-dir]").forEach((sel) => (sel.onchange = async () => { await api(`/api/local/businesses/${b.id}/sync`, { method: "POST", body: { directory: sel.dataset.dir, status: sel.value } }); toast("Saved."); draw(); }));
  };
  draw();
}

// ===== DataForSEO: Domain Overview market data =====
function marketBlock(r) {
  const m = r.market, o = m.overview;
  if (o.found === false) return `<div class="card vol-note" style="margin-bottom:16px"><b>No estimate for ${esc(r.domain)}.</b> DataForSEO has no data on this site yet. This is common for small local sites. It does not mean the site gets no visits.${r.gsc && !r.gsc.error ? " Use the Google Search Console numbers above." : ""}</div>`;
  return `<div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Estimate: Google organic search · ${esc(r.domain)}</h2><span class="muted" style="font-size:12px">Estimated by DataForSEO for ${esc(locName(loc().location))} as a whole. Not real counts.${r.gsc && !r.gsc.error ? " For this site, trust the Search Console numbers above." : ""}</span></div>
    <div class="kpis">${kpi("Organic keywords", fmt(o.keywords), `${fmt(o.top10)} in the top 10`, true)}${kpi("Est. traffic / month", fmt(o.traffic))}${kpi("Traffic value", "$" + fmt(o.traffic_value), "cost of this traffic in Google Ads")}
      ${kpi("Top 3", fmt(o.top3))}${kpi("Paid keywords", fmt(o.paid_keywords), o.paid_traffic ? fmt(o.paid_traffic) + " paid visits" : "")}</div>
    <div class="grid g2" style="grid-template-columns:1.5fr 1fr">${m.history.length > 1 ? `<div><b style="font-size:13px">Traffic &amp; keywords over time</b><div class="chart-box" style="height:200px"><canvas id="mkh"></canvas></div></div>` : "<div></div>"}
      <div><b style="font-size:13px">Keyword positions</b><div class="chart-box" style="height:200px"><canvas id="mkp"></canvas></div></div></div></div>
    <div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Top organic keywords</h2><a href="#/estimate?d=${encodeURIComponent(r.domain)}">All keywords →</a></div><div id="mkk"></div></div>`;
}
function marketCharts(r) {
  const m = r.market;
  if (!$("#mkp")) return;  // no estimate was drawn (DataForSEO has no data on this site)
  if (m.history.length > 1 && $("#mkh")) charts.push(new Chart($("#mkh"), { type: "line", data: { labels: m.history.map((h) => h.date), datasets: [
    { label: "Traffic", data: m.history.map((h) => h.traffic), borderColor: "#ff642d", tension: .3, pointRadius: 0, yAxisID: "y" },
    { label: "Keywords", data: m.history.map((h) => h.keywords), borderColor: "#2f6fec", tension: .3, pointRadius: 0, yAxisID: "y1" }] },
    options: { maintainAspectRatio: false, scales: { y: { position: "left" }, y1: { position: "right", grid: { display: false } } } } }));
  const ps = m.overview.positions, lab = { pos_1: "1", pos_2_3: "2–3", pos_4_10: "4–10", pos_11_20: "11–20", pos_21_30: "21–30", pos_31_40: "31–40", pos_41_50: "41–50", pos_51_60: "51–60", pos_61_70: "61–70", pos_71_80: "71–80", pos_81_90: "81–90", pos_91_100: "91–100" };
  if ($("#mkp")) charts.push(new Chart($("#mkp"), { type: "bar", data: { labels: Object.keys(ps).map((k) => lab[k]), datasets: [{ data: Object.values(ps), backgroundColor: "#2f6fec" }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } } } }));
  const t = makeTable($("#mkk"), { csv: `${r.domain}-keywords`, pageSize: 10, rows: m.keywords, selectable: true, columns: [
    { key: "keyword", label: "Keyword", render: (x) => kwLink(x.keyword), cls: "kw" }, { key: "position", label: "Pos.", num: true, render: (x) => `<span class="pos">${x.position ?? "—"}</span>` },
    { key: "volume", label: "Volume", num: true, render: (x) => num(x.volume) }, { key: "kd", label: "KD %", num: true, render: (x) => (x.kd != null ? kd(x.kd) : "—") },
    { key: "traffic", label: "Traffic", num: true, render: (x) => num(x.traffic) }, { key: "url", label: "URL", render: (x) => urlCell(x.url), cls: "url" }] });
  addTrackButton($("#mkk").parentElement, t);
}

// ===== Keyword gap (Content Gap page) =====
const _gapView = views.gap;
views.gap = async (p) => {
  if (p.mode !== "kw") {
    await _gapView(p);
    if (STATUS && STATUS.dfs) view.querySelector("h1").insertAdjacentHTML("afterend", `<div class="tabs"><a class="tab active" href="#/gap?d=${encodeURIComponent(p.d || "")}">Topics (sitemaps)</a><a class="tab" href="#/gap?mode=kw&d=${encodeURIComponent(p.d || "")}">Keyword gap (Google data)</a></div>`);
    return;
  }
  const ds = (p.d || "").split(",").filter(Boolean);
  while (ds.length < 3) ds.push("");
  view.innerHTML = `<h1>Content Gap</h1><div class="tabs"><a class="tab" href="#/gap?d=${encodeURIComponent(p.d || "")}">Topics (sitemaps)</a><a class="tab active" href="#/gap?mode=kw&d=${encodeURIComponent(p.d || "")}">Keyword gap (Google data)</a></div>
    <p class="sub">Keywords your competitors rank for on Google and you don't — sorted by how many competitors have them and by search volume.</p>
    <form class="searchbar" id="kgf">${ds.slice(0, 4).map((d, i) => `<input type="text" class="gd" placeholder="${i ? "Competitor " + i : "Your domain"}" value="${esc(d)}" style="min-width:170px;flex:1">`).join("")}<button class="btn">Find keyword gap</button></form><div id="out"></div>`;
  $("#kgf").onsubmit = (e) => { e.preventDefault(); location.hash = `#/gap?mode=kw&d=${[...view.querySelectorAll(".gd")].map((i) => i.value.trim()).filter(Boolean).map(encodeURIComponent).join(",")}`; };
  const domains = ds.filter(Boolean);
  if (domains.length < 2) return emptyState("Enter your domain and at least one competitor.");
  $("#out").innerHTML = loading("Comparing Google rankings…");
  let r;
  try { r = await api("/api/keyword-gap", { method: "POST", body: { you: domains[0], competitors: domains.slice(1), ...loc() } }); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  const comps = domains.slice(1);
  $("#out").innerHTML = `<div class="kpis">${kpi("Missing keywords", num(r.items.length), "they rank, you don't", true)}${kpi("Total monthly searches", fmt(r.items.reduce((a, x) => a + (x.volume || 0), 0)))}${kpi("Shared by all competitors", num(r.items.filter((x) => Object.keys(x.competitors).length === comps.length).length))}</div>
    <div class="card"><div id="t"></div></div>`;
  const t = makeTable($("#t"), { csv: `keyword-gap-${r.you}`, rows: r.items, selectable: true, empty: "No gaps found.", columns: [
    { key: "keyword", label: "Keyword", render: (x) => kwLink(x.keyword), cls: "kw" }, { key: "intent", label: "Intent", render: (x) => intent(x.intent) },
    { key: "volume", label: "Volume", num: true, render: (x) => num(x.volume) }, { key: "kd", label: "KD %", num: true, render: (x) => (x.kd != null ? kd(x.kd) : "—") },
    ...comps.map((c) => ({ key: "c_" + c, label: c, num: true, value: (x) => x.competitors[c] ?? null, render: (x) => (x.competitors[c] ? `<span class="pos">${x.competitors[c]}</span>` : '<span class="muted">—</span>') }))] });
  addTrackButton($("#t").parentElement, t);
};

// ===== Settings: DataForSEO =====
const _settingsView3 = views.settings;
views.settings = async (p) => {
  await _settingsView3(p);
  const s = await api("/api/dfs");
  const card = document.createElement("div");
  card.className = "card setup section";
  card.id = "dfsSettings";
  const pct = s.limit ? Math.min(100, Math.round((s.month / s.limit) * 100)) : 0;
  card.innerHTML = `<h2>⚡ DataForSEO — real Google data ${s.connected ? '<span class="chip transactional">Connected</span>' : '<span class="chip">Off</span>'}</h2>
    <p class="muted" style="margin-top:0;font-size:13px">Pay-as-you-go data from <a href="https://dataforseo.com" target="_blank" rel="noopener">DataForSEO</a>: real Google rankings (top 100 + AI Overviews), keyword volumes &amp; difficulty, competitor traffic and keywords, keyword gap, top pages, Google Maps rankings and backlinks. When connected, every RankScope tool uses it automatically. A typical single website costs about $3–10 a month.</p>
    ${s.connected ? "" : `<ol class="steps"><li>Sign up at <a href="https://app.dataforseo.com/register" target="_blank" rel="noopener">app.dataforseo.com</a> and add funds ($50 minimum, lasts months).</li><li>Open <b>API Access</b> in the DataForSEO dashboard and copy your <b>API login</b> and <b>API password</b> (not your website password).</li><li>Paste them below and press <b>Connect</b>.</li></ol>`}
    <form id="dfsf" class="form-grid"><label>API login<input type="text" id="dfl" value="${esc(s.login || "")}" placeholder="you@example.com" autocomplete="off"></label>
      <label>API password<input type="password" id="dfp" placeholder="${s.connected ? "•••••••• (saved)" : "API password"}" autocomplete="new-password"></label>
      <label>Monthly spending limit (USD)<input type="number" id="dflim" min="0" step="1" value="${s.limit}"></label>
      <div style="display:flex;gap:8px"><button class="btn">${s.connected ? "Save" : "Connect"}</button>${s.connected ? '<button type="button" class="btn secondary" id="dfbal">Check balance</button><button type="button" class="btn danger" id="dfoff">Disconnect</button>' : ""}</div></form>
    <div id="dfmsg" style="margin-top:8px"></div>
    ${s.connected ? `<h3 style="margin-top:16px">This month: $${s.month.toFixed(2)} of $${s.limit.toFixed(2)}</h3><div class="progress"><span style="width:${pct}%;${pct > 85 ? "background:var(--bad)" : ""}"></span></div>
      ${s.by_tool.length ? `<table style="margin-top:10px;font-size:13px">${s.by_tool.map((t) => `<tr><td>${esc(t.endpoint)}</td><td class="num">${num(t.n)} requests</td><td class="num">$${Number(t.cost).toFixed(3)}</td></tr>`).join("")}</table>` : '<p class="muted" style="font-size:12px">No paid requests yet this month.</p>'}
      <p class="muted" style="font-size:12px">When the limit is reached, RankScope stops paid requests and falls back to free data until next month. Results are cached (rankings 20 h, keywords 30 days) so you never pay twice for the same thing.</p>` : ""}`;
  (document.getElementById("kpSettings") || document.getElementById("aiSettings") || view.querySelector("p.sub")).before(card);
  $("#dfsf").onsubmit = async (e) => {
    e.preventDefault();
    const body = { login: $("#dfl").value.trim(), monthly_limit: Number($("#dflim").value || 20) };
    if ($("#dfp").value.trim()) body.password = $("#dfp").value.trim();
    $("#dfmsg").innerHTML = loading("Checking with DataForSEO…");
    try { const r = await api("/api/dfs", { method: "POST", body }); STATUS.dfs = r.connected; $("#dfmsg").innerHTML = r.balance != null ? `<div class="ok-box">✓ Connected. Your DataForSEO balance: $${r.balance.toFixed(2)}</div>` : '<div class="ok-box">✓ Saved.</div>'; const sq = navSeq; setTimeout(() => { if (sq === navSeq) views.settings(p); }, 1800); }
    catch (err) { $("#dfmsg").innerHTML = errorBox(err); }
  };
  if ($("#dfbal")) $("#dfbal").onclick = async () => { try { const b = await api("/api/dfs/balance"); $("#dfmsg").innerHTML = `<div class="ok-box">Balance: $${b.balance.toFixed(2)}</div>`; } catch (err) { $("#dfmsg").innerHTML = errorBox(err); } };
  if ($("#dfoff")) $("#dfoff").onclick = async () => { if (!confirm("Disconnect DataForSEO? RankScope goes back to free data.")) return; await api("/api/dfs", { method: "POST", body: { login: "" } }); STATUS.dfs = false; views.settings(p); };
  if (p && p.dfs) card.scrollIntoView({ block: "start" });
};

// ===== AI Search & GEO tab =====
async function projectAISearch(pr, el, p) {
  const sub = p.sub || "visibility";
  el.innerHTML = `<div class="subtabs">${[["visibility", "AI visibility"], ["brand", "🏷 Brand performance"], ["gap", "🥊 Competitor gap"], ["sites", "🔗 AI-trusted sites"], ["booster", "🚀 AI Booster"], ["geo", "GEO optimizer"]].map(([k, l]) => `<a class="${k === sub ? "active" : ""}" href="#/project?id=${pr.id}&tab=aivis&sub=${k}">${l}</a>`).join("")}</div><div id="ais"></div>`;
  return sub === "geo" ? projectGEO(pr, $("#ais")) : sub === "booster" ? projectBooster(pr, $("#ais")) : sub === "gap" ? projectAIGap(pr, $("#ais"))
    : sub === "sites" ? projectAISites(pr, $("#ais")) : sub === "brand" ? projectAIBrand(pr, $("#ais")) : projectAIVis(pr, $("#ais"));
}

const AI_ENG = { chatgpt: "ChatGPT", perplexity: "Perplexity", gemini: "Gemini", claude: "Claude", google_ai: "Google AI", chatbot: "AI chatbot" };
const noAIChecks = (pr) => `<div class="card section"><p>No AI checks yet. Open <a href="#/project?id=${pr.id}&tab=aivis">AI visibility</a>, add the questions your customers ask, and run a check. Then come back here.</p></div>`;

async function projectAIGap(pr, el) {
  el.innerHTML = loading();
  const seq = navSeq;
  let g;
  try { g = await api(`/api/projects/${pr.id}/aigap`); } catch (e) { if (seq === navSeq) el.innerHTML = errorBox(e); return; }
  if (seq !== navSeq) return;
  const intro = `<div class="card geo-intro"><div><h2 style="margin:0">🥊 AI competitor gap</h2><p class="muted" style="margin:4px 0 0;font-size:13px">For each question your customers ask AI, who gets named: you, your competitors, or both. Start with the questions you lose: see the competitor page the AI quoted, then answer the question better on your site and get listed where the AI looked.</p></div>
    <a class="btn secondary" href="#/project?id=${pr.id}&tab=aivis">Run a new AI check</a></div>`;
  if (!g.checked) { el.innerHTML = intro + noAIChecks(pr); return; }
  const lose = g.prompts.filter((x) => x.status === "lose").length;
  const ST = { win: ["✓ Only you", "pass"], shared: ["Shared", "warn"], lose: ["✕ They win", "fail"], nobody: ["Nobody named", ""] };
  el.innerHTML = intro + `<div class="kpis section">${kpi("You're named in", g.you_share + "%", `of ${g.checked} questions`, true)}
      ${kpi("Questions you lose", lose, "AI named someone else, not you")}
      ${g.competitors.slice(0, 3).map((c) => kpi(c.domain, c.share + "%", `named · beats you on ${c.wins}`)).join("")}</div>
    ${g.has_competitors ? "" : `<div class="card vol-note" style="margin-bottom:16px">Add your competitors in the project's <a href="#/project?id=${pr.id}&tab=settings">Settings</a> to see who beats you on each question. Below, “named instead” shows any business the AI recommended.</div>`}
    <div class="grid g2" style="grid-template-columns:1.6fr 1fr"><div class="card"><div class="card-head"><h2>Question by question</h2>
      <div class="tabs" style="margin:0;border:0" id="gapF">${[["all", "All"], ["lose", "You lose"], ["shared", "Shared"], ["win", "You win"]].map(([k, l], i) => `<button class="tab ${i ? "" : "active"}" data-f="${k}">${l}</button>`).join("")}</div></div><div id="gapRows"></div></div>
      <div>${g.competitors.length ? `<div class="card"><h2>Competitors in AI answers</h2>${g.competitors.map((c) => `<div class="section" style="margin-top:10px"><div style="display:flex;justify-content:space-between;gap:8px"><b>${esc(c.domain)}</b><span class="muted" style="font-size:12px">named in ${c.named} · beats you on <b style="color:var(--bad)">${c.wins}</b></span></div>
          ${c.pages.length ? `<div class="muted" style="font-size:12px;margin-top:4px">Pages the AI quoted:</div>${c.pages.map((p) => `<div style="font-size:12px">${urlCell(p.url)} <span class="muted">×${p.count}</span></div>`).join("")}` : '<div class="muted" style="font-size:12px">The AI named them from memory or other sites, not their own pages.</div>'}</div>`).join("")}</div>` : ""}
        ${g.others.length ? `<div class="card section"><h2>Also named instead of you</h2>${g.others.map((o) => `<div class="check-row"><span class="check-icon warn">${o.count}</span><div><b dir="auto">${esc(o.name)}</b></div></div>`).join("")}</div>` : ""}
        <div class="card section"><h2>Your pages the AI quoted</h2>${g.your_pages.length ? g.your_pages.map((p) => `<div style="font-size:13px">${urlCell(p.url)} <span class="muted">×${p.count}</span></div>`).join("") : '<p class="muted" style="font-size:13px;margin:0">None yet. Pages that answer one question clearly, with FAQ schema, get quoted most. The <a href="#/project?id=' + pr.id + '&tab=aivis&sub=geo">GEO optimizer</a> fixes that.</p>'}</div></div></div>`;
  const draw = (f) => {
    const rows = g.prompts.filter((x) => f === "all" || x.status === f);
    $("#gapRows").innerHTML = rows.length ? rows.map((x) => `<div class="check-row"><span class="check-icon ${ST[x.status][1]}">${x.status === "win" ? "✓" : x.status === "lose" ? "✕" : x.status === "shared" ? "=" : "–"}</span><div class="grow" style="min-width:0">
      <b dir="auto">${esc(x.prompt)}</b> <span class="muted" style="font-size:12px">· ${ST[x.status][0]}</span>
      <div class="d">You: ${Object.entries(x.you).map(([e, v]) => `<span class="chip ${v ? "transactional" : ""}" style="font-size:11px">${v ? "✓" : "✕"} ${esc(AI_ENG[e] || e)}</span>`).join(" ")}</div>
      ${Object.keys(x.rivals).length ? `<div class="d">Competitors: ${Object.entries(x.rivals).map(([c, es]) => `<b>${esc(c)}</b> <span class="muted">(${es.map((e) => esc(AI_ENG[e] || e)).join(", ")})</span>`).join(" · ")}</div>` : ""}
      ${x.others.length ? `<div class="d">Named instead: ${x.others.map(esc).join(", ")}</div>` : ""}</div></div>`).join("") : '<p class="muted">No questions here.</p>';
  };
  $("#gapF").onclick = (e) => { const b = e.target.closest("[data-f]"); if (!b) return; $("#gapF").querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === b)); draw(b.dataset.f); };
  draw("all");
}

// Weekly AI answers: the questions AI doesn't name you in get answered on your website and Google profile (through Autopilot).
async function aiAnswersCard(pr, box, s) {
  let a; try { a = await api(`/api/projects/${pr.id}/ai-answers`); } catch (e) { return; }
  if (!box.isConnected) return;
  const lost = (s.prompts || []).filter((x) => Object.keys(x.results).length && !Object.values(x.results).some((c) => c.mentioned)).length;
  const n = a.counts || {}, admin = STATUS.user && STATUS.user.is_admin;
  const where = [a.site ? "your website" : "", a.gbp ? "your Google Business Profile" : ""].filter(Boolean).join(" and ");
  const modeTxt = { auto: "they go live by themselves (answers with missing facts wait for you)", smart: "they wait for your OK in the Autopilot tab", approve: "they wait for your OK in the Autopilot tab", off: "Autopilot is off" }[a.mode] || "";
  box.innerHTML = `<div class="card" style="margin-bottom:16px;${a.on ? "border:2px solid #22a06b" : "border:2px dashed #8b5cf6"}"><div class="card-head" style="margin:0"><h2 style="margin:0">🤖 AI answers ${a.on ? '<span class="chip transactional">On</span>' : '<span class="chip">Off</span>'}</h2>
      ${admin ? `<span style="display:flex;gap:6px">${a.on ? `<button class="btn secondary small" id="aiaRun">Write answers now</button>` : ""}<button class="btn small ${a.on ? "secondary" : ""}" id="aiaT">${a.on ? "Turn off" : "Turn on"}</button></span>` : ""}</div>
    <p class="muted" style="font-size:13px;margin:6px 0 0">AI assistants recommend businesses whose sites answer the question clearly. Every week RankScope takes up to 3 questions where ChatGPT, Claude or Gemini name other roofers but not you${lost ? ` (<b>${lost}</b> right now)` : ""}, writes a short answer using only your real details, adds it to the best matching page on your website with FAQ schema, and posts it on your Google profile for each office. ${a.on ? `Right now ${esc(modeTxt)}.` : ""} Anything it can't confirm is marked [ADD: …] and never published until you fill it in. Every change can be undone.</p>
    <div style="font-size:13px;margin-top:8px">${where ? `Goes to: <b>${where}</b>` : `<span style="color:#b45309">Connect your website in the <a href="#/project?id=${pr.id}&tab=autopilot">Autopilot tab</a> or your Google profile first.</span>`}
      ${a.on ? ` · ${n.applied || 0} live · ${n.pending || 0} waiting for you${n.failed ? ` · ${n.failed} failed` : ""}${a.last ? ` · last run ${ago(a.last)}` : ""} · <a href="#/project?id=${pr.id}&tab=autopilot">Review in Autopilot →</a>` : ""}</div></div>`;
  const t = box.querySelector("#aiaT");
  if (t) t.onclick = async () => {
    try { await api(`/api/projects/${pr.id}/ai-answers`, { method: "POST", body: { on: !a.on } }); toast(a.on ? "AI answers are off." : "AI answers are on. Press “Write answers now” or wait for this week's run."); aiAnswersCard(pr, box, s); }
    catch (e) { toast(e.message, true); } };
  const r = box.querySelector("#aiaRun");
  if (r) r.onclick = async () => {
    r.disabled = true; r.textContent = "Writing…";
    try { const x = await api(`/api/projects/${pr.id}/ai-answers/run`, { method: "POST" }); toast(x.made ? `Wrote ${x.made} answer${x.made > 1 ? "s" : ""}. ${x.counts.pending ? "Approve them in the Autopilot tab." : ""}` : (x.log[0] || "Nothing new to answer.")); aiAnswersCard(pr, box, s); }
    catch (e) { toast(e.message, true); r.disabled = false; r.textContent = "Write answers now"; } };
}

async function projectAIBrand(pr, el) {
  el.innerHTML = loading();
  const seq = navSeq;
  let b;
  try { b = await api(`/api/projects/${pr.id}/aibrand`); } catch (e) { if (seq === navSeq) el.innerHTML = errorBox(e); return; }
  if (seq !== navSeq) return;
  const a = b.analysis;
  const intro = `<div class="card geo-intro"><div><h2 style="margin:0">🏷 Brand performance in AI</h2><p class="muted" style="margin:4px 0 0;font-size:13px">How ChatGPT, Perplexity, Gemini, Claude and Google AI describe your business: the words they use, what they praise, what's missing, and claims you should double-check. Built from the answers in your last AI check.</p></div>
    <button class="btn" id="abRun" ${b.answers && b.ai ? "" : "disabled"}>${a ? "✨ Re-analyze" : "✨ Analyze"}</button></div>`;
  if (!b.answers) { el.innerHTML = intro + noAIChecks(pr); return; }
  const tot = b.sentiment.positive + b.sentiment.neutral + b.sentiment.negative;
  const pct = (n) => (tot ? Math.round((n / tot) * 100) : 0);
  const PRI = { high: "fail", medium: "warn", low: "pass" };
  el.innerHTML = intro + `<div class="kpis section">${kpi("Answers that name you", `${b.named} of ${b.answers}`, "in your last AI check", true)}
      ${kpi("Positive", pct(b.sentiment.positive) + "%", `${b.sentiment.positive} answers`)}${kpi("Neutral", pct(b.sentiment.neutral) + "%", `${b.sentiment.neutral} answers`)}${kpi("Negative", pct(b.sentiment.negative) + "%", `${b.sentiment.negative} answers`)}</div>
    ${!b.ai ? `<div class="card ai-setup-note">The analysis uses the free AI. <a href="#/settings?ai=1">Turn it on in Settings</a>.</div>` : ""}
    <div id="abOut">${a ? "" : `<div class="card section"><p style="margin:0">Press <b>Analyze</b> to read every AI answer and see how AI describes your business. It takes about 30 seconds.</p></div>`}</div>`;
  const list = (items, f) => (items && items.length ? items.map(f).join("") : '<p class="muted" style="margin:0">None found.</p>');
  if (a) {
    $("#abOut").innerHTML = `${b.stale ? `<div class="card vol-note" style="margin-bottom:12px">There's a newer AI check than this analysis (${ago(b.analyzed)}). Re-analyze to update it.</div>` : ""}
      <div class="card"><h2>How AI sees you</h2><p dir="auto" style="margin:0 0 10px">${esc(a.summary)}</p>${(a.words || []).map((w) => `<span class="chip" style="margin:2px" dir="auto">${esc(typeof w === "string" ? w : JSON.stringify(w))}</span>`).join("")}
        <div class="muted" style="font-size:12px;margin-top:8px">Analyzed ${ago(b.analyzed)}</div></div>
      <div class="grid g2 section"><div class="card"><h2>👍 Strengths</h2>${list(a.strengths, (x) => `<div class="check-row"><span class="check-icon pass">✓</span><div><b dir="auto">${esc(x.point || "")}</b>${x.evidence ? `<div class="d" dir="auto">“${esc(String(x.evidence).replace(/\*\*|__/g, ""))}”</div>` : ""}</div></div>`)}</div>
        <div class="card"><h2>👎 Weak spots</h2>${list(a.weaknesses, (x) => `<div class="check-row"><span class="check-icon fail">!</span><div><b dir="auto">${esc(x.point || "")}</b>${x.evidence ? `<div class="d" dir="auto">“${esc(String(x.evidence).replace(/\*\*|__/g, ""))}”</div>` : ""}</div></div>`)}</div></div>
      ${a.selling_points && a.selling_points.length ? `<div class="card section"><h2>Selling points: you vs competitors</h2><p class="muted" style="font-size:12px;margin-top:0">How many answer excerpts credit each quality to you or to a competitor.</p>${a.selling_points.map((x) => { const m = Math.max(1, (x.you || 0) + (x.competitors || 0));
        return `<div style="display:grid;grid-template-columns:170px 1fr 70px;gap:8px;align-items:center;margin:6px 0;font-size:13px"><span dir="auto">${esc(x.point || "")}</span><span style="display:flex;height:10px;border-radius:4px;overflow:hidden;background:var(--line,#eef0f3)"><span style="width:${((x.you || 0) / m) * 100}%;background:#ff642d"></span><span style="width:${((x.competitors || 0) / m) * 100}%;background:#8a94a6"></span></span><span class="muted">${x.you || 0} vs ${x.competitors || 0}</span></div>`; }).join("")}
        <div class="muted" style="font-size:12px"><span style="color:#ff642d">■</span> you · <span style="color:#8a94a6">■</span> competitors</div></div>` : ""}
      ${a.check_claims && a.check_claims.length ? `<div class="card section"><h2>🔍 Claims to double-check</h2><p class="muted" style="font-size:12px;margin-top:0">Things AI says about you that may be outdated or wrong. If one is wrong, fix it on your site and listings: AI repeats what it finds there.</p>${list(a.check_claims, (x) => `<div class="check-row"><span class="check-icon warn">?</span><div><b dir="auto">${esc(x.claim || "")}</b>${x.why ? `<div class="d" dir="auto">${esc(x.why)}</div>` : ""}</div></div>`)}</div>` : ""}
      <div class="card section"><h2>What to do</h2>${list(a.actions, (x) => `<div class="check-row"><span class="check-icon ${PRI[x.priority] || "warn"}">${esc((x.priority || "").slice(0, 1).toUpperCase() || "•")}</span><div><b dir="auto">${esc(x.title || "")}</b>${x.why ? `<div class="d" dir="auto">${esc(x.why)}</div>` : ""}${x.how ? `<div class="muted" style="font-size:12px" dir="auto">How: ${esc(x.how)}</div>` : ""}</div></div>`)}</div>`;
  }
  $("#abRun").onclick = async () => {
    if (!aiGuard()) return;
    $("#abRun").disabled = true;
    $("#abOut").innerHTML = aiThinking("Reading every AI answer about your business…");
    try { await api(`/api/projects/${pr.id}/aibrand`, { method: "POST" }); if (seq === navSeq) projectAIBrand(pr, el); }
    catch (e) { if (seq === navSeq) { $("#abOut").innerHTML = errorBox(e); $("#abRun").disabled = false; } }
  };
}

async function projectAISites(pr, el) {
  el.innerHTML = loading();
  const seq = navSeq;
  let s;
  try { s = await api(`/api/projects/${pr.id}/aisites`); } catch (e) { if (seq === navSeq) el.innerHTML = errorBox(e); return; }
  if (seq !== navSeq) return;
  const intro = `<div class="card geo-intro"><div><h2 style="margin:0">🔗 Sites AI trusts</h2><p class="muted" style="margin:4px 0 0;font-size:13px">Every site ChatGPT, Perplexity and Google AI cited when answering your customers' questions. A link or mention on these sites helps twice: Google ranks you higher, and the AI finds you next time it looks there. Sites used when the AI named someone else come first.</p></div>
    <button class="btn" id="aisAll" ${s.linkable ? "" : "disabled"}>+ Add ${s.linkable} to Link Building</button></div>`;
  if (!s.checked) { el.innerHTML = intro + noAIChecks(pr); return; }
  const KIND = { directory: "📇 Directory", list: "🏆 Best-of list", news: "📰 News", forum: "💬 Forum", site: "🔎 Site", competitor: "🥊 Competitor" };
  el.innerHTML = intro + `<div class="card section"><div id="aisT"></div></div>`;
  makeTable($("#aisT"), { csv: `${pr.domain}-ai-trusted-sites`, rows: s.sites, pageSize: 60, empty: "The AI didn't show sources for these questions. ChatGPT and Perplexity checks (DataForSEO) and Google AI show sources.", columns: [
    { key: "domain", label: "Site", render: (x) => `<a href="${esc(safeHref(x.url || "https://" + x.domain))}" target="_blank" rel="noopener">${esc(x.domain)}</a>${x.title ? `<div class="muted" style="font-size:11px">${esc(x.title.slice(0, 80))}</div>` : ""}`, csv: (x) => x.domain },
    { key: "kind", label: "Type", render: (x) => esc(KIND[x.kind] || x.kind) + (x.directory ? ` <span class="muted">(${esc(x.directory)})</span>` : "") },
    { key: "questions", label: "Questions", num: true },
    { key: "missed", label: "When you weren't named", num: true, render: (x) => (x.missed ? `<b style="color:var(--bad)">${x.missed}</b>` : "0") },
    { key: "engines", label: "Cited by", value: (x) => x.engines.length, csv: (x) => x.engines.join("; "), render: (x) => x.engines.map((e) => esc(AI_ENG[e] || e)).join(", ") },
    { key: "prompts", label: "For example", value: (x) => x.prompts[0] || "", render: (x) => `<span style="font-size:12px" dir="auto">${esc(x.prompts[0] || "")}</span>` },
    { key: "act", label: "", csv: () => "", render: (x) => x.in_links ? `<a href="#/project?id=${pr.id}&tab=links" class="muted">✓ In Link Building</a>`
      : x.kind === "directory" ? '<a class="btn secondary small" href="#/listings">Get listed</a>'
      : x.linkable ? `<button class="btn secondary small" data-add="${esc(x.domain)}">+ Link Building</button>` : '<span class="muted" style="font-size:12px">not a link target</span>' }] });
  const add = async (domains, btn) => {
    btn.disabled = true;
    try {
      const r = await api(`/api/projects/${pr.id}/aisites/links`, { method: "POST", body: { domains } });
      toast(r.added ? `${r.added} site${r.added > 1 ? "s" : ""} added to Link Building. Open it to find contacts and write outreach.` : "Already in Link Building.");
      projectAISites(pr, el);
    } catch (e) { toast(e.message, true); btn.disabled = false; }
  };
  $("#aisT").onclick = (e) => { const b = e.target.closest("[data-add]"); if (b) add([b.dataset.add], b); };
  $("#aisAll").onclick = () => add(s.sites.filter((x) => x.linkable && !x.in_links).map((x) => x.domain), $("#aisAll"));
}

async function projectBooster(pr, el) {
  el.innerHTML = loading();
  let b;
  try { b = await api(`/api/projects/${pr.id}/aibooster`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const intro = `<div class="card geo-intro"><div><h2 style="margin:0">🚀 AI Booster: get recommended by AI</h2><p class="muted" style="margin:4px 0 0;font-size:13px">No tool can force ChatGPT, Gemini or Claude to name you. They recommend businesses they keep finding on sources they trust. This shows where the AI looked when it recommended someone else, and what to do so it finds you there next time.</p></div>
    <a class="btn secondary" href="#/project?id=${pr.id}&tab=aivis">Run a new AI check</a></div>`;
  if (!b.checked) { el.innerHTML = intro + `<div class="card section"><p>No AI checks yet. Open <a href="#/project?id=${pr.id}&tab=aivis">AI visibility</a>, add the questions your customers ask, and run a check. Then come back here for your to-do list.</p></div>`; return; }
  const ICON = { directory: "📇", list: "🏆", news: "📰", forum: "💬", site: "🔎" };
  const ST = { done: ["✓ Done", "pass"], waiting: ["⏳ Waiting", "warn"], todo: ["To do", "fail"] };
  const act = (t, i) => t.action === "listings" ? `<a class="btn secondary small" href="#/listings">Open listings</a>`
    : t.action === "outreach" ? `<button class="btn secondary small" data-out="${i}">+ Add to outreach</button>`
    : t.action === "content" ? `<a class="btn secondary small" href="https://${esc(t.domain)}" target="_blank" rel="noopener">Open the page ↗</a>` : `<a class="btn secondary small" href="https://${esc(t.domain)}" target="_blank" rel="noopener">Open ↗</a>`;
  el.innerHTML = intro + `<div class="kpis section">${kpi("AI mentions you", b.share == null ? "–" : b.share + "%", `in ${b.checked} questions checked`, true)}
      ${kpi("Questions you're missing", b.missed, "the AI named someone else")}${kpi("Things to do", b.tasks.filter((t) => t.status !== "done").length, "from the sources the AI used")}
      ${kpi("Engines checked", b.engines.length, b.engines.map((e) => AI_ENG[e] || e).join(", ") || "–")}</div>
    <div class="grid g2" style="grid-template-columns:1.6fr 1fr"><div class="card"><div class="card-head"><h2>Your to-do list</h2></div>
      ${b.tasks.length ? b.tasks.map((t, i) => `<div class="check-row"><span class="check-icon ${ST[t.status][1]}">${ICON[t.kind] || "•"}</span><div class="grow" style="min-width:0">
        <b>${esc(t.title)}</b> <span class="muted" style="font-size:12px">· used in ${t.count} answer${t.count > 1 ? "s" : ""} · ${ST[t.status][0]}</span>
        <div class="d">${esc(t.why)}</div><div class="muted" style="font-size:12px" dir="auto">e.g. “${esc(t.prompts[0] || "")}”</div>
        <div class="task-actions">${act(t, i)}</div></div></div>`).join("") : `<p class="muted">The AI didn't show its sources for the questions you're missing. Run the check again with Google AI turned on.</p>`}</div>
      <div><div class="card"><h2>Who the AI named instead</h2>${b.rivals.length ? b.rivals.map((r) => `<div class="check-row"><span class="check-icon warn">${r.count}</span><div><b dir="auto">${esc(r.name)}</b></div></div>`).join("") : '<p class="muted">No other businesses named yet.</p>'}</div>
        <div class="card section"><h2>Answers for your website</h2><p class="muted" style="font-size:13px;margin-top:0">Short, direct answers to the questions you're missing, with FAQ schema, so AI can quote your site. Facts come only from your listings; anything missing is marked [ADD].</p>
          <button class="btn small" id="bAns" ${b.missed ? "" : "disabled"}>✨ Write ${Math.min(b.missed, 6)} answers</button><div id="bAnsOut"></div></div>
        <p class="muted" style="font-size:12px">${b.not_checked.length > 1 ? esc(b.not_checked.slice(0, -1).join(", ")) + " aren't checked yet" + (STATUS.dfs ? " (run a new check)" : " (connect DataForSEO to check them)") + ". " : ""}Copilot isn't checked directly, but it leans on the same sources.</p></div></div>`;
  el.querySelectorAll("[data-out]").forEach((x) => (x.onclick = async () => {
    const t = b.tasks[Number(x.dataset.out)];
    x.disabled = true;
    try { await api(`/api/outreach`, { method: "POST", body: [{ name: t.domain, site: t.domain, page_url: t.url || `https://${t.domain}`, kind: t.kind === "news" ? "Local news" : "Best-of list", why: `AI used this source to answer: ${t.prompts[0] || ""}`, status: "todo" }] }); x.textContent = "✓ Added"; toast("Added to Outreach."); }
    catch (e) { toast(e.message, true); x.disabled = false; }
  }));
  const ab = $("#bAns");
  if (ab) ab.onclick = async () => {
    if (!aiGuard()) return;
    ab.disabled = true; $("#bAnsOut").innerHTML = aiThinking("Writing answers from your business facts…");
    try {
      const r = await api(`/api/projects/${pr.id}/aibooster/answers`, { method: "POST", body: {} });
      if (!r.items.length) { $("#bAnsOut").innerHTML = '<p class="muted">Nothing to write.</p>'; return; }
      const html = r.items.map((x) => `<h3>${esc(x.question)}</h3>\n<p>${esc(x.answer)}</p>`).join("\n");
      const schema = '<script type="application/ld+json">' + r.items[0].schema + "<\/script>";
      $("#bAnsOut").innerHTML = r.items.map((x) => `<div class="section"><b dir="auto">${esc(x.question)}</b><p dir="auto" style="margin:4px 0">${esc(x.answer)}</p><div class="muted" style="font-size:12px">Put it on: ${esc(x.page_hint || "")}</div></div>`).join("")
        + `<div class="task-actions"><button class="link-btn" id="bCH">Copy HTML</button> <button class="link-btn" id="bCS">Copy FAQ schema</button></div>`;
      $("#bCH").onclick = () => copyText(html); $("#bCS").onclick = () => copyText(schema);
    } catch (e) { $("#bAnsOut").innerHTML = errorBox(e); }
    ab.disabled = false;
  };
}

async function projectGEO(pr, el) {
  el.innerHTML = loading();
  let g;
  try { g = await api(`/api/projects/${pr.id}/geo`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const r = g.report;
  const intro = `<div class="card geo-intro"><div><h2 style="margin:0">🧠 GEO — get recommended by AI</h2><p class="muted" style="margin:4px 0 0;font-size:13px">ChatGPT, Google AI Overviews, Gemini and Perplexity quote pages that answer clearly, show facts, use FAQ/schema and let AI crawlers in. RankScope checks your pages and ${g.connected ? "fixes them through Autopilot" : "writes the fixes for you"}.</p></div>
    <button class="btn" id="geoRun">${r ? "Re-check" : "Check my site"}</button></div>`;
  if (!r) { el.innerHTML = intro; bindRun(); return; }
  const fails = (id) => r.pages.filter((x) => !x.checks.find((c) => c.id === id).ok).length;
  el.innerHTML = intro + `<div class="kpis section">${kpi("GEO score", r.score + "/100", "how ready your site is for AI search", true)}
      ${kpi("AI crawlers blocked", r.blocked.length, r.blocked.length ? r.blocked.slice(0, 2).join(", ") : "all allowed ✓")}
      ${kpi("llms.txt", r.site.llms_txt ? "✓ found" : "missing", "a summary file for AI engines")}${kpi("Pages without FAQ", fails("faq"), `of ${r.pages.length} checked`)}${kpi("Pages without schema", fails("schema"))}</div>
    <div class="grid g2" style="grid-template-columns:1.6fr 1fr"><div class="card"><div class="card-head"><h2>Your pages</h2>${g.connected ? '<button class="btn small" id="geoFixAll">✨ Fix the 3 weakest pages</button>' : ""}</div><div id="geoPages"></div></div>
      <div><div class="card"><h2>AI crawlers</h2>${Object.entries(r.site.robots).map(([b, v]) => `<div class="check-row"><span class="check-icon ${v.allowed ? "pass" : "fail"}">${v.allowed ? "✓" : "✕"}</span><div><b>${esc(v.label)}</b><div class="d">${esc(b)}${v.allowed ? "" : " — blocked in robots.txt"}</div></div></div>`).join("")}
        ${r.blocked.length ? `<p class="muted" style="font-size:12px">Blocked bots can't read your site, so their AI can't recommend you. Remove the “Disallow” lines for them in robots.txt (or in your SEO plugin).</p>` : ""}</div>
        <div class="card section"><h2>llms.txt</h2><p class="muted" style="font-size:13px;margin-top:0">${r.site.llms_txt ? "✓ Your site has an llms.txt file." : "A short file at yoursite.com/llms.txt that tells AI engines who you are and which pages matter."}</p>
          <button class="btn secondary small" id="llmsGo">✨ ${r.site.llms_txt ? "Rewrite" : "Write"} llms.txt</button><div id="llmsOut"></div></div></div></div>
    <p class="muted" style="font-size:12px">Checked ${ago(r.checked)}. Track the effect in <a href="#/project?id=${pr.id}&tab=aivis">AI visibility</a>.</p>`;
  bindRun();
  $("#geoPages").innerHTML = r.pages.map((x, i) => `<div class="geo-page"><div class="score-dot" style="background:${scoreColor(x.score)}">${x.score}</div><div class="grow" style="min-width:0">
      <div>${urlCell(x.url)}</div><div class="muted" style="font-size:12px">${esc(x.title)} · ${num(x.words)} words${x.schemas.length ? " · schema: " + x.schemas.map(esc).join(", ") : ""}</div>
      <div class="geo-checks">${x.checks.map((c) => `<span class="geo-c ${c.ok ? "ok" : "no"}" title="${esc(c.tip)}">${c.ok ? "✓" : "✕"} ${esc(c.title)}</span>`).join("")}</div>
      <div class="task-actions"><button class="btn secondary small" data-gfix="${i}">✨ ${g.connected ? "Fix with Autopilot" : "Write the fixes"}</button></div><div class="ai-answer hidden"></div></div></div>`).join("");
  $("#geoPages").querySelectorAll("[data-gfix]").forEach((b) => (b.onclick = async () => {
    if (!aiGuard()) return;
    const x = r.pages[Number(b.dataset.gfix)], box = b.closest(".grow").querySelector(".ai-answer");
    box.classList.remove("hidden"); box.innerHTML = aiThinking("Writing GEO fixes for this page…"); b.disabled = true;
    try {
      const res = await api(`/api/projects/${pr.id}/geo/fix`, { method: "POST", body: { url: x.url } });
      if (res.manual) {
        const m = res.manual;
        box.innerHTML = `<b>Answer-first summary</b> (put it at the top of the page):<p dir="auto">${esc(m.summary)}</p><button class="link-btn" data-c="s">Copy</button>
          <h3>FAQ section</h3><div class="new-html" dir="auto">${m.faq_html}</div><button class="link-btn" data-c="h">Copy HTML</button>
          <h3>FAQ schema</h3><pre class="code-mini">${esc('<script type="application/ld+json">' + m.faq_schema + "</script>")}</pre><button class="link-btn" data-c="j">Copy code</button>`;
        box.querySelector('[data-c="s"]').onclick = () => copyText(m.summary);
        box.querySelector('[data-c="h"]').onclick = () => copyText(m.faq_html);
        box.querySelector('[data-c="j"]').onclick = () => copyText('<script type="application/ld+json">' + m.faq_schema + "</script>");
      } else box.innerHTML = res.queued ? `✓ ${res.queued} fix${res.queued > 1 ? "es" : ""} prepared. Safe ones go live by themselves; the page text waits for you in <a href="#/project?id=${pr.id}&tab=autopilot">Autopilot</a>.` : "Nothing new to fix on this page (fixes already prepared).";
    } catch (e) { box.innerHTML = errorBox(e); }
    b.disabled = false;
  }));
  if ($("#geoFixAll")) $("#geoFixAll").onclick = async () => {
    if (!aiGuard()) return;
    $("#geoFixAll").disabled = true; $("#geoFixAll").textContent = "Writing fixes…";
    try { const res = await api(`/api/projects/${pr.id}/geo/fix`, { method: "POST", body: {} }); toast(`${res.queued} GEO fixes prepared — see Autopilot.`); location.hash = `#/project?id=${pr.id}&tab=autopilot`; }
    catch (e) { toast(e.message, true); $("#geoFixAll").disabled = false; }
  };
  $("#llmsGo").onclick = async () => {
    if (!aiGuard()) return;
    $("#llmsOut").innerHTML = aiThinking("Writing llms.txt…");
    try { const t = (await api(`/api/projects/${pr.id}/geo/llms`, { method: "POST" })).text; $("#llmsOut").innerHTML = `<pre class="code-mini" dir="auto">${esc(t)}</pre><button class="btn secondary small" id="llmsCp">Copy</button><p class="muted" style="font-size:12px">${g.connected ? "On WordPress, Autopilot publishes it for you. " : ""}Otherwise upload it as <b>llms.txt</b> to your site's main folder.</p>`; $("#llmsCp").onclick = () => copyText(t); }
    catch (e) { $("#llmsOut").innerHTML = errorBox(e); }
  };
  function bindRun() {
    $("#geoRun").onclick = async () => { $("#geoRun").disabled = true; $("#geoRun").textContent = "Checking pages…"; try { await api(`/api/projects/${pr.id}/geo/audit`, { method: "POST" }); } catch (e) { toast(e.message, true); } projectGEO(pr, el); };
  }
}

// ===== Link Building tab =====
const LSTAT = { new: ["New", ""], drafted: ["Email ready", "warning"], contacted: ["Contacted", "informational"], replied: ["Replied!", "transactional"], won: ["Link live 🎉", "transactional"], lost: ["No", "error"], skip: ["Skipped", ""] };
async function projectLinks(pr, el, p) {
  el.innerHTML = loading();
  let d;
  try { d = await api(`/api/projects/${pr.id}/links`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const f = p.lf || "todo";
  const c = d.counts;
  el.innerHTML = `${d.email ? "" : `<div class="card vol-note">To send outreach emails, add a Gmail account to send from in <a href="#/outreach">Link building → Outreach → Sending accounts</a> (free). Until then you can copy the emails or use contact forms.</div>`}
    <div class="kpis">${kpi("Prospects", num(d.items.length), "sites that could link to you", true)}${kpi("Contacted", num((c.contacted || 0) + (c.replied || 0) + (c.won || 0) + (c.lost || 0)), `${d.sent_today}/${d.cap} emails today`)}${kpi("Replies", num(c.replied || 0))}${kpi("Links won", num(c.won || 0), "checked automatically every day")}</div>
    <div class="card"><div class="card-head"><div class="tabs" style="margin:0;border:0">${[["todo", "To do"], ["contacted", "Waiting"], ["won", "Won"], ["all", "All"]].map(([k, l]) => `<a class="tab ${k === f ? "active" : ""}" href="#/project?id=${pr.id}&tab=links&lf=${k}">${l}</a>`).join("")}</div>
      <div style="display:flex;gap:6px"><button class="btn secondary small" id="lkAdd">+ Add a site</button><button class="btn secondary small" id="lkVer">Check for new links</button><button class="btn small" id="lkFind">🔎 Find link opportunities</button></div></div>
      <div class="auto-box"><div class="grow"><b>🤖 Auto outreach</b> <span class="chip ${d.auto.on ? "transactional" : ""}">${d.auto.on ? "On" : "Off"}</span>
          <div class="muted" style="font-size:12px;margin-top:2px">Every day RankScope finds sites, writes a personal email with AI and sends it from the email chosen under Send from, plus one follow-up after 5 days. Skips directories and competing businesses. Stops when someone replies.${d.auto.last ? " Last run " + ago(d.auto.last) + "." : ""}</div></div>
        <label style="font-size:12px;display:flex;gap:4px;align-items:center;min-width:0;max-width:100%">Send from <select id="lkFrom" style="min-width:0;max-width:100%;flex:1">${d.accounts.length > 1 || !d.accounts.length ? `<option value="">${d.accounts.length ? "Choose an email…" : "No email yet"}</option>` : ""}${d.accounts.map((a) => `<option value="${esc(a)}" ${a === d.sender || (d.accounts.length === 1 && !d.sender) ? "selected" : ""}>${esc(a)}</option>`).join("")}${d.admin ? '<option value="+">+ Add another email…</option>' : ""}</select></label>
        <select id="lkDaily">${[3, 5, 10].map((n) => `<option value="${n}" ${n === d.auto.daily ? "selected" : ""}>${n} emails / day</option>`).join("")}</select>
        <button class="btn small ${d.auto.on ? "secondary" : ""}" id="lkAuto">${d.auto.on ? "Turn off" : "Turn on"}</button>${d.auto.on ? '<button class="btn secondary small" id="lkAutoRun">Run now</button>' : ""}</div>
      <div id="lkAddMail" class="card" style="display:none;margin:0 0 10px"><b style="font-size:13px">Add another email to send from</b>
        <p class="muted" style="font-size:12px;margin:2px 0 6px">A Gmail address and its 16-letter <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">App Password</a> (not the normal password). RankScope checks it with Gmail before saving.</p>
        <div style="display:flex;gap:6px;flex-wrap:wrap"><input type="text" id="lkMailE" placeholder="name@gmail.com" style="flex:1;min-width:170px" autocomplete="off"><input type="password" id="lkMailP" placeholder="its 16-letter App Password" style="flex:1;min-width:170px" autocomplete="new-password"><button type="button" class="btn small" id="lkMailSave">Add</button><button type="button" class="btn secondary small" id="lkMailX">Cancel</button></div></div>
      <div id="lkMsg"></div>${d.followups.length ? `<div class="vol-note card" style="margin:0 0 10px">⏰ ${d.followups.length} contacted site${d.followups.length > 1 ? "s haven't" : " hasn't"} answered in 5+ days — a short follow-up often gets the link.</div>` : ""}
      <div id="lkList"></div>
      ${srcNote("White-hat only: RankScope finds real sites and helps you ask them personally. It never creates spam links (comments, link farms, paid links) — those get sites penalised by Google.")}</div>`;
  const items = d.items.filter((x) => f === "all" ? true : f === "todo" ? ["new", "drafted", "replied"].includes(x.status) : f === "contacted" ? x.status === "contacted" : x.status === "won");
  $("#lkList").innerHTML = items.length ? items.map((x) => `<div class="lk" data-id="${x.id}"><div class="lk-head"><span class="chip ${LSTAT[x.status][1]}">${LSTAT[x.status][0]}</span><b>${esc(x.domain)}</b>${x.score != null ? `<span class="muted" style="font-size:12px">authority ${x.score}</span>` : ""}<span class="chip">${esc(d.types[x.kind] || x.kind)}</span>
        <span class="spacer" style="flex:1"></span>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener" style="font-size:12px">Open page ↗</a>` : ""}</div>
      <div class="muted" style="font-size:12px;margin:2px 0 6px">${esc(x.reason)}${x.link_url ? ` · <a href="${esc(x.link_url)}" target="_blank" rel="noopener">your link ↗</a>` : ""}</div>
      ${x.body ? `<div class="lk-mail"><div class="form-grid" style="max-width:none"><label>To<input type="text" class="lk-to" value="${esc(x.email || "")}" placeholder="${x.contact_url ? "no email — use the contact form" : "email address"}"></label>
        <label>Subject<input type="text" class="lk-sub" value="${esc(x.subject || "")}" dir="auto"></label><label>Message<textarea class="lk-body" rows="7" dir="auto">${esc(x.body)}</textarea></label></div></div>` : ""}
      <div class="task-actions">${x.status === "won" ? "" : x.body ? `${x.email ? `<button class="btn small" data-a="send">${x.sent_at ? "Send follow-up" : "Send"}</button>` : ""}<button class="btn secondary small" data-a="copy">Copy email</button>${x.contact_url ? `<a class="btn secondary small" href="${esc(x.contact_url)}" target="_blank" rel="noopener">Contact form ↗</a>` : ""}<button class="btn secondary small" data-a="redraft">✨ Rewrite</button>`
        : `<button class="btn small" data-a="draft">✨ Write outreach email</button>`}
        ${d.followups.includes(x.id) ? '<button class="btn small" data-a="followup">✨ Write follow-up</button>' : ""}
        <select class="lk-st">${Object.entries(LSTAT).map(([k, [l]]) => `<option value="${k}" ${k === x.status ? "selected" : ""}>${l}</option>`).join("")}</select></div></div>`).join("")
    : `<div class="empty">${d.items.length ? "Nothing here." : "Press <b>Find link opportunities</b> — RankScope searches for sites that could link to you."}</div>`;
  $("#lkList").querySelectorAll(".lk").forEach((row) => {
    const id = row.dataset.id, x = d.items.find((i) => String(i.id) === id);
    const save = async () => { if (!row.querySelector(".lk-body")) return; await api(`/api/links/${id}`, { method: "POST", body: { email: row.querySelector(".lk-to").value, subject: row.querySelector(".lk-sub").value, body: row.querySelector(".lk-body").value } }); };
    row.querySelector(".lk-st").onchange = async (e) => { await api(`/api/links/${id}`, { method: "POST", body: { status: e.target.value } }); projectLinks(pr, el, p); };
    row.querySelectorAll("[data-a]").forEach((b) => (b.onclick = async () => {
      const a = b.dataset.a;
      if (a === "copy") { await save(); return copyText(`${row.querySelector(".lk-sub").value}\n\n${row.querySelector(".lk-body").value}`); }
      if (["draft", "redraft", "followup"].includes(a) && !aiGuard()) return;
      b.disabled = true; const old = b.textContent; b.textContent = a === "send" ? "Sending…" : "Writing…";
      try {
        if (a === "send") { await save(); if (!confirm(`Send this email to ${row.querySelector(".lk-to").value} from your Gmail?`)) { b.disabled = false; b.textContent = old; return; } await api(`/api/links/${id}/send`, { method: "POST" }); toast("Sent from your Gmail ✓"); }
        else await api(`/api/links/${id}/draft`, { method: "POST", body: { followup: a === "followup" } });
        projectLinks(pr, el, p);
      } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = old; }
    }));
  });
  $("#lkFrom").onchange = async (e) => {
    if (e.target.value === "+") { e.target.value = d.sender; $("#lkAddMail").style.display = ""; $("#lkMailE").focus(); return; }
    try { await api(`/api/projects/${pr.id}/links/sender`, { method: "POST", body: { sender: e.target.value } }); toast(e.target.value ? `${pr.domain} now sends from ${e.target.value}.` : "Saved."); d.sender = e.target.value; }
    catch (err) { toast(err.message, true); e.target.value = d.sender; }
  };
  $("#lkMailX").onclick = () => { $("#lkAddMail").style.display = "none"; };
  $("#lkMailSave").onclick = async () => {
    const em = $("#lkMailE").value.trim(); $("#lkMailSave").disabled = true; $("#lkMailSave").textContent = "Checking with Gmail…";
    try { await api("/api/email/accounts", { method: "POST", body: { email: em, password: $("#lkMailP").value } });
      await api(`/api/projects/${pr.id}/links/sender`, { method: "POST", body: { sender: em } }); toast(`Connected. ${pr.domain} now sends from ${em}.`); projectLinks(pr, el, p); }
    catch (err) { toast(err.message, true); $("#lkMailSave").disabled = false; $("#lkMailSave").textContent = "Add"; }
  };
  $("#lkAuto").onclick = async () => {
    const from = $("#lkFrom").value;
    if (!d.auto.on && (!from || from === "+")) { toast("Choose which email this site sends from first.", true); return; }
    if (!d.auto.on && !confirm(`Turn on Auto outreach? RankScope will send up to ${$("#lkDaily").value} outreach emails a day from ${from}, written by AI, without asking each time. You can turn it off anytime.`)) return;
    try { await api(`/api/projects/${pr.id}/links/auto`, { method: "POST", body: { enabled: !d.auto.on, daily: Number($("#lkDaily").value), ...(d.auto.on ? {} : { sender: from }) } }); toast(d.auto.on ? "Auto outreach is off." : "Auto outreach is on — first emails go out within the hour."); }
    catch (e) { toast(e.message, true); }
    projectLinks(pr, el, p);
  };
  $("#lkDaily").onchange = async () => { if (d.auto.on) { await api(`/api/projects/${pr.id}/links/auto`, { method: "POST", body: { enabled: true, daily: Number($("#lkDaily").value) } }); toast("Saved."); } };
  if ($("#lkAutoRun")) $("#lkAutoRun").onclick = async () => {
    $("#lkAutoRun").disabled = true; $("#lkMsg").innerHTML = loading("Finding sites, writing and sending emails… (a few minutes)");
    try { const r = await api(`/api/projects/${pr.id}/links/auto/run`, { method: "POST" }); toast(`${r.sent} emails and ${r.followups} follow-ups sent${r.found ? `, ${r.found} new sites found` : ""}.`); if (r.errors.length) toast(r.errors[0], true); }
    catch (e) { toast(e.message, true); }
    projectLinks(pr, el, p);
  };
  $("#lkFind").onclick = async () => {
    $("#lkFind").disabled = true;
    $("#lkMsg").innerHTML = loading("Searching for sites that could link to you (1–3 minutes)…");
    try { const r = await api(`/api/projects/${pr.id}/links/find`, { method: "POST" }); toast(`${r.added} new link opportunities found.`); if (r.notes.length) toast(r.notes[0], true); }
    catch (e) { toast(e.message, true); }
    projectLinks(pr, el, p);
  };
  $("#lkVer").onclick = async () => { $("#lkVer").disabled = true; try { const r = await api(`/api/projects/${pr.id}/links/verify`, { method: "POST" }); toast(r.won ? `🎉 ${r.won} new link(s) found!` : r.replies ? `📬 ${r.replies} new repl${r.replies > 1 ? "ies" : "y"} — check your Gmail.` : "No new links or replies yet — checked again automatically every day."); } catch (e) { toast(e.message, true); } projectLinks(pr, el, p); };
  $("#lkAdd").onclick = async () => { const u = prompt("Website or page that could link to you:"); if (!u) return; try { await api(`/api/projects/${pr.id}/links/add`, { method: "POST", body: { url: u } }); projectLinks(pr, el, p); } catch (e) { toast(e.message, true); } };
}
