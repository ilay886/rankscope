/* Saved site data: RankScope's own copy of the project's search data, refreshed on a schedule (every 2 weeks by default). */
const DATA_EVERY = [[7, "Every week"], [14, "Every 2 weeks"], [30, "Every month"], [0, "Off"]];
const DATA_SUBS = [["changes", "What changed"], ["keywords", "Keywords"], ["pages", "Top pages"], ["competitors", "Competitors"], ["links", "Backlinks"]];

async function projectData(pr, el) {
  el.innerHTML = loading();
  const seq = navSeq;
  let d;
  try { d = await api(`/api/projects/${pr.id}/data`); } catch (e) { if (seq === navSeq) el.innerHTML = errorBox(e); return; }
  if (seq !== navSeq) return;
  const k = d.kinds, ov = k.overview?.data, bl = k.backlinks?.data, ch = d.changes;
  const since = ch.overview || ch.backlinks ? "change since last update" : "";
  const sub = store.get("dataSub", "changes");
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "—");
  const diff = (c, inv) => {
    if (!c || c.now == null || c.was == null || c.now === c.was) return "";
    const up = c.now > c.was, good = inv ? !up : up;
    return `<span class="${good ? "up" : "down"}" style="font-size:12px">${up ? "▲" : "▼"} ${fmt(Math.abs(c.now - c.was))}</span>`;
  };
  const head = `<div class="card section"><div class="card-head" style="flex-wrap:wrap;gap:10px"><div>
      <h2 style="margin:0">📦 Saved site data</h2>
      <p class="muted" style="margin:4px 0 0;font-size:13px">RankScope keeps its own copy of ${esc(pr.domain)}'s keywords, pages, competitors and backlinks, and updates it on its own. Every update is kept, so you can see what changed.</p>
      <p style="margin:6px 0 0;font-size:13px">${d.running ? "<b>Updating now…</b>" : d.last ? `Last update: <b>${when(d.last)}</b>` : "<b>No copy saved yet.</b>"}
        ${d.every && d.dfs ? ` · Next: <b>${d.next ? when(d.next) : "within the next hour"}</b>` : ""} · ${d.snapshots} saved ${d.snapshots === 1 ? "copy" : "copies"}</p></div>
      <div style="display:flex;gap:8px;align-items:center"><select id="dEvery">${DATA_EVERY.map(([v, l]) => `<option value="${v}" ${v === d.every ? "selected" : ""}>${l}</option>`).join("")}</select>
        <button class="btn" id="dNow" ${d.running || !d.dfs ? "disabled" : ""}>${d.running ? "Updating…" : "Update now"}</button></div></div>
    ${d.dfs ? "" : `<div class="error-box" style="margin-top:10px">This data comes from DataForSEO. <a href="#/settings">Connect DataForSEO in Settings</a> and RankScope starts saving it automatically.</div>`}</div>`;
  if (!ov && !bl) {
    const bad = Object.values(k).filter((x) => x.error);
    el.innerHTML = head + (bad.length && !d.running ? `<div class="card section error-box" style="font-size:13px"><b>The last update did not work.</b><ul style="margin:6px 0 0;padding-left:18px">${bad.slice(0, 4).map((x) => `<li>${esc(x.label)}: ${esc(x.error)}</li>`).join("")}</ul></div>` : "") + `<div class="card section empty">${d.running ? "The first copy is being saved. This takes about a minute." : d.dfs ? "The first copy is saved automatically within the next hour, or press <b>Update now</b>." : ""}</div>`;
    return wire();
  }
  // found === false: DataForSEO doesn't know this site. Show "no data", never a zero that looks real.
  const ovOk = ov && ov.found !== false, blOk = bl && bl.found !== false;
  const fails = Object.values(k).filter((x) => x.error);
  el.innerHTML = head + `
    ${fails.length ? `<div class="card section error-box" style="font-size:13px"><b>Some of this data could not be updated.</b> The older copy is shown where there is one.<ul style="margin:6px 0 0;padding-left:18px">${fails.slice(0, 4).map((x) => `<li>${esc(x.label)}: ${esc(x.error)}</li>`).join("")}</ul></div>` : ""}
    <p class="muted section" style="font-size:13px;margin-bottom:6px"><b>Estimates</b> from DataForSEO for the whole country${k.overview?.fetched ? `, saved ${when(k.overview.fetched)}` : ""}. They are not real visitor counts.</p>
    <div class="kpis">
      ${kpi("Est. monthly visits", (ovOk ? fmt(ov.traffic) : "No data") + " " + diff(ch.overview?.traffic), ovOk ? since || "estimate" : ov ? "DataForSEO doesn't know this site yet" : k.overview?.error ? "could not be loaded" : "", true)}
      ${kpi("Keywords ranking", (ovOk ? fmt(ov.keywords) : "No data") + " " + diff(ch.overview?.keywords), ovOk ? since || "estimate" : "")}
      ${kpi("On page 1", (ovOk ? fmt(ov.top10) : "No data") + " " + diff(ch.overview?.top10), ovOk ? since || "estimate" : "")}
      ${kpi("Sites linking to you", (blOk ? fmt(bl.referring_domains) : "No data") + " " + diff(ch.backlinks?.referring_domains), blOk ? since : k.backlinks?.error ? "could not be loaded" : bl ? "no link data for this site" : "")}
      ${kpi("Domain rating", esc(blOk ? bl.dr ?? "—" : "No data") + " " + diff(ch.backlinks?.dr), blOk ? since : "")}
    </div>
    ${d.trend.length > 1 ? `<div class="card section"><h2>Over time (one point per update)</h2><div class="chart-box" style="height:220px"><canvas id="dTrend"></canvas></div></div>` : ""}
    <div class="tabs section">${DATA_SUBS.map(([s, l]) => `<button class="tab ${s === sub ? "active" : ""}" data-ds="${s}">${l}</button>`).join("")}</div>
    <div id="dBody"></div>`;
  if (d.trend.length > 1) {
    charts.push(new Chart($("#dTrend"), {
      type: "line",
      data: { labels: d.trend.map((t) => when(t.date)), datasets: [
        { label: "Est. visits", data: d.trend.map((t) => t.traffic), borderColor: "#2f6fec", backgroundColor: "#2f6fec18", fill: true, tension: .3, pointRadius: 3, yAxisID: "y" },
        { label: "Keywords", data: d.trend.map((t) => t.keywords), borderColor: "#ff642d", tension: .3, pointRadius: 3, borderDash: [4, 3], yAxisID: "y1" },
        { label: "Linking sites", data: d.trend.map((t) => t.referring_domains), borderColor: "#16a34a", tension: .3, pointRadius: 3, yAxisID: "y1" },
      ] },
      options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { position: "bottom" } },
        scales: { y: { grid: { color: "#eef0f3" }, ticks: { callback: (v) => fmt(v) } }, y1: { position: "right", grid: { display: false }, ticks: { callback: (v) => fmt(v) } }, x: { grid: { display: false } } } },
    }));
  }
  const missing = (kind) => `<div class="empty">${k[kind]?.error ? esc(k[kind].error) : "Not saved yet."}</div>`;
  const savedOn = (kind) => (k[kind]?.fetched ? `<p class="muted" style="font-size:12px;margin:0 0 8px">Saved ${when(k[kind].fetched)}${k[kind].error ? ` · last update failed: ${esc(k[kind].error)}` : ""}</p>` : "");
  const kwCols = [
    { key: "keyword", label: "Keyword", render: (x) => `<a href="#/keywords?q=${encodeURIComponent(x.keyword)}">${esc(x.keyword)}</a>` },
    { key: "position", label: "Position" },
    { key: "volume", label: "Volume", render: (x) => fmt(x.volume) },
    { key: "traffic", label: "Est. visits", render: (x) => fmt(x.traffic) },
    { key: "url", label: "Page", render: (x) => (x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener" class="muted" style="font-size:12px">${esc(x.url.replace(/^https?:\/\/[^/]+/, "") || "/")}</a>` : "") },
  ];
  const draw = (s) => {
    store.set("dataSub", s);
    el.querySelectorAll("[data-ds]").forEach((b) => b.classList.toggle("active", b.dataset.ds === s));
    const box = $("#dBody");
    if (s === "changes") {
      const kc = ch.keywords, rc = ch.refdomains;
      if (!kc && !rc) { box.innerHTML = `<div class="card empty">Changes show after the second update${d.next ? ` (${when(d.next)})` : ""}. RankScope compares each update with the one before.</div>`; return; }
      const list = (title, rows, fmtRow, cls) => `<div class="card"><h2 style="font-size:15px">${title} <span class="muted">(${rows.length})</span></h2>${rows.length ? `<div style="max-height:320px;overflow:auto">${rows.map((r) => `<div class="list-row" style="padding:6px 2px;font-size:13px">${fmtRow(r)}</div>`).join("")}</div>` : `<p class="muted" style="font-size:13px">None.</p>`}</div>`;
      const kwRow = (r) => `<div class="grow">${esc(r.keyword)}</div><span class="muted">#${r.position ?? "—"}</span>`;
      box.innerHTML = `<p class="muted" style="font-size:13px">Compared with the update on ${when((kc || rc).since)}.${kc?.partial ? " Only the top 500 keywords are saved, so some “new” and “lost” keywords just moved in or out of that list." : ""}${rc?.partial ? " Only the 200 strongest linking sites are saved, so a site in “stopped linking” may still link to you." : ""}</p>
        <div class="grid2">${kc ? list("📈 Moved up", kc.up, (r) => `<div class="grow">${esc(r.keyword)}</div><span class="up">#${r.was} → #${r.position}</span>`)
          + list("📉 Moved down", kc.down, (r) => `<div class="grow">${esc(r.keyword)}</div><span class="down">#${r.was} → #${r.position}</span>`)
          + list("🆕 New keywords", kc.new, kwRow) + list("❌ Lost keywords", kc.lost, kwRow) : ""}
        ${rc ? list("🔗 New sites linking to you", rc.new, (r) => `<div class="grow">${esc(r.domain)}</div>${r.dr != null ? `<span class="muted">DR ${r.dr}</span>` : ""}`)
          + list("💔 Sites that stopped linking", rc.lost, (r) => `<div class="grow">${esc(r.domain)}</div>${r.dr != null ? `<span class="muted">DR ${r.dr}</span>` : ""}`) : ""}</div>`;
    } else if (s === "keywords") {
      if (!k.keywords?.data) { box.innerHTML = `<div class="card">${missing("keywords")}</div>`; return; }
      box.innerHTML = `<div class="card">${savedOn("keywords")}<div id="dT"></div></div>`;
      makeTable($("#dT"), { csv: `${pr.domain}-keywords`, pageSize: 50, rows: k.keywords.data, columns: kwCols });
    } else if (s === "pages") {
      if (!k.pages?.data) { box.innerHTML = `<div class="card">${missing("pages")}</div>`; return; }
      box.innerHTML = `<div class="card">${savedOn("pages")}<div id="dT"></div></div>`;
      makeTable($("#dT"), { csv: `${pr.domain}-pages`, pageSize: 50, rows: k.pages.data, columns: [
        { key: "url", label: "Page", render: (x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.url)}</a>` },
        { key: "traffic", label: "Est. visits", render: (x) => fmt(x.traffic) }, { key: "keywords", label: "Keywords", render: (x) => fmt(x.keywords) }] });
    } else if (s === "competitors") {
      const comp = k.competitors?.data, riv = k.rivals?.data;
      if (!comp && !riv) { box.innerHTML = `<div class="card">${missing("competitors")}</div>`; return; }
      box.innerHTML = (riv?.length ? `<div class="card section"><h2>You vs. your competitors</h2>${savedOn("rivals")}<div id="dR"></div></div>` : "")
        + (comp ? `<div class="card"><h2>Sites competing for your keywords</h2>${savedOn("competitors")}<div id="dT"></div></div>` : "");
      if (riv?.length) makeTable($("#dR"), { csv: `${pr.domain}-vs`, rows: [{ domain: pr.domain + " (you)", ...ov }, ...riv], columns: [
        { key: "domain", label: "Site" }, { key: "traffic", label: "Est. visits", render: (x) => fmt(x.traffic) },
        { key: "keywords", label: "Keywords", render: (x) => fmt(x.keywords) }, { key: "top10", label: "On page 1", render: (x) => fmt(x.top10) }] });
      if (comp) makeTable($("#dT"), { csv: `${pr.domain}-competitors`, rows: comp, columns: [
        { key: "domain", label: "Site", render: (x) => `<a href="#/overview?d=${encodeURIComponent(x.domain)}">${esc(x.domain)}</a>` },
        { key: "common", label: "Shared keywords", render: (x) => fmt(x.common) }, { key: "avg_position", label: "Avg. position" },
        { key: "traffic", label: "Est. visits", render: (x) => fmt(x.traffic) }, { key: "keywords", label: "Keywords", render: (x) => fmt(x.keywords) }] });
    } else if (s === "links") {
      const rd = k.refdomains?.data, ln = k.links?.data;
      if (!rd && !ln) { box.innerHTML = `<div class="card">${missing("refdomains")}</div>`; return; }
      box.innerHTML = (rd ? `<div class="card section"><h2>Sites linking to you</h2>${savedOn("refdomains")}<div id="dR"></div></div>` : "")
        + (ln ? `<div class="card"><h2>Backlinks (one per site)</h2>${savedOn("links")}<div id="dT"></div></div>` : `<div class="card">${missing("links")}</div>`);
      if (rd) makeTable($("#dR"), { csv: `${pr.domain}-linking-sites`, rows: rd, columns: [
        { key: "domain", label: "Site" }, { key: "dr", label: "DR" }, { key: "backlinks", label: "Links", render: (x) => fmt(x.backlinks) }, { key: "first_seen", label: "First seen" }] });
      if (ln) makeTable($("#dT"), { csv: `${pr.domain}-backlinks`, rows: ln, columns: [
        { key: "url_from", label: "From", render: (x) => `<a href="${esc(x.url_from)}" target="_blank" rel="noopener">${esc(x.domain_from || x.url_from)}</a>` },
        { key: "anchor", label: "Anchor text" }, { key: "dr", label: "DR" }, { key: "dofollow", label: "Follow", render: (x) => (x.dofollow ? "✓" : "nofollow") },
        { key: "first_seen", label: "First seen" }] });
    }
  };
  draw(DATA_SUBS.some(([s]) => s === sub) ? sub : "changes");
  el.querySelectorAll("[data-ds]").forEach((b) => (b.onclick = () => draw(b.dataset.ds)));
  wire();

  function wire() {
    $("#dEvery").onchange = async () => {
      try { await api(`/api/projects/${pr.id}/data/every`, { method: "POST", body: { every: Number($("#dEvery").value) } }); toast(Number($("#dEvery").value) ? "Saved. RankScope updates the data on this schedule." : "Automatic updates are off."); projectData(pr, el); }
      catch (e) { toast(e.message, true); }
    };
    $("#dNow").onclick = async () => {
      const b = $("#dNow"); b.disabled = true; b.textContent = "Updating… (about a minute)";
      try { const r = await api(`/api/projects/${pr.id}/data/refresh`, { method: "POST" }); toast(`Saved ${r.saved} data sets.${r.errors.length ? " " + r.errors[0] : ""}`, !!r.errors.length); projectData(pr, el); }
      catch (e) { toast(e.message, true); if (b.isConnected) { b.disabled = false; b.textContent = "Update now"; } }
    };
  }
}
