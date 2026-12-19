/* Site Explorer (Ahrefs-style: one page per domain with tabs) + smart search bar + sidebar groups. */

// ---------- helpers ----------
const SE_TABS = [["overview", "Overview"], ["keywords", "Organic keywords"], ["pages", "Top pages"], ["backlinks", "Backlinks"], ["competitors", "Competitors"]];
const cleanDomain = (v) => String(v || "").trim().replace(/^https?:\/\//i, "").replace(/^www\./i, "").split(/[/?#]/)[0].toLowerCase();
const queryKind = (v) => {
  v = String(v || "").trim();
  if (!v) return "";
  if (/\s/.test(v)) return "keyword";
  if (/^https?:\/\//i.test(v) || /^[a-z0-9-]+(\.[a-z0-9-]+)+\/.+/i.test(v)) return "url";
  if (/^(www\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,24}$/i.test(v)) return "domain";
  return "keyword";
};
const favColor = (d) => { let h = 0; for (const c of d) h = (h * 31 + c.charCodeAt(0)) % 360; return `hsl(${h} 55% 45%)`; };
const metric = (label, value, note = "", dim = false) => `<div class="metric"><div class="l">${label}</div><div class="v ${dim ? "dim" : ""}">${value}</div><div class="n">${note}</div></div>`;
const seLink = (d, tab) => `#/explorer?${qs({ d, ...(tab && tab !== "overview" ? { tab } : {}) })}`;
const kwLinkSE = (k) => `<a href="#/kwoverview?q=${encodeURIComponent(k)}">${esc(k)}</a>`;
const needsDfs = (msg) => /dataforseo/i.test(msg || "")
  ? `<div class="card vol-note">This needs DataForSEO (pay-as-you-go Google data). <a href="#/settings">Connect it in Settings →</a></div>`
  : `<div class="card vol-note">${esc(msg)}</div>`;
const posChip = (p) => (p == null ? "—" : `<span class="pos" style="color:${p <= 3 ? "var(--good)" : p <= 10 ? "var(--blue)" : "var(--ink-2)"}">${p}</span>`);

// cache the overview per domain + database while you switch tabs, so tabs don't refetch (or re-spend) it
const seCache = new Map();
async function seOverview(d) {
  const key = `${d}|${loc().location}`;
  if (!seCache.has(key)) seCache.set(key, api(`/api/domain/overview?${qs({ domain: d, ...loc() })}`, { keep: true }).catch((e) => { seCache.delete(key); throw e; }));
  return seCache.get(key);
}

// ---------- Site Explorer ----------
views.explorer = async (p) => {
  const d = cleanDomain(p.d);
  const tab = SE_TABS.some(([k]) => k === p.tab) ? p.tab : "overview";
  if (!d) {
    const recent = store.get("recentSearches", []).filter((x) => x.kind !== "keyword").slice(0, 8);
    view.innerHTML = `<h1>Site Explorer</h1><p class="sub">Everything about any website on one page: authority, organic keywords and traffic, top pages, backlinks and competitors.</p>
      <form class="searchbar" id="sef"><input type="text" id="seq" placeholder="Enter a domain, e.g. competitor.com" autofocus><button class="btn">Explore</button></form>
      ${recent.length ? `<div class="card"><h2>Recently explored</h2><div class="recent">${recent.map((x) => `<a href="${seLink(x.q)}">${esc(x.q)}</a>`).join("")}</div></div>` : ""}`;
    $("#sef").onsubmit = (e) => { e.preventDefault(); const v = cleanDomain($("#seq").value); if (v) location.hash = seLink(v); };
    return;
  }
  view.innerHTML = `<div class="se-head"><div class="se-fav" style="background:${favColor(d)}">${esc(d[0].toUpperCase())}</div>
      <div><h1>${esc(d)}</h1><p class="sub" id="seSub">Site Explorer · ${esc(locName(loc().location))} database</p></div>
      <div class="se-actions"><a class="btn secondary small" href="https://${esc(d)}" target="_blank" rel="noopener">Visit site ↗</a>
        <a class="btn secondary small" href="#/compare?d=${encodeURIComponent(d)}">Compare</a><button class="btn small" id="seTrack">Track this site</button></div></div>
    <div class="se-tabs">${SE_TABS.map(([k, l]) => `<a href="${seLink(d, k)}" class="${k === tab ? "on" : ""}">${l}</a>`).join("")}</div>
    <div id="out"></div>`;
  $("#seTrack").onclick = () => { location.hash = `#/projects?new=${encodeURIComponent(d)}`; };
  const out = $("#out");
  const mine = navSeq;
  const live = () => mine === navSeq;
  try {
    await ({ overview: seTabOverview, keywords: seTabKeywords, pages: seTabPages, backlinks: seTabBacklinks, competitors: seTabCompetitors }[tab])(d, out, live);
  } catch (e) { if (live()) out.innerHTML = errorBox(e); }
};

async function seTabOverview(d, out, live) {
  out.innerHTML = loading(`Analysing ${d}… (10–20 seconds the first time)`);
  const r = await seOverview(d);
  if (!live()) return;
  const m = r.market && !r.market.error ? r.market : null, o = m?.overview;
  const pr = r.profile || {};
  const auth = r.authority;
  out.innerHTML = `
    <div class="metrics">
      <div class="metric"><div class="l">Authority</div><div class="dr-ring" style="--v:${auth ?? 0}"><b>${auth ?? "—"}</b></div><div class="n">${esc(r.authority_source || "0–100")}</div></div>
      ${o ? metric("Organic keywords", `<a href="${seLink(d, "keywords")}">${fmt(o.keywords)}</a>`, `${fmt(o.top10)} in top 10 · ${fmt(o.top3)} in top 3`)
          + metric("Organic traffic", fmt(o.traffic), "est. visits / month")
          + metric("Traffic value", "$" + fmt(o.traffic_value), "same clicks bought as ads")
          + metric("Paid keywords", fmt(o.paid_keywords), o.paid_traffic ? fmt(o.paid_traffic) + " paid visits" : "Google Ads")
        : metric("Organic keywords &amp; traffic", `<a href="#/settings" style="font-size:14px">Connect DataForSEO →</a>`, "Google keywords, traffic and value for any site")
          + metric("Popularity", rankText(r.rank), "Tranco top-1M rank")}
      ${metric("Pages", num(r.page_count), `${num(r.recent_pages)} updated in 90 days`)}
    </div>
    ${r.market && r.market.error ? needsDfs(r.market.error) : ""}
    ${m ? `<div class="grid se-split">
        <div class="card"><div class="card-head"><h2>Organic traffic &amp; keywords</h2><div class="seg" id="seRange"><button data-n="6">6M</button><button data-n="12" class="on">1Y</button><button data-n="0">All</button></div></div>
          <div class="chart-box" style="height:230px"><canvas id="seHist"></canvas></div></div>
        <div class="card"><h2>Keyword positions</h2>${posBuckets(o.positions)}<div class="chart-box" style="height:150px;margin-top:10px"><canvas id="sePos"></canvas></div></div></div>
      <div class="grid se-split section">
        <div class="card"><div class="card-head"><h2>Top organic keywords</h2><a href="${seLink(d, "keywords")}">View all ${fmt(o.keywords)} →</a></div><div id="seKw"></div></div>
        <div class="card"><div class="card-head"><h2>Organic competitors</h2><a href="${seLink(d, "competitors")}">All →</a></div><div id="seComp"></div></div></div>`
      : `<div class="card"><div class="card-head"><h2>Organic competitors</h2><a href="${seLink(d, "competitors")}">All →</a></div><div id="seComp"></div></div>`}
    <div class="grid g2 section">
      <div class="card"><h2>Homepage SEO</h2><table>
        <tr><td class="muted">Title</td><td>${esc(pr.title) || '<span class="down">missing</span>'}</td></tr>
        <tr><td class="muted">Meta description</td><td>${esc((pr.meta_description || "").slice(0, 160)) || '<span class="down">missing</span>'}</td></tr>
        <tr><td class="muted">H1</td><td>${(pr.h1 || []).map(esc).join(" · ") || '<span class="down">missing</span>'}</td></tr>
        <tr><td class="muted">HTTPS · Mobile</td><td>${pr.https ? "✓" : '<span class="down">✕</span>'} HTTPS · ${pr.viewport ? "✓" : '<span class="down">✕</span>'} viewport</td></tr>
        <tr><td class="muted">Structured data</td><td>${(pr.schema || []).map(esc).join(", ") || '<span class="muted">none</span>'}</td></tr>
        <tr><td class="muted">Speed</td><td>${pr.load_time ?? "—"}s · ${num(pr.size_kb)} KB</td></tr></table>
        <p style="margin:10px 0 0"><a href="#/audit">Run a full Site Audit →</a></p></div>
      <div class="card"><h2>Site profile</h2><table>
        <tr><td class="muted">Online since</td><td>${esc(r.wayback?.first_seen || "—")}</td></tr>
        <tr><td class="muted">Popularity</td><td>${rankText(r.rank)}</td></tr>
        <tr><td class="muted">Built with</td><td>${(pr.tech || []).map(esc).join(", ") || "—"}</td></tr>
        <tr><td class="muted">Ad platforms</td><td>${(pr.ads || []).map(esc).join(", ") || "none found"}</td></tr>
        <tr><td class="muted">Social</td><td>${(pr.socials || []).map((s) => `<a href="https://${esc(s)}" target="_blank" rel="noopener">${esc(s)}</a>`).join(" · ") || "—"}</td></tr></table></div>
    </div>`;
  if (m) {
    const drawHist = (n) => {
      const h = n ? m.history.slice(-n) : m.history;
      const old = charts.find((c) => c.canvas === $("#seHist")); if (old) { old.destroy(); charts = charts.filter((c) => c !== old); }
      if (h.length < 2) { $("#seHist").parentElement.innerHTML = `<div class="empty">Not enough history yet.</div>`; return; }
      charts.push(new Chart($("#seHist"), { type: "line", data: { labels: h.map((x) => x.date), datasets: [
        { label: "Traffic", data: h.map((x) => x.traffic), borderColor: "#ff642d", backgroundColor: "#ff642d14", fill: true, tension: .3, pointRadius: 0, yAxisID: "y" },
        { label: "Keywords", data: h.map((x) => x.keywords), borderColor: "#2563eb", tension: .3, pointRadius: 0, yAxisID: "y1" }] },
        options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { position: "bottom", labels: { boxWidth: 10 } } },
          scales: { y: { grid: { color: "#eef1f6" }, ticks: { callback: (v) => fmt(v) } }, y1: { position: "right", grid: { display: false }, ticks: { callback: (v) => fmt(v) } }, x: { grid: { display: false } } } } }));
    };
    drawHist(12);
    $("#seRange").querySelectorAll("button").forEach((b) => (b.onclick = () => { $("#seRange").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); drawHist(Number(b.dataset.n)); }));
    const ps = o.positions || {}, lab = { pos_1: "1", pos_2_3: "2–3", pos_4_10: "4–10", pos_11_20: "11–20", pos_21_30: "21–30", pos_31_40: "31–40", pos_41_50: "41–50", pos_51_60: "51–60", pos_61_70: "61–70", pos_71_80: "71–80", pos_81_90: "81–90", pos_91_100: "91–100" };
    charts.push(new Chart($("#sePos"), { type: "bar", data: { labels: Object.keys(ps).map((k) => lab[k] || k), datasets: [{ data: Object.values(ps), backgroundColor: Object.keys(ps).map((k, i) => (i < 3 ? "#2563eb" : "#a9c1f5")), borderRadius: 3 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { grid: { color: "#eef1f6" } }, x: { grid: { display: false }, ticks: { font: { size: 10 } } } } } }));
    const t = makeTable($("#seKw"), { csv: `${d}-top-keywords`, pageSize: 10, rows: m.keywords, selectable: true, columns: [
      { key: "keyword", label: "Keyword", render: (x) => kwLinkSE(x.keyword), cls: "kw" },
      { key: "position", label: "Pos.", num: true, render: (x) => posChip(x.position) },
      { key: "volume", label: "Volume", num: true, render: (x) => num(x.volume) },
      { key: "kd", label: "KD", num: true, render: (x) => kd(x.kd) },
      { key: "traffic", label: "Traffic", num: true, render: (x) => num(x.traffic) },
      { key: "url", label: "URL", render: (x) => urlCell(x.url), cls: "url" }] });
    addTrackButton($("#seKw").parentElement, t);
  }
  seCompetitorTable($("#seComp"), r, d, 8);
}

