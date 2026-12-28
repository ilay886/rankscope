/* Your own sites on every domain report: pick one with a click, and see which sites need an upgrade and why. Loaded last. */
const MS_STATUS = { upgrade: ["Needs upgrade", "error"], fixes: ["Small fixes", "warning"], good: ["Good", "transactional"], unknown: ["Not checked yet", ""] };
const msVs = (v) => (s) => `#/${v}?d=${[s.domain, ...s.competitors].map(encodeURIComponent).join(",")}`;
const msOne = (v) => (s) => `#/${v}?d=${encodeURIComponent(s.domain)}`;
// report -> the address that opens it for one of your sites (comparisons add the competitors saved in its project)
const MS_VIEWS = {
  overview: msOne("overview"), explorer: msOne("explorer"), organic: msOne("organic"), pages: msOne("pages"), ads: msOne("ads"),
  seranking: msOne("seranking"), backlinks: msOne("backlinks"), blaudit: msOne("blaudit"), estimate: msOne("estimate"),
  compare: msVs("compare"), gap: msVs("gap"), linkgap: msVs("linkgap"),
  speed: (s) => `#/speed?${qs({ url: `https://${s.domain}/` })}`,
  audit: (s) => (s.audit_id ? `#/audit?id=${s.audit_id}` : null),
};

let msCache = null;
function mySites() {
  const who = STATUS?.user?.email;  // never reuse the list after someone else logs in
  if (!msCache || msCache.who !== who || Date.now() - msCache.t > 300000) {
    const c = { t: Date.now(), who };
    c.p = api("/api/mysites").then((r) => r.items);
    c.p.catch(() => { if (msCache === c) msCache = null; });  // failed or page changed: load again next time
    msCache = c;
  }
  return msCache.p;
}

const msChip = (s) => `<span class="chip ${MS_STATUS[s.status][1]}" style="text-transform:none">${MS_STATUS[s.status][0]}</span>`;
function msFix(s, r) {
  if (r.fix === "audit" && s.audit_id) return [`#/audit?id=${s.audit_id}`, "See what to fix"];
  if (r.fix === "speed") return [MS_VIEWS.speed(s), "Test speed"];
  if (r.fix === "index") return ["#/index", "Check pages"];
  if (r.fix === "traffic" && s.project_id) return [`#/project?id=${s.project_id}&tab=data`, "See what changed"];
  return null;
}
const msReasons = (s) => s.reasons.map((r) => { const f = msFix(s, r); return `<li class="${r.level}">${esc(r.text)}${f ? ` · <a href="${f[0]}">${f[1]}</a>` : ""}</li>`; }).join("");
const msCheck = (s) => (s.project_id ? `<button class="btn secondary small" data-mscheck="${s.project_id}">Check now</button>`
  : `<a class="btn secondary small" href="#/projects?new=${encodeURIComponent(s.domain)}">Track this site</a>`);
const msNote = (s) => (s.reasons.length ? `<ul class="ms-why">${msReasons(s)}</ul>`
  : `<p class="ms-none">${s.status === "good" ? `No upgrade needed. Site health is ${s.metrics.health} out of 100${s.metrics.speed != null ? `, phone speed ${s.metrics.speed}` : ""}.`
    : s.project_id ? "No finished check yet." : "Track it as a project and RankScope checks it every 2 weeks."}</p>`);

function msWire(el) {
  el.querySelectorAll("[data-mscheck]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try { await api(`/api/projects/${b.dataset.mscheck}/health-now`, { method: "POST", body: {} }); b.textContent = "Running…"; msCache = null; toast("Check started. Results in 5–30 minutes."); }
    catch (e) { toast(e.message, true); b.disabled = false; }
  }));
  el.querySelectorAll("[data-msfill]").forEach((b) => (b.onclick = () => { $("#aurl").value = `https://${b.dataset.msfill}/`; $("#aurl").focus(); }));
}

