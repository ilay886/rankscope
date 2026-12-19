/* Content ideas: new pages and posts for one site. Free to open; the AI outline runs only when its button is pressed. */
const ID_TABS = [["all", "All"], ["town", "Town pages"], ["question", "Questions people ask"], ["topic", "Competitor topics"], ["plan", "In your plan"], ["hidden", "Hidden"]];
const ID_ICON = { town: "📍", question: "❓", topic: "🥊" };

views.ideas = async (p) => {
  view.innerHTML = `<h1>Content ideas</h1><p class="sub">New pages and posts worth writing for one of your sites: towns you serve but have no page for, questions people ask, and topics your competitors cover. Each idea comes with a target keyword and a title.</p><div id="idTop">${loading()}</div><div id="out"></div>`;
  let projects;
  try { projects = await toolProjects(); } catch (e) { $("#idTop").innerHTML = errorBox(e); return; }
  if (!projects.length) { $("#idTop").innerHTML = toolNoProjects("you get page ideas for it here."); return; }
  const pr = projects.find((x) => String(x.id) === String(p.pid || store.get("lastProject", ""))) || projects[0];
  $("#idTop").innerHTML = `<div class="card kg-form"><label>Website ${toolPick(projects, pr.id)}</label></div>`;
  $("#tpick").onchange = () => (location.hash = `#/ideas?pid=${$("#tpick").value}`);
  ideasLoad(pr, p.tab || "all", false);
};