function posBuckets(ps = {}) {
  const g = (...k) => k.reduce((a, x) => a + (ps[x] || 0), 0);
  const b = [["1–3", g("pos_1", "pos_2_3")], ["4–10", g("pos_4_10")], ["11–20", g("pos_11_20")], ["21–50", g("pos_21_30", "pos_31_40", "pos_41_50")], ["51–100", g("pos_51_60", "pos_61_70", "pos_71_80", "pos_81_90", "pos_91_100")]];
  return `<div class="pos-bars">${b.map(([l, n]) => `<div><b>${fmt(n)}</b><span>${l}</span></div>`).join("")}</div>`;
}

function seCompetitorTable(el, r, d, pageSize = 25) {
  const dfs = r.market && !r.market.error;
  const rows = dfs ? r.market.competitors : r.competitors;
  makeTable(el, { csv: `${d}-competitors`, pageSize, rows, empty: "No competitors found", columns: [
    { key: "domain", label: "Domain", render: (c) => `<a href="${seLink(c.domain)}">${esc(c.domain)}</a>` },
    ...(dfs ? [{ key: "common", label: "Common kw", num: true, render: (c) => fmt(c.common) }, { key: "keywords", label: "Keywords", num: true, render: (c) => fmt(c.keywords) },
      { key: "traffic", label: "Traffic", num: true, render: (c) => fmt(c.traffic) }, { key: "avg_position", label: "Avg. pos.", num: true }]
      : [{ key: "authority", label: "Authority", num: true, render: (c) => c.authority ?? "—" }, { key: "shared", label: "Shared searches", num: true }])] });
}

