// ---------- RankScope AI: Copilot chat, Action Plan, AI writing tools ----------
"use strict";

// Small, safe markdown renderer (escape first, then format)
function md(src) {
  const blocks = [];
  let t = String(src || "").replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => { blocks.push(code); return `\u0000${blocks.length - 1}\u0000`; });
  t = esc(t);
  const inline = (s) => s.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const lines = t.split("\n");
  let out = "", list = null, table = [];
  const flushList = () => { if (list) { out += `</${list}>`; list = null; } };
  const flushTable = () => {
    if (!table.length) return;
    const rows = table.filter((r) => !/^\s*\|?\s*:?-{2,}/.test(r)).map((r) => r.trim().replace(/\\\|/g, "\u0001").replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim().replace(/\u0001/g, "|"))));
    out += `<div class="table-wrap"><table class="md-table"><thead><tr>${rows[0].map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.slice(1).map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    table = [];
  };
  for (const raw of lines) {
    const l = raw.trimEnd();
    if (/^\s*\|.*\|\s*$/.test(l)) { flushList(); table.push(l); continue; }
    flushTable();
    let m;
    if ((m = l.match(/^\u0000(\d+)\u0000$/))) { flushList(); out += `<div class="code-block"><button class="btn secondary small" data-copycode="${m[1]}">Copy</button><pre>${esc(blocks[m[1]])}</pre></div>`; continue; }
    if ((m = l.match(/^(#{1,4})\s+(.*)/))) { flushList(); const n = Math.min(4, m[1].length + 1); out += `<h${n}>${inline(m[2])}</h${n}>`; continue; }
    if ((m = l.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { flushList(); out += "<ul>"; list = "ul"; } const ck = m[1].match(/^\[( |x)\]\s*(.*)/i); out += ck ? `<li class="ck">${ck[1].trim() ? "☑" : "☐"} ${inline(ck[2])}</li>` : `<li>${inline(m[1])}</li>`; continue; }
    if ((m = l.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { flushList(); out += "<ol>"; list = "ol"; } out += `<li>${inline(m[1])}</li>`; continue; }
    flushList();
    if (/^-{3,}$/.test(l.trim())) { out += "<hr>"; continue; }
    if (l.trim()) out += `<p>${inline(l)}</p>`;
  }
  flushList(); flushTable();
  out = out.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(blocks[i])}</code>`);
  return { html: `<div class="md" dir="auto">${out}</div>`, blocks };
}
function mdInto(el, text) {
  const r = md(text);
  el.innerHTML = r.html;
  el.querySelectorAll("[data-copycode]").forEach((b) => (b.onclick = () => copyText(r.blocks[b.dataset.copycode])));
}

const aiReady = () => !!(STATUS && STATUS.ai);
function aiNeedSetup(el) {
  el.innerHTML = `<div class="card ai-setup-note"><b>✨ Turn on the free AI first</b><p class="muted" style="margin:4px 0 10px">It takes one minute: get a free Google Gemini key (no credit card), or use Ollama on your own computer.</p><a class="btn" href="#/settings?ai=1">Set up AI</a></div>`;
}
function aiGuard() {
  if (aiReady()) return true;
  toast("Set up the free AI in Settings first.", true);
  location.hash = "#/settings?ai=1";
  return false;
}
const aiThinking = (msg = "AI is thinking…") => `<div class="ai-thinking"><span class="dots"><i></i><i></i><i></i></span>${esc(msg)}</div>`;

// ---------- Copilot ----------
const PROMPT_LIBRARY = [
  ["🩺 Audit", [
    ["What should I fix first?", "Look at all my site's data and tell me the 5 most important things to do this week to get more Google traffic, in priority order, with exact steps."],
    ["Why is my traffic changing?", "Compare my last 28 days with the previous period. What changed, what are the likely reasons, and what should I do?"],
    ["Technical SEO review", "Review my site audit and page speed results. Explain each problem in simple words and tell me exactly how to fix it."]]],
  ["🔑 Keywords", [
    ["Quick-win keywords", "Which of my keywords are closest to page 1 / the top 3, and what exactly should I change on each page to move them up?"],
    ["New keyword ideas", "Suggest 30 new keywords my site should target, grouped by topic and search intent, with which page (existing or new) should target each."],
    ["Beat my competitors", "Compare my rankings with my competitors. Where are they beating me and what's my plan to overtake them?"]]],
  ["✍️ Content", [
    ["Content plan for 1 month", "Create a 4-week content plan for my site: 8 articles with title, target keyword, search intent and an outline for each."],
    ["Improve my top page", "Take my page with the most impressions and tell me how to improve its title, description, headings and content to get more clicks."],
    ["Write titles & descriptions", "Write new SEO titles (max 60 chars) and meta descriptions (max 155 chars) for my top 10 pages. Return a table."]]],
  ["📍 Local", [
    ["Rank higher on Google Maps", "Give me a step-by-step plan to rank higher on Google Maps for my business, using my profile and reviews data."],
    ["Google Business posts", "Write 4 Google Business Profile posts for this month (with a call to action each)."],
    ["Get more reviews", "Write a short WhatsApp message and an email I can send customers to ask for a Google review, plus tips to get more reviews."]]],
  ["🧩 Technical", [
    ["Schema markup for my site", "Which schema.org markup should my site have? Write the JSON-LD code ready to paste."],
    ["Internal linking plan", "Suggest an internal linking plan between my top pages: which page should link to which, with what anchor text."],
    ["robots.txt & sitemap check", "Explain what a good robots.txt and sitemap should look like for my site and what to check in Search Console."]]],
];

