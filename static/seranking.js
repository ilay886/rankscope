/* SE Ranking data: a site's keywords and competitors, its backlinks, keyword ideas and keyword gap (app/seranking.py).
   Every report is paid in credits, so opening a page never buys anything: it shows the saved copy, or a button with the cost. */
const SK_TABS = [["site", "Keywords & competitors"], ["links", "Backlinks"], ["gap", "Keyword gap"], ["ideas", "Keyword ideas"]];
const SK_KINDS = { similar: "Similar keywords", related: "Related keywords", questions: "Questions" };
const skHref = (tab, o) => `#/seranking?${qs({ tab, ...Object.fromEntries(Object.entries(o).filter(([, v]) => v)) })}`;
const skDay = (d) => (d ? esc(String(d).slice(0, 10)) : "—");
const skKwCols = [
  { key: "keyword", label: "Keyword", render: (x) => kwLink(x.keyword), cls: "kw" },
  { key: "intent", label: "Intent", render: (x) => intent(x.intent) },
  { key: "volume", label: "Volume", num: true, render: (x) => num(x.volume) },
  { key: "kd", label: "KD %", num: true, render: (x) => (x.kd != null ? kd(x.kd) : "—") },
  { key: "cpc", label: "CPC", num: true, render: (x) => (x.cpc ? "$" + x.cpc.toFixed(2) : "—") }];

views.seranking = async (p) => {
  const tab = SK_TABS.some(([k]) => k === p.tab) ? p.tab : "site";
  const ds = (p.d || "").split(",").filter(Boolean);
  const keep = { d: p.d, q: p.q };
  const form = tab === "ideas"
    ? searchForm("Enter a keyword, e.g. garage door repair", p.q, "Search", `<select id="skKind" aria-label="Kind of ideas">${Object.entries(SK_KINDS).map(([k, l]) => `<option value="${k}" ${k === p.kind ? "selected" : ""}>${l}</option>`).join("")}</select>`)
    : tab === "gap"
      ? `<form class="searchbar" id="sf">${[0, 1, 2, 3].map((i) => `<input type="text" class="gd" aria-label="${i ? "Competitor " + i : "Your website"}" placeholder="${i ? "Competitor " + i : "Your website"}" value="${esc(ds[i] || "")}" style="min-width:170px;flex:1">`).join("")}<button class="btn">Compare</button></form>`
      : searchForm("Enter a website, e.g. example.com", ds[0], "Search");
  view.innerHTML = `<h1>SE Ranking data</h1><p class="sub">Keywords, competitors and backlinks for any website, from your SE Ranking account. Numbers are for the whole country, not one city.</p>
    <div class="tabs">${SK_TABS.map(([k, l]) => `<a class="tab ${k === tab ? "active" : ""}" href="${esc(skHref(k, keep))}">${esc(l)}</a>`).join("")}</div>${form}<div id="out"></div>`;
  const on = view.querySelector(".tabs .active"); on.parentElement.scrollLeft = on.offsetLeft - on.parentElement.offsetLeft - 40;  // phones: keep the open tab in sight
  $("#sf").onsubmit = (e) => {
    e.preventDefault();
    const h = tab === "ideas" ? skHref(tab, { q: $("#q").value.trim(), d: p.d, kind: $("#skKind").value })
      : skHref(tab, { q: p.q, d: tab === "gap" ? [...view.querySelectorAll(".gd")].map((i) => i.value.trim()).filter(Boolean).join(",") : $("#q").value.trim() });
    if (h === location.hash) views.seranking(p); else location.hash = h;
  };
  if (tab === "ideas" ? !p.q : tab === "gap" ? ds.length < 2 : !ds.length) {
    return emptyState(tab === "ideas" ? "Type a keyword." : tab === "gap" ? "Enter your website and at least one competitor." : "Type a website.");
  }
  const body = tab === "ideas" ? { tool: tab, q: p.q, kind: SK_KINDS[p.kind] ? p.kind : "similar", ...skLoc() } : { tool: tab, domain: ds[0], competitors: tab === "gap" ? ds.slice(1, 4) : [], ...skLoc() };
  await skLoad(body);
};
const skLoc = () => ({ location: loc().location });