async function seTabKeywords(d, out, live) {
  out.innerHTML = loading("Loading every keyword this site ranks for…");
  let r;
  try { r = await api(`/api/tools/organic?${qs({ d, ...loc() })}`); } catch (e) { if (live()) out.innerHTML = needsDfs(e.message); return; }
  if (!live()) return;
  const s = r.summary;
  const part = s.shown && s.shown < s.total ? `<p class="se-note">The site ranks for ${fmt(s.total)} keywords; the numbers and table below cover the top ${fmt(s.shown)} by traffic.</p>` : "";
  out.innerHTML = `${part}<div class="metrics">${metric("Keywords", fmt(s.total), "ranking in top 100")}${metric("Traffic", fmt(s.traffic), "est. visits / month")}${metric("Top 3", fmt(s.top3))}${metric("Top 10", fmt(s.top10))}
      ${metric("New", `<span class="up">${fmt(s.new)}</span>`, "since last month")}${metric("Improved", `<span class="up">${fmt(s.up)}</span>`)}${metric("Declined", `<span class="down">${fmt(s.down)}</span>`)}</div>
    <div class="card"><div class="kw-filter">
        <div class="seg" id="kwMove"><button data-f="all" class="on">All</button><button data-f="new">New</button><button data-f="up">Improved</button><button data-f="down">Declined</button></div>
        <input type="text" id="kwInc" placeholder="Include words…" style="width:170px">
        <select id="kwPos"><option value="">Any position</option><option value="3">Top 3</option><option value="10">Top 10</option><option value="20">Top 20</option><option value="50">Top 50</option></select>
        <input type="number" id="kwVol" placeholder="Min volume" min="0">
        <input type="number" id="kwKd" placeholder="Max KD" min="0" max="100">
        <select id="kwInt"><option value="">Any intent</option><option>informational</option><option>commercial</option><option>transactional</option><option>navigational</option></select>
        <span class="se-note" id="kwCount"></span></div><div id="ot"></div></div>`;
  const t = makeTable($("#ot"), { csv: `${d}-organic-keywords`, rows: r.items, pageSize: 100, selectable: true, columns: [
    { key: "keyword", label: "Keyword", render: (x) => kwLinkSE(x.keyword), cls: "kw" },
    { key: "intent", label: "Intent", render: (x) => intent(x.intent) },
    { key: "position", label: "Pos.", num: true, render: (x) => posChip(x.position) },
    { key: "change", label: "Change", num: true, render: (x) => x.is_new ? '<span class="chip">new</span>' : x.is_up ? '<span class="up">▲</span>' : x.is_down ? '<span class="down">▼</span>' : "—" },
    { key: "volume", label: "Volume", num: true, render: (x) => num(x.volume) },
    { key: "kd", label: "KD", num: true, render: (x) => kd(x.kd) },
    { key: "traffic", label: "Traffic", num: true, render: (x) => num(x.traffic) },
    { key: "cpc", label: "CPC", num: true, render: (x) => (x.cpc == null ? "—" : "$" + Number(x.cpc).toFixed(2)) },
    { key: "url", label: "URL", render: (x) => `<a href="${esc(x.url || "")}" target="_blank" rel="noopener" class="muted" style="font-size:12px">${esc((x.url || "").replace(/^https?:\/\/[^/]+/, "") || "/")}</a>` }] });
  addTrackButton($("#ot").parentElement, t);
  let move = "all";
  const apply = () => {
    const inc = $("#kwInc").value.trim().toLowerCase(), pos = Number($("#kwPos").value) || 0, vol = Number($("#kwVol").value) || 0;
    const kdMax = $("#kwKd").value === "" ? null : Number($("#kwKd").value), it = $("#kwInt").value;
    const rows = r.items.filter((x) => (move === "all" || (move === "new" && x.is_new) || (move === "up" && x.is_up && !x.is_new) || (move === "down" && x.is_down))
      && (!inc || inc.split(/\s+/).every((w) => x.keyword.toLowerCase().includes(w))) && (!pos || (x.position && x.position <= pos))
      && (!vol || (x.volume || 0) >= vol) && (kdMax == null || (x.kd != null && x.kd <= kdMax)) && (!it || x.intent === it));
    $("#kwCount").textContent = `${num(rows.length)} of ${num(r.items.length)} keywords`;
    t.setRows(rows);
  };
  $("#kwMove").querySelectorAll("button").forEach((b) => (b.onclick = () => { move = b.dataset.f; $("#kwMove").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); apply(); }));
  ["kwInc", "kwPos", "kwVol", "kwKd", "kwInt"].forEach((id) => ($("#" + id).oninput = apply));
  apply();
}