views.copilot = async (p) => {
  const [projects, chats] = await Promise.all([api("/api/projects"), api("/api/ai/chats")]);
  let pid = p.pid ? Number(p.pid) : (projects.items[0] || {}).id || null;
  let chatId = p.chat ? Number(p.chat) : null;
  let messages = [];
  if (chatId) {
    try { const c = await api(`/api/ai/chats/${chatId}`); messages = c.messages; pid = c.project_id || pid; } catch { chatId = null; }
  }
  view.innerHTML = `<div class="copilot">
    <aside class="card cp-side"><a class="btn" href="#/copilot${pid ? "?pid=" + pid : ""}" style="width:100%;text-align:center">+ New chat</a>
      <div class="nav-label" style="color:var(--ink-3);padding:14px 2px 6px">Your chats</div>
      <div id="cpChats">${chats.items.length ? chats.items.map((c) => `<div class="cp-chat ${c.id === chatId ? "active" : ""}"><a href="#/copilot?chat=${c.id}" title="${esc(c.title)}">${esc(c.title)}</a><button class="link-btn" data-del="${c.id}" title="Delete">✕</button></div>`).join("") : '<p class="muted" style="font-size:12px">No chats yet.</p>'}</div>
      <div class="nav-label" style="color:var(--ink-3);padding:18px 2px 6px">AI tools</div>
      <a href="#/copilot?tool=schema" class="cp-tool">🧩 Schema generator</a>
      <a href="#/onpage" class="cp-tool">🏷 Title &amp; meta writer</a>
      <a href="#/content" class="cp-tool">✍️ AI article writer</a>
      ${pid ? `<a href="#/project?id=${pid}&tab=plan" class="cp-tool">✅ Action Plan</a>` : ""}
    </aside>
    <section class="cp-main card"><div class="cp-head"><div><h1 style="margin:0">✨ AI SEO Copilot</h1><p class="sub" style="margin:2px 0 0">Ask anything about your site's SEO. It reads your real data: Search Console, rankings, audit, speed and Google profile.</p></div>
      <label class="muted" style="font-size:12px">Website<select id="cpProj">${projects.items.map((x) => `<option value="${x.id}" ${x.id === pid ? "selected" : ""}>${esc(x.domain)}</option>`).join("")}<option value="" ${pid ? "" : "selected"}>No website (general question)</option></select></label></div>
      <div id="cpBody" class="cp-body"></div>
      <form id="cpForm" class="cp-input"><textarea id="cpMsg" rows="2" dir="auto" placeholder="Ask in English or Hebrew… e.g. “How do I get more clicks from Google?”"></textarea><button class="btn" id="cpSend">Send</button></form>
    </section></div>`;
  view.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => { if (!confirm("Delete this chat?")) return; await api(`/api/ai/chats/${b.dataset.del}`, { method: "DELETE" }); location.hash = "#/copilot"; }));
  $("#cpProj").onchange = () => { pid = $("#cpProj").value ? Number($("#cpProj").value) : null; };
  const body = $("#cpBody");
  if (p.tool === "schema") return schemaTool(body);
  if (!aiReady()) { aiNeedSetup(body); $("#cpForm").classList.add("hidden"); return; }
  const draw = () => {
    if (!messages.length) {
      body.innerHTML = `<div class="cp-empty"><p class="muted">Pick a ready-made prompt or write your own:</p>${PROMPT_LIBRARY.map(([cat, items]) => `<div class="cp-cat"><b>${cat}</b><div class="cp-prompts">${items.map(([l, q]) => `<button type="button" class="cp-prompt" data-q="${esc(q)}">${esc(l)}</button>`).join("")}</div></div>`).join("")}</div>`;
      body.querySelectorAll("[data-q]").forEach((b) => (b.onclick = () => { $("#cpMsg").value = b.dataset.q; send(); }));
      return;
    }
    body.innerHTML = messages.map((m, i) => `<div class="msg ${m.role}"><div class="bubble" data-i="${i}"></div>${m.role === "assistant" ? `<div class="msg-tools"><button class="link-btn" data-copy="${i}">Copy</button></div>` : ""}</div>`).join("");
    body.querySelectorAll(".bubble").forEach((el) => { const m = messages[el.dataset.i]; if (m.role === "assistant") mdInto(el, m.content); else { el.dir = "auto"; el.textContent = m.content; } });
    body.querySelectorAll("[data-copy]").forEach((b) => (b.onclick = () => copyText(messages[b.dataset.copy].content)));
    body.scrollTop = body.scrollHeight;
  };
  const send = async () => {
    const text = $("#cpMsg").value.trim();
    if (!text) return;
    messages.push({ role: "user", content: text });
    $("#cpMsg").value = "";
    $("#cpSend").disabled = true;
    draw();
    body.insertAdjacentHTML("beforeend", aiThinking("Reading your site data and thinking…"));
    body.scrollTop = body.scrollHeight;
    try {
      const r = await api("/api/ai/chat", { method: "POST", body: { message: text, chat_id: chatId, project_id: pid } });
      messages.push({ role: "assistant", content: r.reply });
      if (!chatId) {
        chatId = r.chat_id; history.replaceState(null, "", `#/copilot?chat=${chatId}`);
        const list = $("#cpChats");
        if (list) { if (!list.querySelector(".cp-chat")) list.innerHTML = ""; list.insertAdjacentHTML("afterbegin", `<div class="cp-chat active"><a href="#/copilot?chat=${chatId}" title="${esc(text)}">${esc(text.slice(0, 70))}</a></div>`); }
      }
    } catch (e) {
      if (e.message === "__stale__") return;
      messages.pop();
      $("#cpMsg").value = text;
      toast(e.message, true);
    }
    $("#cpSend").disabled = false;
    draw();
  };
  $("#cpForm").onsubmit = (e) => { e.preventDefault(); send(); };
  $("#cpMsg").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
  draw();
  if (p.q) { $("#cpMsg").value = p.q; history.replaceState(null, "", "#/copilot" + (pid ? "?pid=" + pid : "")); send(); }
};

function schemaTool(el) {
  $("#cpForm").classList.add("hidden");
  el.innerHTML = `<h2>🧩 Schema generator</h2><p class="muted" style="margin-top:0">Creates schema.org JSON-LD (structured data) for any page, so Google can show rich results: stars, FAQs, business info, prices.</p>
    <form id="scf" class="searchbar"><input type="text" id="scu" placeholder="https://yoursite.com/page"><select id="sct">${["auto", "LocalBusiness", "Organization", "Product", "Article", "FAQPage", "Service", "BreadcrumbList", "Event", "Recipe"].map((t) => `<option>${t}</option>`).join("")}</select><button class="btn">✨ Generate</button></form><div id="sco"></div>`;
  $("#scf").onsubmit = async (e) => {
    e.preventDefault();
    if (!aiGuard()) return;
    $("#sco").innerHTML = aiThinking("Reading the page and writing the code…");
    try {
      const r = await api("/api/ai/schema", { method: "POST", body: { url: $("#scu").value.trim(), type: $("#sct").value } });
      $("#sco").innerHTML = `<div class="code-block"><button class="btn secondary small" id="scc">Copy</button><pre>${esc(r.code)}</pre></div>
        <p class="muted" style="font-size:12px">Replace any PLACEHOLDER values, paste it inside the page's &lt;head&gt;, then test it at <a href="https://search.google.com/test/rich-results" target="_blank" rel="noopener">Google's Rich Results Test</a>.</p>`;
      $("#scc").onclick = () => copyText(r.code);
    } catch (err) { $("#sco").innerHTML = errorBox(err); }
  };
}

