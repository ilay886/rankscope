/* Website report: one editable document for all your sites, written every 2 weeks (app/sitereport.py). */
const SR_BOX = /^\s*[☐☑]/;
const srDay = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });

views.sitereport = async (p) => {
  view.innerHTML = loading("Opening your reports…");
  const r = await api("/api/site-reports");
  const open = r.items.find((x) => x.id === Number(p.id)) || r.items[0];
  view.innerHTML = `<div class="sr-top"><h1>Website report</h1><p class="sub">Every 2 weeks: what to fix on each of your websites, and which pages to add for the towns you work in. Edit it, tick things off and add your own notes.</p></div>
    <div class="filters sr-bar">
      ${r.items.length ? `<select id="srPick" aria-label="Choose a report">${r.items.map((x) => `<option value="${x.id}" ${x === open ? "selected" : ""}>${esc(x.title)}</option>`).join("")}</select>` : ""}
      <button class="btn ${r.items.length ? "secondary" : ""} small" id="srNew" ${r.running ? "disabled" : ""}>${r.running ? "Writing the report…" : "Make a new report now"}</button>
      ${open ? `<button class="btn secondary small" id="srPdf">Save as PDF</button><button class="link-btn" id="srDel">Delete</button>` : ""}
      <label class="sr-auto"><input type="checkbox" id="srAuto" ${r.on ? "checked" : ""}> Make one every 2 weeks</label>
      <span class="muted" style="font-size:12px">${r.on && r.next ? `Next: ${srDay(r.next)}` : ""}</span></div>
    ${r.error ? `<div class="error-box">The last report couldn't be made: ${esc(r.error)}</div>` : ""}<div id="srDoc"></div>`;
  $("#srNew").onclick = async () => {
    const b = $("#srNew"); b.disabled = true; b.textContent = "Writing the report…";
    try { await api("/api/site-reports/run", { method: "POST" }); toast("Writing the report. This takes a minute or two."); srWait(open?.id); }
    catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "Make a new report now"; }
  };
  $("#srAuto").onchange = async (e) => {
    try { await api("/api/site-reports/auto", { method: "POST", body: { on: e.target.checked } }); toast(e.target.checked ? "RankScope makes a new report every 2 weeks." : "Automatic reports are off."); }
    catch (er) { toast(er.message, true); e.target.checked = !e.target.checked; }
  };
  if (r.running) srWait(open?.id);
  if (!open) {
    $("#srDoc").innerHTML = `<div class="card empty">${r.running ? "Your first report is being written. It opens here when it's ready." : r.on ? "Your first report is written automatically within a few minutes, or press <b>Make a new report now</b>." : "No reports yet. Press <b>Make a new report now</b>."}</div>`;
    return;
  }
  $("#srPick").onchange = (e) => { location.hash = `#/sitereport?id=${e.target.value}`; };
  $("#srPdf").onclick = () => window.print();
  $("#srDel").onclick = async () => {
    if (!confirm("Delete this report and your edits in it? This can't be undone.")) return;
    try { leaveHook = null; await api(`/api/site-reports/${open.id}`, { method: "DELETE" }); if (p.id) location.hash = "#/sitereport"; else views.sitereport({}); } catch (e) { toast(e.message, true); }
  };
  srOpen(open.id);
};

// A new report is being written: open it when it appears, unless you moved on or are typing in the current one.
function srWait(had) {
  const seq = navSeq;
  const tick = async () => {
    if (seq !== navSeq) return;
    try {
      const r = await api("/api/site-reports");
      if (r.running) return void setTimeout(tick, 4000);
      const b = $("#srNew");
      if (r.error) { toast(r.error, true); if (b) { b.disabled = false; b.textContent = "Make a new report now"; } return; }
      if (!r.items.length || r.items[0].id === had) { if (b) { b.disabled = false; b.textContent = "Make a new report now"; } return; }
      toast("Your new report is ready.");
      location.hash = `#/sitereport?id=${r.items[0].id}`;
    } catch (e) { if (e.message !== "__stale__") setTimeout(tick, 8000); }
  };
  setTimeout(tick, 3000);
}

