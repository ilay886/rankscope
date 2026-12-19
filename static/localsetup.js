/* Local setup: the right town, phone results and real searches for each site. Also Google's own numbers in Rankings and Site data. */
const lsTown = (a) => (a ? a.split(",").slice(0, -1).join(", ") : "Whole United States");
const lsDev = (d) => (d === "mobile" ? "phone" : "desktop");

async function lsDraw(r) {
  const same = (x) => x.suggest && x.area === x.suggest.area && x.device === x.suggest.device && x.suggest.keywords.every((k) => x.now.includes(k.keyword));
  $("#lsu").innerHTML = r.length ? r.map((x) => {
    const s = x.suggest, gone = s && s.keywords.length ? x.now.filter((k) => !s.keywords.some((q) => q.keyword === k)) : [];
    return `<div class="card section lsu" data-id="${x.id}"><div class="card-head"><h2>${esc(x.name)} <span class="muted" style="font-weight:400;font-size:13px">${esc(x.domain)}</span></h2>${same(x) ? '<span class="chip transactional" style="text-transform:none">Already set up</span>' : ""}</div>
      <p style="margin:0 0 4px">Now: <b>${esc(lsTown(x.area))}</b>, ${lsDev(x.device)}, ${x.now.length} keywords</p>
      ${s ? `<p class="lsu-to">Suggested: <select data-town aria-label="Town">${x.towns.map((t) => `<option value="${esc(t.area)}" ${t.area === s.area ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select> ${lsDev(s.device)}, ${s.keywords.length ? `${s.keywords.length} keywords` : "same keywords"}</p>` : ""}
      ${x.reason ? `<p class="muted" style="margin:0 0 10px">${esc(x.reason)}</p>` : ""}
      ${s && s.keywords.length ? `<div class="lsu-kws">${s.keywords.map((k) => `<label><input type="checkbox" value="${esc(k.keyword)}" checked><span>${esc(k.keyword)}</span><span class="muted">${k.position == null ? "main service, not shown yet" : `position ${k.position} · ${num(k.impressions)} views`}</span></label>`).join("")}</div>
        ${gone.length ? `<details><summary>${gone.length} keywords this stops following</summary><p class="muted" style="font-size:13px">${gone.map(esc).join(", ")}</p></details>` : ""}` : ""}
      ${s && !same(x) ? `<button class="btn" data-use>Use this setup</button>` : ""}</div>`;
  }).join("") : `<div class="card empty">No projects yet.</div>`;
  view.querySelectorAll(".lsu").forEach((card) => {
    const x = r.find((y) => y.id === Number(card.dataset.id)), b = card.querySelector("[data-use]"), town = card.querySelector("[data-town]");
    if (town) town.onchange = async () => {
      town.disabled = true;
      try { const [z] = (await api(`/api/local-setup?${new URLSearchParams({ pid: x.id, area: town.value })}`)).items; lsDraw(r.map((y) => (y.id === x.id ? z : y))); }
      catch (e) { toast(e.message, true); town.disabled = false; }
    };
    if (!b) return;
    b.onclick = async () => {
      const kws = [...card.querySelectorAll(".lsu-kws input:checked")].map((i) => i.value), replace = x.suggest.keywords.length > 0;
      if (replace && !kws.length) return toast("Keep at least one keyword ticked.", true);
      const out = replace ? x.now.filter((k) => !kws.includes(k)).length : 0;
      const moved = x.area !== x.suggest.area || x.device !== x.suggest.device;
      const lose = [out ? `${out} old keywords` : "", moved ? "the old ranking history, which can't be compared with the new town" : ""].filter(Boolean).join(" and ");
      if (lose && !confirm(`This removes ${lose} for ${x.domain}. It can't be undone. Continue?`)) return;
      b.disabled = true; b.textContent = "Saving…";
      try {
        const z = await api(`/api/projects/${x.id}/local-setup`, { method: "POST", body: { area: x.suggest.area, device: x.suggest.device, keywords: kws, replace } });
        b.remove(); if (town) town.disabled = true; card.querySelector(".card-head").insertAdjacentHTML("beforeend", '<span class="chip transactional" style="text-transform:none">Saved</span>');
        toast(`Saved: ${z.added} keywords added, ${z.removed} removed.${STATUS.rank_paused ? " The first local check runs when your DataForSEO limit allows it." : " The first local check starts within a few minutes."}`);
      } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "Use this setup"; }
    };
  });
}

views.localsetup = async () => {
  view.innerHTML = `<h1>Local setup</h1><p class="sub">Check rankings from the town each site serves, on a phone, for searches people really used to find it on Google. Nothing changes until you press Use this setup.</p><div id="lsu">${loading("Reading your real Google searches… (up to a minute)")}</div>`;
  try { lsDraw((await api("/api/local-setup")).items); } catch (e) { if ($("#lsu")) $("#lsu").innerHTML = errorBox(e); }
};

