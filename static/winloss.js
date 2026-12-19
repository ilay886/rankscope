/* Wins and losses: all your sites on one page. Biggest ranking moves of the last week and the sites that need a look. */
views.winloss = async () => {
  view.innerHTML = `<h1>Wins and losses</h1><p class="sub">The last week across all your sites: which keywords moved the most, and which sites need a look. Built from the ranking checks RankScope already saved.</p><div id="out">${loading()}</div>`;
  let r;
  try { r = await api("/api/winloss"); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  if (!r.sites.length) { $("#out").innerHTML = toolNoProjects("its wins and losses show up here."); return; }
  const t = r.totals;
  const move = (i) => `<div class="ra-row"><span class="ra-kw">${esc(i.keyword)}<small class="muted"> · <a href="#/project?id=${i.project_id}&tab=rankings">${esc(i.site)}</a></small></span>
    <span class="ra-move">${raPos(i.was)} → <b>${raPos(i.now)}</b>${i.change ? ` <span class="${i.change > 0 ? "up" : "down"}">${i.change > 0 ? "▲" : "▼"}${Math.abs(i.change)}</span>` : ""}</span>
    ${i.tags.map((x) => `<span class="chip ${x.startsWith("in_") ? "transactional" : "error"}" style="text-transform:none">${RA_TAGS[x]}</span>`).join("")}</div>`;
  const any = t.up + t.down + t.new + t.lost;
  $("#out").innerHTML = `<div class="kpis">${kpi("Went up", num(t.up + t.new), t.new ? `${t.new} new in the results` : "keywords, all sites", true)}${kpi("Went down", num(t.down + t.lost), t.lost ? `${t.lost} dropped out of the results` : "keywords, all sites")}${kpi("In the top 10", num(t.top10), `${num(t.top3)} in the top 3, of ${num(t.tracked)} followed`)}${kpi("Sites to look at", num(r.attention), `of ${r.sites.length} sites`)}</div>
    ${any ? `<div class="grid g2"><div class="card"><h2>Biggest wins</h2>${r.wins.length ? r.wins.map(move).join("") : '<p class="muted">No keyword went up this week.</p>'}</div>
      <div class="card"><h2>Biggest losses</h2>${r.losses.length ? r.losses.map(move).join("") : '<p class="muted">No keyword went down this week. 🎉</p>'}</div></div>`
    : `<div class="card empty">No ranking moves to show yet.<br>This page compares each keyword's newest check with the one from a week before, so it needs at least two checks a week apart.</div>`}
    <div class="card section"><h2>Your sites</h2><div class="wl-sites">${r.sites.map((s) => `<div class="wl-site ${s.attention.length ? "warn" : ""}">
        <div class="wl-head"><a href="#/project?id=${s.id}&tab=rankings"><b>${esc(s.name)}</b></a> <span class="muted">${esc(s.domain)}</span>
          ${s.attention.length ? '<span class="chip warning" style="text-transform:none">Needs a look</span>' : s.compared ? '<span class="chip transactional" style="text-transform:none">Steady</span>' : ""}</div>
        <div class="wl-nums"><span class="up">▲ ${s.up + s.new}</span><span class="down">▼ ${s.down + s.lost}</span><span>Top 3: <b>${s.top3}</b></span><span>Top 10: <b>${s.top10}</b></span><span class="muted">${s.tracked} followed · ${s.checked ? "checked " + ago(s.checked) : "never checked"}</span></div>
        ${s.attention.length ? `<ul class="wl-why">${s.attention.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : !s.compared && s.tracked ? '<div class="muted" style="font-size:13px">Not enough checks yet to compare with last week.</div>' : ""}
      </div>`).join("")}</div>
      <p class="muted" style="font-size:12px;margin:12px 0 0">Want this as a weekly message? Set it per site in <a href="#/rankalerts">Weekly ranking alerts</a>.</p></div>`;
};