async function skLoad(body, buy = false) {
  const seq = navSeq, out = $("#out");
  out.innerHTML = loading(buy ? "Getting the data from SE Ranking…" : "Looking for a saved copy…");
  let r;
  try { r = await api("/api/seranking/report", { method: "POST", body: { ...body, buy } }); }
  catch (e) { if (seq === navSeq) out.innerHTML = errorBox(e); return; }
  if (seq !== navSeq) return;
  if (r.need) {
    let s;
    try { s = await api("/api/seranking"); } catch (e) { if (seq === navSeq) out.innerHTML = errorBox(e); return; }
    if (!s.connected) { out.innerHTML = `<div class="card empty">SE Ranking isn't connected yet. Add your key in <a href="#/settings?ser=1">Settings → SE Ranking</a>.</div>`; return; }
    out.innerHTML = `<div class="card empty"><p style="margin-top:0">There's no saved copy of this report yet.</p><button class="btn" id="skBuy">Get the data (up to ${num(r.need)} credits)</button>
      <p class="muted" style="font-size:12px;margin-bottom:0">Used this month: ${num(s.month)} of your ${num(s.limit)} credit limit. The report is then saved for 30 days, so opening it again is free.</p></div>`;
    $("#skBuy").onclick = () => skLoad(body, true);
    return;
  }
  skDraw[body.tool](out, r, body);
  out.insertAdjacentHTML("beforeend", `<p class="muted" style="font-size:12px">From SE Ranking, ${new Date(r.at * 1000).toLocaleDateString()}. Saved for 30 days.</p>`);
}

