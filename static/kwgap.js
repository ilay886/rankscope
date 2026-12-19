/* Keyword gap: one of your sites against 1-4 competitors. Reads saved data; the paid button is the only thing that costs money. */

// Your projects, for the pickers on the tool pages (also used by ideas.js).
async function toolProjects() { return (await api("/api/kwgap/projects")).items; }
function toolPick(projects, id) {
  return `<select id="tpick" aria-label="Website">${projects.map((p) => `<option value="${p.id}" ${String(p.id) === String(id) ? "selected" : ""}>${esc(p.name)} (${esc(p.domain)})</option>`).join("")}</select>`;
}
const toolNoProjects = (what) => `<div class="card empty"><b>No projects yet.</b><br>Add your website as a project first. Then ${esc(what)}<br><br><a class="btn" href="#/projects">Go to Projects</a></div>`;

const KG_GROUPS = [["missing", "Missing", "They rank, you don't"], ["weak", "Weak", "They are ahead of you"], ["strong", "Strong", "You are ahead"],
  ["shared", "Shared", "All of you rank"], ["only_you", "Only you", "No competitor ranks"], ["all", "All", ""]];
const KG_CHIP = { missing: "error", weak: "warning", strong: "transactional", only_you: "notice" };
const KG_NAME = { missing: "Missing", weak: "Weak", strong: "Strong", only_you: "Only you" };

views.kwgap = async (p) => {
  view.innerHTML = `<h1>Keyword gap</h1><p class="sub">Pick one of your sites and up to 4 competitors. See which searches they show up for and you don't, where they beat you, and where you win.</p><div id="kgTop">${loading()}</div><div id="out"></div>`;
  let projects;
  try { projects = await toolProjects(); } catch (e) { $("#kgTop").innerHTML = errorBox(e); return; }
  if (!projects.length) { $("#kgTop").innerHTML = toolNoProjects("you can compare it with your competitors."); return; }
  const pr = projects.find((x) => String(x.id) === String(p.pid || store.get("lastProject", ""))) || projects[0];
  const picked = (p.c || "").split(",").map((s) => s.trim()).filter(Boolean);
  const known = [...new Set([...pr.competitors, ...picked])];
  const on = picked.length ? picked : pr.competitors.slice(0, 4);
  $("#kgTop").innerHTML = `<form class="card kg-form" id="kgf">
      <label>Your site ${toolPick(projects, pr.id)}</label>
      <div><div class="kg-lbl">Competitors (up to 4)</div>
        <div class="kg-comps" id="kgc">${known.map((c) => `<label class="kg-comp"><input type="checkbox" value="${esc(c)}" ${on.includes(c) ? "checked" : ""}><span>${esc(c)}</span></label>`).join("")}
          ${known.length ? "" : '<span class="muted">This project has no saved competitors. Type one below.</span>'}</div>
        <div class="kg-add"><input type="text" id="kgn" placeholder="Add a competitor, e.g. example.com" autocomplete="off" aria-label="Add a competitor"><button type="button" class="btn secondary" id="kga">Add</button></div></div>
      <div><button class="btn">Compare</button></div></form>`;
  const chosen = () => [...view.querySelectorAll("#kgc input:checked")].map((i) => i.value);
  const go = (pid, comps) => { const h = `#/kwgap?${qs({ pid, c: comps.join(",") })}`; if (location.hash === h) views.kwgap({ pid, c: comps.join(",") }); else location.hash = h; };
  $("#tpick").onchange = () => go($("#tpick").value, []);
  const addComp = () => {
    const v = $("#kgn").value.trim().toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0];
    if (!v) return;
    if (!/^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$/.test(v)) return toast("Type the website like example.com.", true);
    if (chosen().length >= 4) return toast("Pick up to 4 competitors. Untick one first.", true);
    if (![...view.querySelectorAll("#kgc input")].some((i) => i.value === v)) {
      $("#kgc .muted")?.remove();
      $("#kgc").insertAdjacentHTML("beforeend", `<label class="kg-comp"><input type="checkbox" value="${esc(v)}" checked><span>${esc(v)}</span></label>`);
    }
    $("#kgn").value = "";
  };
  $("#kga").onclick = addComp;
  $("#kgn").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); addComp(); } };
  $("#kgf").onsubmit = (e) => {
    e.preventDefault();
    addComp();
    const c = chosen();
    if (!c.length) return toast("Tick at least one competitor.", true);
    if (c.length > 4) return toast("Pick up to 4 competitors.", true);
    go(pr.id, c);
  };
  if (!on.length) { $("#out").innerHTML = `<div class="card empty">Add at least one competitor above, then press Compare.<br>Tip: save competitors in the project's Settings and they show up here every time.</div>`; return; }
  if (on.length > 4) { $("#out").innerHTML = `<div class="card empty">Pick up to 4 competitors, then press Compare.</div>`; return; }
  kgLoad(pr, on);
};