// ---------- Action Plan (project tab) ----------
const CAT_ICON = { Setup: "⚙️", Content: "✍️", "Click-through": "🖱", Traffic: "📉", Rankings: "📈", Technical: "🛠", "On-page": "🏷", Indexing: "🗂", Speed: "⚡", Local: "📍" };
async function projectPlan(pr, el) {
  el.innerHTML = loading("Building your action plan from your site's data…");
  let d;
  try { d = await api(`/api/projects/${pr.id}/plan`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const cats = [...new Set(d.tasks.map((t) => t.category))];
  let filter = "open";
  const pct = d.counts.total ? Math.round((d.counts.done / d.counts.total) * 100) : 0;
  el.innerHTML = `<div class="grid g3"><div class="card kpi"><div class="label">Tasks to do</div><div class="value">${d.counts.total - d.counts.done}</div><div class="note">${d.counts.high} high priority</div></div>
      <div class="card kpi"><div class="label">Done</div><div class="value accent">${d.counts.done}</div><div class="progress"><span style="width:${pct}%"></span></div></div>
      <div class="card kpi"><div class="label">AI help</div><div class="value" style="font-size:16px;line-height:1.4">${aiReady() ? "Press <b>✨ Fix it with AI</b> on any task" : '<a href="#/settings?ai=1">Turn on the free AI</a>'}</div><div class="note">Ready-to-paste fixes from your data</div></div></div>
    <div class="card section"><div class="card-head"><h2>Your SEO to-do list</h2><div class="tabs" style="margin:0;border:0" id="pf">${[["open", "To do"], ["high", "High priority"], ...cats.map((c) => [c, c]), ["done", "Done"]].map(([k, l], i) => `<button class="tab ${i ? "" : "active"}" data-f="${esc(k)}">${esc(l)}</button>`).join("")}</div></div>
      <p class="muted" style="margin-top:-4px;font-size:12px">Built from your Search Console, rankings, site audit, index, speed and Google profile data. Refreshes every time you open it.</p>
      <div id="ptasks"></div></div>`;
  const draw = () => {
    const list = d.tasks.filter((t) => filter === "done" ? t.done : filter === "open" ? !t.done : filter === "high" ? !t.done && t.priority === "high" : !t.done && t.category === filter);
    $("#ptasks").innerHTML = list.length ? list.map((t) => `<div class="task ${t.done ? "done" : ""}" data-k="${esc(t.key)}">
        <label class="task-check"><input type="checkbox" ${t.done ? "checked" : ""}></label>
        <div class="grow"><div class="task-title"><span class="pri ${t.priority}">${t.priority}</span><span class="muted" style="font-size:12px">${CAT_ICON[t.category] || ""} ${esc(t.category)}</span></div>
          <b>${esc(t.title)}</b><div class="muted" style="font-size:13px;margin-top:2px">${esc(t.detail)}</div>
          ${t.impact ? `<div class="impact">↗ ${esc(t.impact)}</div>` : ""}
          ${t.data && t.data.pages && t.data.pages.length ? `<details class="task-pages"><summary>${t.data.pages.length} affected page${t.data.pages.length > 1 ? "s" : ""}</summary>${t.data.pages.map((x) => `<div>${urlCell(x.url)}${x.title !== undefined ? ` <span class="muted">— ${esc(x.title || "(no title)")}</span>` : ""}</div>`).join("")}</details>` : ""}
          <div class="task-actions">${t.done ? "" : `<button class="btn small" data-fix>✨ Fix it with AI</button>`}${t.link ? `<a class="btn secondary small" href="${esc(t.link)}" ${t.link.startsWith("http") ? 'target="_blank" rel="noopener"' : ""}>Open tool</a>` : ""}</div>
          <div class="ai-answer hidden"></div></div></div>`).join("") : `<div class="empty">${filter === "done" ? "Nothing marked done yet." : "🎉 Nothing to do here."}</div>`;
    $("#ptasks").querySelectorAll(".task").forEach((row) => {
      const t = d.tasks.find((x) => x.key === row.dataset.k);
      row.querySelector("input").onchange = async (e) => {
        t.done = e.target.checked;
        await api(`/api/projects/${pr.id}/plan/done`, { method: "POST", body: { key: t.key, done: t.done } });
        d.counts.done += t.done ? 1 : -1;
        toast(t.done ? "Nice work! Marked as done." : "Moved back to the to-do list.");
        draw();
      };
      const fb = row.querySelector("[data-fix]");
      if (fb) fb.onclick = async () => {
        if (!aiGuard()) return;
        const box = row.querySelector(".ai-answer");
        box.classList.remove("hidden");
        box.innerHTML = aiThinking("Writing the fix from your data…");
        fb.disabled = true;
        try {
          const r = await api(`/api/projects/${pr.id}/plan/fix`, { method: "POST", body: { key: t.key } });
          mdInto(box, r.answer);
          box.insertAdjacentHTML("beforeend", `<div class="task-actions"><button class="btn secondary small" data-cp>Copy</button><a class="btn secondary small" href="#/copilot?${qs({ pid: pr.id, q: `About this task: "${t.title}". ` })}">Ask a follow-up</a><button class="btn secondary small" data-dn>Mark as done</button></div>`);
          box.querySelector("[data-cp]").onclick = () => copyText(r.answer);
          box.querySelector("[data-dn]").onclick = () => row.querySelector("input").click();
        } catch (e) { box.innerHTML = errorBox(e); }
        fb.disabled = false;
      };
    });
  };
  $("#pf").querySelectorAll("[data-f]").forEach((b) => (b.onclick = () => { $("#pf").querySelectorAll("[data-f]").forEach((x) => x.classList.toggle("active", x === b)); filter = b.dataset.f; draw(); }));
  draw();
}

// ---------- Content Editor AI tools ----------
function aiEditorTools(brief, ed, changed, titleEl, getScore) {
  const bar = $("#aitb");
  if (!bar) return;
  const acts = [["outline", "Outline"], ["draft", "Write article"], ["section", "Next section"], ["improve", "Improve selection"], ["faq", "Add FAQ"], ["terms", "Add missing terms"], ["titles", "Title ideas"]];
  const flows = [["flow_outline", "1 · Outline with real experience"], ["flow_dupes", "2 · Hunt duplicate pages"], ["flow_trim", "3 · Cut the padding"], ["flow_facts", "4 · Fact check before publishing"]];
  bar.innerHTML = `<div class="ai-menu"><button type="button" class="btn small ai-btn" id="aiMenuBtn">✨ AI writer ▾</button><div class="ai-pop hidden" id="aiPop">${acts.map(([k, l]) => `<button type="button" data-ai="${k}">${l}</button>`).join("")}<div class="muted" style="font-size:11px;padding:8px 10px 2px;border-top:1px solid var(--line,#e5e7eb);margin-top:4px">CONTENT WORKFLOW</div>${flows.map(([k, l]) => `<button type="button" data-flow="${k}">${l}</button>`).join("")}</div></div>`;
  let saved = null;
  const pop = $("#aiPop");
  $("#aiMenuBtn").onmousedown = (e) => e.preventDefault();
  $("#aiMenuBtn").onclick = () => {
    const sel = window.getSelection();
    saved = sel.rangeCount && ed.contains(sel.anchorNode) && !sel.isCollapsed ? sel.getRangeAt(0).cloneRange() : null;
    pop.classList.toggle("hidden");
  };
  document.addEventListener("click", (e) => { if (!bar.contains(e.target)) pop.classList.add("hidden"); });
  const panel = document.createElement("div");
  panel.className = "ai-panel hidden";
  ed.before(panel);
  // the 4-step content workflow: a small form for what each step needs, then the answer to read and copy (never auto-replaces text)
  const FLOW_FORM = {
    flow_outline: { title: "Outline with real experience", help: "Marks every spot that needs your own experience, real numbers or a case from the field, and leaves [brackets] for you to fill. Nothing invented.",
      fields: [["topic", "Topic", () => brief.keyword], ["notes", "Notes for the AI (optional)", () => ""]] },
    flow_dupes: { title: "Hunt duplicate pages", help: "Compares the draft in the editor with pages already on your site: repeated angles, near-identical paragraphs, pages where only the town or service changes. For each overlap: merge, delete or rewrite.",
      fields: [["pages", "Your site: type the domain (uses its latest Site Audit) or paste page URLs / topics", () => localStorage.getItem("rs_flow_site") || ""]] },
    flow_trim: { title: "Cut the padding", help: "Shortens and sharpens the draft in the editor. Adds nothing new, and lists the sentences that read like generic SEO padding.",
      fields: [["intent", "What was the reader searching for?", () => brief.keyword]] },
    flow_facts: { title: "Fact check before publishing", help: "Lists every factual claim to verify by hand, assumptions that may be out of date, and what kind of primary source can confirm each. It doesn't fix or invent sources.",
      fields: [["topic", "Topic", () => brief.keyword], ["year", "Year", () => String(new Date().getFullYear())]] },
  };
  pop.querySelectorAll("[data-flow]").forEach((b) => {
    b.onmousedown = (e) => e.preventDefault();
    b.onclick = () => {
      pop.classList.add("hidden");
      if (!aiGuard()) return;
      const k = b.dataset.flow, f = FLOW_FORM[k];
      panel.classList.remove("hidden");
      panel.innerHTML = `<div class="card-head" style="margin:0 0 6px"><b>✨ ${esc(f.title)}</b><button type="button" class="link-btn" id="aiX">Close</button></div>
        <p class="muted" style="font-size:12px;margin:0 0 8px">${esc(f.help)}</p>
        <form id="flowF" class="form-grid">${f.fields.map(([n, l, v]) => `<label>${esc(l)}${n === "pages" ? `<textarea name="${n}" rows="3">${esc(v())}</textarea>` : `<input name="${n}" value="${esc(v())}">`}</label>`).join("")}
        <div><button class="btn small">Run</button></div></form><div id="flowOut"></div>`;
      $("#aiX").onclick = () => panel.classList.add("hidden");
      $("#flowF").onsubmit = async (e) => {
        e.preventDefault();
        const body = { action: k, draft: ed.innerHTML };
        new FormData(e.target).forEach((v, n) => (body[n] = String(v)));
        if (body.pages) { try { localStorage.setItem("rs_flow_site", body.pages.slice(0, 2000)); } catch (x) { /* private mode */ } }
        const out = $("#flowOut");
        out.innerHTML = aiThinking(k === "flow_dupes" ? "Comparing with your site's pages…" : "Working…");
        try {
          const r = await api("/api/ai/flow", { method: "POST", body });
          out.innerHTML = `<div style="display:flex;gap:6px;margin:8px 0">${k === "flow_outline" ? '<button type="button" class="btn small" id="flIns">Insert outline</button>' : ""}<button type="button" class="btn secondary small" id="flCp">Copy</button></div><div id="flTxt"></div>`;
          mdInto($("#flTxt"), r.text);
          $("#flCp").onclick = () => copyText(r.text);
          if ($("#flIns")) $("#flIns").onclick = () => { ed.insertAdjacentHTML("beforeend", outlineHtml(r.text)); changed(); panel.classList.add("hidden"); };
        } catch (err) { out.innerHTML = errorBox(err); }
      };
    };
  });
  pop.querySelectorAll("[data-ai]").forEach((b) => {
    b.onmousedown = (e) => e.preventDefault();
    b.onclick = async () => {
      pop.classList.add("hidden");
      if (!aiGuard()) return;
      const action = b.dataset.ai;
      const body = { action, keyword: brief.keyword, brief, text: ed.innerHTML };
      if (action === "improve") {
        if (!saved) return toast("Select some text in the editor first.", true);
        const div = document.createElement("div"); div.appendChild(saved.cloneContents());
        body.selection = div.innerHTML;
      }
      if (action === "terms") {
        const miss = getScore().terms.filter((t) => t.st === "missing" || t.st === "low").map((t) => t.term);
        if (!miss.length) return toast("You already use all the recommended terms.");
        body.instructions = "Missing recommended terms: " + miss.join(", ");
      }
      if (action === "draft" && (ed.innerText || "").trim().split(/\s+/).length > 80 && !confirm("Replace your current text with a full AI-written article?")) return;
      panel.classList.remove("hidden");
      panel.innerHTML = aiThinking(action === "draft" ? "Writing the full article (about a minute)…" : "Writing…");
      try {
        const r = await api("/api/ai/write", { method: "POST", body });
        const text = r.text;
        if (action === "outline" || action === "titles") {
          panel.innerHTML = `<div class="card-head" style="margin:0"><b>✨ ${action === "outline" ? "Suggested outline" : "Title & description ideas"}</b><div style="display:flex;gap:6px">${action === "outline" ? '<button type="button" class="btn small" id="aiIns">Insert outline</button>' : ""}<button type="button" class="btn secondary small" id="aiCopy">Copy</button><button type="button" class="link-btn" id="aiX">Close</button></div></div><div id="aiOut"></div>`;
          mdInto($("#aiOut"), text);
          $("#aiCopy").onclick = () => copyText(text);
          $("#aiX").onclick = () => panel.classList.add("hidden");
          if ($("#aiIns")) $("#aiIns").onclick = () => { ed.insertAdjacentHTML("beforeend", outlineHtml(text)); changed(); panel.classList.add("hidden"); };
          return;
        }
        const clean = sanitizeHtml(text);
        if (action === "improve" && saved) {
          saved.deleteContents();
          const frag = document.createRange().createContextualFragment(clean);
          saved.insertNode(frag);
        } else if (action === "draft" || action === "terms") {
          ed.innerHTML = (ed.querySelector("h1") && !/<h1/i.test(clean) ? ed.querySelector("h1").outerHTML : "") + clean;
        } else {
          ed.insertAdjacentHTML("beforeend", clean);
        }
        changed();
        panel.innerHTML = `<span>✨ Done — review and edit the text. Score updates automatically.</span><button type="button" class="link-btn" id="aiX">Close</button>`;
        $("#aiX").onclick = () => panel.classList.add("hidden");
        setTimeout(() => panel.classList.add("hidden"), 6000);
      } catch (e) { panel.innerHTML = errorBox(e); }
    };
  });
}
function outlineHtml(text) {
  return text.split("\n").map((l) => {
    const m = l.match(/^\s*(#{1,4}|[-*]|\d+[.)])?\s*(?:\*\*)?(H[1-3])?[:\s-]*(.+?)(?:\*\*)?\s*$/i);
    if (!m || !m[3].trim()) return "";
    const lvl = m[2] ? m[2].toLowerCase() : m[1] && m[1].startsWith("#") ? "h" + Math.min(3, m[1].length) : m[1] ? "h3" : "h2";
    return lvl === "h1" ? "" : `<${lvl}>${esc(m[3].replace(/\*\*/g, ""))}</${lvl}><p><br></p>`;
  }).join("");
}
// Allow-list cleaner: parses in an inert document (nothing runs), keeps simple formatting and safe links only.
const SAFE_TAGS = new Set("h1 h2 h3 h4 h5 h6 p br hr b strong i em u s sub sup ul ol li blockquote pre code a table thead tbody tr th td span div img figure figcaption".split(" "));
const DROP_TAGS = new Set("script style iframe object embed template noscript textarea select svg math link meta base form".split(" "));
const SAFE_ATTRS = { a: ["href", "title"], img: ["src", "alt", "title", "width", "height"], th: ["colspan", "rowspan"], td: ["colspan", "rowspan"], ol: ["start"] };
function safeUrl(v, img) {
  const s = String(v || "").replace(/[\u0000- \u007f]/g, "").toLowerCase();
  if (/^https?:\/\//.test(s) || (!img && s.startsWith("mailto:")) || (/^[/#]/.test(s) && !s.startsWith("//"))) return String(v).trim();
  return null;
}
function sanitizeHtml(html) {
  const src = new DOMParser().parseFromString(`<body>${html || ""}</body>`, "text/html").body;
  const out = document.createElement("div");
  const walk = (from, to) => {
    for (const n of [...from.childNodes]) {
      if (n.nodeType === 3) { to.appendChild(document.createTextNode(n.textContent)); continue; }
      if (n.nodeType !== 1) continue;
      const tag = n.tagName.toLowerCase();
      if (DROP_TAGS.has(tag)) continue;
      if (!SAFE_TAGS.has(tag)) { walk(n, to); continue; } // unwrap unknown tags, keep their text
      const el = document.createElement(tag);
      for (const a of SAFE_ATTRS[tag] || []) {
        if (!n.hasAttribute(a)) continue;
        let v = n.getAttribute(a);
        if (a === "href" || a === "src") { v = safeUrl(v, tag === "img"); if (v == null) continue; }
        el.setAttribute(a, v);
      }
      if (tag === "a") el.setAttribute("rel", "noopener nofollow");
      walk(n, el);
      to.appendChild(el);
    }
  };
  walk(src, out);
  return out.innerHTML;
}

// ---------- On-Page checker: AI title & meta writer ----------
function aiOnPage(r) {
  const out = $("#out");
  if (!out) return;
  const card = document.createElement("div");
  card.className = "card section ai-card";
  card.innerHTML = `<div class="card-head" style="margin:0"><div><h2>✨ Let AI rewrite this page's title, description &amp; H1</h2><p class="muted" style="margin:2px 0 0;font-size:13px">Three options written for “${esc(r.keyword)}”, ready to paste into your website.</p></div><button class="btn" id="aimeta">✨ Write options</button></div><div id="aimo"></div>`;
  out.appendChild(card);
  $("#aimeta").onclick = async () => {
    if (!aiGuard()) return;
    $("#aimo").innerHTML = aiThinking("Reading the page…");
    try {
      const x = await api("/api/ai/meta", { method: "POST", body: { url: r.url, keyword: r.keyword } });
      $("#aimo").innerHTML = (x.options || []).map((o, i) => `<div class="meta-opt"><div class="serp-prev" dir="auto"><div class="t">${esc(o.title)}</div><div class="u">${esc(r.url)}</div><div class="d">${esc(o.description)}</div></div>
          <div class="muted" style="font-size:12px">Title ${o.title.length} chars · description ${o.description.length} chars${o.h1 ? ` · H1: <b>${esc(o.h1)}</b>` : ""}</div>
          <div style="display:flex;gap:6px;margin-top:6px"><button class="btn secondary small" data-c="${i}" data-f="title">Copy title</button><button class="btn secondary small" data-c="${i}" data-f="description">Copy description</button>${o.h1 ? `<button class="btn secondary small" data-c="${i}" data-f="h1">Copy H1</button>` : ""}</div></div>`).join("")
        + ((x.tips || []).length ? `<h3>Tips</h3><ul>${x.tips.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : "");
      $("#aimo").querySelectorAll("[data-c]").forEach((b) => (b.onclick = () => copyText(x.options[b.dataset.c][b.dataset.f])));
    } catch (e) { $("#aimo").innerHTML = errorBox(e); }
  };
}

// ---------- Reviews: AI reply ----------
async function aiReviewReply(b, review, btn) {
  if (!review || !aiGuard()) return;
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "Writing…";
  try {
    const r = await api("/api/ai/review-reply", { method: "POST", body: { business: b.title, rating: review.rating, text: review.text || "", reviewer: review.author || "" } });
    const ta = document.getElementById("rp_" + review.id);
    if (ta) { ta.value = r.reply; ta.dir = "auto"; ta.focus(); }
    else {
      const box = btn.closest(".draft");
      box.innerHTML = `<b>✨ AI reply</b> — edit and post it on Google:<br><span dir="auto">${esc(r.reply)}</span><div style="margin-top:6px"><button class="btn secondary small">Copy reply</button></div>`;
      box.querySelector("button").onclick = () => copyText(r.reply);
    }
  } catch (e) { toast(e.message, true); }
  btn.disabled = false;
  btn.textContent = old;
}

// ---------- Settings: AI card ----------
const _settingsView = views.settings;
views.settings = async (p) => {
  await _settingsView(p);
  const s = await api("/api/ai/settings");
  const card = document.createElement("div");
  card.className = "card setup section ai-settings";
  card.id = "aiSettings";
  card.innerHTML = `<div class="card-head" style="margin:0 0 6px"><h2 style="margin:0">✨ AI assistant ${s.ready ? '<span class="chip transactional">On</span>' : '<span class="chip">Off</span>'}</h2></div>
    <p class="muted" style="margin-top:0;font-size:13px">Powers the AI Copilot, Google Posts, Action Plan fixes, the AI article writer, title &amp; meta writer and review replies. Gemini and Ollama are free; Claude is paid by use (usually a few dollars a month).</p>
    <div class="ai-prov">${[["claude", "Claude (Anthropic)", "Best writing quality. Paid by use with an Anthropic API key (separate from a Claude.ai subscription). Keep a Gemini key too as a free backup."], ["gemini", "Google Gemini", "Free key, no credit card. Fast and smart. Google may use free-tier prompts to improve its products."], ["ollama", "Ollama", "On your PC (free, private, offline) or Ollama Cloud with an API key (big models, nothing to install)."]].map(([k, l, d]) => `<label class="prov ${s.provider === k ? "on" : ""}"><input type="radio" name="aip" value="${k}" ${s.provider === k ? "checked" : ""}><b>${l}</b><span class="muted">${d}</span></label>`).join("")}</div>
    <div id="aiG" class="${s.provider === "gemini" ? "" : "hidden"}"><ol style="padding-left:18px;font-size:13px;margin:10px 0"><li>Open <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">aistudio.google.com/apikey</a> and sign in with your Google account.</li><li>Click <b>Create API key</b> and copy it.</li><li>Paste it here and press <b>Save &amp; test</b>.</li></ol>
      <form id="aigf" class="form-grid"><label>Gemini API key<input type="password" id="aigk" placeholder="${s.gemini_key ? "•••••••• (saved)" : "AIza…"}" autocomplete="off"></label>
      <label>Model<select id="aigm"><option value="">${s.gemini_model ? esc(s.gemini_model) + " (current)" : "Automatic (best free model)"}</option></select></label>
      <div style="display:flex;gap:8px"><button class="btn">Save &amp; test</button></div></form></div>
    <div id="aiC" class="${s.provider === "claude" ? "" : "hidden"}"><ol style="padding-left:18px;font-size:13px;margin:10px 0"><li>Open <a href="https://console.anthropic.com/settings/keys" target="_blank" rel="noopener">console.anthropic.com</a> and sign in (or sign up).</li><li>Under <b>Billing</b>, add some credit ($5 is plenty to start).</li><li>Under <b>API keys</b>, click <b>Create key</b>, name it “RankScope”, and copy it.</li><li>Paste it here and press <b>Save &amp; test</b>.</li></ol>
      <form id="aicf" class="form-grid"><label>Claude API key<input type="password" id="aick" placeholder="${s.claude_key ? "•••••••• (saved)" : "sk-ant-…"}" autocomplete="off"></label>
      <label>Model<select id="aicm"><option value="">${esc(s.claude_model || "claude-sonnet-5-5")} (current)</option></select></label>
      <div style="display:flex;gap:8px"><button class="btn">Save &amp; test</button></div></form>
      ${s.gemini_key ? "" : '<p class="muted" style="font-size:12px;margin:6px 0 0">Tip: also save a free Gemini key (switch to Google Gemini, save, then switch back). RankScope uses it if Claude is ever out of credit, and for the Google AI search checks.</p>'}</div>
    <div id="aiO" class="${s.provider === "ollama" ? "" : "hidden"}">
      <div class="tabs" style="margin:10px 0 6px;border:0"><a href="#" class="tab ${s.ollama_key || (s.ollama_url || "").includes("ollama.com") ? "active" : ""}" data-om="cloud">Ollama Cloud (API key)</a><a href="#" class="tab ${s.ollama_key || (s.ollama_url || "").includes("ollama.com") ? "" : "active"}" data-om="local">Ollama on this PC</a></div>
      <ol id="omCloud" style="padding-left:18px;font-size:13px;margin:6px 0 10px"><li>Sign in at <a href="https://ollama.com/settings/keys" target="_blank" rel="noopener">ollama.com/settings/keys</a> and click <b>Add API key</b>, then copy it.</li><li>Paste it below and press <b>Find models</b>.</li><li>Pick a model (e.g. <code>gpt-oss:120b</code> or <code>qwen3-coder:480b</code>), then <b>Save &amp; test</b>.</li></ol>
      <ol id="omLocal" style="padding-left:18px;font-size:13px;margin:6px 0 10px"><li>Install Ollama from <a href="https://ollama.com/download" target="_blank" rel="noopener">ollama.com/download</a>.</li><li>Open Command Prompt and run <code>ollama pull qwen2.5:7b</code> (good with Hebrew) or <code>ollama pull llama3.1:8b</code>.</li><li>Press <b>Find models</b>, choose one, then <b>Save &amp; test</b>.</li></ol>
      <form id="aiof" class="form-grid"><label>Ollama address<input type="text" id="aiou" value="${esc(s.ollama_url)}"></label>
      <label id="aiokL">Ollama API key<input type="password" id="aiok" placeholder="${s.ollama_key ? "•••••••• (saved)" : "Paste your Ollama API key"}" autocomplete="off"></label>
      <label>Model<div style="display:flex;gap:6px"><input id="aiom" list="aiomL" style="flex:1" value="${esc(s.ollama_model || "")}" placeholder="press Find models, or type a model name"><datalist id="aiomL"></datalist><button type="button" class="btn secondary small" id="aiof2">Find models</button></div></label>
      <div><button class="btn">Save &amp; test</button></div></form></div>
    <div id="aiTest" style="margin-top:8px"></div>`;
  card.style.marginBottom = "16px";
  (view.querySelector("p.sub") || view.querySelector("h1")).after(card);
  if (!s.is_admin) card.querySelectorAll("input,select,button").forEach((x) => (x.disabled = true));
  card.querySelectorAll("[name=aip]").forEach((r) => (r.onchange = () => {
    card.querySelectorAll(".prov").forEach((x) => x.classList.toggle("on", x.contains(r) && r.checked));
    $("#aiG").classList.toggle("hidden", r.value !== "gemini"); $("#aiO").classList.toggle("hidden", r.value !== "ollama"); $("#aiC").classList.toggle("hidden", r.value !== "claude");
  }));
  if (s.provider === "claude" && s.claude_key) api("/api/ai/models").then((m) => { $("#aicm").insertAdjacentHTML("beforeend", m.items.filter((x) => x.startsWith("claude")).map((x) => `<option>${esc(x)}</option>`).join("")); }).catch(() => {});
  if (s.provider === "gemini" && s.gemini_key) api("/api/ai/models").then((m) => { $("#aigm").insertAdjacentHTML("beforeend", m.items.map((x) => `<option>${esc(x)}</option>`).join("")); }).catch(() => {});
  const test = async () => {
    $("#aiTest").innerHTML = aiThinking("Testing the AI…");
    try { const r = await api("/api/ai/test", { method: "POST" }); $("#aiTest").innerHTML = `<div class="ok-box">✓ AI is working: “${esc(r.reply)}”</div>`; STATUS.ai = true; const c = card.querySelector("h2 .chip"); if (c) { c.textContent = "On"; c.classList.add("transactional"); } }
    catch (e) { $("#aiTest").innerHTML = errorBox(e); }
  };
  $("#aicf").onsubmit = async (e) => {
    e.preventDefault();
    const body = { provider: "claude" };
    if ($("#aick").value.trim()) body.claude_key = $("#aick").value.trim();
    else if (!s.claude_key) return toast("Paste your Claude API key first.", true);
    if ($("#aicm").value) body.claude_model = $("#aicm").value;
    try { await api("/api/ai/settings", { method: "POST", body }); $("#aick").value = ""; await test(); } catch (err) { $("#aiTest").innerHTML = errorBox(err); }
  };
  $("#aigf").onsubmit = async (e) => {
    e.preventDefault();
    const body = { provider: "gemini" };
    if ($("#aigk").value.trim()) body.gemini_key = $("#aigk").value.trim();
    if ($("#aigm").value) body.gemini_model = $("#aigm").value;
    try { await api("/api/ai/settings", { method: "POST", body }); await test(); } catch (err) { $("#aiTest").innerHTML = errorBox(err); }
  };
  const omode = (m) => {
    card.querySelectorAll("[data-om]").forEach((a) => a.classList.toggle("active", a.dataset.om === m));
    $("#omCloud").classList.toggle("hidden", m !== "cloud"); $("#omLocal").classList.toggle("hidden", m !== "local"); $("#aiokL").classList.toggle("hidden", m !== "cloud");
    const u = $("#aiou").value;
    if (m === "cloud" && (!u || u.includes("localhost"))) $("#aiou").value = "https://ollama.com";
    if (m === "local" && u.includes("ollama.com")) $("#aiou").value = "http://localhost:11434";
  };
  card.querySelectorAll("[data-om]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); omode(a.dataset.om); }));
  omode(s.ollama_key || (s.ollama_url || "").includes("ollama.com") ? "cloud" : "local");
  const obody = () => {
    const b = { provider: "ollama", ollama_url: $("#aiou").value.trim() };
    if (!$("#aiokL").classList.contains("hidden") && $("#aiok").value.trim()) b.ollama_key = $("#aiok").value.trim();
    if ($("#aiokL").classList.contains("hidden")) b.ollama_key = "";
    return b;
  };
  $("#aiof2").onclick = async () => {
    try {
      await api("/api/ai/settings", { method: "POST", body: obody() });
      const m = await api("/api/ai/models");
      $("#aiomL").innerHTML = m.items.map((x) => `<option value="${esc(x)}">`).join("");
      if (!m.items.length) $("#aiTest").innerHTML = `<div class="error-box">No models found${$("#aiou").value.includes("ollama.com") ? "" : " — run “ollama pull qwen2.5:7b” first"}.</div>`;
      else { if (!$("#aiom").value) $("#aiom").value = m.items[0]; $("#aiTest").innerHTML = `<div class="ok-box">Found ${m.items.length} models. Click the Model box to pick one, then Save &amp; test.</div>`; }
    } catch (err) { $("#aiTest").innerHTML = errorBox(err); }
  };
  $("#aiof").onsubmit = async (e) => {
    e.preventDefault();
    if (!$("#aiom").value.trim()) return toast("Choose a model first (press Find models).", true);
    try { await api("/api/ai/settings", { method: "POST", body: { ...obody(), ollama_model: $("#aiom").value.trim() } }); await test(); } catch (err) { $("#aiTest").innerHTML = errorBox(err); }
  };
  if (p && p.ai) card.scrollIntoView({ block: "start" });
};

// ---------- Autopilot (project tab) ----------
const AP_MODES = [
  ["smart", "Smart autopilot", "Recommended. Safe fixes go live by themselves (meta descriptions, image alt text, schema, replies to 4–5★ reviews). Titles, page text, Google posts and replies to bad reviews wait for one click."],
  ["auto", "Full autopilot", "Everything goes live by itself and you get an email of what changed. Page-text rewrites still wait for you. Every change can be undone."],
  ["approve", "Approve everything", "Autopilot prepares every fix daily; nothing changes until you click Apply."],
  ["off", "Off", "Autopilot doesn't run on its own. You can still press Run now."]];
const PLATFORMS = {
  wordpress: { name: "WordPress", icon: "🅦" }, shopify: { name: "Shopify", icon: "🛍" }, wix: { name: "Wix", icon: "✳" } };
const KIND = { seo: ["🏷", "SEO tag"], alt: ["🖼", "Image alt text"], schema: ["🧩", "Schema markup"], content: ["✍️", "Page content"], review_reply: ["⭐", "Review reply"], gbp_post: ["📣", "Google post"], llms: ["🤖", "llms.txt (for AI engines)"], ai_answer: ["💬", "AI answer on your page"] };

async function projectAutopilot(pr, el) {
  el.innerHTML = loading("Loading Autopilot…");
  let s;
  try { s = await api(`/api/projects/${pr.id}/site`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const waiting = (s.counts.pending || 0) + (s.counts.failed || 0);
  el.innerHTML = `${s.ai ? "" : `<div class="card ai-setup-note" style="margin-bottom:16px"><b>Autopilot uses the free AI to write fixes.</b> <a href="#/settings?ai=1">Turn it on in Settings</a> first.</div>`}
    <div class="grid ap-top"><div class="card"><div class="card-head"><h2>🤖 SEO Autopilot</h2><button class="btn" id="apRun" ${s.ai ? "" : "disabled"}>Run Autopilot now</button></div>
        <p class="muted" style="margin-top:-6px;font-size:13px">Every day, Autopilot checks ${esc(s.domain)} (Site Audit, Search Console, Google profile), writes the fixes with AI and applies them${s.connection ? "" : " once your website is connected"}. Last run: ${s.last_run ? ago(s.last_run) : "never"}.</p>
        <div class="ap-modes">${AP_MODES.map(([k, l, d]) => `<label class="prov ${s.mode === k ? "on" : ""}"><input type="radio" name="apm" value="${k}" ${s.mode === k ? "checked" : ""}><b>${l}</b><span class="muted">${d}</span></label>`).join("")}</div>
        <div id="apMsg"></div></div>
      <div class="card"><h2>What Autopilot did</h2><div class="ap-stats"><div><b>${s.counts.applied || 0}</b><span>fixes live</span></div><div><b class="${waiting ? "warn-t" : ""}">${waiting}</b><span>waiting for you</span></div><div><b>${s.counts.reverted || 0}</b><span>undone</span></div></div>
        <div class="ap-conn">${s.connection ? `<div class="list-row"><span class="plat">${PLATFORMS[s.connection.platform].icon}</span><div class="grow"><b>${PLATFORMS[s.connection.platform].name} connected</b><div class="muted" style="font-size:12px">${esc(s.connection.site || "")}${s.connection.info && s.connection.info.user ? " · " + esc(s.connection.info.user) : ""}${s.connection.platform === "wordpress" && !(s.connection.info || {}).plugin ? ' · <span class="down">Connector plugin not found</span>' : ""}</div></div><button class="link-btn" id="apDis">Disconnect</button></div>` : `<div class="list-row"><span class="plat">🌐</span><div class="grow"><b>Website not connected</b><div class="muted" style="font-size:12px">Connect it below so Autopilot can make changes.</div></div></div>`}
          <div class="list-row"><span class="plat">📍</span><div class="grow"><b>Google Business Profile ${s.gbp ? "linked" : "not linked"}</b><div class="muted" style="font-size:12px">${s.gbp ? "Autopilot replies to reviews and writes a weekly post." : '<a href="#/local">Link it in Local SEO</a> to automate reviews and posts.'}</div></div></div></div></div></div>
    ${s.connection ? "" : `<div class="card section" id="apConnect"></div>`}
    <div class="card section"><div class="card-head"><div class="tabs" style="margin:0;border:0" id="apTabs"><button class="tab active" data-v="pending">Waiting for you${waiting ? ` <span class="count">${waiting}</span>` : ""}</button><button class="tab" data-v="history">History &amp; undo</button></div>
      <button class="btn secondary small hidden" id="apAll">Apply all (except page text)</button></div><div id="apList"></div></div>`;
  el.querySelectorAll("[name=apm]").forEach((r) => (r.onchange = async () => {
    el.querySelectorAll(".ap-modes .prov").forEach((x) => x.classList.toggle("on", x.contains(r)));
    await api(`/api/projects/${pr.id}/autopilot`, { method: "POST", body: { mode: r.value } });
    toast(`Autopilot: ${AP_MODES.find((m) => m[0] === r.value)[1]}`);
  }));
  $("#apRun").onclick = async () => {
    $("#apRun").disabled = true; $("#apRun").textContent = "Working…";
    $("#apMsg").innerHTML = aiThinking("Checking your site and writing fixes — this can take a few minutes…");
    try {
      const r = await api(`/api/projects/${pr.id}/autopilot/run`, { method: "POST" });
      toast(`Autopilot: ${r.new} new fixes, ${r.applied} applied automatically, ${r.waiting} waiting for you.`);
      projectAutopilot(pr, el);
    } catch (e) { $("#apMsg").innerHTML = errorBox(e); $("#apRun").disabled = false; $("#apRun").textContent = "Run Autopilot now"; }
  };
  if ($("#apDis")) $("#apDis").onclick = async () => { if (!confirm("Disconnect your website from RankScope?")) return; await api(`/api/projects/${pr.id}/site`, { method: "DELETE" }); projectAutopilot(pr, el); };
  if ($("#apConnect")) connectSiteCard(pr, $("#apConnect"), () => projectAutopilot(pr, el));
  let view_ = "pending";
  $("#apTabs").querySelectorAll("[data-v]").forEach((b) => (b.onclick = () => { $("#apTabs").querySelectorAll("[data-v]").forEach((x) => x.classList.toggle("active", x === b)); view_ = b.dataset.v; drawChanges(); }));
  $("#apAll").onclick = async () => {
    if (!confirm("Apply all waiting fixes (except page-text changes) now?")) return;
    $("#apAll").disabled = true;
    try { const r = await api(`/api/projects/${pr.id}/changes/apply-all`, { method: "POST" }); toast(`${r.applied} fixes applied${r.failed ? `, ${r.failed} failed` : ""}.`); } catch (e) { toast(e.message, true); }
    projectAutopilot(pr, el);
  };
  const drawChanges = async () => {
    const box = $("#apList");
    box.innerHTML = loading();
    const r = await api(`/api/projects/${pr.id}/changes?status=${view_}`);
    $("#apAll").classList.toggle("hidden", !(view_ === "pending" && r.items.some((c) => c.kind !== "content")));
    if (!r.items.length) {
      box.innerHTML = `<div class="empty">${view_ === "pending" ? (s.last_run ? "🎉 Nothing waiting — Autopilot will check again tomorrow." : "Press <b>Run Autopilot now</b> to find your first fixes.") : "No changes yet."}</div>`;
      return;
    }
    box.innerHTML = r.items.map((c) => changeHtml(c)).join("");
    box.querySelectorAll(".change").forEach((row) => {
      const c = r.items.find((x) => String(x.id) === row.dataset.id);
      const act = async (what, okMsg) => {
        row.querySelectorAll("button").forEach((b) => (b.disabled = true));
        try {
          if (what === "apply" && row.querySelector("textarea") && row.querySelector("textarea").value !== c.new_value)
            await api(`/api/changes/${c.id}`, { method: "POST", body: { new_value: row.querySelector("textarea").value } });
          await api(`/api/changes/${c.id}/${what}`, { method: "POST" });
          toast(okMsg); row.classList.add("gone"); setTimeout(() => row.remove(), 300);
        } catch (e) { toast(e.message, true); row.querySelectorAll("button").forEach((b) => (b.disabled = false)); }
      };
      const on = (sel, fn) => { const b = row.querySelector(sel); if (b) b.onclick = fn; };
      on("[data-apply]", () => act("apply", "Applied — it's live."));
      on("[data-skip]", () => act("reject", "Skipped."));
      on("[data-undo]", () => { if (confirm("Undo this change and put back the old version?")) act("revert", "Undone — the old version is back."); });
      on("[data-edit]", () => { row.querySelector(".new-val").outerHTML = `<textarea class="new-edit" dir="auto">${esc(c.new_value)}</textarea>`; row.querySelector("[data-edit]").remove(); });
    });
  };
  drawChanges();
}

function changeHtml(c) {
  const [icon, label] = KIND[c.kind] || ["•", c.kind];
  const field = c.kind === "seo" ? (c.field === "title" ? "SEO title" : "Meta description") : label;
  const target = c.kind === "review_reply" ? esc(c.ref.business || "") : c.kind === "gbp_post" ? esc(c.ref.business || "") : urlCell(c.target);
  let body;
  if (c.kind === "content") {
    const old = c.old_value || "", at = old ? c.new_value.indexOf(old) : -1;
    const added = at >= 0 ? c.new_value.slice(0, at) + c.new_value.slice(at + old.length) : c.new_value;
    body = `<div class="muted" style="font-size:12px;margin:6px 0 4px">New text added to the page:</div><div class="new-html" dir="auto">${sanitizeHtml(added)}</div>`;
  } else if (c.kind === "schema" || c.kind === "llms") {
    body = `<details><summary>Show code</summary><pre class="code-mini">${esc(c.new_value)}</pre></details>`;
  } else {
    const len = c.kind === "seo" ? ` <span class="muted">(${c.new_value.length} chars)</span>` : "";
    body = `${c.old_value && c.kind !== "alt" ? `<div class="old-val" dir="auto">${esc(c.old_value)}</div>` : c.kind === "seo" ? '<div class="old-val empty-v">(empty)</div>' : ""}
      <div class="new-val" dir="auto">${esc(c.new_value)}${len}</div>`;
  }
  const st = c.status;
  const actions = st === "pending" || st === "failed"
    ? `<button class="btn small" data-apply>${c.kind === "review_reply" || c.kind === "gbp_post" ? "Post it" : "Apply"}</button>${c.kind !== "schema" && c.kind !== "content" ? '<button class="btn secondary small" data-edit>Edit</button>' : ""}<button class="btn secondary small" data-skip>Skip</button>`
    : st === "applied" ? `<span class="chip transactional">Live ${c.applied ? ago(c.applied) : ""}</span><button class="btn secondary small" data-undo>Undo</button>`
    : `<span class="chip">${st === "reverted" ? "Undone" : "Skipped"}</span>`;
  return `<div class="change" data-id="${c.id}"><div class="ch-icon">${icon}</div><div class="grow" style="min-width:0">
      <div class="ch-head"><b>${esc(field)}</b>${c.safe ? '<span class="chip safe-chip">safe</span>' : ""}<span class="muted ch-target">${target}</span></div>
      <div class="muted" style="font-size:12px">${esc(c.reason)}</div>${body}
      ${c.error ? `<div class="down" style="font-size:12px;margin-top:4px">⚠ ${esc(c.error)}</div>` : ""}
      <div class="task-actions">${actions}</div></div></div>`;
}

function connectSiteCard(pr, el, done) {
  let plat = "wordpress";
  const forms = {
    wordpress: `<ol class="steps"><li><a class="btn secondary small" href="/api/wp-plugin.zip">⬇ Download RankScope Connector plugin</a> In WordPress go to <b>Plugins → Add New → Upload Plugin</b>, upload it and press <b>Activate</b>. (It lets RankScope edit SEO titles, descriptions and schema — works with Yoast, Rank Math and SEOPress.)</li>
        <li>In WordPress open <b>Users → Profile</b>, scroll to <b>Application Passwords</b>, type “RankScope”, press <b>Add New Application Password</b> and copy it.</li><li>Fill in below and press <b>Connect</b>.</li></ol>
      <div class="form-grid"><label>Website address<input type="text" name="url" value="https://${esc(pr.domain)}"></label><label>WordPress username<input type="text" name="user" autocomplete="off"></label>
        <label>Application password<input type="password" name="password" placeholder="xxxx xxxx xxxx xxxx xxxx xxxx" autocomplete="new-password"></label></div>`,
    shopify: `<ol class="steps"><li>Open the <a href="https://dev.shopify.com/dashboard" target="_blank" rel="noopener">Shopify Dev Dashboard</a> (log in with your store account) → <b>Create app</b> → name it “RankScope”.</li>
        <li>Under <b>Access / scopes</b> add: <code>read_products, write_products, read_content, write_content, read_online_store_pages, write_online_store_pages, read_files, write_files</code>. Release the version and <b>Install</b> it on your store.</li>
        <li>In the app's <b>Settings</b> copy the <b>Client ID</b> and <b>Client secret</b> and paste them below. (Already have an Admin API token that starts with <code>shpat_</code>? Paste that instead.)</li></ol>
      <div class="form-grid"><label>Store address<input type="text" name="shop" placeholder="yourstore.myshopify.com"></label><label>Client ID<input type="text" name="client_id" autocomplete="off"></label>
        <label>Client secret<input type="password" name="client_secret" autocomplete="new-password"></label><label>…or Admin API access token<input type="password" name="token" placeholder="shpat_…" autocomplete="new-password"></label></div>`,
    wix: `<ol class="steps"><li>Open <a href="https://manage.wix.com/account/api-keys" target="_blank" rel="noopener">Wix API Keys</a> → <b>Generate API Key</b>, name it “RankScope”, and tick <b>Manage SEO Settings</b> (plus Wix Stores and Wix Blog if you use them). Copy the key.</li>
        <li>Open your site's dashboard. The <b>site ID</b> is the long code in the address bar right after <code>/dashboard/</code>.</li>
        <li>Fill in below and press <b>Connect</b>. On Wix, Autopilot fixes titles, descriptions and schema; Wix doesn't let apps rewrite page text, so those suggestions stay copy-paste.</li></ol>
      <div class="form-grid"><label>API key<input type="password" name="api_key" autocomplete="new-password"></label><label>Site ID<input type="text" name="site_id" placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"></label></div>`,
  };
  const draw = (note = "") => {
    el.innerHTML = `<div class="card-head"><h2>🔌 Connect your website</h2><span class="muted" style="font-size:13px">${note}</span></div>
      <div class="tabs" id="platTabs">${Object.entries(PLATFORMS).map(([k, v]) => `<button class="tab ${k === plat ? "active" : ""}" data-p="${k}">${v.icon} ${v.name}</button>`).join("")}</div>
      <form id="siteF">${forms[plat]}<div style="margin-top:12px"><button class="btn" id="siteGo">Connect</button></div></form>
      <p class="muted" style="font-size:12px">Your login details are stored only in RankScope on your computer. Built on another platform? Autopilot still handles your Google profile, and the Action Plan gives copy-paste fixes.</p>`;
    el.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => { plat = b.dataset.p; draw(note); }));
    $("#siteF").onsubmit = async (e) => {
      e.preventDefault();
      const body = { platform: plat };
      new FormData($("#siteF")).forEach((v, k) => (body[k] = v));
      $("#siteGo").disabled = true; $("#siteGo").textContent = "Connecting…";
      try { await api(`/api/projects/${pr.id}/site`, { method: "POST", body }); toast(`${PLATFORMS[plat].name} connected — Autopilot is on (Smart).`); done(); }
      catch (err) { toast(err.message, true); $("#siteGo").disabled = false; $("#siteGo").textContent = "Connect"; }
    };
  };
  draw("Checking what your site is built with…");
  api(`/api/projects/${pr.id}/site/detect`, { method: "POST" }).then((r) => {
    if (PLATFORMS[r.platform]) { plat = r.platform; draw(`Detected: ${PLATFORMS[r.platform].name}`); }
    else draw("We couldn't detect WordPress, Shopify or Wix — pick yours.");
  }).catch(() => draw(""));
}