async function seTabPages(d, out, live) {
  out.innerHTML = loading("Reading pages…");
  const r = await api(`/api/domain/pages?${qs({ domain: d, ...loc() })}`);
  if (!live()) return;
  const src = r.source === "gsc" ? `${GLOGO} Real clicks from your Google Search Console (last 28 days).`
    : r.source === "google" ? "Pages ranked by estimated Google traffic (DataForSEO)." : `${num(r.items.length)} pages from the site's sitemap, newest first. Connect DataForSEO to rank them by traffic.`;
  out.innerHTML = `<div class="card"><p class="se-note" style="margin-top:0">${src}</p><div id="t"></div></div>`;
  const cols = r.source === "google"
    ? [{ key: "url", label: "Page", render: (x) => urlCell(x.url), cls: "url" }, { key: "traffic", label: "Traffic", num: true, render: (x) => num(x.traffic) }, { key: "keywords", label: "Keywords", num: true, render: (x) => num(x.keywords) }]
    : r.source === "gsc"
      ? [{ key: "page", label: "Page", render: (x) => urlCell(x.page), cls: "url" }, { key: "clicks", label: "Clicks", num: true, render: (x) => num(x.clicks) }, { key: "impressions", label: "Impressions", num: true, render: (x) => num(x.impressions) },
         { key: "ctr", label: "CTR", num: true, render: (x) => x.ctr + "%" }, { key: "position", label: "Avg. pos.", num: true }]
      : [{ key: "url", label: "Page", render: (x) => urlCell(x.url), cls: "url" }, { key: "topic", label: "Topic", render: (x) => esc(x.topic) || "—" }, { key: "lastmod", label: "Last updated", render: (x) => esc(x.lastmod || "—") }];
  makeTable($("#t"), { csv: `${d}-top-pages`, rows: r.items, pageSize: 50, columns: cols });
}