async function kgLoad(pr, comps) {
  const out = $("#out");
  out.innerHTML = loading("Comparing saved keywords…");
  let r;
  try { r = await api(`/api/kwgap/${pr.id}?${qs({ competitors: comps.join(",") })}`); } catch (e) { out.innerHTML = errorBox(e); return; }
  const s = r.sources, from = [];
  if (s.site_data) from.push(`saved site data (${ago(s.site_data)})`);
  if (s.list) from.push(`a saved keyword list (${ago(s.list)})`);
  if (s.gsc) from.push("Search Console");
  if (s.tracked) from.push(`${s.tracked} keywords you follow`);
  const paidNote = !r.paid.ready ? `Full keyword lists need DataForSEO. <a href="#/settings">Add it in Settings</a>.`
    : r.paid.over_budget ? "Your DataForSEO monthly limit is used up, so new lists wait until next month."
    : `<button class="btn secondary small" id="kgPaid">Get competitor keywords (uses paid credits)</button>`;
  const need = r.paid.need.length || r.paid.own_missing;
  out.innerHTML = `<div class="card section kg-src"><b>Where the numbers come from</b>
      <div>Your site: ${from.length ? esc(from.join(", ")) : "<span class='down'>nothing saved yet.</span> Follow some keywords in the project, connect Search Console, or get the lists below."}</div>
      ${r.competitors.map((m) => `<div>${esc(m.domain)}: ${m.list ? `${num(m.keywords)} saved keywords (${ago(m.fetched)})` : "no saved keyword list"}${m.tracked ? `, plus its positions on ${m.tracked} keywords you follow` : ""}</div>`).join("")}
      ${need ? `<div class="kg-paid">${r.paid.need.length ? `No fresh keyword list for ${esc(r.paid.need.join(", "))}. Without it you only see the keywords you already follow.` : "Your own site has no saved keyword list."} ${paidNote}</div>` : ""}
      <div class="muted" style="font-size:12px">“Missing” means RankScope has no saved position for your site on that search. Positions from saved lists are for the whole country; followed keywords are checked for your own area.</div></div>
    ${r.total ? `<div class="kpis">${kpi("Missing", num(r.counts.missing), "they rank, you don't", true)}${kpi("Weak", num(r.counts.weak), "they are ahead of you")}${kpi("Strong", num(r.counts.strong), "you are ahead")}${kpi("Shared", num(r.counts.shared), "all of you rank")}</div>
    <div class="card"><div class="tabs" id="kgTabs">${KG_GROUPS.map(([k, l], i) => `<button class="tab ${i ? "" : "active"}" data-g="${k}">${l} <span class="count">${num(k === "all" ? r.total : r.counts[k])}</span></button>`).join("")}</div>
      <div class="filters"><label class="kg-comp"><input type="checkbox" id="kgBrand" checked><span>Hide competitor brand names</span></label><span class="muted" id="kgHint" style="font-size:12px"></span></div>
      <div id="t"></div></div>` : `<div class="card empty">Nothing to compare yet.<br>There are no saved keywords for these sites. ${r.paid.ready ? "Press the button above to get them, or follow some keywords in the project." : "Follow some keywords in the project and add these competitors to it, or connect DataForSEO in Settings."}</div>`}`;
  const paidBtn = $("#kgPaid");
  if (paidBtn) paidBtn.onclick = async () => {
    const sites = r.paid.need.length + (r.paid.own_missing ? 1 : 0);
    if (!confirm(`This uses paid DataForSEO credits: one request for each of ${sites} website${sites > 1 ? "s" : ""}, usually a few cents each. The lists are saved for 30 days, so looking again is free. Continue?`)) return;
    paidBtn.disabled = true; paidBtn.textContent = "Getting keywords…";
    try {
      const f = await api(`/api/kwgap/${pr.id}/fetch`, { method: "POST", body: { competitors: comps, confirm: true, include_own: r.paid.own_missing } });
      if (f.errors.length) toast(f.errors[0], true); else toast(`Saved ${f.fetched.length} keyword list${f.fetched.length === 1 ? "" : "s"}.`);
      kgLoad(pr, comps);
    } catch (e) { toast(e.message, true); paidBtn.disabled = false; paidBtn.textContent = "Get competitor keywords (uses paid credits)"; }
  };
  if (!r.total) return;
  let group = "missing";
  const rowsOf = (g) => r.items.filter((x) => (g === "all" || (g === "shared" ? x.shared : x.group === g)) && !($("#kgBrand").checked && x.brand));
  const rows = () => rowsOf(group);
  const recount = () => $("#kgTabs").querySelectorAll(".tab").forEach((b) => (b.querySelector(".count").textContent = num(rowsOf(b.dataset.g).length)));
  recount();
  const posCell = (v) => (v ? `<span class="pos">${v}</span>` : '<span class="muted">—</span>');
  const cols = [
    { key: "keyword", label: "Keyword", cls: "kw", nofilter: true, render: (x) => `${kwLink(x.keyword)}${x.brand ? ' <span class="chip">brand</span>' : ""}<div class="kg-act">${x.tracked ? '<span class="muted">✓ Followed</span>' : `<button class="btn secondary small" data-track="${esc(x.keyword)}">+ Track this keyword</button>`}</div>` },
    { key: "group", label: "Group", value: (x) => KG_NAME[x.group], render: (x) => `<span class="chip ${KG_CHIP[x.group]}" style="text-transform:none">${KG_NAME[x.group]}</span>` },
    { key: "volume", label: "Searches a month", num: true, render: (x) => num(x.volume) },
    { key: "you", label: "You", num: true, render: (x) => posCell(x.you) },
    ...comps.map((c) => ({ key: "c_" + c, label: c, num: true, value: (x) => x.competitors[c] ?? null, render: (x) => posCell(x.competitors[c]) })),
    { key: "tracked", label: "Followed", nofilter: true, value: (x) => (x.tracked ? "yes" : ""), render: (x) => (x.tracked ? "Yes" : '<span class="muted">—</span>') }];
  const t = makeTable($("#t"), { csv: `keyword-gap-${r.project.domain}`, rows: rows(), columns: cols, empty: "No keywords in this group." });
  const hint = () => { const g = KG_GROUPS.find((x) => x[0] === group); $("#kgHint").textContent = g[2] ? `${g[1]}: ${g[2].toLowerCase()}. Export CSV saves this list.` : "Export CSV saves this list."; };
  hint();
  $("#kgTabs").querySelectorAll(".tab").forEach((b) => (b.onclick = () => {
    group = b.dataset.g;
    $("#kgTabs").querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
    t.setRows(rows()); hint();
  }));
  $("#kgBrand").onchange = () => { t.setRows(rows()); recount(); };
  $("#t").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-track]");
    if (!b) return;
    b.disabled = true; b.textContent = "Adding…";
    try {
      await api(`/api/projects/${pr.id}/keywords`, { method: "POST", body: { keywords: [b.dataset.track] } });
      const row = r.items.find((x) => x.keyword === b.dataset.track);
      if (row) row.tracked = true;
      toast(`Now following “${b.dataset.track}” in ${pr.name}.`);
      t.refresh();
    } catch (err) { toast(err.message, true); b.disabled = false; b.textContent = "+ Track this keyword"; }
  });
}