// Google's own numbers on top of a project tab. Everything below it there is an estimate or a single check.
async function googleTop(pr, el, note) {
  const seq = navSeq;
  let g;
  try { g = await api(`/api/projects/${pr.id}/google-numbers`); } catch { return null; }
  if (seq !== navSeq || !el.isConnected) return null;
  if (!g.connected) {
    el.insertAdjacentHTML("afterbegin", `<div class="card section" style="font-size:13px">${GLOGO} Connect <b>${esc(pr.domain)}</b> to Search Console to see its real Google numbers here. Until then you only see estimates.</div>`);
    return null;
  }
  if (g.error) {  // connected, but Google didn't answer: say so, don't just leave the estimates on their own
    el.insertAdjacentHTML("afterbegin", `<div class="card section error-box" style="font-size:13px">${GLOGO} <b>Google's real numbers couldn't be loaded.</b> ${esc(g.error)} What you see below is an estimate or a single check.</div>`);
    return null;
  }
  el.insertAdjacentHTML("afterbegin", `<div class="card section ls-real"><h2>${GLOGO} From Google Search Console: real numbers, ${g.start && g.end ? `${esc(g.start)} to ${esc(g.end)} (28 days)` : "last 28 days"}</h2>
    ${g.impressions ? "" : `<p class="muted" style="font-size:13px;margin:0 0 8px">Google has no searches for this site in these 28 days. A new site can take a few weeks to show up.</p>`}
    <div class="kpis">${kpi("Clicks", num(g.clicks), "", true)}${kpi("Times shown", num(g.impressions))}${kpi("Different searches", num(g.searches) + (g.searches >= 4900 ? "+" : ""))}${kpi("Searches on page 1", num(g.page1), "average position 10 or better")}${kpi("Average position", g.position ?? "—")}</div>
    <details><summary>See the searches people used</summary><p class="muted" style="font-size:12px;margin:6px 0">Google leaves very rare searches out of this list, so its clicks add up to less than the total above.</p><div class="lsTop"></div></details><p class="muted" style="font-size:12px;margin:8px 0 0">${esc(note)}</p></div>`);
  const det = el.querySelector(".ls-real details");
  det.addEventListener("toggle", () => { if (det.open && !det.dataset.on) { det.dataset.on = 1; makeTable(det.querySelector(".lsTop"), { csv: `${pr.domain}-google-searches`, rows: g.top, pageSize: 25, columns: [
    { key: "query", label: "Search", render: (x) => kwLink(x.query) }, { key: "position", label: "Avg. position", num: true }, { key: "impressions", label: "Times shown", num: true, render: (x) => num(x.impressions) }, { key: "clicks", label: "Clicks", num: true }] }); } });
  return g;
}

const _projectRankings = projectRankings, _projectData = projectData;
projectRankings = function (pr, el) {
  _projectRankings(pr, el);
  let note = null;
  try { note = pr.rank_note ? JSON.parse(pr.rank_note) : null; } catch { note = null; }
  if (note && note.errors && note.errors.length) {  // the last check had problems: say it in plain words
    const when = new Date(note.ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
    el.insertAdjacentHTML("afterbegin", `<div class="card section error-box" style="font-size:13px"><b>The last ranking check (${when}) ${note.checked ? `only finished ${note.checked} of ${note.total} keywords` : "did not work"}.</b> ${note.checked < note.total ? "The other keywords still show their older position." : ""}
      <ul style="margin:6px 0 0;padding-left:18px">${note.errors.slice(0, 3).map((e) => `<li>${esc(e)}</li>`).join("")}</ul></div>`);
  }
  if (!pr.rank_area && pr.location_code === 2840) el.insertAdjacentHTML("afterbegin", `<div class="card section ls-warn"><b>Rankings are checked for the whole United States.</b> For a local business that shows the wrong positions. <a href="#/localsetup">Set the right town</a></div>`);
  googleTop(pr, el, "The table below shows single checks from one place, so it can differ from Google's 28-day average.").then((g) => {
    if (!g) return;
    pr.keywords.forEach((k) => (k.gsc = g.keywords[k.keyword.toLowerCase()] || null));
    if ($("#rkTabs .active")?.dataset.rv === "kw") rankKeywords(pr, $("#rkBody"));
  });
};
projectData = async function (pr, el) {
  await _projectData(pr, el);
  if (el.isConnected) googleTop(pr, el, "Everything below is an estimate from DataForSEO. For small local sites it misses most searches, so trust the Google numbers above for your own site.");
};