async function seTabBacklinks(d, out, live) {
  out.innerHTML = loading("Collecting backlinks…");
  const r = await api(`/api/backlinks?${qs({ domain: d, ...loc() })}`);
  if (!live()) return;
  const dl = r.dfs && !r.dfs.error ? r.dfs : null;
  const own = r.own && !r.own.error ? r.own : null;
  if (!dl && !own) {
    out.innerHTML = `${r.dfs && r.dfs.error ? needsDfs(r.dfs.error) : needsDfs("Backlink data for other sites comes from DataForSEO.")}
      <div class="card section"><h2>Pages mentioning ${esc(d)}</h2><div id="mt"></div></div>`;
  } else {
    const s = dl ? dl.summary : null;
    out.innerHTML = `<div class="metrics">${dl ? metric("Domain rating", drChip(s.dr), "0–100") + metric("Backlinks", fmt(s.backlinks)) + metric("Referring domains", fmt(s.referring_domains)) + metric("Broken backlinks", fmt(s.broken)) + (s.spam_score != null ? metric("Spam score", s.spam_score) : "")
        : metric("Backlinks", num(own.targets.reduce((a, x) => a + x.count, 0)), "Bing Webmaster Tools") + metric("Referring domains", num(r.referring_domains.length)) + metric("Linked pages", num(own.targets.length))}</div>
      <div class="card"><div class="seg" id="blTab" style="margin-bottom:12px"><button data-k="links" class="on">Backlinks</button><button data-k="rd">Referring domains</button>${own ? '<button data-k="an">Anchors</button>' : ""}</div><div id="blt"></div></div>
      <div class="card section"><h2>Pages mentioning ${esc(d)}</h2><div id="mt"></div></div>`;
    const src = dl || { links: own.links, referring_domains: r.referring_domains };
    const defs = {
      links: { rows: src.links.slice().sort((a, b) => (b.dr ?? -1) - (a.dr ?? -1)), columns: [{ key: "url_from", label: "Referring page", render: (x) => urlCell(x.url_from), cls: "url" }, drCol,
        { key: "anchor", label: "Anchor", render: (x) => esc(x.anchor) || '<span class="muted">(empty)</span>' }, { key: "dofollow", label: "Type", render: (x) => (x.dofollow === false ? '<span class="muted">nofollow</span>' : "dofollow") },
        { key: "url_to", label: "Target", render: (x) => urlCell(x.url_to), cls: "url" }, { key: "first_seen", label: "First seen", render: (x) => esc(x.first_seen || "—") }] },
      rd: { rows: src.referring_domains, columns: [{ key: "domain", label: "Domain", render: (x) => `<a href="${seLink(x.domain)}">${esc(x.domain)}</a>` }, drCol,
        { key: "backlinks", label: "Links", num: true, value: (x) => x.backlinks ?? x.links, render: (x) => num(x.backlinks ?? x.links) }, { key: "first_seen", label: "First seen", render: (x) => esc(x.first_seen || "—") }] },
      an: { rows: r.anchors || [], columns: [{ key: "anchor", label: "Anchor text" }, { key: "links", label: "Links", num: true }] } };
    const show = (k) => makeTable($("#blt"), { csv: `${d}-${k}`, pageSize: 25, ...defs[k] });
    show("links");
    $("#blTab").querySelectorAll("button").forEach((b) => (b.onclick = () => { $("#blTab").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); show(b.dataset.k); }));
  }
  if (Array.isArray(r.mentions)) makeTable($("#mt"), { csv: `${d}-mentions`, rows: r.mentions, pageSize: 10, empty: "No mentions found", columns: [
    { key: "domain", label: "Site", render: (x) => esc(x.domain) }, { key: "title", label: "Page", render: (x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a><div class="muted" style="font-size:12px">${esc((x.snippet || "").slice(0, 140))}</div>` }] });
  else $("#mt").innerHTML = errorBox(r.mentions?.error || "Mentions unavailable");
}

async function seTabCompetitors(d, out, live) {
  out.innerHTML = loading("Finding sites that compete for the same searches…");
  const r = await seOverview(d);
  if (!live()) return;
  const dfs = r.market && !r.market.error;
  const rows = dfs ? r.market.competitors : r.competitors;
  out.innerHTML = `<div class="card"><div class="card-head"><h2>Organic competitors</h2>${rows.length ? `<a class="btn secondary small" href="#/compare?d=${[d, ...rows.slice(0, 3).map((c) => c.domain)].map(encodeURIComponent).join(",")}">Compare top 3</a>` : ""}</div>
    <div id="ct"></div><p class="se-note">${dfs ? "Sites ranking for the most of the same Google keywords (DataForSEO)." : "Found with live web searches for this site's main topics (DuckDuckGo / Bing). Connect DataForSEO for Google-based competitors."}</p></div>
    ${dfs && rows.length ? `<div class="card section"><h2>Keyword overlap</h2><div class="chart-box" style="height:${Math.max(160, rows.slice(0, 10).length * 28)}px"><canvas id="ctC"></canvas></div></div>` : ""}`;
  seCompetitorTable($("#ct"), r, d, 50);
  if (dfs && rows.length && $("#ctC")) {
    const top = rows.slice(0, 10);
    charts.push(new Chart($("#ctC"), { type: "bar", data: { labels: top.map((c) => c.domain), datasets: [{ label: "Common keywords", data: top.map((c) => c.common), backgroundColor: "#2563eb", borderRadius: 3 }] },
      options: { indexAxis: "y", maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { grid: { color: "#eef1f6" } }, y: { grid: { display: false } } } } }));
  }
}

// ---------- smart search bar ----------
(function smartSearch() {
  const f = $("#gSearch"), q = $("#gQ"), type = $("#gType"), drop = $("#gDrop");
  if (!f) return;
  const LABEL = { domain: "Domain", url: "URL", keyword: "Keyword", "": "Domain or keyword" };
  const target = (kind, v) => (kind === "keyword" ? `#/kwoverview?q=${encodeURIComponent(v)}` : seLink(cleanDomain(v)));
  let opts = [], sel = -1;
  const remember = (kind, v) => {
    const list = store.get("recentSearches", []).filter((x) => !(x.q === v && x.kind === kind));
    store.set("recentSearches", [{ q: v, kind }, ...list].slice(0, 12));
  };
  const go = (kind, v) => { if (!v) return; const val = kind === "keyword" ? v : cleanDomain(v); remember(kind, val); drop.classList.add("hidden"); q.blur(); location.hash = target(kind, val); };
  const draw = () => {
    const v = q.value.trim(), k = queryKind(v);
    type.textContent = LABEL[k]; type.className = "gs-type " + k;
    opts = [];
    if (v) {
      if (k === "keyword") opts.push({ kind: "keyword", q: v, label: `Keyword Overview for “${v}”`, ico: "🔎" }, { kind: "magic", q: v, label: `Keyword ideas for “${v}”`, ico: "⌕" });
      else opts.push({ kind: "domain", q: cleanDomain(v), label: `Site Explorer: ${cleanDomain(v)}`, ico: "◉" }, { kind: "keyword", q: v, label: `Search “${v}” as a keyword`, ico: "🔎" });
    }
    const rec = store.get("recentSearches", []).filter((x) => !v || x.q.toLowerCase().includes(v.toLowerCase())).slice(0, 6);
    const recOpts = rec.map((x) => ({ kind: x.kind, q: x.q, label: x.q, ico: x.kind === "keyword" ? "🔎" : "◉", recent: true }));
    opts = opts.concat(recOpts);
    if (!opts.length) { drop.classList.add("hidden"); return; }
    sel = Math.min(sel, opts.length - 1);
    drop.innerHTML = (v ? "" : `<div class="hd">Recent</div>`) + opts.map((o, i) => `${o.recent && v && i === opts.findIndex((x) => x.recent) ? `<div class="hd">Recent</div>` : ""}<a class="gs-opt ${i === sel ? "on" : ""}" data-i="${i}"><span class="gs-ico">${o.ico}</span>${esc(o.label)}<small>${o.recent ? (o.kind === "keyword" ? "keyword" : "domain") : ""}</small></a>`).join("");
    drop.classList.remove("hidden");
    drop.querySelectorAll("[data-i]").forEach((a) => (a.onmousedown = (e) => { e.preventDefault(); pick(opts[Number(a.dataset.i)]); }));
  };
  const pick = (o) => { if (o.kind === "magic") { remember("keyword", o.q); drop.classList.add("hidden"); location.hash = `#/keywords?q=${encodeURIComponent(o.q)}`; } else go(o.kind === "keyword" ? "keyword" : "domain", o.q); };
  q.addEventListener("input", () => { sel = -1; draw(); });
  q.addEventListener("focus", draw);
  q.addEventListener("blur", () => setTimeout(() => drop.classList.add("hidden"), 120));
  q.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (!opts.length) return; sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + opts.length) % opts.length; draw(); }
    else if (e.key === "Escape") drop.classList.add("hidden");
  });
  f.onsubmit = (e) => {
    e.preventDefault();
    if (sel >= 0 && opts[sel]) return pick(opts[sel]);
    const v = q.value.trim(); if (!v) return;
    go(queryKind(v) === "keyword" ? "keyword" : "domain", v);
  };
  // "/" focuses search, like Ahrefs and Semrush
  document.addEventListener("keydown", (e) => { if (e.key === "/" && !/input|textarea|select/i.test(document.activeElement?.tagName || "") && !document.activeElement?.isContentEditable) { e.preventDefault(); q.focus(); } });
})();