async function ideasLoad(pr, tab, scan) {
  const out = $("#out");
  out.innerHTML = loading(scan ? "Reading your competitors' websites… (up to a minute)" : "Looking through your saved data…");
  let r;
  try { r = await api(`/api/ideas/${pr.id}${scan ? "?scan=1" : ""}`); } catch (e) { out.innerHTML = errorBox(e); return; }
  const st = r.settings;
  out.innerHTML = `<details class="card section id-set" ${st.towns.length ? "" : "open"}><summary><b>Towns you serve and your services</b> <span class="muted">${st.towns.length ? `${st.towns.length} towns` : "add your towns to get town page ideas"}</span></summary>
      <form id="idSet"><div class="grid g2">
        <label>Towns you serve, one per line (with the state)<textarea id="idTowns" rows="6" placeholder="Allentown, PA&#10;Bethlehem, PA&#10;Phillipsburg, NJ">${esc(st.towns.join("\n"))}</textarea></label>
        <label>Your main services, one per line<textarea id="idSvc" rows="6" placeholder="${esc((st.guessed_services.length ? st.guessed_services : ["garage door repair", "garage door installation"]).join("\n"))}">${esc(st.services.join("\n"))}</textarea>
          <span class="muted" style="font-size:12px;font-weight:400">${st.guessed_services.length ? `Left empty, RankScope uses what people search for: ${esc(st.guessed_services.join(", "))}.` : "Left empty, RankScope picks them from your searches."}${st.offices.length ? ` Your offices: ${esc(st.offices.join("; "))}.` : ""}</span></label></div>
        <button class="btn">Save and refresh ideas</button></form></details>
    ${r.notes.map((n) => `<div class="card section ra-note">${esc(n)}</div>`).join("")}
    <div class="card section"><div class="card-head"><div class="tabs" id="idTabs" style="margin:0;border:0">${ID_TABS.map(([k, l]) => `<button class="tab ${k === tab ? "active" : ""}" data-t="${k}">${l} <span class="count" data-c="${k}"></span></button>`).join("")}</div>
        ${r.sources.competitors.length ? `<button class="btn secondary small" id="idScan" title="Free. Reads their sitemaps to see which pages they have.">${r.scanned ? "Competitor websites read" : "Look at competitor websites (free)"}</button>` : ""}</div>
      ${r.scanned ? `<p class="muted" style="font-size:12px;margin-top:0">Read ${r.scanned.sites.length - r.scanned.unread.length} of ${r.scanned.sites.length} competitor websites and found ${r.scanned.found} page topics you don't have.${r.scanned.unread.length ? ` Could not read: ${esc(r.scanned.unread.join(", "))}.` : ""}</p>` : ""}
      <div id="idList"></div></div>`;
  $("#idSet").onsubmit = async (e) => {
    e.preventDefault();
    const lines = (id) => $(id).value.split("\n").map((s) => s.trim()).filter(Boolean);
    const b = e.target.querySelector("button"); b.disabled = true;
    try { await api(`/api/ideas/${pr.id}/settings`, { method: "POST", body: { towns: lines("#idTowns"), services: lines("#idSvc") } }); toast("Saved."); ideasLoad(pr, tab, false); }
    catch (err) { toast(err.message, true); b.disabled = false; }
  };
  if ($("#idScan")) $("#idScan").onclick = () => ideasLoad(pr, "topic", true);
  const shown = (t) => r.ideas.filter((i) => (t === "plan" ? i.status === "plan" : t === "hidden" ? i.status === "hidden" : i.status !== "hidden" && (t === "all" || i.kind === t)));
  const EMPTY = { all: "No ideas yet. Add the towns you serve above, follow some keywords, or connect Search Console.", town: "No town page ideas. Add the towns you serve above. Towns that already have a page are left out.",
    question: "No questions found yet. They come from Search Console and your saved keywords.", topic: "No competitor topics yet. Add competitors to the project, then use Keyword gap or the button on the right.",
    plan: "Nothing in your plan yet. Press “Add to plan” on an idea.", hidden: "No hidden ideas." };
  const draw = () => {
    ID_TABS.forEach(([k]) => { const c = out.querySelector(`[data-c="${k}"]`); if (c) c.textContent = shown(k).length; });
    const list = shown(tab);
    $("#idList").innerHTML = list.length ? list.map((i) => `<div class="task id-idea" data-k="${esc(i.key)}"><div class="id-ico">${ID_ICON[i.kind]}</div><div class="grow">
        <div class="task-title"><span class="muted" style="font-size:12px">${esc(i.page_type)}</span>${i.status === "plan" ? '<span class="chip transactional" style="text-transform:none">In your plan</span>' : ""}</div>
        <b>${esc(i.title)}</b><div class="id-kw">Target keyword: <span>${esc(i.keyword)}</span></div>
        <div class="muted" style="font-size:13px;margin-top:2px">${esc(i.why)}</div>
        ${i.searches && i.searches.length ? `<div class="muted" style="font-size:12px">Searches: ${esc(i.searches.join(", "))}</div>` : ""}
        <div class="task-actions">${i.status === "plan" ? '<button class="btn secondary small" data-a="">Remove from plan</button>' : i.status === "hidden" ? '<button class="btn secondary small" data-a="">Show again</button>' : '<button class="btn small" data-a="plan">Add to plan</button>'}
          ${i.tracked ? '<span class="muted" style="font-size:12px;align-self:center">Keyword followed</span>' : '<button class="btn secondary small" data-track>Track this keyword</button>'}
          <button class="btn secondary small" data-ai title="Uses the AI you set up in Settings">✨ Write an outline with AI</button>
          <a class="btn secondary small" href="#/content?q=${encodeURIComponent(i.keyword)}">Open in Content Editor</a>
          ${i.status ? "" : '<button class="link-btn" data-a="hidden" style="font-size:12px">Hide</button>'}</div>
        <div class="ai-answer hidden"></div></div></div>`).join("") : `<div class="empty">${EMPTY[tab]}</div>`;
    $("#idList").querySelectorAll(".id-idea").forEach((row) => {
      const i = r.ideas.find((x) => x.key === row.dataset.k);
      row.querySelectorAll("[data-a]").forEach((b) => (b.onclick = async () => {
        b.disabled = true;
        try {
          await api(`/api/ideas/${pr.id}/state`, { method: "POST", body: { key: i.key, status: b.dataset.a, kind: i.kind, keyword: i.keyword, title: i.title, why: i.why } });
          i.status = b.dataset.a;
          toast(i.status === "plan" ? "Added. You will find it in the project's Action Plan." : i.status === "hidden" ? "Hidden. Find it under Hidden." : "Done.");
          draw();
        } catch (e) { toast(e.message, true); b.disabled = false; }
      }));
      const tb = row.querySelector("[data-track]");
      if (tb) tb.onclick = async () => {
        tb.disabled = true;
        try { await api(`/api/projects/${pr.id}/keywords`, { method: "POST", body: { keywords: [i.keyword] } }); i.tracked = true; toast(`Now following “${i.keyword}”.`); draw(); }
        catch (e) { toast(e.message, true); tb.disabled = false; }
      };
      row.querySelector("[data-ai]").onclick = async (e) => {
        if (typeof aiGuard === "function" && !aiGuard()) return;
        const box = row.querySelector(".ai-answer"), b = e.target;
        box.classList.remove("hidden"); box.innerHTML = typeof aiThinking === "function" ? aiThinking("Writing the outline…") : loading("Writing the outline…");
        b.disabled = true;
        try {
          const a = await api(`/api/ideas/${pr.id}/outline`, { method: "POST", body: { keyword: i.keyword, title: i.title, kind: i.kind } });
          if (typeof mdInto === "function") mdInto(box, a.outline); else box.textContent = a.outline;
          box.insertAdjacentHTML("beforeend", '<div class="task-actions"><button class="btn secondary small" data-cp>Copy</button></div>');
          box.querySelector("[data-cp]").onclick = () => copyText(a.outline);
        } catch (err) { box.innerHTML = errorBox(err); }
        b.disabled = false;
      };
    });
  };
  $("#idTabs").querySelectorAll(".tab").forEach((b) => (b.onclick = () => {
    tab = b.dataset.t;
    $("#idTabs").querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
    setHashParams("ideas", { pid: pr.id, tab });
    draw();
  }));
  draw();
}