async function srOpen(id) {
  const seq = navSeq, box = $("#srDoc");
  box.innerHTML = loading("Opening the report…");
  let d;
  try { d = await api(`/api/site-reports/${id}`); } catch (e) { if (seq === navSeq) box.innerHTML = errorBox(e); return; }
  const ideas = d.data.sites.flatMap((s) => s.pages.map((i) => ({ ...i, domain: s.domain })));
  box.innerHTML = `<div class="sr-layout"><div class="card sr-paper"><details class="sr-toc" open><summary>Contents</summary><ul id="srToc"></ul></details><div class="filters sr-tools">
      <button type="button" class="btn secondary small" data-b="h2">Heading</button><button type="button" class="btn secondary small" data-b="h3">Small heading</button><button type="button" class="btn secondary small" data-b="p">Text</button>
      <button type="button" class="btn secondary small" data-c="bold"><b>B</b></button><button type="button" class="btn secondary small" data-c="insertUnorderedList">• List</button>
      <button type="button" class="btn secondary small" id="srTodo">☐ Checklist item</button><button type="button" class="btn secondary small" data-c="undo">Undo</button>
      <span style="flex:1"></span><span class="muted" id="srSaved" style="font-size:12px" aria-live="polite">Saves by itself</span></div>
      <div id="srEd" class="editor sr-doc" contenteditable="true" role="textbox" aria-multiline="true" aria-label="Website report">${sanitizeHtml(d.html)}</div>
      <button type="button" class="btn small sr-askbtn" id="srAsk" hidden title="Ask the AI to do this item">\u2728 Ask AI</button>
      <div class="sr-ai card" id="srAi" hidden role="region" aria-live="polite" aria-label="AI answer"></div></div>
    <aside class="card sr-side"><h2>Pages to add</h2>${ideas.length ? `<p class="muted" style="font-size:13px;margin-top:0">Opens a draft in the Content Editor with spots for your own jobs and reviews.</p>${ideas.map((i, n) => `<div class="sr-idea"><b>${esc(srTitle(i))}</b>
        <div class="muted" style="font-size:12px">${esc(i.domain)} · ${i.why === "office" ? "you have an office there" : `${num(i.impressions)} Google views`}</div><button class="btn secondary small" data-draft="${n}">Start draft</button></div>`).join("")}`
      : `<p class="muted" style="font-size:13px;margin:0">${d.data.sites.some((x) => x.google === "ok") ? "No missing town pages found this time." : "Page ideas come from your Google searches. Connect Search Console to get them."}</p>`}</aside></div>`;
  box.querySelectorAll("[data-draft]").forEach((b) => (b.onclick = () => srDraft(ideas[Number(b.dataset.draft)], b)));
  srEditor(id, d.title);
}

const srTitle = (i) => `${i.service.replace(/\b\w/g, (c) => c.toUpperCase())} in ${i.town}${i.state ? ", " + i.state : ""}`;