// ---------- city / ZIP targeting (top bar) ----------
const areaKey = () => "area:" + $("#locSelect").value;
const areaNow = () => store.get(areaKey(), null);
// small chip a view can show above its results: "📍 Results for Philadelphia, Pennsylvania"
const areaChip = (label) => (label ? `<div class="area-chip">📍 Results as searched from <b>${esc(label)}</b> <a href="#" data-area-clear>use whole country</a></div>` : "");
document.addEventListener("click", (e) => { if (e.target.closest && e.target.closest("[data-area-clear]")) { e.preventDefault(); setArea(null); } });
function setArea(a) {
  store.set(areaKey(), a || null);
  drawAreaBtn(); route();
}
// new-project forms start with the area chosen in the top bar
function prefillArea(kindSel, input) {
  const a = areaNow();
  if (!a || !kindSel || !input || input.value) return;
  kindSel.value = { "Postal Code": "zip", County: "county", District: "county", State: "state", Region: "state", Province: "state" }[a.type] || "city";
  input.disabled = false;
  input.value = a.name;
}
function drawAreaBtn() {
  const a = STATUS && $("#locSelect").value ? areaNow() : null;
  if (!$("#areaLbl")) return;
  $("#areaLbl").textContent = a ? a.label : "Whole country";
  $("#areaBtn").classList.toggle("on", !!a);
}
(function areaPicker() {
  const btn = $("#areaBtn"), pop = $("#areaPop"), q = $("#areaQ"), list = $("#areaList");
  if (!btn) return;
  let timer, seq = 0, items = [], sel = -1;
  const draw = () => {
    const cur = areaNow();
    list.innerHTML = (cur ? `<a class="area-opt" data-i="-2"><span>🌐</span>Whole country<small>clear</small></a>` : "")
      + (items.length ? items.map((x, i) => `<a class="area-opt ${i === sel ? "on" : ""}" data-i="${i}"><span>${x.type === "Postal Code" ? "#" : "📍"}</span>${esc(x.label)}<small>${esc(x.type === "Postal Code" ? "ZIP" : x.type)}</small></a>`).join("")
        : `<div class="area-empty">${q.value.trim() ? "No places match." : "Start typing a city, county or ZIP code."}</div>`);
    list.querySelectorAll("[data-i]").forEach((a) => (a.onmousedown = (e) => { e.preventDefault(); pick(Number(a.dataset.i)); }));
  };
  const pick = (i) => { pop.classList.add("hidden"); if (i === -2) return setArea(null); const x = items[i]; if (x) setArea({ name: x.name, label: x.label, type: x.type }); };
  const search = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const v = q.value.trim(), mine = ++seq;
      if (!v) { items = []; sel = -1; return draw(); }
      try {
        const r = await api(`/api/areas?${qs({ q: v, location: $("#locSelect").value })}`);
        if (mine !== seq) return;
        items = r.items.filter((x) => x.type !== "Country").slice(0, 12); sel = items.length ? 0 : -1;
      } catch (e) { if (mine !== seq) return; items = []; list.innerHTML = `<div class="area-empty">${esc(e.message)}</div>`; return; }
      draw();
    }, 200);
  };
  btn.onclick = () => { const open = pop.classList.toggle("hidden") === false; if (open) { q.value = ""; items = []; sel = -1; draw(); q.focus(); } };
  q.addEventListener("input", search);
  q.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (items.length) { sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length; draw(); } }
    else if (e.key === "Enter") { e.preventDefault(); if (sel >= 0) pick(sel); }
    else if (e.key === "Escape") pop.classList.add("hidden");
  });
  document.addEventListener("mousedown", (e) => { if (!$("#areaPick").contains(e.target)) pop.classList.add("hidden"); });
  $("#locSelect").addEventListener("change", drawAreaBtn);
  const wait = setInterval(() => { if (typeof STATUS !== "undefined" && STATUS && $("#locSelect").value) { clearInterval(wait); drawAreaBtn(); } }, 200);
})();