const skDraw = {
  site(out, r) {
    const top = r.keywords.length;
    out.innerHTML = `<div class="kpis">${kpi("Keywords in the top 100", num(r.keywords_count), r.month ? `data from ${r.month}` : "", true)}${kpi("In the top 10", num(r.top10))}${kpi("Visits a month", fmt(r.traffic), "from Google, estimated")}${kpi("Worth in ads", r.value != null ? "$" + fmt(r.value) : "—", "same visits bought as Google Ads")}</div>
      <div class="card section"><h2>Keywords ${esc(r.domain)} ranks for</h2>${r.keywords_count > top ? `<p class="muted" style="font-size:12px;margin-top:0">Showing the ${num(top)} that bring the most visits, out of ${num(r.keywords_count)}.</p>` : ""}<div id="skk"></div></div>
      <div class="card section"><h2>Competitors on Google</h2><p class="muted" style="font-size:12px;margin-top:0">Websites that rank for the same keywords. Big directories like Yelp show up here too.</p><div id="skc"></div></div>`;
    const t = makeTable($("#skk"), { csv: `${r.domain}-keywords`, rows: r.keywords, selectable: true, empty: "SE Ranking found no keywords for this website.", columns: [skKwCols[0],
      { key: "position", label: "Position", num: true, render: (x) => (x.position ? `<span class="pos">${x.position}</span>` : "—") },
      { key: "change", label: "Change", num: true, value: (x) => (x.prev && x.position ? x.prev - x.position : null), render: (x) => { const c = x.prev && x.position ? x.prev - x.position : 0; return c ? `<span style="color:${c > 0 ? "var(--good)" : "var(--bad)"}">${c > 0 ? "▲" : "▼"}${Math.abs(c)}</span>` : "—"; } },
      ...skKwCols.slice(1), { key: "traffic", label: "Visits", num: true, render: (x) => num(x.traffic) }, { key: "url", label: "Page", render: (x) => urlCell(x.url), cls: "url" }] });
    addTrackButton($("#skk").parentElement, t);
    makeTable($("#skc"), { csv: `${r.domain}-competitors`, rows: r.competitors, pageSize: 20, empty: "SE Ranking found no competitors for this website.", columns: [
      { key: "domain", label: "Website", render: (x) => `<a href="${esc(skHref("site", { d: x.domain }))}">${esc(x.domain)}</a>` },
      { key: "common", label: "Same keywords", num: true, render: (x) => num(x.common) }, { key: "missing", label: "Only they have", num: true, render: (x) => num(x.missing) },
      { key: "keywords", label: "All keywords", num: true, render: (x) => num(x.keywords) }, { key: "traffic", label: "Visits", num: true, render: (x) => num(x.traffic) },
      { key: "go", label: "", nofilter: true, csv: () => "", render: (x) => `<a href="${esc(skHref("gap", { d: `${r.domain},${x.domain}` }))}">Compare</a>` }] });
  },
  links(out, r) {
    out.innerHTML = `<div class="kpis">${kpi("Backlinks", fmt(r.backlinks), "", true)}${kpi("Linking websites", fmt(r.domains))}${kpi("Domain trust", r.authority ?? "—", "0 to 100, SE Ranking's score")}${kpi("Links that count for Google", fmt(r.dofollow), "dofollow")}</div>
      <div class="card section"><h2>Linking websites</h2><p class="muted" style="font-size:12px;margin-top:0">The strongest ${num(r.refdomains.length)}.</p><div id="skr"></div></div>
      <div class="card section"><h2>Backlinks</h2><p class="muted" style="font-size:12px;margin-top:0">The strongest ${num(r.links.length)}, at most 3 from each website.</p><div id="skl"></div></div>`;
    makeTable($("#skr"), { csv: `${r.domain}-linking-websites`, rows: r.refdomains, pageSize: 25, empty: "SE Ranking found no links to this website.", columns: [
      { key: "domain", label: "Website", render: (x) => urlCell(x.domain ? "https://" + x.domain : "") }, { key: "authority", label: "Trust", num: true, render: (x) => num(x.authority) },
      { key: "backlinks", label: "Links", num: true, render: (x) => num(x.backlinks) }, { key: "dofollow", label: "Dofollow", num: true, render: (x) => num(x.dofollow) },
      { key: "first_seen", label: "First seen", render: (x) => skDay(x.first_seen) }] });
    makeTable($("#skl"), { csv: `${r.domain}-backlinks`, rows: r.links, pageSize: 25, empty: "SE Ranking found no links to this website.", columns: [
      { key: "from", label: "Page with the link", render: (x) => urlCell(x.from), cls: "url" }, { key: "anchor", label: "Link text" },
      { key: "to", label: "Links to", render: (x) => urlCell(x.to), cls: "url" }, { key: "authority", label: "Trust", num: true, render: (x) => num(x.authority) },
      { key: "nofollow", label: "Type", render: (x) => (x.nofollow ? "nofollow" : "dofollow"), value: (x) => (x.nofollow ? "nofollow" : "dofollow") },
      { key: "last_seen", label: "Last seen", render: (x) => skDay(x.last_seen) }] });
  },
  gap(out, r) {
    const comps = r.compared;
    out.innerHTML = `<div class="kpis">${kpi("Keywords you're missing", num(r.items.length), "they rank, you don't", true)}${kpi("Searches a month", fmt(r.items.reduce((a, x) => a + (x.volume || 0), 0)))}${comps.length > 1 ? kpi("All competitors have", num(r.items.filter((x) => Object.keys(x.competitors).length === comps.length).length)) : ""}</div>
      <div class="card"><p class="muted" style="font-size:12px;margin-top:0">Positions of each competitor. Up to 1,000 keywords from each, most searched first.</p><div id="skg"></div></div>`;
    const t = makeTable($("#skg"), { csv: `${r.domain}-keyword-gap`, rows: r.items, selectable: true, empty: "No missing keywords found.", columns: [...skKwCols,
      ...comps.map((c) => ({ key: "c_" + c, label: c, num: true, value: (x) => x.competitors[c] ?? null, render: (x) => (x.competitors[c] ? `<span class="pos">${x.competitors[c]}</span>` : '<span class="muted">—</span>') }))] });
    addTrackButton($("#skg").parentElement, t);
  },
  ideas(out, r, body) {
    out.innerHTML = `<div class="card"><h2>${esc(SK_KINDS[body.kind])}: ${esc(body.q)}</h2><p class="muted" style="font-size:12px;margin-top:0">${r.total > r.items.length ? `The ${num(r.items.length)} most searched, out of ${num(r.total)}.` : `${num(r.items.length)} found.`}</p><div id="ski"></div></div>`;
    const t = makeTable($("#ski"), { csv: `${body.kind}-${body.q}`, rows: r.items, selectable: true, empty: "SE Ranking found nothing for this keyword.", columns: skKwCols });
    addTrackButton($("#ski").parentElement, t);
  },
};