function srEditor(id, title) {
  const ed = $("#srEd"), saved = $("#srSaved");
  let dirty = false;
  const firstText = (li) => { const w = document.createTreeWalker(li, NodeFilter.SHOW_TEXT); let n; while ((n = w.nextNode())) if (n.data.trim()) return n; return null; };
  const paint = () => ed.querySelectorAll("li").forEach((li) => { const t = li.textContent; li.classList.toggle("todo", SR_BOX.test(t)); li.classList.toggle("done", /^\s*☑/.test(t)); });
  const changed = () => { dirty = true; saved.textContent = "Editing…"; paint(); };
  const flip = (li) => { const n = firstText(li); if (!n) return; n.data = n.data.replace(/[☐☑]/, (c) => (c === "☐" ? "☑" : "☐")); changed(); };
  const here = () => { const n = getSelection().anchorNode; const el = n && (n.nodeType === 1 ? n : n.parentElement); const li = el && el.closest("li"); return li && ed.contains(li) ? li : null; };
  const caret = (node, at) => { const r = document.createRange(); r.setStart(node, at); r.collapse(true); const s = getSelection(); s.removeAllRanges(); s.addRange(r); };
  const boxIn = (li) => { if (SR_BOX.test(li.textContent)) return; const n = document.createTextNode("☐\u00a0"); li.prepend(n); if (li.childNodes.length > 1 && li.childNodes[1].nodeName === "BR") li.childNodes[1].remove(); if (li.textContent === "☐\u00a0") caret(n, 2); };
  ed.addEventListener("input", (e) => {
    if (e.inputType === "insertParagraph") {  // Enter inside a checklist starts the next box
      const li = here(), up = li && li.previousElementSibling;
      if (up && SR_BOX.test(up.textContent)) boxIn(li);
    }
    changed();
  });
  ed.addEventListener("click", (e) => {
    const a = e.target.closest("a");
    if (a) { e.preventDefault(); const h = a.getAttribute("href") || ""; if (h.startsWith("#")) location.hash = h; else window.open(a.href, "_blank", "noopener"); return; }
    const li = e.target.closest("li.todo");
    if (li && ed.contains(li) && e.clientX < li.getBoundingClientRect().left + 26) flip(li);
  });
  ed.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { const li = here(); if (li && li.classList.contains("todo")) { e.preventDefault(); flip(li); } } });
  ed.addEventListener("paste", (e) => { e.preventDefault(); document.execCommand("insertText", false, e.clipboardData.getData("text/plain")); });
  const tools = view.querySelector(".sr-tools");
  tools.querySelectorAll("button").forEach((b) => (b.onmousedown = (e) => e.preventDefault()));  // keep the cursor where it was
  tools.querySelectorAll("[data-b]").forEach((b) => (b.onclick = () => { ed.focus(); document.execCommand("formatBlock", false, b.dataset.b); changed(); }));
  tools.querySelectorAll("[data-c]").forEach((b) => (b.onclick = () => { ed.focus(); document.execCommand(b.dataset.c); changed(); }));
  $("#srTodo").onclick = () => { ed.focus(); if (!here()) document.execCommand("insertUnorderedList"); const li = here(); if (li) { boxIn(li); changed(); } };
  paint();
  srToc(ed);
  srAsk(id, ed, changed);
  let tocT;
  ed.addEventListener("input", () => { clearTimeout(tocT); tocT = setTimeout(() => srToc(ed), 600); });

  const body = () => JSON.stringify({ title, html: ed.innerHTML });
  clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    if (!ed.isConnected) return clearInterval(pollTimer);
    if (!dirty) return;
    dirty = false;
    try { await api(`/api/site-reports/${id}`, { method: "POST", body: body() }); if (!dirty) saved.textContent = "Saved"; }
    catch (e) { if (e.message !== "__stale__") { dirty = true; saved.textContent = "Not saved yet, trying again…"; } }
  }, 2000);
  leaveHook = (closing) => {
    if (!dirty) return true;
    const b = body(), big = new Blob([b]).size > 60000;  // browsers only let small requests outlive a closing tab
    if (closing && big) return false;
    dirty = false;
    fetch(`/api/site-reports/${id}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: b, keepalive: !big })
      .then((r) => { if (!r.ok) throw 0; }).catch(() => toast("Your last edits couldn't be saved. Open the report again to check it.", true));
    return true;
  };
}

// Contents: every heading in the report, click to jump to it. Rebuilt as you edit; never saved into the report.
function srToc(ed) {
  const list = $("#srToc"); if (!list) return;
  const hs = [...ed.querySelectorAll("h1,h2,h3")].filter((h) => h.textContent.trim());
  list.innerHTML = hs.length ? hs.map((h, n) => `<li class="${h.tagName === "H3" ? "sub" : ""}"><a href="#" data-h="${n}">${esc(h.textContent.trim().slice(0, 90))}</a></li>`).join("")
    : '<li class="muted">Add headings to the report and they show up here.</li>';
  list.querySelectorAll("[data-h]").forEach((a) => (a.onclick = (e) => {
    e.preventDefault(); const h = hs[Number(a.dataset.h)];
    if (h && h.isConnected) { h.scrollIntoView({ behavior: "smooth", block: "start" }); h.classList.add("sr-flash"); setTimeout(() => h.classList.remove("sr-flash"), 1200); }
  }));
}

// "Ask AI" on an open checklist item: the AI does the task in writing (steps + ready-to-paste text);
// you read it and choose whether to put it into the report under that item.
function srAsk(id, ed, changed) {
  const btn = $("#srAsk"), panel = $("#srAi"), paper = ed.closest(".sr-paper");
  let cur = null, busy = false;
  const open = (li) => li && li.classList.contains("todo") && !li.classList.contains("done") && ed.contains(li);
  const place = (li) => {
    if (busy) return;
    if (!open(li)) { btn.hidden = true; cur = null; return; }
    cur = li; const pr = paper.getBoundingClientRect(), r = li.getBoundingClientRect();
    btn.hidden = false; btn.style.top = `${r.top - pr.top}px`;
  };
  ed.addEventListener("mouseover", (e) => { const li = e.target.closest("li"); if (li) place(li); });
  document.addEventListener("selectionchange", () => { const n = getSelection().anchorNode; const el = n && (n.nodeType === 1 ? n : n.parentElement); const li = el && el.closest && el.closest("li"); if (li && ed.contains(li)) place(li); });
  btn.onmousedown = (e) => e.preventDefault();
  const section = (li) => {  // the heading above the item plus the item's own list, so the AI knows which site it is about
    let h = null, n = li;
    while (n && n !== ed) { let s = n.previousElementSibling; while (s && !/^H[1-3]$/.test(s.tagName)) s = s.previousElementSibling; if (s) { h = s; break; } n = n.parentElement; }
    return `${h ? h.textContent.trim() : ""}\n${(li.closest("ul,ol") || li).textContent.trim()}`.slice(0, 5000);
  };
  btn.onclick = async () => {
    const li = cur; if (!li || busy) return;
    if (typeof aiGuard === "function" && !aiGuard()) return;
    busy = true; btn.disabled = true; btn.textContent = "Asking the AI\u2026";
    const item = li.textContent.trim();
    panel.hidden = false;
    { const pr = paper.getBoundingClientRect(), r = li.getBoundingClientRect(); panel.style.top = `${r.bottom - pr.top + 6}px`; }
    panel.innerHTML = `<div class="sr-ai-head"><b>\u2728 AI: ${esc(item.replace(/^[\u2610\u2611\s]+/, "").slice(0, 120))}</b><button type="button" class="link-btn" data-x>Close</button></div>${loading("The AI is working on this item\u2026 (up to a minute)")}`;
    panel.querySelector("[data-x]").onclick = () => { panel.hidden = true; };
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    try {
      const r = await api(`/api/site-reports/${id}/ask`, { method: "POST", body: { item, section: section(li) } });
      panel.innerHTML = `<div class="sr-ai-head"><b>\u2728 AI: ${esc(item.replace(/^[\u2610\u2611\s]+/, "").slice(0, 120))}</b><button type="button" class="link-btn" data-x>Close</button></div>
        <div class="sr-ai-body">${sanitizeHtml(r.html)}</div>
        <p class="muted" style="font-size:12px;margin:8px 0">Check it before you use it. Fill in every [ADD: ...] with your own real details.</p>
        <div class="filters"><button type="button" class="btn small" data-put>Put it in the report under this item</button><button type="button" class="btn secondary small" data-copy>Copy</button><button type="button" class="btn secondary small" data-again>Ask again</button></div>`;
      panel.querySelector("[data-x]").onclick = () => { panel.hidden = true; };
      panel.querySelector("[data-copy]").onclick = () => copyText(panel.querySelector(".sr-ai-body").innerText);
      panel.querySelector("[data-again]").onclick = () => { cur = li; btn.onclick(); };
      panel.querySelector("[data-put]").onclick = () => {
        if (!li.isConnected) { toast("That item is no longer in the report.", true); return; }
        const box = document.createElement("div"); box.className = "sr-ans";
        box.innerHTML = `<p><b>AI notes:</b></p>${sanitizeHtml(r.html)}`;
        li.appendChild(box); changed(); srToc(ed); panel.hidden = true; toast("Added under the item. Edit it like any other text.");
      };
    } catch (e) {
      if (e.message !== "__stale__") panel.innerHTML = `<div class="sr-ai-head"><b>\u2728 AI</b><button type="button" class="link-btn" data-x>Close</button></div>${errorBox(e)}`;
      const x = panel.querySelector("[data-x]"); if (x) x.onclick = () => { panel.hidden = true; };
    } finally { busy = false; btn.disabled = false; btn.textContent = "\u2728 Ask AI"; place(li); }
  };
}

// A suggested page becomes a Content Editor draft. Nothing is invented: [ADD …] marks what only you know.
async function srDraft(i, btn) {
  const title = srTitle(i), keyword = `${i.service} ${i.town}`.toLowerCase(), svc = i.service.toLowerCase(), town = esc(i.town);
  btn.disabled = true; btn.textContent = "Opening the draft…";
  try {
    const have = (await api("/api/content/docs")).items.find((x) => x.keyword === keyword && x.title.includes(i.domain));
    if (have) { location.hash = `#/content?id=${have.id}`; return; }
    btn.textContent = "Reading the top pages… (30 seconds)";
    let brief;
    try { brief = await api("/api/content/brief", { method: "POST", body: { keyword, ...loc() } }); }
    catch (e) {
      if (e.message === "__stale__") throw e;  // without the top pages the draft still works, just with fewer tips
      brief = { keyword, words: { min: 500, max: 1200, target: 800 }, headings_target: 4, headings: [], questions: [], pages: [], terms: [] };
    }
    const html = `<h1>${esc(title)}</h1><p>[ADD: two or three sentences in your own words. What you do in ${town}, and how fast you can get there.]</p>
<h2>What we do in ${town}</h2><p>[ADD: the ${esc(svc)} work you really do here, with prices or price ranges if you share them.]</p>
<h2>Recent jobs in ${town}</h2><p>[ADD: one or two real jobs. The problem, what you did, and a photo.]</p>
<h2>What customers in ${town} say</h2><p>[ADD: a real review from a customer in this town.]</p>
<h2>Common questions</h2><h3>[ADD: a question customers in ${town} ask you]</h3><p>[ADD: your answer.]</p>`;
    const doc = await api("/api/content/docs", { method: "POST", body: { keyword, brief, location: loc().location, title: `${title} | ${i.domain}`, html } });
    location.hash = `#/content?id=${doc.id}`;
  } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Start draft"; }
}