// ---------- sidebar: icon rail of sections; the panel shows the chosen section's tools ----------
(function navSections() {
  const rail = document.getElementById("rail");
  if (!rail) return;
  const show = (sec, remember) => {
    document.querySelectorAll(".nav-sec").forEach((s) => s.classList.toggle("on", s.dataset.sec === sec));
    rail.querySelectorAll("button[data-sec]").forEach((b) => b.classList.toggle("on", b.dataset.sec === sec));
    if (remember) store.set("navSec", sec);
  };
  rail.querySelectorAll("button[data-sec]").forEach((b) => (b.onclick = () => show(b.dataset.sec, true)));
  // Project tools (AI visibility, Link Building, Reports…) open in the last project you looked at.
  let proj = null;
  const projLinks = () => {
    const p = proj;
    document.querySelectorAll(".proj-link").forEach((a) => {
      a.href = p ? `#/project?id=${p.id}&tab=${a.dataset.ptab}${a.dataset.psub ? "&sub=" + a.dataset.psub : ""}` : "#/projects";
      a.title = p ? "" : "Create a project first";
    });
    document.querySelectorAll(".proj-name").forEach((s) => (s.textContent = p ? "· " + p.name : ""));
  };
  const loadProj = async () => {
    try {
      const r = await api("/api/projects"), last = store.get("lastProject", null);
      proj = r.items.find((p) => String(p.id) === String(last)) || r.items[0] || null;
    } catch { proj = null; }
    projLinks();
  };
  const sync = () => {
    const hp = hashParams(), name = (location.hash.match(/^#\/(\w+)/) || [, "home"])[1];
    if (name === "project" && hp.id) {
      store.set("lastProject", hp.id);
      if (!proj || String(proj.id) !== String(hp.id)) loadProj();
    }
    document.querySelectorAll(".proj-link").forEach((a) => a.classList.toggle("active", name === "project" && String(proj && proj.id) === String(hp.id) &&
      (hp.tab || "overview") === a.dataset.ptab && (!a.dataset.psub || (hp.sub || "visibility") === a.dataset.psub)));
    const projActive = document.querySelector(".proj-link.active");
    if (projActive) document.querySelectorAll('nav a[data-view="projects"]').forEach((a) => a.classList.remove("active"));
    const rs = rail.querySelector("a.rail-set"); if (rs) rs.classList.toggle("active", name === "settings");
    const cur = document.querySelector(".nav-sec.on");
    if (cur && cur.querySelector("a.active")) return;  // the open section already shows this page
    const a = projActive || document.querySelector("nav a.active");
    show(a ? a.closest(".nav-sec").dataset.sec : store.get("navSec", "home"), false);
  };
  show(store.get("navSec", "home"), false);
  window.addEventListener("hashchange", () => { if (!proj) loadProj().then(sync); else setTimeout(sync, 0); });
  setTimeout(() => { loadProj().then(sync); }, 600);
})();