// ===== Settings: SE Ranking =====
const _skSettings = views.settings;
views.settings = async (p) => {
  await _skSettings(p);
  const seq = navSeq, s = await api("/api/seranking");
  if (seq !== navSeq) return;
  const owner = STATUS?.user?.is_admin !== false && STATUS?.user?.is_admin !== 0;
  const pct = s.limit ? Math.min(100, Math.round((s.month / s.limit) * 100)) : 0;
  const card = document.createElement("div");
  card.className = "card setup section"; card.id = "serSettings";
  card.innerHTML = `<h2>SE Ranking: keywords and backlinks ${s.connected ? '<span class="chip transactional">Connected</span>' : '<span class="chip">Off</span>'}</h2>
    <p class="muted" style="margin-top:0;font-size:13px">A second source for the <a href="#/seranking">SE Ranking data</a> page. It's paid in credits, and RankScope only uses them when you press a button that shows the cost.</p>
    ${s.connected ? "" : `<ol class="steps"><li>Open SE Ranking and click the <b>API</b> icon on the left, then <b>Dashboard</b>.</li><li>Press <b>Create API key</b> and copy the key.</li><li>Paste it below and press <b>Connect</b>.</li></ol>`}
    ${owner ? `<form id="serf" class="form-grid"><label>API key<input type="password" id="serk" placeholder="${s.connected ? "•••••••• (saved)" : "API key"}" autocomplete="new-password"></label>
      <label>Monthly limit (credits)<input type="number" id="serl" min="0" step="1000" value="${s.limit}"></label>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn">${s.connected ? "Save" : "Connect"}</button>${s.connected ? '<button type="button" class="btn secondary" id="serb">Check credits left</button><button type="button" class="btn danger" id="sero">Disconnect</button>' : ""}</div></form>` : '<p class="muted">Only the account owner can change this.</p>'}
    <div id="serm" style="margin-top:8px"></div>
    ${s.connected || s.month ? `<h3 style="margin-top:16px">This month: ${num(s.month)} of ${num(s.limit)} credits</h3><div class="progress"><span style="width:${pct}%;${pct > 85 ? "background:var(--bad)" : ""}"></span></div>
      ${s.by_tool.length ? `<table style="margin-top:10px;font-size:13px">${s.by_tool.map((t) => `<tr><td>${esc(t.tool)}</td><td class="num">${num(t.n)} request${t.n === 1 ? "" : "s"}</td><td class="num">${num(t.credits)} credits</td></tr>`).join("")}</table>` : ""}
      <p class="muted" style="font-size:12px">RankScope counts these from SE Ranking's price list. "Check credits left" shows SE Ranking's own number.</p>` : ""}`;
  const after = $("#dfsSettings");
  if (after) after.after(card); else view.appendChild(card);
  if (p && p.ser) setTimeout(() => card.scrollIntoView({ block: "start" }), 50);  // after the page has scrolled itself to the top
  if (!owner) return;
  const left = (a) => `${num(a.left)}${a.total ? ` of ${num(a.total)}` : ""} credits left${a.ends ? `, until ${esc(String(a.ends).slice(0, 10))}` : ""}`;
  $("#serf").onsubmit = async (e) => {
    e.preventDefault();
    const body = { monthly_limit: Math.round(Number($("#serl").value) || 0) }, k = $("#serk").value.trim();
    if (k) body.key = k;
    else if (!s.connected) { $("#serm").innerHTML = errorBox("Paste your API key first."); return; }
    $("#serm").innerHTML = loading("Checking with SE Ranking…");
    try {
      const r = await api("/api/seranking", { method: "POST", body });
      $("#serm").innerHTML = `<div class="ok-box">✓ ${r.account ? `Connected. ${left(r.account)}` : "Saved."}</div>`;
      const sq = navSeq; setTimeout(() => { if (sq === navSeq) views.settings(p); }, 1800);
    } catch (er) { if ($("#serm")) $("#serm").innerHTML = errorBox(er); }
  };
  if ($("#serb")) $("#serb").onclick = async () => { $("#serm").innerHTML = loading("Checking with SE Ranking…"); try { $("#serm").innerHTML = `<div class="ok-box">${left(await api("/api/seranking/balance"))}</div>`; } catch (er) { if ($("#serm")) $("#serm").innerHTML = errorBox(er); } };
  if ($("#sero")) $("#sero").onclick = async () => { if (!confirm("Disconnect SE Ranking? Saved reports stay.")) return; try { await api("/api/seranking", { method: "POST", body: { key: "" } }); views.settings(p); } catch (er) { $("#serm").innerHTML = errorBox(er); } };
};