function msBoard(sites, link) {
  const n = (k) => sites.filter((s) => s.status === k).length;
  const sum = [[n("upgrade"), "needs an upgrade", "need an upgrade"], [n("fixes"), "needs small fixes", "need small fixes"], [n("good"), "good"], [n("unknown"), "not checked yet"]].filter(([c]) => c).map(([c, one, many]) => `<b>${c}</b> ${c === 1 ? one : many || one}`).join(" · ");
  return `<div class="card ms-board"><div class="card-head"><h2>Your sites</h2><a href="#/mydomains">Add or hide sites</a></div><p class="muted ms-sum">${sum}</p>
    ${sites.map((s) => {
      const to = link(s);
      return `<div class="ms-row"><div class="ms-main"><div class="ms-name">${to ? `<a href="${esc(to)}"><b>${esc(s.domain)}</b></a>` : `<b>${esc(s.domain)}</b>`} ${msChip(s)}</div>${msNote(s)}
        ${s.checked ? `<div class="muted ms-when">Checked ${ago(s.checked)}</div>` : ""}</div>
        <div class="ms-act">${to ? `<a class="btn small" href="${esc(to)}">Open report</a>` : `<button class="btn small" data-msfill="${esc(s.domain)}">Use this site</button>`}${msCheck(s)}</div></div>`;
    }).join("")}</div>`;
}

async function msMount(name, p, ran) {
  const seq = navSeq, chosen = p.d || p.url;
  if (p.id || (name === "seranking" && (p.tab === "ideas" || p.tab === "gap"))) return;  // an opened audit or estimate, not the start page
  let sites;
  for (;;) {
    try { [sites] = await Promise.all([mySites(), name === "estimate" ? ran : null]); break; }
    catch (e) {
      if (seq !== navSeq) return;
      if (e.message === "__stale__") continue;  // load started on the page before: ask again
      const at = view.querySelector(".searchbar") || view.querySelector(".se-head");
      if (!at || e.message === "Please log in") return;
      at.insertAdjacentHTML("afterend", `<div class="card ms-fail">Your sites didn't load. <button class="link-btn" id="msRetry">Try again</button></div>`);
      $("#msRetry").onclick = () => { view.querySelector(".ms-fail").remove(); msMount(name, p, ran); };
      return;
    }
  }
  if (seq !== navSeq || !sites.length) return;
  const link = MS_VIEWS[name];
  const anchor = view.querySelector(".searchbar") || view.querySelector(".se-head");
  if (!anchor || view.querySelector(".ms-board, .ms-pick")) return;
  if (!chosen) {
    const box = $("#out .empty");
    if (box) box.remove();
    anchor.insertAdjacentHTML("afterend", msBoard(sites, link));
    return msWire(view);
  }
  const cur = String(chosen).split(",")[0].trim().toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0];
  const mine = sites.find((s) => s.domain === cur);
  const show = (name === "overview" || name === "explorer") && mine;
  anchor.insertAdjacentHTML("afterend", `<div class="ms-pick"><span class="muted">Your sites</span>${sites.map((s) => `<a href="${esc(link(s))}" class="${s === mine ? "on" : ""}"><i class="ms-dot ${s.status}" title="${MS_STATUS[s.status][0]}"></i>${esc(s.domain)}</a>`).join("")}</div>
    ${show ? `<div class="card ms-verdict"><div class="ms-row"><div class="ms-main"><div class="ms-name"><b>Does this site need an upgrade?</b> ${msChip(mine)}</div>${msNote(mine)}
      ${mine.checked ? `<div class="muted ms-when">Checked ${ago(mine.checked)}</div>` : ""}</div><div class="ms-act">${msCheck(mine)}</div></div></div>` : ""}`);
  msWire(view);
  const on = view.querySelector(".ms-pick .on");
  if (on) on.parentElement.scrollLeft = on.offsetLeft - on.parentElement.offsetLeft - 60;
}

for (const name of Object.keys(MS_VIEWS)) {
  const draw = views[name];
  views[name] = (p = {}) => {
    const ran = draw(p);
    msMount(name, p, ran);
    return ran;
  };
}
