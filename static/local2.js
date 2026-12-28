// ===== BrightLocal-style local tools: Local Audit, Citations, Reviews from all sites, Get Reviews =====
const tick = (v) => (v === true ? '<span class="up" title="Matches">✓</span>' : v === false ? '<span class="down" title="Different">✕</span>' : '<span class="muted" title="Not shown">–</span>');
const CIT_ST = {
  correct: ['<span class="chip transactional">Correct</span>', 0], wrong: ['<span class="chip error">Wrong details</span>', 1],
  unverified: ['<span class="chip warning">Check by hand</span>', 2], missing: ['<span class="chip">Not listed</span>', 3],
  manual: ['<span class="chip informational">Check by hand</span>', 4], error: ['<span class="chip">Couldn\'t check</span>', 5],
};
const sevChip = { high: '<span class="chip error">High</span>', medium: '<span class="chip warning">Medium</span>', low: '<span class="chip">Low</span>' };
const dfsNote = () => (STATUS.dfs ? "" : `<div class="card vol-note" style="margin-bottom:16px">Connect DataForSEO in <a href="#/settings">Settings</a> for the full checks (real Google results, Google reviews without waiting for Google's approval, competitor data). Without it RankScope uses free search, which finds less.</div>`);

// ---------- Citations ----------
async function citationsTab(b, el, p) {
  el.innerHTML = loading("Checking ~35 directories for your name, address and phone… (about 30–60 seconds the first time)");
  let r;
  try { r = await api(`/api/local/businesses/${b.id}/citations${p.refresh ? "?refresh=1" : ""}`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const f = p.f || "all";
  const rows = r.rows.filter((x) => f === "all" || (f === "fix" ? ["wrong", "unverified", "manual"].includes(x.status) || x.duplicates : x.status === f))
    .sort((a, c) => CIT_ST[a.status][1] - CIT_ST[c.status][1]);
  const napText = [r.nap.name, r.nap.address, r.nap.phone, r.nap.website].filter(Boolean).join("\n");
  const none = r.failed_scan && !r.good;  // never really checked: no numbers to show
  const badScan = r.failed_scan ? `<div class="card" style="margin-bottom:14px;border-left:4px solid #f59e0b"><b>The last check didn't work.</b> <span class="muted">DataForSEO didn't answer or this month's limit is used up. ${r.good ? `What you see is from ${ago(r.good)}.` : "There are no real results for this office yet."} RankScope tries again by itself.</span></div>` : "";
  el.innerHTML = `${dfsNote()}${badScan}<div class="kpis">${kpi("Citation score", none ? "–" : `<span style="color:${scoreColor(r.score)}">${r.score}</span>/100`, "listed + accurate", true)}
      ${kpi("Listed on", none ? "–" : `${r.found} / ${r.checked}`, "directories checked")}${kpi("Correct", none ? "–" : r.correct, "name, address & phone match")}
      ${kpi("Wrong details", none ? "–" : r.wrong, "fix these first")}${kpi("Not listed", none ? "–" : r.missing, "add these")}</div>
    <div class="grid g2" style="grid-template-columns:minmax(0,1fr) minmax(0,1.4fr)">
      <div class="card"><h2>Your official details (NAP)</h2><p class="muted" style="margin-top:0;font-size:12px">Use exactly this everywhere: same spelling, same phone, same address format as Google.</p>
        <table><tr><td>Name</td><td><b>${esc(r.nap.name)}</b></td></tr><tr><td>Address</td><td>${esc(r.nap.address || "—")}</td></tr><tr><td>Phone</td><td>${esc(r.nap.phone || "—")}</td></tr><tr><td>Website</td><td>${esc(r.nap.website || "—")}</td></tr></table>
        <button class="btn secondary small" style="margin-top:10px" id="napCopy">Copy details</button></div>
      <div class="card"><h2>How to read this</h2><ul style="margin:0;padding-left:18px;font-size:13px;line-height:1.7">
        <li><b>Wrong details</b>: the listing shows a different phone or address. Google trusts you less when your details disagree — log in and fix it.</li>
        <li><b>Not listed</b>: add a free listing with the details on the left (button opens the right page).</li>
        <li><b>Check by hand</b>: the site hides details from robots. Open it, check, then mark it.</li>
        <li>Re-checked automatically every month${STATUS.dfs ? " (about 20–40¢ in DataForSEO per check)" : " when DataForSEO is connected"}; you get an alert when something changes.</li></ul></div></div>
    <div id="cbBox"></div>
    <div class="card section"><div class="card-head"><h2>Directories</h2><span class="muted" style="font-size:12px">${r.failed_scan ? (r.good ? `Checked ${ago(r.good)}` : "Not checked yet") : `Checked ${ago(r.fetched)}`} via ${esc(r.source || "search")} · <a href="#/local?id=${b.id}&tab=listings&refresh=1">re-check now</a></span></div>
      <div class="tabs" style="margin:0 0 10px;border:0">${[["all", "All"], ["fix", "Needs attention"], ["missing", "Not listed"], ["correct", "Correct"]].map(([k, l]) => `<a class="tab ${k === f ? "active" : ""}" href="#/local?id=${b.id}&tab=listings&f=${k}">${l}</a>`).join("")}</div>
      ${r.changes?.length ? `<div class="ok-box" style="margin-bottom:10px">Changes since last check: ${r.changes.map(esc).join(" · ")}</div>` : ""}
      <div id="citT"></div></div>
    <div id="kitBox"></div>`;
  $("#napCopy").onclick = () => copyText(napText);
  makeTable($("#citT"), { csv: `${b.title}-citations`, pageSize: 60, rows, empty: "Nothing in this filter.", columns: [
    { key: "directory", label: "Directory", render: (x) => `<b>${esc(x.directory)}</b><div class="muted" style="font-size:11px">${esc(x.group)}</div>` },
    { key: "status", label: "Status", value: (x) => CIT_ST[x.status][1], render: (x) => CIT_ST[x.status][0] + (x.submitted ? ' <span class="chip">Submitted</span>' : "") },
    { key: "name", label: "Name", render: (x) => (x.status === "missing" || x.status === "manual" ? "" : tick(x.name)) },
    { key: "address", label: "Address", render: (x) => (x.status === "missing" || x.status === "manual" ? "" : tick(x.address)) },
    { key: "phone", label: "Phone", render: (x) => (x.status === "missing" || x.status === "manual" ? "" : tick(x.phone)) },
    { key: "rating", label: "Rating", num: true, value: (x) => x.rating || 0, render: (x) => (x.rating ? `${x.rating}★ <span class="muted">(${num(x.votes || 0)})</span>` : '<span class="muted">—</span>') },
    { key: "note", label: "Details", render: (x) => `<span class="muted" style="font-size:12px">${esc(x.note)}</span>` },
    { key: "act", label: "", render: (x) => `<div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">${x.url ? `<a class="btn secondary small" href="${esc(x.url)}" target="_blank" rel="noopener">${x.status === "wrong" ? "Fix it" : "View"} ↗</a>` : x.status === "missing" ? `<a class="btn small" href="${esc(x.add_url)}" target="_blank" rel="noopener">Add listing ↗</a>` : `<a class="btn secondary small" href="${esc(x.add_url)}" target="_blank" rel="noopener">Open ↗</a>`}
        ${x.status === "missing" && !x.submitted ? `<button class="btn secondary small" data-mk="${esc(x.directory)}" data-st="submitted">I submitted it</button>` : ""}
        ${["wrong", "unverified", "manual"].includes(x.status) ? `<button class="btn secondary small" data-mk="${esc(x.directory)}" data-st="done">Correct now</button>` : ""}</div>` }] });
  el.querySelectorAll("[data-mk]").forEach((x) => (x.onclick = async () => {
    await api(`/api/local/businesses/${b.id}/citations/mark`, { method: "POST", body: { directory: x.dataset.mk, status: x.dataset.st } });
    toast(x.dataset.st === "submitted" ? "Marked as submitted. RankScope checks it again next month." : "Marked as correct."); bizView(b.id, "listings", { f });
  }));
  citeBuilder(b, $("#cbBox"));
  if (typeof syncCenter === "function") { const k = document.createElement("div"); $("#kitBox").appendChild(k); kitOnly(b, k); }
}
// ---------- Citation builder: every detail a directory form asks for + a "Fill listing" bookmark ----------
// The bookmark runs on the directory's own page and only types into empty fields; the person checks and submits.
const FILL_JS = `(function(D){var n=0,d=document;
function hint(e){var t=[e.name,e.id,e.placeholder,e.getAttribute('aria-label'),e.getAttribute('autocomplete'),e.title].join(' ');
try{for(var i=0;i<(e.labels||[]).length;i++)t+=' '+e.labels[i].textContent}catch(x){}
var lb=e.getAttribute('aria-labelledby');if(lb)lb.split(' ').forEach(function(i){var x=d.getElementById(i);if(x)t+=' '+x.textContent});
if(!(e.labels&&e.labels.length)){var p=e.parentElement;for(var k=0;p&&k<3;k++,p=p.parentElement){var c=p.textContent.trim();if(c&&c.length<60){t+=' '+c;break}}}
return t.toLowerCase()}
function mark(e){e.style.outline='2px solid #16a34a';e.style.outlineOffset='1px';n++}
function setv(e,v){if(!v)return;if(e.maxLength>0&&v.length>e.maxLength)v=v.slice(0,e.maxLength);
var pr=e.tagName=='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(pr,'value').set.call(e,v);
['input','change','blur'].forEach(function(t){e.dispatchEvent(new Event(t,{bubbles:true}))});mark(e)}
function pick(e,vs){for(var i=0;i<e.options.length;i++){var o=e.options[i];for(var j=0;j<vs.length;j++){var v=(vs[j]||'').toLowerCase();
if(v&&(o.text.trim().toLowerCase()==v||o.value.trim().toLowerCase()==v)){e.selectedIndex=i;e.dispatchEvent(new Event('change',{bubbles:true}));mark(e);return}}}}
d.querySelectorAll('input,textarea,select').forEach(function(e){
if(e.disabled||e.readOnly||e.offsetParent===null)return;var ty=(e.type||'').toLowerCase();
if(/^(password|hidden|file|checkbox|radio|submit|button|image|reset|date|range|color|search)$/.test(ty))return;
var h=hint(e),nm=((e.name||'')+' '+(e.id||'')).toLowerCase();if(/search|captcha|coupon|promo/.test(nm))return;
if(e.tagName=='SELECT'){if(/country/.test(h))pick(e,['United States','United States of America','USA','US']);else if(/state|province|region/.test(h))pick(e,[D.state,D.state_full]);return}
if(e.value)return;
if(ty=='email'||/e-?mail/.test(h))return setv(e,D.email);
if(ty=='tel'||/phone|telephone|mobile|\\btel\\b/.test(h))return setv(e,e.maxLength>0&&e.maxLength<14?D.phone_digits:D.phone);
if(ty=='url'||/website|web site|\\burl\\b|homepage|domain/.test(h))return setv(e,D.website);
if(/zip|postal|postcode/.test(h))return setv(e,D.zip);
if(/\\bcity\\b|\\btown\\b|locality/.test(h))return setv(e,D.city);
if(/\\bstate\\b|province|region/.test(h))return setv(e,D.state);
if(/country/.test(h))return setv(e,'United States');
if(/address.?2|line.?2|suite|\\bapt\\b|\\bunit\\b/.test(h))return D.street2&&setv(e,D.street2);
if(/street|address|\\baddr|line.?1/.test(h))return D.service_area_only?0:setv(e,D.street);
if(/first|last|full.?name|contact|your.?name|owner|user.?name|login/.test(h))return;
if(/desc|about|summary|overview|\\bbio\\b/.test(h))return setv(e,e.maxLength>0&&e.maxLength<400&&D.description_short?D.description_short:D.description);
if(/business|company|organi[sz]ation|\\bbiz\\b|listing|store|\\bfirm\\b/.test(h)&&/name|title/.test(h))return setv(e,D.name)});
var t=d.createElement('div');t.textContent=n?('RankScope filled '+n+' fields with '+D.name+' ('+D.city+'). Check them, add anything missing, then submit it yourself.'):'RankScope found no empty fields it could fill on this page.';
t.style.cssText='position:fixed;z-index:2147483647;top:16px;right:16px;max-width:360px;background:#0f172a;color:#fff;padding:12px 16px;border-radius:10px;font:14px/1.45 system-ui,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.3)';
d.body.appendChild(t);setTimeout(function(){t.remove()},8000)})`;
function fillBookmark(p) {
  const D = {};
  ["name", "street", "street2", "city", "state", "state_full", "zip", "phone", "phone_digits", "website", "email", "description", "description_short", "service_area_only"].forEach((k) => (D[k] = p[k]));
  return "javascript:" + encodeURIComponent(FILL_JS.replace(/\n/g, "") + "(" + JSON.stringify(D) + ")");
}
async function citeBuilder(b, box, refresh) {
  if (!box) return;
  box.className = "card section";
  box.innerHTML = `<h2>🧱 Citation builder</h2>${loading("Getting this office's details from Google…")}`;
  let p;
  try { p = await api(`/api/local/businesses/${b.id}/citation-pack${refresh ? "?refresh=1" : ""}`); } catch (e) { box.innerHTML = `<h2>🧱 Citation builder</h2>${errorBox(e)}`; return; }
  const fields = [["Business name", p.name], ["Street address", p.service_area_only ? "" : [p.street, p.street2].filter(Boolean).join(", ")], ["City", p.city], ["State", p.state], ["ZIP", p.zip],
    ["Phone", p.phone], ["Website", p.website], ["Email", p.email], ["Main category", p.category], ["More categories", (p.categories || []).join(", ")],
    ["Hours", p.hours_text], ["Short description", p.description_short], ["Description", p.description], ["Services", (p.services || []).join(", ")],
    ["Service area", (p.service_area || []).join(", ")]].filter(([, v]) => v);
  box.innerHTML = `<div class="card-head"><div><h2>🧱 Citation builder</h2><p class="muted" style="margin:2px 0 0;font-size:13px">Add a listing in about 2 minutes. Details come from ${esc(p.source)}, so every listing matches Google exactly.</p></div>
      <a href="#" id="cbRef" style="font-size:12px">Reload from Google</a></div>
    <div class="grid g2" style="grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);align-items:start">
      <div><ol style="margin:0 0 12px;padding-left:20px;font-size:13px;line-height:1.75">
        <li>Drag this button to your browser's bookmarks bar (once): <a class="btn small" id="cbBm" draggable="true" style="cursor:grab">⚡ Fill: ${esc(p.name.split(" ")[0])} – ${esc(p.city)}</a></li>
        <li>Below, click <b>Add listing ↗</b> on a directory that says <b>Not listed</b>.</li>
        <li>Create the account or sign in there, then on the business form click the <b>⚡ Fill</b> bookmark. It types the details into the empty fields and outlines them in green.</li>
        <li>Pick the category, check everything, submit, then click <b>I submitted it</b> here. RankScope re-checks it next month.</li></ol>
        <p class="muted" style="font-size:12px;margin:0">The bookmark never submits a form or touches passwords. One bookmark per office: open another office here to get its own.${p.service_area_only ? " This office is a service area, so the street address is left empty: most directories have a “hide my address” option for that." : ""}</p></div>
      <div class="kit">${fields.map(([l, v]) => `<div class="kit-item"><b>${esc(l)}</b><p dir="auto">${esc(v)}</p><button class="link-btn" data-c="${esc(v)}">Copy</button></div>`).join("")}</div></div>`;
  const bm = $("#cbBm");
  bm.href = fillBookmark(p);
  bm.onclick = (e) => { e.preventDefault(); toast("Drag this button to your bookmarks bar, then click it on a directory's signup form."); };
  box.querySelectorAll("[data-c]").forEach((x) => (x.onclick = () => copyText(x.dataset.c)));
  $("#cbRef").onclick = (e) => { e.preventDefault(); citeBuilder(b, box, true); };
}
// the AI listing kit (descriptions/categories to paste into directories) from the old sync center
async function kitOnly(b, box) {
  box.className = "card section";
  const draw = async () => {
    const r = await api(`/api/local/businesses/${b.id}/sync`);
    const k = r.kit;
    box.innerHTML = `<div class="card-head"><div><h2>✨ Listing kit</h2><p class="muted" style="margin:2px 0 0;font-size:13px">Ready-to-paste descriptions, categories and services for new listings.</p></div>
      <button class="btn ${k ? "secondary" : ""} small" id="kitGo">${k ? "Rewrite" : "Create"} with AI</button></div>
      ${k ? `<div class="kit">${[["Short description", k.short_en || k.short], ["Long description", k.long_en || k.long], ["Categories", (k.categories || []).join(", ")], ["Services", (k.services || []).join(", ")]]
        .map(([l, v]) => `<div class="kit-item"><b>${l}</b><p dir="auto">${esc(v || "")}</p><button class="link-btn" data-c="${esc(v || "")}">Copy</button></div>`).join("")}</div>` : '<p class="muted" style="margin:0">Create it once, then copy from here every time you add a listing.</p>'}`;
    box.querySelectorAll("[data-c]").forEach((x) => (x.onclick = () => copyText(x.dataset.c)));
    $("#kitGo").onclick = async () => { if (typeof aiGuard === "function" && !aiGuard()) return; $("#kitGo").disabled = true; $("#kitGo").textContent = "Writing…"; try { await api(`/api/local/businesses/${b.id}/kit`, { method: "POST" }); } catch (e) { toast(e.message, true); } draw(); };
  };
  try { await draw(); } catch (e) { box.innerHTML = errorBox(e); }
}

// ---------- Ratings on all review sites (top of the Reviews tab) ----------
async function reviewSitesCard(b, box, refresh) {
  box.className = "card";
  box.style.marginBottom = "16px";
  box.innerHTML = `<h2>⭐ Your ratings on every review site</h2>${loading("Looking up your ratings on Google, Yelp, Facebook, BBB, Angi, Houzz…")}`;
  let r;
  try { r = await api(`/api/local/businesses/${b.id}/review-sites${refresh ? "?refresh=1" : ""}`); } catch (e) { box.innerHTML = `<h2>⭐ Your ratings on every review site</h2>${errorBox(e)}`; return; }
  box.innerHTML = `<div class="card-head"><h2>⭐ Your ratings on every review site</h2><span class="muted" style="font-size:12px">${r.average ? `<b style="color:var(--ink)">${r.average}★ average</b> across ${num(r.total_reviews)} reviews on ${r.rated_sites} sites · ` : ""}updated ${ago(r.fetched)} · <a href="#" id="rsRef">refresh</a></span></div>
    <div class="site-ratings">${r.sites.map((s) => `<a class="site-rating" href="${esc(s.url || "#")}" target="_blank" rel="noopener"><b>${esc(s.site)}</b>
      ${s.rating ? `<span>${stars(s.rating)} ${s.rating}</span><small>${num(s.votes || 0)} reviews</small>` : `<span class="muted">Listed</span><small>no rating shown</small>`}</a>`).join("")}</div>
    ${r.sites.length < 3 ? `<p class="muted" style="font-size:12px;margin:8px 0 0">Only found on ${r.sites.length} review site${r.sites.length === 1 ? "" : "s"}. Homeowners check Yelp, Angi, BBB and Houzz too — add listings in the <a href="#/local?id=${b.id}&tab=listings&f=missing">Citations</a> tab.</p>` : ""}`;
  $("#rsRef").onclick = (e) => { e.preventDefault(); reviewSitesCard(b, box, true); };
}

// ---------- Get Reviews: customers, requests, widget ----------
const REQ_ST = { new: ["Not asked", ""], sent: ["Asked", "informational"], reminded: ["Reminded", "informational"], clicked: ["Clicked link", "commercial"], reviewed: ["Reviewed ✓", "transactional"], opted_out: ["Opted out", "error"] };
async function requestsTab(b, el, p) {
  el.innerHTML = loading();
  let r;
  try { r = await api(`/api/local/businesses/${b.id}/customers`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const s = r.stats, t = r.template;
  const waLink = (c) => `https://wa.me/${(c.phone || "").replace(/\D/g, "").replace(/^(\d{10})$/, "1$1")}?text=${encodeURIComponent(c.sms)}`;
  const smsLink = (c) => `sms:${(c.phone || "").replace(/[^\d+]/g, "")}?&body=${encodeURIComponent(c.sms)}`;
  el.innerHTML = `<div class="kpis">${kpi("Customers", s.total, `${s.new} not asked yet`, true)}${kpi("Asked", s.asked, `${s.reminded} got a reminder`)}
      ${kpi("Clicked the link", r.tracked ? s.clicked + s.reviewed : "—", r.tracked ? (s.click_rate != null ? s.click_rate + "% of asked" : "") : "tracked when RankScope is online")}
      ${kpi("Reviewed", s.reviewed, "you mark these")}${kpi("Emails today", `${r.sent_today}/${r.daily_cap}`, "daily limit keeps Gmail happy")}</div>
    ${r.email_ready ? "" : `<div class="card vol-note" style="margin-bottom:16px">Set up your Gmail in <a href="#/settings">Settings → Email alerts</a> to email requests. Texts and WhatsApp work right away.</div>`}
    <div class="grid g2" style="grid-template-columns:minmax(0,1fr) minmax(0,1.3fr)">
      <div class="card"><h2>Add customers</h2><p class="muted" style="margin-top:0;font-size:13px">One per line: name, email and/or phone. Paste straight from a spreadsheet.</p>
        <textarea id="custIn" style="width:100%;min-height:120px" placeholder="Dana Cohen, dana@gmail.com, 215-555-0100&#10;Mike Smith, (484) 555-0142"></textarea>
        <div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap"><button class="btn" id="custAdd">Add customers</button>
          ${s.new && r.email_ready ? `<button class="btn secondary" id="sendNew">✉ Email all ${s.new} new</button>` : ""}</div>
        <label style="display:flex;gap:8px;align-items:center;margin-top:12px;font-size:13px"><input type="checkbox" id="autoRem" ${r.auto ? "checked" : ""}> Send one friendly reminder after ${4} days if they haven't clicked</label></div>
      <div class="card"><div class="card-head"><h2>Your messages</h2><button class="btn secondary small" id="tplSave">Save</button></div>
        <p class="muted" style="margin-top:0;font-size:12px">{first} = first name, {business} = ${esc(b.title)}, {link} = your Google review link. Asking every customer (not just happy ones) keeps you within Google's rules.</p>
        <div class="form-grid" style="max-width:none"><label>Email subject<input type="text" id="tSub" value="${esc(t.subject)}"></label>
          <label>Email<textarea id="tBody" style="min-height:140px">${esc(t.body)}</textarea></label>
          <label>Text / WhatsApp<textarea id="tSms" style="min-height:60px">${esc(t.sms)}</textarea></label>
          <label>Reminder email<textarea id="tRem" style="min-height:90px">${esc(t.reminder)}</textarea></label></div></div></div>
    <div class="card section"><h2>Customers</h2><div id="custT"></div>
      ${srcNote("Email goes from your own Gmail. Text and WhatsApp buttons open the message ready to send on this device; RankScope marks the customer as asked. Mark people as “Reviewed” when you see their review.")}</div>
    <div class="grid g2 section" style="grid-template-columns:220px minmax(0,1fr)">
      <div class="card" style="text-align:center"><h2>QR card</h2><div class="qr-box" id="qr2"></div><button class="btn secondary small" id="qrdl2" style="width:100%;margin-top:8px">Download QR code</button>
        <p class="muted" style="font-size:11px">Print it on invoices, yard signs and truck magnets.</p></div>
      <div class="card"><div class="card-head"><h2>Reviews widget for your website</h2><button class="btn secondary small" id="wCopy">Copy code</button></div>
        <p class="muted" style="margin-top:0;font-size:13px">Shows your Google rating, 3 recent 4–5★ reviews and a “Write a review” button. Paste the code into your site (WordPress: a “Custom HTML” block). No scripts, nothing slows your site down. Copy it again now and then to refresh the reviews.</p>
        <iframe id="wPrev" title="Widget preview" sandbox="allow-popups allow-popups-to-escape-sandbox" style="width:100%;height:330px;border:1px solid var(--line);border-radius:10px;background:#fff"></iframe></div></div>`;
  makeTable($("#custT"), { csv: `${b.title}-customers`, pageSize: 25, rows: r.items, empty: "No customers yet — add your recent jobs above.", columns: [
    { key: "name", label: "Customer", render: (c) => `<b>${esc(c.name || "—")}</b><div class="muted" style="font-size:12px">${esc([c.email, c.phone].filter(Boolean).join(" · "))}</div>` },
    { key: "status", label: "Status", render: (c) => `<span class="chip ${REQ_ST[c.status][1]}">${REQ_ST[c.status][0]}</span>${c.sent_at ? `<div class="muted" style="font-size:11px">asked ${ago(c.sent_at)}${c.channel ? " by " + esc(c.channel) : ""}</div>` : ""}` },
    { key: "act", label: "", render: (c) => `<div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">
        ${c.email && r.email_ready && c.status !== "opted_out" ? `<button class="btn small ${c.sent_at ? "secondary" : ""}" data-send="${c.id}" ${c.sent_at && c.reminded_at ? "disabled" : ""}>${c.sent_at ? (c.reminded_at ? "Reminded" : "Send reminder") : "Email"}</button>` : ""}
        ${c.phone && c.status !== "opted_out" ? `<a class="btn secondary small" data-ch="whatsapp" data-id="${c.id}" href="${waLink(c)}" target="_blank" rel="noopener">WhatsApp</a><a class="btn secondary small" data-ch="text" data-id="${c.id}" href="${smsLink(c)}">Text</a>` : ""}
        <select data-mark="${c.id}" class="small"><option value="">More…</option><option value="reviewed">Mark reviewed</option><option value="sent">Mark asked</option><option value="opted_out">Opted out</option><option value="del">Remove</option></select></div>` }] });
  $("#custAdd").onclick = async () => {
    try { const x = await api(`/api/local/businesses/${b.id}/customers`, { method: "POST", body: { text: $("#custIn").value } }); toast(`Added ${x.added} customer${x.added === 1 ? "" : "s"}${x.parsed > x.added ? ` (${x.parsed - x.added} already there)` : ""}.`); requestsTab(b, el, p); }
    catch (e) { toast(e.message, true); }
  };
  if ($("#sendNew")) $("#sendNew").onclick = async () => {
    $("#sendNew").disabled = true; $("#sendNew").textContent = "Sending…";
    const x = await api(`/api/local/businesses/${b.id}/customers/send-new`, { method: "POST" });
    toast(x.error ? `Sent ${x.sent}. ${x.error}` : `Sent ${x.sent} review request${x.sent === 1 ? "" : "s"}.`, !!x.error); requestsTab(b, el, p);
  };
  $("#autoRem").onchange = async () => { await api(`/api/local/businesses/${b.id}/customers/template`, { method: "POST", body: { auto_remind: $("#autoRem").checked } }); toast("Saved."); };
  $("#tplSave").onclick = async () => {
    try { await api(`/api/local/businesses/${b.id}/customers/template`, { method: "POST", body: { subject: $("#tSub").value, body: $("#tBody").value, sms: $("#tSms").value, reminder: $("#tRem").value } }); toast("Messages saved."); requestsTab(b, el, p); }
    catch (e) { toast(e.message, true); }
  };
  el.querySelectorAll("[data-send]").forEach((x) => (x.onclick = async () => {
    const c = r.items.find((i) => String(i.id) === x.dataset.send);
    x.disabled = true; x.textContent = "Sending…";
    try { await api(`/api/local/businesses/${b.id}/customers/${c.id}/send`, { method: "POST", body: { reminder: !!c.sent_at } }); toast(`Sent to ${c.name || c.email}.`); requestsTab(b, el, p); }
    catch (e) { toast(e.message, true); x.disabled = false; x.textContent = c.sent_at ? "Send reminder" : "Email"; }
  }));
  el.querySelectorAll("[data-ch]").forEach((x) => (x.onclick = () => { api(`/api/local/businesses/${b.id}/customers/${x.dataset.id}/mark`, { method: "POST", body: { status: "sent", channel: x.dataset.ch } }).then(() => setTimeout(() => requestsTab(b, el, p), 800)); }));
  el.querySelectorAll("[data-mark]").forEach((x) => (x.onchange = async () => {
    if (!x.value) return;
    if (x.value === "del") await api(`/api/local/businesses/${b.id}/customers/${x.dataset.mark}`, { method: "DELETE" });
    else await api(`/api/local/businesses/${b.id}/customers/${x.dataset.mark}/mark`, { method: "POST", body: { status: x.value } });
    requestsTab(b, el, p);
  }));
  const link = "https://experts-crm.netlify.app/f.html?s=shmbnaobr&k=8604202e139d06023b8e3d04";
  if (window.qrcode && link) {
    const q = qrcode(0, "M"); q.addData(link); q.make();
    $("#qr2").innerHTML = q.createImgTag(5, 8);
    $("#qrdl2").onclick = () => { const a = document.createElement("a"); a.href = q.createDataURL(10, 16); a.download = `${b.title}-review-qr.gif`; a.click(); };
  }
  try {
    const w = await api(`/api/local/businesses/${b.id}/widget`);
    $("#wPrev").srcdoc = `<body style="margin:0">${w.html}</body>`;
    $("#wCopy").onclick = () => copyText(w.html);
  } catch (e) { $("#wPrev").replaceWith(Object.assign(document.createElement("div"), { innerHTML: errorBox(e) })); }
}

// ---------- Local Search Audit ----------
const SEC_LABEL = { profile: "Google Business Profile", reviews: "Reviews", citations: "Citations", rankings: "Map rankings", website: "Website" };
async function localAuditTab(b, el, p) {
  let r;
  try { r = await api(`/api/local/businesses/${b.id}/audit`); } catch (e) { el.innerHTML = errorBox(e); return; }
  const runIt = async () => {
    el.innerHTML = loading("Running your Local Search Audit: Business Profile, reviews vs competitors, ~35 directories, map rankings and your website… (1–2 minutes)");
    try { r = await api(`/api/local/businesses/${b.id}/audit`, { method: "POST" }); draw(); } catch (e) { el.innerHTML = errorBox(e); }
  };
  const draw = () => {
    if (r.empty) {
      el.innerHTML = `${dfsNote()}<div class="card" style="text-align:center;padding:40px"><h2>Local Search Audit</h2>
        <p class="muted" style="max-width:560px;margin:0 auto 16px">One report on everything that decides whether you show up in Google Maps: your Business Profile, reviews compared with your top competitors, your listings on ~35 directories, map rankings and your website. With a clear list of what to fix first.</p>
        <button class="btn" id="laRun">Run the audit</button></div>`;
      $("#laRun").onclick = runIt;
      return;
    }
    const sec = r.sections;
    el.innerHTML = `<div class="card audit-hero"><div style="display:flex;gap:24px;align-items:center;flex-wrap:wrap">
        ${gauge(r.score, "Local SEO score", 130)}
        <div style="flex:1;min-width:240px"><div class="muted" style="font-size:12px">Grade</div><div style="font-size:40px;font-weight:700;line-height:1;color:${scoreColor(r.score)}">${r.grade}</div>
          <p class="muted" style="margin:6px 0 0;font-size:13px">${esc(r.business.title)} · ${esc(r.business.category || "")} · ${esc(r.business.address || "")}<br>Audited ${ago(r.fetched)} · <a href="#" id="laAgain">run again</a> · <a href="#" id="laPrint">save as PDF</a></p></div></div>
        ${r.summary ? `<div class="ai-summary" style="margin-top:14px;white-space:pre-line;font-size:14px;line-height:1.6">${esc(r.summary)}</div>` : ""}</div>
      <div class="audit-secs section">${Object.entries(SEC_LABEL).map(([k, l]) => { const s = sec[k] || {}; return `<div class="card audit-sec"><div class="muted" style="font-size:12px">${l}</div>
        <div style="display:flex;align-items:baseline;gap:8px"><b style="font-size:26px;color:${scoreColor(s.score)}">${s.score ?? "—"}</b><span class="muted">${s.score != null ? "/100 · " + s.grade : ""}</span></div>
        <div class="muted" style="font-size:12px">${secLine(k, s)}</div></div>`; }).join("")}</div>
      <div class="card section"><h2>What to fix, in order</h2>${r.issues.length ? r.issues.map((i) => `<div class="check-row"><span>${sevChip[i.severity]}</span><div><b>${esc(i.text)}</b><div style="font-size:13px;margin-top:3px">👉 ${esc(i.fix)}</div>
        <a href="#/local?id=${b.id}&tab=${{ profile: "profile", reviews: "requests", citations: "listings", rankings: "map", website: "listings" }[i.section]}" style="font-size:12px">Open ${SEC_LABEL[i.section]} →</a></div></div>`).join("") : '<p class="muted">Nothing important to fix. 🎉</p>'}</div>
      ${r.competitors?.length ? `<div class="card section"><h2>You vs. the Google Maps top results</h2><p class="muted" style="margin-top:0;font-size:12px">For “${esc(b.category || "your category")}” near your address.</p><div id="laComp"></div></div>` : ""}`;
    $("#laAgain").onclick = (e) => { e.preventDefault(); runIt(); };
    $("#laPrint").onclick = (e) => { e.preventDefault(); window.print(); };
    if (r.competitors?.length) makeTable($("#laComp"), { csv: `${b.title}-map-competitors`, pageSize: 10, rows: r.competitors, columns: [
      { key: "rank", label: "#", num: true }, { key: "title", label: "Business", render: (c) => `<b>${esc(c.title)}</b>${c.mine ? ' <span class="chip transactional">You</span>' : ""}<div class="muted" style="font-size:11px">${esc(c.category || "")}</div>` },
      { key: "rating", label: "Rating", num: true, render: (c) => (c.rating ? `${c.rating}★` : "—") }, { key: "votes", label: "Reviews", num: true, render: (c) => num(c.votes || 0) },
      { key: "photos", label: "Photos", num: true, render: (c) => (c.photos != null ? num(c.photos) : "—") }, { key: "domain", label: "Website", render: (c) => esc(c.domain || "—") }] });
  };
  draw();
}
function secLine(k, s) {
  if (s.error) return esc(s.error);
  if (s.note) return esc(s.note);
  if (k === "profile") return s.info ? `${esc(s.info.category || "No category")} · ${s.info.total_photos ?? "?"} photos${s.info.is_claimed === false ? " · <b style='color:#d93f3f'>not claimed</b>" : ""}` : "";
  if (k === "reviews") return s.rating ? `${s.rating}★ · ${num(s.count)} reviews · ${s.recent_90d} in 90 days${s.competitor_median_reviews ? ` · competitors ~${num(s.competitor_median_reviews)}` : ""}` : "No rating";
  if (k === "citations") return `${s.found}/${s.checked} listed · ${s.correct} correct · ${s.wrong} wrong`;
  if (k === "rankings") return `“${esc(s.keyword)}” · avg. rank ${s.avg_rank} · top 3 in ${s.top3_share}%`;
  if (k === "website") return [s.phone ? "phone ✓" : "phone ✕", s.address ? "address ✓" : "address ✕", s.schema ? "schema ✓" : "schema ✕"].join(" · ");
  return "";
}

// ---------- Local Keyword Finder: real Google monthly searches for every service × town ----------
views.localkw = async (p) => {
  view.innerHTML = loading("Loading…");
  let d, projects, bizs;
  try { [d, projects, bizs] = await Promise.all([api("/api/localkw/defaults"), api("/api/projects"), api("/api/local/businesses")]); }
  catch (e) { view.innerHTML = errorBox(e); return; }
  const saved = store.get("localkw", null);
  const services = saved?.services || d.services, towns = saved?.towns || d.towns;
  view.innerHTML = `<h1>Local Keyword Finder</h1>
    <p class="sub">Which searches have the most customers in your towns — for your Google Maps listings and your website. Real monthly Google searches (Google Ads data via DataForSEO).</p>
    ${d.ready ? "" : `<div class="card vol-note" style="margin-bottom:16px">Connect <b>DataForSEO</b> in <a href="#/settings">Settings</a> first — that's where the search volumes come from.</div>`}
    <div class="card section"><div class="grid g2">
      <label>Your services <span class="muted">(one per line)</span><textarea id="lkS" rows="9">${esc(services.join("\n"))}</textarea></label>
      <label>Your towns <span class="muted">(one per line, "Town, PA")</span><textarea id="lkT" rows="9">${esc(towns.join("\n"))}</textarea></label></div>
      <label style="display:flex;gap:8px;align-items:center;margin-top:10px"><input type="checkbox" id="lkN" checked style="width:auto"> Also check "near me" and plain searches made from inside each town (these trigger the Google Maps results)</label>
      <div style="display:flex;gap:10px;align-items:center;margin-top:12px"><button class="btn" id="lkGo">Find keywords</button>
        <span class="muted" style="font-size:12px" id="lkCost"></span></div></div>
    <div class="card section"><div class="card-head"><h2>🌐 Full keyword database from Google</h2></div>
      <p class="muted" style="margin-top:0;font-size:13px">Every search Google knows for your kind of business: Google's keyword ideas for each service above, plus the keywords your website and your competitors already show up for. Sorted into categories by service, search type (near me, town name, cost, urgent, questions…) and town. Click any cell in the table to show only that category; click a column title to sort.</p>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><select id="lkDbP" style="width:auto">${projects.items.map((x) => `<option value="${x.id}">${esc(x.name)} (${esc(x.domain)})</option>`).join("")}</select>
        <button class="btn" id="lkDb">Build database</button><span class="muted" style="font-size:12px">About $0.20–$0.60 from DataForSEO; cached for a week.</span></div>
      <div id="lkDbOut"></div></div>
    <div id="lkOut"></div>`;
  const lines = (id) => $(id).value.split("\n").map((x) => x.trim()).filter(Boolean);
  $("#lkDb").onclick = async () => {
    const b = $("#lkDb"); b.disabled = true;
    $("#lkDbOut").innerHTML = loading("Collecting Google's keywords for your services, your site and your competitors… (30–90 seconds)");
    try {
      const r = await api("/api/localkw/database", { method: "POST", body: { services: lines("#lkS"), towns: lines("#lkT"), project_id: Number($("#lkDbP").value) || null } });
      const top = r.categories[0]?.volume || 1, total = r.items.reduce((a, x) => a + (x.volume || 0), 0);
      $("#lkDbOut").innerHTML = `${r.notes.length ? `<div class="vol-note" style="font-size:12px;margin:10px 0">${r.notes.map(esc).join("<br>")}</div>` : ""}
        <div class="kpis section">${kpi("Keywords found", num(r.items.length), "with monthly searches")}${kpi("Monthly searches", num(total), "US, all together")}${kpi("Categories", r.categories.length, "by service")}</div>
        <h3>By service</h3>${r.categories.map((c) => `<div style="display:flex;gap:10px;align-items:center;margin:5px 0"><span style="width:190px">${esc(c.service)} <span class="muted" style="font-size:11px">(${c.keywords})</span></span>
          <div style="flex:1;background:var(--line,#eee);border-radius:4px;height:10px"><div style="width:${Math.max(2, Math.round(100 * c.volume / top))}%;background:var(--accent,#f97316);height:10px;border-radius:4px"></div></div><b style="width:80px;text-align:right">${num(c.volume)}</b></div>`).join("")}
        <div id="lkDbT" class="section"></div>`;
      makeTable($("#lkDbT"), { csv: "keyword-database", pageSize: 100, rows: r.items, columns: [
        { key: "keyword", label: "Keyword", render: (x) => `<b>${esc(x.keyword)}</b>` },
        { key: "service", label: "Service" }, { key: "type", label: "Type" }, { key: "town", label: "Town" },
        { key: "volume", label: "Searches/mo", num: true, render: (x) => num(x.volume) },
        { key: "cpc", label: "CPC", num: true, render: (x) => (x.cpc != null ? "$" + Number(x.cpc).toFixed(2) : "–") },
        { key: "kd", label: "Difficulty", num: true, render: (x) => x.kd ?? "–" },
        { key: "your_position", label: "Your rank", num: true, render: (x) => x.your_position ?? "–" },
        { key: "source", label: "Found in" }] });
    } catch (e) { $("#lkDbOut").innerHTML = errorBox(e); }
    b.disabled = false;
  };
  const cost = () => { const s = lines("#lkS").length, t = lines("#lkT").length; $("#lkCost").textContent = `${s} services × ${t} towns · about $${(0.09 * (1 + t)).toFixed(2)} from your DataForSEO balance (cached 30 days — re-running is free)`; };
  $("#lkS").oninput = $("#lkT").oninput = cost; cost();
  $("#lkGo").onclick = async () => {
    const body = { services: lines("#lkS"), towns: lines("#lkT"), near_me: $("#lkN").checked };
    store.set("localkw", { services: body.services, towns: body.towns });
    $("#lkGo").disabled = true;
    $("#lkOut").innerHTML = loading("Asking Google for the monthly searches of every combination… (about 10–30 seconds)");
    try { draw(await api("/api/localkw", { method: "POST", body })); } catch (e) { $("#lkOut").innerHTML = errorBox(e); }
    $("#lkGo").disabled = false;
  };

  const bizFor = (town) => { const c = (town || "").split(",")[0].trim().toLowerCase(); return bizs.items.find((b) => (b.city || "").toLowerCase() === c) || null; };
  function draw(r) {
    const total = r.items.reduce((a, x) => a + (x.volume || 0), 0);
    let filter = "all";
    const out = $("#lkOut");
    out.innerHTML = `${r.notes.length ? `<div class="card vol-note" style="margin-bottom:16px;font-size:12px">${r.notes.map(esc).join("<br>")}</div>` : ""}
      <div class="kpis">${kpi("Keywords with searches", num(r.items.length), `of ${num(r.checked.keywords)} checked`)}${kpi("Monthly searches", num(total), "all of them together")}
        ${kpi("Biggest service", esc(r.services[0]?.service || "—"), r.services[0] ? num(r.services[0].volume) + " searches/month" : "")}</div>
      <div class="card section"><h2>Demand by service</h2><p class="muted" style="margin-top:0;font-size:12px">Monthly Google searches across your towns. Put your effort where the volume is.</p>
        ${r.services.map((s) => `<div style="display:flex;gap:10px;align-items:center;margin:6px 0"><span style="width:170px">${esc(s.service)}</span>
          <div style="flex:1;background:var(--line,#eee);border-radius:4px;height:12px"><div style="width:${Math.max(2, Math.round(100 * s.volume / (r.services[0].volume || 1)))}%;background:var(--accent,#f97316);height:12px;border-radius:4px"></div></div>
          <b style="width:70px;text-align:right">${num(s.volume)}</b></div>`).join("")}</div>
      <div class="card section"><div class="card-head"><h2>All keywords</h2>
        <div class="tabs" style="margin:0;border:0">${[["all", "All"], ["near me", "Near me"], ["town name", "With town name"], ["general", "General"]].map(([k, l]) => `<a href="#" class="tab ${k === filter ? "active" : ""}" data-f="${k}">${l}</a>`).join("")}</div></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0 12px">
          <select id="lkP" style="width:auto">${projects.items.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join("")}</select>
          <button class="btn secondary small" id="lkTrack">Track selected in this project</button>
          <button class="btn secondary small" id="lkCsv">Download CSV</button>
          <span class="muted" style="font-size:12px">Tip: “Maps scan” checks where you rank on Google Maps for that search around the nearest office.</span></div>
        <div id="lkTbl"></div></div>`;
    const tbl = () => {
      const rows = r.items.filter((x) => filter === "all" || x.type === filter);
      $("#lkTbl").innerHTML = `<table><thead><tr><th><input type="checkbox" id="lkAll" style="width:auto"></th><th>Keyword</th><th>Town</th><th>Type</th><th style="text-align:right">Searches/mo</th><th style="text-align:right">CPC</th><th>Competition</th><th></th></tr></thead><tbody>
        ${rows.map((x, i) => `<tr><td><input type="checkbox" class="lkC" data-k="${esc(x.keyword)}" style="width:auto"></td><td><b>${esc(x.keyword)}</b></td><td>${esc(x.town)}</td>
          <td><span class="chip ${x.type === "near me" ? "transactional" : x.type === "town name" ? "informational" : ""}">${esc(x.type)}</span></td>
          <td style="text-align:right"><b>${num(x.volume)}</b></td><td style="text-align:right">${x.cpc != null ? "$" + x.cpc.toFixed(2) : "—"}</td><td>${esc(x.competition || "—")}</td>
          <td>${bizFor(x.town) || bizs.items[0] ? `<button class="btn secondary small" data-scan="${i}">Maps scan</button>` : ""}</td></tr>`).join("")}</tbody></table>`;
      $("#lkAll").onchange = (e) => $("#lkTbl").querySelectorAll(".lkC").forEach((c) => (c.checked = e.target.checked));
      $("#lkTbl").querySelectorAll("[data-scan]").forEach((bt) => (bt.onclick = async () => {
        const x = rows[Number(bt.dataset.scan)], b = bizFor(x.town) || bizs.items[0];
        const kw = x.type === "town name" ? x.service : x.keyword.replace(/ near me$/, "");
        if (!confirm(`Run a Google Maps scan for “${kw}” around ${b.city || b.title}? (5×5 grid, 3 km — about 5 cents)`)) return;
        try { const s = await api(`/api/local/businesses/${b.id}/scans`, { method: "POST", body: { keyword: kw, grid: 5, radius_km: 3 } }); location.hash = `#/local?id=${b.id}&tab=map&scan=${s.id}`; }
        catch (e) { toast(e.message, true); }
      }));
    };
    out.querySelectorAll("[data-f]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); filter = a.dataset.f; out.querySelectorAll("[data-f]").forEach((t) => t.classList.toggle("active", t === a)); tbl(); }));
    $("#lkTrack").onclick = async () => {
      const kws = [...new Set([...$("#lkTbl").querySelectorAll(".lkC:checked")].map((c) => c.dataset.k))];
      if (!kws.length) return toast("Tick the keywords to track first.", true);
      try { const x = await api(`/api/projects/${$("#lkP").value}/keywords`, { method: "POST", body: { keywords: kws } }); toast(`Added ${x.added} keyword${x.added === 1 ? "" : "s"} to rank tracking (already-tracked ones are skipped).`); }
      catch (e) { toast(e.message, true); }
    };
    $("#lkCsv").onclick = () => {
      const csv = [["keyword", "town", "type", "searches_per_month", "cpc", "competition"], ...r.items.map((x) => [x.keyword, x.town, x.type, x.volume, x.cpc ?? "", x.competition ?? ""])]
        .map((row) => row.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(",")).join("\n");
      const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" })); a.download = "local-keywords.csv"; a.click();
    };
    tbl();
  }
};

// ---------- Job Photos: crew uploads real job photos; each goes to the Google profile of the office nearest the job ----------
const JOB_SERVICES = ["Roof replacement", "Roof repair", "Flat roof", "Storm damage repair", "Siding", "Gutters", "Windows", "Doors", "Other exterior work"];
function jobImg(file) {
  return new Promise((res, rej) => {
    const url = URL.createObjectURL(file), im = new Image();
    im.onload = () => {
      const s = Math.min(1, 2048 / Math.max(im.naturalWidth, im.naturalHeight));
      const c = document.createElement("canvas"); c.width = Math.round(im.naturalWidth * s); c.height = Math.round(im.naturalHeight * s);
      c.getContext("2d").drawImage(im, 0, 0, c.width, c.height); URL.revokeObjectURL(url);
      res(c.toDataURL("image/jpeg", 0.9));
    };
    im.onerror = () => { URL.revokeObjectURL(url); rej(new Error(`Couldn't read ${file.name}`)); };
    im.src = url;
  });
}
views.jobphotos = async () => {
  view.innerHTML = loading("Loading…");
  let d; try { d = await api("/api/jobphotos"); } catch (e) { view.innerHTML = errorBox(e); return; }
  let where = null, files = [];
  const byOffice = {};
  d.items.forEach((x) => (byOffice[x.office] ||= []).push(x));
  view.innerHTML = `<div class="page-head"><h1>Job Photos</h1><p class="muted">Snap real photos at the job. RankScope sends each job to the Google profile of the <b>closest office</b>, which is what helps you rank in that area.</p></div>
    <div class="card" id="raCard" style="margin-bottom:16px;border:2px solid var(--accent,#1a73e8)"><div class="card-head"><h2>⭐ Ask this customer for a Google review</h2><a href="#/local?id=${(d.offices[0] || {}).id || ""}&tab=requests" id="raAll" style="font-size:12px">Everyone you asked →</a></div>
      <p class="muted" style="margin:0 0 10px;font-size:13px">Best moment: right when the job is done and the customer is happy. Takes 10 seconds. Ask every customer, not only the happy ones (Google's rule).</p>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px">
        <input id="raName" placeholder="Customer first name">
        <input id="raPhone" type="tel" placeholder="Cell number">
        <input id="raMail" type="email" placeholder="Email (optional)">
        <select id="raOff">${d.offices.map((o) => `<option value="${o.id}">${esc(o.office)} office</option>`).join("")}</select></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
        <button class="btn" data-ra="text">💬 Send text</button><button class="btn secondary" data-ra="whatsapp">WhatsApp</button><button class="btn secondary" data-ra="email">✉ Email</button></div>
      <div id="raMsg" class="muted" style="font-size:12px;margin-top:8px"></div></div>
    <div class="grid g2" style="grid-template-columns:minmax(0,1.1fr) minmax(0,1fr)">
    <div class="card"><h2>1. Where's the job?</h2>
      <button class="btn" id="jpGps" style="width:100%">📍 Use my location (I'm at the job)</button>
      <div class="muted" style="text-align:center;margin:8px 0;font-size:12px">or type the job address</div>
      <div style="display:flex;gap:8px"><input id="jpAddr" placeholder="e.g. 12 Oak St, Jenkintown, PA" style="flex:1"><button class="btn secondary" id="jpFind">Find</button></div>
      <div id="jpWhere" style="margin-top:10px"></div>
      <h2 style="margin-top:18px">2. What was the job?</h2>
      <select id="jpSvc" style="width:100%">${JOB_SERVICES.map((s) => `<option>${s}</option>`).join("")}</select>
      <h2 style="margin-top:18px">3. Photos</h2>
      <input type="file" id="jpFiles" accept="image/*" multiple style="width:100%">
      <div id="jpPrev" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(80px,1fr));gap:6px;margin-top:8px"></div>
      <h2 style="margin-top:18px">4. Notes from the crew <span class="muted" style="font-size:12px;font-weight:400">(optional)</span></h2>
      <textarea id="jpNotes" rows="2" style="width:100%" placeholder="e.g. full tear-off, GAF Timberline HDZ Charcoal, new ridge vent, done in 2 days"></textarea>
      <p class="muted" style="font-size:12px;margin:4px 0 0">RankScope writes the job description automatically from the service, town and these notes. No address or customer names.</p>
      <button class="btn" id="jpGo" style="width:100%;margin-top:14px" disabled>Save photos for this office</button>
      <div id="jpMsg" style="margin-top:10px"></div></div>
    <div class="card"><h2>Photo rules (Google)</h2><ul style="margin:0;padding-left:18px;font-size:13px;line-height:1.7">
      <li><b>Real photos only</b>, taken at the job. No AI, no stock, no edited-in logos.</li>
      <li>Good ones: before & after, the crew working, the finished roof or siding, close-ups of the details.</li>
      <li>Daylight, steady, horizontal when you can. Skip blurry shots.</li>
      <li>Don't show house numbers, license plates or people who didn't agree to be in the photo.</li>
      <li>A few photos every week beats a big batch once a month.</li></ul>
      <h2 style="margin-top:16px">Your offices</h2><table>${d.offices.map((o) => `<tr><td><b>${esc(o.office)}</b><div class="muted" style="font-size:11px">${esc(o.address || "")}</div></td><td>${o.gbp_url ? `<a href="${o.gbp_url}" target="_blank" rel="noopener">Google photos ↗</a>` : '<span class="chip warning">No Google profile</span>'}</td></tr>`).join("")}</table></div></div>
    <div class="card section" id="jdSet"><div class="card-head"><h2>Automatic job description</h2><span class="muted" style="font-size:12px">Applies to every new job you save.</span></div>
      <div style="display:flex;gap:14px;flex-wrap:wrap;font-size:13px;margin-bottom:8px">
        <label><input type="radio" name="jdm" value="ai" ${d.desc_settings.mode === "ai" ? "checked" : ""}> Written by AI from the job facts (different wording each job)</label>
        <label><input type="radio" name="jdm" value="template" ${d.desc_settings.mode === "template" ? "checked" : ""}> Use my template</label></div>
      <div style="display:flex;gap:8px"><input id="jdTpl" style="flex:1" value="${esc(d.desc_settings.template)}"><button class="btn secondary small" id="jdSave">Save</button></div>
      <p class="muted" style="font-size:12px;margin:6px 0 0">Template words: {service} {town} {office} {month} {notes}. The template is also the backup when the AI is busy.</p></div>
    <div class="card section"><div class="card-head"><h2>Saved job photos</h2><span class="muted" style="font-size:12px">Upload the "Ready" ones on each office's Google profile, then mark them uploaded.</span></div>
      ${Object.keys(byOffice).length ? Object.entries(byOffice).map(([off, xs]) => {
        const ready = xs.filter((x) => x.status !== "uploaded").length;
        return `<div style="margin:14px 0 6px;display:flex;gap:10px;align-items:center;flex-wrap:wrap"><h3 style="margin:0">${esc(off)}</h3><span class="chip ${ready ? "warning" : "transactional"}">${ready} ready</span>${xs[0].gbp_url ? `<a class="btn secondary small" href="${xs[0].gbp_url}" target="_blank" rel="noopener">Open ${esc(off)} Google photos ↗</a>` : '<span class="chip warning">No Google profile yet</span>'}</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px">${xs.map((x) => `<div class="card" style="padding:8px;${x.status === "uploaded" ? "opacity:.6" : ""}">
            <img src="/api/jobphotos/${x.id}/file" loading="lazy" style="width:100%;aspect-ratio:4/3;object-fit:cover;border-radius:6px">
            <div style="font-size:12px;margin-top:4px"><b>${esc(x.service || "Job")}</b> · ${esc(x.town || "")}</div>
            <div class="muted" style="font-size:11px">${ago(x.created)} · ${x.dist_mi} mi from office</div>
            ${x.description ? `<p style="font-size:12px;margin:6px 0 0;line-height:1.4" data-desc="${x.id}">${esc(x.description)}</p>` : ""}
            <div style="display:flex;gap:8px;margin-top:2px">${x.description ? `<button class="link-btn" style="font-size:11px" data-cpd="${esc(x.description)}">Copy text</button>` : ""}<button class="link-btn" style="font-size:11px" data-ed="${x.id}" data-t="${esc(x.description || "")}">${x.description ? "Edit" : "Add description"}</button></div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:6px"><a class="btn secondary small" href="/api/jobphotos/${x.id}/file?dl=1">Download</a>
            <button class="btn secondary small" data-up="${x.id}" data-v="${x.status !== "uploaded"}">${x.status === "uploaded" ? "Undo" : "✓ Uploaded"}</button>
            <button class="btn secondary small" data-del="${x.id}" title="Delete">✕</button></div></div>`).join("")}</div>`;
      }).join("") : '<p class="muted">No photos yet. Add the first job above.</p>'}</div>`;
  const raPick = (name) => { const o = d.offices.find((x) => x.office === name); if (o) $("#raOff").value = o.id; };
  $("#raOff").onchange = () => { $("#raAll").href = `#/local?id=${$("#raOff").value}&tab=requests`; };
  view.querySelectorAll("[data-ra]").forEach((btn) => (btn.onclick = async () => {
    const ch = btn.dataset.ra, bid = $("#raOff").value;
    // Open the window first (phones block pop-ups opened after a wait), then point it at the message.
    const w = ch === "whatsapp" ? window.open("about:blank", "_blank") : null;
    try {
      const c = await api(`/api/local/businesses/${bid}/customers/quick`, { method: "POST", body: { name: $("#raName").value, phone: ch === "email" ? $("#raPhone").value : $("#raPhone").value || "", email: $("#raMail").value } });
      if (ch === "email") {
        if (!c.email) throw new Error("Add the customer's email first.");
        if (c.email_ready) { await api(`/api/local/businesses/${bid}/customers/${c.id}/send`, { method: "POST", body: { reminder: false } }); $("#raMsg").textContent = `Email sent to ${c.email}.`; toast("Review request emailed."); }
        else { window.open(`https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(c.email)}&su=${encodeURIComponent("Thank you from " + (d.offices.find((o) => String(o.id) === bid) || {}).office + " - quick favor?")}&body=${encodeURIComponent(c.sms)}`, "_blank");
          await api(`/api/local/businesses/${bid}/customers/${c.id}/mark`, { method: "POST", body: { status: "sent", channel: "email" } }); $("#raMsg").textContent = "Gmail opened with the message. Press Send there."; }
      } else {
        if (!c.phone) throw new Error("Add the customer's cell number first.");
        const num = c.phone.replace(/\D/g, "").replace(/^(\d{10})$/, "1$1");
        const url = ch === "whatsapp" ? `https://wa.me/${num}?text=${encodeURIComponent(c.sms)}` : `sms:${c.phone.replace(/[^\d+]/g, "")}?&body=${encodeURIComponent(c.sms)}`;
        if (w) w.location = url; else location.href = url;
        await api(`/api/local/businesses/${bid}/customers/${c.id}/mark`, { method: "POST", body: { status: "sent", channel: ch } });
        $("#raMsg").textContent = `${ch === "whatsapp" ? "WhatsApp" : "Your messages app"} opened with the review link for ${c.name || "the customer"}. Press Send there.${c.asked_before ? " (You asked this customer before.)" : ""}`;
      }
      $("#raName").value = $("#raPhone").value = $("#raMail").value = "";
    } catch (e) { if (w) w.close(); toast(e.message, true); }
  }));
  const showWhere = (r) => {
    where = r; raPick(r.office);
    $("#jpWhere").innerHTML = `<div class="ok-box">Job in <b>${esc(r.town || r.label || "this spot")}</b> → goes to the <b>${esc(r.office)}</b> office (${r.dist_mi} mi away).
      ${r.has_profile ? "" : `<br><b>${esc(r.office)} has no Google profile yet</b>, so these photos will wait here. ${r.nearest_with_profile ? `The closest office with a profile is ${esc(r.nearest_with_profile)}.` : ""}`}</div>`;
    $("#jpGo").disabled = !files.length;
  };
  const err = (e) => { $("#jpWhere").innerHTML = errorBox(e); };
  $("#jpGps").onclick = () => {
    if (!navigator.geolocation) return err(new Error("This phone doesn't share location. Type the address instead."));
    $("#jpWhere").innerHTML = loading("Finding you…");
    navigator.geolocation.getCurrentPosition(async (p) => {
      try { const r = await api("/api/jobphotos/locate", { method: "POST", body: { lat: p.coords.latitude, lng: p.coords.longitude } }); r.lat = p.coords.latitude; r.lng = p.coords.longitude; showWhere(r); } catch (e) { err(e); }
    }, () => err(new Error("Location is blocked. Allow location for this site, or type the address.")), { enableHighAccuracy: true, timeout: 20000 });
  };
  $("#jpFind").onclick = async () => {
    const a = $("#jpAddr").value.trim(); if (!a) return;
    $("#jpWhere").innerHTML = loading("Looking up the address…");
    try { const r = await api("/api/jobphotos/locate", { method: "POST", body: { address: a } }); r.address = a; showWhere(r); } catch (e) { err(e); }
  };
  $("#jpAddr").onkeydown = (e) => { if (e.key === "Enter") $("#jpFind").click(); };
  $("#jpFiles").onchange = () => {
    files = [...$("#jpFiles").files].slice(0, 20);
    $("#jpPrev").innerHTML = files.map((f) => `<img src="${URL.createObjectURL(f)}" style="width:100%;aspect-ratio:1;object-fit:cover;border-radius:6px">`).join("");
    $("#jpGo").disabled = !files.length || !where;
  };
  $("#jpGo").onclick = async () => {
    $("#jpGo").disabled = true; $("#jpMsg").innerHTML = loading(`Preparing ${files.length} photo${files.length > 1 ? "s" : ""}…`);
    try {
      const images = []; for (const f of files) images.push(await jobImg(f));
      $("#jpMsg").innerHTML = loading("Saving…");
      const body = { service: $("#jpSvc").value, notes: $("#jpNotes").value.trim(), images, ...(where.address ? { address: where.address } : { lat: where.lat, lng: where.lng }) };
      const r = await api("/api/jobphotos", { method: "POST", body });
      toast(`${r.saved} photo${r.saved > 1 ? "s" : ""} saved for ${r.office}${r.description ? " with a job description" : ""}`);
      views.jobphotos();
    } catch (e) { $("#jpMsg").innerHTML = errorBox(e); $("#jpGo").disabled = false; }
  };
  view.querySelectorAll("[data-cpd]").forEach((b) => (b.onclick = () => copyText(b.dataset.cpd)));
  view.querySelectorAll("[data-ed]").forEach((b) => (b.onclick = async () => {
    const t = prompt("Job description (applies to every photo from this job):", b.dataset.t);
    if (t === null) return;
    try { await api(`/api/jobphotos/${b.dataset.ed}/description`, { method: "POST", body: { text: t } }); views.jobphotos(); } catch (e) { toast(e.message, true); }
  }));
  $("#jdSave").onclick = async () => {
    const mode = (view.querySelector("[name=jdm]:checked") || {}).value || "ai";
    try { await api("/api/jobphotos/desc-settings", { method: "POST", body: { mode, template: $("#jdTpl").value } }); toast("Saved. New jobs will use this."); } catch (e) { toast(e.message, true); }
  };
  view.querySelectorAll("[name=jdm]").forEach((r) => (r.onchange = () => $("#jdSave").click()));
  view.querySelectorAll("[data-up]").forEach((b) => b.onclick = async () => { await api(`/api/jobphotos/${b.dataset.up}/uploaded?uploaded=${b.dataset.v}`, { method: "POST" }); views.jobphotos(); });
  view.querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => { if (!confirm("Delete this photo from RankScope?")) return; await api(`/api/jobphotos/${b.dataset.del}`, { method: "DELETE" }); views.jobphotos(); });
};

// ---------- Link Building: local backlink outreach, sent by the owner one at a time, links checked weekly ----------
const autoCard = (a) => {
  const warn = [a.no_draft ? `${a.no_draft} target${a.no_draft > 1 ? "s have" : " has"} an email address but no email written yet` : "",
    a.no_email ? `${a.no_email} only ha${a.no_email > 1 ? "ve" : "s"} a contact form (send those by hand)` : ""].filter(Boolean);
  return `<div class="card" id="obAuto" style="margin-bottom:14px;${a.on ? "border:2px solid #22a06b" : ""}">
    <div class="card-head"><h2 style="margin:0">🤖 Auto-send ${a.on ? '<span class="chip transactional">On</span>' : '<span class="chip">Off</span>'}</h2>
      ${a.owner ? `<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap"><label style="font-size:13px;display:flex;gap:6px;align-items:center">Per day, each account
        <select id="obDaily">${Array.from({ length: a.max }, (_, i) => i + 1).map((n) => `<option ${n === a.daily ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <button class="btn secondary small" id="obRun" ${a.problem ? "disabled" : ""} title="Each connected account sends its next one right now">Send next now</button>
        <button class="btn small ${a.on ? "secondary" : ""}" id="obToggle" ${a.problem && !a.on ? "disabled" : ""}>${a.on ? "Turn off" : "Turn on"}</button></div>` : ""}</div>
    <p class="muted" style="font-size:13px;margin:6px 0 0">Sends from the Gmail accounts below${a.accounts.length > 1 ? ", taking turns" : ""}: one email an hour from each account on weekdays 8am–5pm (Eastern), up to ${a.daily} a day per account, so it looks like you sending them one by one.
      If there's no answer after 5 days it sends one short follow-up in the same thread. A reply or a bounce stops it for that target, and you get an alert.</p>
    ${a.problem ? `<div class="card vol-note" style="margin-top:10px">⚠ ${esc(a.problem)}</div>` : ""}
    ${a.owner ? `<div style="margin-top:12px;border-top:1px solid var(--line,#eef0f3);padding-top:10px"><h3 style="margin:0 0 2px;font-size:14px">Sending accounts</h3>
      <p class="muted" style="margin:0 0 6px;font-size:12px">Only for outreach: your alerts and reports email in Settings is separate. Each account needs its own <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">App Password</a>, made while signed in to that account (2-Step Verification must be on).</p>
      ${a.accounts.map((x) => `<div style="display:flex;gap:8px;align-items:center;padding:5px 0;border-bottom:1px solid var(--line,#eef0f3);font-size:13px">
        <span style="flex:1">✉ <b>${esc(x.email)}</b> ${x.error ? `<span class="chip error">${esc(x.error)}</span>` : ""}</span><span class="muted">${x.sent_today} sent today</span>
        <button type="button" class="btn secondary small" data-gmrm="${esc(x.email)}">Remove</button></div>`).join("") || '<p class="muted" style="font-size:13px;margin:4px 0">No sending account yet.</p>'}
      ${a.accounts.length < a.max_accounts ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px"><input type="text" id="gmE" placeholder="you@gmail.com" style="flex:1;min-width:170px" autocomplete="off">
        <input type="password" id="gmP" placeholder="its 16-letter App Password" style="flex:1;min-width:170px" autocomplete="new-password"><button type="button" class="btn small" id="gmAdd">+ Add account</button></div>` : ""}</div>` : ""}
    <div style="display:flex;gap:16px;flex-wrap:wrap;font-size:13px;margin-top:10px"><span><b>${a.queued}</b> ready to send</span><span><b>${a.followups_due}</b> follow-ups due</span>
      <span><b>${a.sent_today}</b> of ${a.capacity} sent in the last 24h</span><span class="muted">${a.last_run ? "Last run " + ago(a.last_run) : "Hasn't run yet"}${a.on && !a.in_hours ? " · waiting for sending hours" : ""}</span></div>
    ${warn.length ? `<div class="muted" style="font-size:12px;margin-top:6px">Not included: ${esc(warn.join("; "))}.</div>` : ""}
    ${!a.owner ? '<div class="muted" style="font-size:12px;margin-top:6px">Only the account owner can turn this on (it sends from their Gmail).</div>' : ""}</div>`;
};

views.outreach = async () => {
  view.innerHTML = loading("Loading…");
  let d, au; try { [d, au] = await Promise.all([api("/api/outreach"), api("/api/outreach/auto").catch(() => null)]); } catch (e) { view.innerHTML = errorBox(e); return; }
  const L = { todo: ["Not contacted", ""], drafted: ["Draft ready", "warning"], sent: ["Sent", "informational"], followed_up: ["Followed up", "informational"],
    replied: ["Replied", "commercial"], live: ["Link live ✓", "transactional"], declined: ["Declined", "error"], stop: ["Said stop", "error"], bounced: ["Bounced", "error"] };
  const c = d.counts, items = d.items, due = items.filter((x) => x.followup_now);
  const card = (x) => {
    const [lab, cls] = L[x.status] || [x.status, ""];
    const how = x.contact_kind === "email" ? `✉ ${esc(x.contact)}` : x.contact && /^https?:/.test(x.contact) ? `<a href="${esc(x.contact)}" target="_blank" rel="noopener">Their form ↗</a>` : esc(x.contact || "");
    return `<div class="card" style="padding:12px;margin-top:10px${["declined", "stop"].includes(x.status) ? ";opacity:.55" : ""}">
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b>${esc(x.name)}</b><span class="chip ${cls}">${lab}</span>${x.office ? `<span class="chip">${esc(x.office)}</span>` : ""}${x.followup_now ? '<span class="chip warning">Follow-up due</span>' : ""}
        ${x.page_url ? `<a href="${esc(x.page_url)}" target="_blank" rel="noopener" style="font-size:12px">their page ↗</a>` : ""}</div>
      ${x.why ? `<div class="muted" style="font-size:12px;margin-top:4px">${esc(x.why)}</div>` : ""}
      <div style="font-size:12px;margin-top:4px">${how}${x.sent ? ` · sent ${ago(x.sent)}` : ""}${x.check_note ? ` · <span class="muted">${esc(x.check_note)}</span>` : ""}${x.link_url ? ` · <a href="${esc(x.link_url)}" target="_blank" rel="noopener">link ↗</a>` : ""}</div>
      ${x.subject ? `<details style="margin-top:6px"><summary style="cursor:pointer;font-size:12px">Email: <b>${esc(x.subject)}</b></summary><p style="white-space:pre-wrap;font-size:12px;margin:6px 0">${esc(x.body || "")}</p></details>` : ""}
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
        ${x.gmail_url && ["todo", "drafted"].includes(x.status) ? `<a class="btn small" href="${esc(x.gmail_url)}" target="_blank" rel="noopener">Open in Gmail ↗</a>` : ""}
        ${x.body ? `<button class="btn secondary small" data-cp="${x.id}">Copy email</button>` : ""}
        ${["todo", "drafted"].includes(x.status) ? `<button class="btn secondary small" data-st="${x.id}" data-v="sent">✓ I sent it</button>` : ""}
        ${x.followup_now ? `${x.contact_kind === "email" ? `<a class="btn small" href="${esc(x.followup_url)}" target="_blank" rel="noopener">Follow-up in Gmail ↗</a>` : ""}<button class="btn secondary small" data-st="${x.id}" data-v="followed_up">✓ Followed up</button>` : ""}
        ${["sent", "followed_up"].includes(x.status) ? `<button class="btn secondary small" data-st="${x.id}" data-v="replied">They replied</button>` : ""}
        ${!["live", "stop", "declined"].includes(x.status) ? `<button class="btn secondary small" data-ck="${x.id}">Check for link</button><button class="btn secondary small" data-st="${x.id}" data-v="declined">Declined</button><button class="btn secondary small" data-st="${x.id}" data-v="stop" title="They asked not to be contacted">Said stop</button>` : ""}
      </div></div>`;
  };
  view.innerHTML = `<div class="page-head"><h1>Link Building</h1><p class="muted">Local sites that could link to you: chambers, sponsors, news, community groups. Each one has a personal email ready. ${au && au.on ? "<b>Auto-send is on</b>: RankScope sends them for you, one at a time, and follows up once after 5 days." : "Send them yourself one or two a day and click <b>I sent it</b>, or turn on <b>Auto-send</b> below."} Every week it checks whether your link went live.</p></div>${au ? autoCard(au) : ""}
    <div class="kpis">${[["Not contacted", c.todo + c.drafted], ["Waiting for reply", c.sent + c.followed_up], ["Replied", c.replied], ["Links live", c.live]].map(([l, n]) => `<div class="card kpi"><div class="label">${l}</div><div class="value">${n || 0}</div></div>`).join("")}</div>
    ${due.length ? `<div class="card" style="border:2px solid var(--warn,#f59e0b);margin-bottom:14px"><h2 style="margin:0">⏰ Follow-up due (${due.length})</h2><p class="muted" style="font-size:12px;margin:4px 0 0">One short, polite follow-up. If they don't answer that, move on.</p>${due.map(card).join("")}</div>` : ""}
    <div class="card"><div class="card-head"><h2>Targets (${items.length})</h2><div style="display:flex;gap:6px"><select id="obF"><option value="">All</option><option value="open">To contact</option><option value="wait">Waiting</option><option value="live">Live</option></select><button class="btn secondary small" id="obAdd">+ Add target</button></div></div>
      <div id="obList">${items.map(card).join("") || '<p class="muted">No targets yet.</p>'}</div></div>`;
  const wire = () => {
    view.querySelectorAll("[data-cp]").forEach((b) => (b.onclick = () => { const x = items.find((i) => String(i.id) === b.dataset.cp); copyText(`Subject: ${x.subject}\n\n${x.body}`); }));
    view.querySelectorAll("[data-st]").forEach((b) => (b.onclick = async () => { await api(`/api/outreach/${b.dataset.st}`, { method: "PATCH", body: { status: b.dataset.v } }); views.outreach(); }));
    view.querySelectorAll("[data-ck]").forEach((b) => (b.onclick = async () => { b.disabled = true; b.textContent = "Checking…"; try { const r = await api(`/api/outreach/${b.dataset.ck}/check`, { method: "POST" }); toast(r.note); views.outreach(); } catch (e) { toast(e.message, true); b.disabled = false; } }));
  };
  wire();
  if (au && au.owner) {
    const setAuto = async (on) => { try { await api("/api/outreach/auto", { method: "POST", body: { on, daily: Number($("#obDaily").value) } }); toast(on ? "Auto-send is on." : "Auto-send is off."); views.outreach(); } catch (e) { toast(e.message, true); } };
    $("#obToggle").onclick = () => {
      if (!au.on && !confirm(`Turn on auto-send?\n\nRankScope will email your ${au.queued} ready targets from ${au.accounts.map((x) => x.email).join(", ")}, up to ${$("#obDaily").value} a day per account, plus one follow-up each after 5 days.`)) return;
      setAuto(!au.on);
    };
    $("#obDaily").onchange = () => { if (au.on) setAuto(true); };
    view.querySelectorAll("[data-gmrm]").forEach((b) => (b.onclick = async () => {
      if (!confirm(`Stop sending outreach from ${b.dataset.gmrm}?`)) return;
      try { await api(`/api/email/accounts?${qs({ email: b.dataset.gmrm })}`, { method: "DELETE" }); toast("Removed."); views.outreach(); } catch (e) { toast(e.message, true); }
    }));
    const add = $("#gmAdd");
    if (add) add.onclick = async () => {
      add.disabled = true; add.textContent = "Checking with Gmail…";
      try { await api("/api/email/accounts", { method: "POST", body: { email: $("#gmE").value, password: $("#gmP").value } }); toast("Connected."); views.outreach(); }
      catch (e) { toast(e.message, true); add.disabled = false; add.textContent = "+ Add account"; }
    };
    $("#obRun").onclick = async () => {
      $("#obRun").disabled = true; $("#obRun").textContent = "Sending…";
      try { const r = await api("/api/outreach/auto/run", { method: "POST" }); const done = [...r.sent.map((n) => "sent to " + n), ...r.followup.map((n) => "follow-up to " + n)]; toast(done.length ? done.join(", ").replace(/^./, (c) => c.toUpperCase()) + "." : r.skipped || "Nothing sent.", !done.length); views.outreach(); }
      catch (e) { toast(e.message, true); $("#obRun").disabled = false; $("#obRun").textContent = "Send next now"; }
    };
  }
  $("#obF").onchange = () => {
    const f = $("#obF").value, keep = { open: ["todo", "drafted"], wait: ["sent", "followed_up", "replied"], live: ["live"] }[f];
    $("#obList").innerHTML = items.filter((x) => !keep || keep.includes(x.status)).map(card).join("") || '<p class="muted">Nothing here.</p>';
    wire();
  };
  $("#obAdd").onclick = async () => {
    const name = prompt("Organization name:"); if (!name) return;
    const page_url = prompt("Their page (where your link would go):", "https://") || "";
    const contact = prompt("Their email, or the link to their contact form:") || "";
    await api("/api/outreach", { method: "POST", body: [{ name, page_url, contact }] }); views.outreach();
  };
};

// ---------- Website Leads: quote-form leads + the automatic reply 2 minutes later ----------
views.leads = async () => {
  view.innerHTML = loading("Loading…");
  let d; try { d = await api("/api/leads"); } catch (e) { view.innerHTML = errorBox(e); return; }
  const s = d.settings;
  const ST = { queued: '<span class="chip warning">Reply in 2 min</span>', replied: '<span class="chip transactional">Auto-replied</span>',
    failed: '<span class="chip error">Reply failed</span>', "no-reply": '<span class="chip">No email given</span>', paused: '<span class="chip">Auto-reply off</span>' };
  view.innerHTML = `<div class="page-head"><h1>Website Leads</h1><p class="muted">Every quote request from ecogreenextrior.com. Two minutes after someone sends the form, they get a short personal email from you asking for their full name and full address.</p></div>
    ${d.email_ready ? "" : `<div class="error-box" style="margin-bottom:14px">Email isn't connected yet, so auto-replies can't go out. Connect your sending account in <a href="#/settings">Settings → Email</a> (Brevo SMTP recommended).</div>`}
    <div class="grid g2" style="grid-template-columns:minmax(0,1fr) minmax(0,1.3fr)">
    <div class="card"><h2>Auto-reply</h2>
      <label style="display:flex;gap:8px;align-items:center;margin-bottom:10px"><input type="checkbox" id="lrOn" ${s.enabled ? "checked" : ""}> Send the reply 2 minutes after a form is sent</label>
      <label class="muted" style="font-size:12px">From name</label><input id="lrName" value="${esc(s.from_name)}" style="width:100%;margin-bottom:8px">
      <label class="muted" style="font-size:12px">From email (must be verified in your email tool)</label><input id="lrFrom" value="${esc(s.from_email)}" style="width:100%;margin-bottom:8px">
      <label class="muted" style="font-size:12px">Subject</label><input id="lrSub" value="${esc(s.subject)}" style="width:100%;margin-bottom:8px">
      <label class="muted" style="font-size:12px">Message: {first} = first name, {service} = service they picked, {phone} = their phone</label>
      <textarea id="lrBody" rows="14" style="width:100%">${esc(s.body)}</textarea>
      <label class="muted" style="font-size:12px;display:block;margin-top:10px">Also send every new lead to (e.g. your Workiz lead email; separate several with commas)</label><input id="lrTo" value="${esc(s.notify_to || "")}" placeholder="name@msg.workiz.com" style="width:100%">
      <button class="btn" id="lrSave" style="margin-top:8px">Save</button></div>
    <div class="card"><h2>Leads</h2><div id="ldT"></div></div></div>`;
  $("#lrSave").onclick = async () => {
    await api("/api/leads/settings", { method: "POST", body: { enabled: $("#lrOn").checked, from_name: $("#lrName").value, from_email: $("#lrFrom").value, subject: $("#lrSub").value, body: $("#lrBody").value, notify_to: $("#lrTo").value } });
    toast("Saved");
  };
  makeTable($("#ldT"), { csv: "website-leads", pageSize: 50, rows: d.items, empty: "No leads yet. They'll show up here as soon as someone sends the form on the website.", columns: [
    { key: "created", label: "When", value: (x) => -x.created, render: (x) => ago(x.created) },
    { key: "name", label: "Lead", render: (x) => `<b>${esc(x.name || "—")}</b><div class="muted" style="font-size:11px">${esc(x.phone || "")} ${x.email ? "· " + esc(x.email) : ""}</div>` },
    { key: "service", label: "Service", render: (x) => `${esc(x.service || "")}<div class="muted" style="font-size:11px">ZIP ${esc(x.zip || "—")}</div>` },
    { key: "status", label: "Auto-reply", render: (x) => (ST[x.status] || esc(x.status)) + (x.error ? `<div class="muted" style="font-size:11px">${esc(x.error)}</div>` : "") },
  ] });
};

// ---------- Google Posts autopilot ----------
views.gbpposts = async () => {
  view.innerHTML = loading("Loading…");
  let d; try { d = await api("/api/gbpposts"); } catch (e) { view.innerHTML = errorBox(e); return; }
  const s = d.settings, DN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const ST = { posted: '<span class="chip transactional">Posted</span>', failed: '<span class="chip error">Failed</span>', writing: '<span class="chip warning">Writing…</span>' };
  view.innerHTML = `<div class="page-head"><h1>Google Posts</h1><p class="muted">RankScope writes a fresh, useful update for each office and posts it on that office's Google profile on your schedule, with a "Learn more" button to the office's page and a real job photo from the area when the crew has uploaded one.</p></div>
    ${d.ai ? "" : `<div class="error-box" style="margin-bottom:14px">Turn on the AI in <a href="#/settings">Settings</a> so RankScope can write the posts.</div>`}
    ${d.offices.length ? "" : `<div class="error-box" style="margin-bottom:14px">No office is linked to its Google profile yet. Link them under Local SEO → Business Profile.</div>`}
    <div class="grid g2" style="grid-template-columns:minmax(0,1fr) minmax(0,1.4fr)">
    <div class="card"><h2>Schedule</h2>
      <label style="display:flex;gap:8px;align-items:center;margin-bottom:12px"><input type="checkbox" id="gpOn" ${s.enabled ? "checked" : ""}> <b>Post automatically</b></label>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px">${DN.map((n, i) => `<label class="chip" style="cursor:pointer"><input type="checkbox" class="gpDay" value="${i}" ${s.days.includes(i) ? "checked" : ""}> ${n}</label>`).join("")}</div>
      <label class="muted" style="font-size:12px">Time (Eastern)</label>
      <select id="gpHour" style="width:100%">${Array.from({ length: 15 }, (_, i) => i + 7).map((h) => `<option value="${h}" ${h === s.hour ? "selected" : ""}>${h > 12 ? h - 12 : h}:00 ${h >= 12 ? "PM" : "AM"}</option>`).join("")}</select>
      <button class="btn" id="gpSave" style="margin-top:12px;width:100%">Save schedule</button>
      <p class="muted" style="font-size:12px;margin-top:10px">${d.next ? `Next posts: <b>${esc(d.next)}</b>, one for each office (${d.offices.map((o) => esc(o.office)).join(", ")}).` : "Automatic posting is off."}</p>
      <h2 style="margin-top:16px">Preview</h2><p class="muted" style="font-size:12px;margin-top:0">See what a post would look like. Nothing is published.</p>
      <select id="gpOff" style="width:100%">${d.offices.map((o) => `<option value="${o.id}">${esc(o.office)}</option>`).join("")}</select>
      <button class="btn secondary" id="gpPrev" style="margin-top:8px;width:100%">Write a sample post</button><div id="gpPv" style="margin-top:10px"></div>
      <div class="muted" style="font-size:12px;margin-top:14px;line-height:1.6"><b>Rules every post follows:</b> real tips only, no prices or offers we don't have, no phone numbers or links in the text (Google rejects those; the button links to the office page), each office gets its own topic and wording.</div></div>
    <div class="card"><h2>Posted</h2><div id="gpT"></div></div></div>`;
  $("#gpSave").onclick = async () => {
    const days = [...view.querySelectorAll(".gpDay:checked")].map((x) => +x.value);
    await api("/api/gbpposts/settings", { method: "POST", body: { enabled: $("#gpOn").checked, days, hour: +$("#gpHour").value } });
    toast("Schedule saved"); views.gbpposts();
  };
  $("#gpPrev").onclick = async () => {
    $("#gpPv").innerHTML = loading("Writing…");
    try { const r = await api(`/api/gbpposts/preview/${$("#gpOff").value}`, { method: "POST" });
      $("#gpPv").innerHTML = `<div class="card" style="background:var(--bg,#f6f7f6)"><div class="muted" style="font-size:11px">${esc(r.office)} · ${esc(r.topic)}</div><p style="white-space:pre-wrap;margin:6px 0 0">${esc(r.text)}</p><div style="margin-top:8px"><span class="chip">Learn more →</span></div></div>`;
    } catch (e) { $("#gpPv").innerHTML = errorBox(e); }
  };
  makeTable($("#gpT"), { csv: "google-posts", pageSize: 30, rows: d.items, empty: "No posts yet. The first ones go out at the next scheduled time.", columns: [
    { key: "created", label: "When", value: (x) => -x.created, render: (x) => ago(x.created) },
    { key: "office", label: "Office", render: (x) => `<b>${esc(x.office || "")}</b><div class="muted" style="font-size:11px">${esc(x.topic || "")}</div>` },
    { key: "summary", label: "Post", render: (x) => `<div style="font-size:12px;max-width:420px">${esc((x.summary || "").slice(0, 220))}${(x.summary || "").length > 220 ? "…" : ""}</div>${x.photo_id ? '<div class="muted" style="font-size:11px">📷 with job photo</div>' : ""}` },
    { key: "status", label: "Status", render: (x) => (ST[x.status] || esc(x.status)) + (x.error ? `<div class="muted" style="font-size:11px">${esc(x.error.slice(0, 160))}</div>` : "") },
  ] });
};

// ---- All listings: every directory × every office, with a status you can act on ----
views.listings = async () => {
  view.innerHTML = loading("Loading your listings…");
  let d, la; try { [d, la] = await Promise.all([api("/api/listings"), api("/api/listings/auto").catch(() => null)]); } catch (e) { view.innerHTML = errorBox(e); return; }
  const COL = { live: ["#16a34a", "✓"], fix: ["#dc2626", "!"], check: ["#a855f7", "?"], working: ["#f59e0b", "…"], code: ["#f59e0b", "#"], submitted: ["#3b82f6", "↗"], todo: ["#9ca3af", "+"], skip: ["#e5e7eb", "–"] };
  const c = d.counts, groups = [...new Set(d.dirs.map((x) => x.group))];
  const chip = (oid, dn) => { const x = d.cells[oid][dn], [col, sym] = x.todo_kind === "unscanned" ? ["#d1d5db", "·"] : COL[x.status] || COL.todo;
    return `<button class="lchip" data-o="${oid}" data-d="${esc(dn)}" title="${esc(x.label + (x.issue ? " · " + x.issue : x.set_by_you ? "" : " · " + x.scan))}" style="width:30px;height:26px;border:0;border-radius:6px;background:${col};color:${x.status === "skip" ? "#6b7280" : "#fff"};font-weight:700;cursor:pointer">${sym}</button>`; };
  view.innerHTML = `<div class="page-head"><h1>All listings</h1><p class="muted">Every directory for every office in one place. Each listing should show the <b>same name, address and phone</b> as your Google profile and link to your website: that's what Google, Bing and AI search check. Click a square to update it. Your statuses always win over the automatic scan.</p></div>
    ${la ? `<div class="card" id="lsAuto" style="margin-bottom:14px;${la.on ? "border:2px solid #22a06b" : ""}"><div class="card-head" style="margin:0"><h2 style="margin:0">🤖 Auto-scan ${la.on ? '<span class="chip transactional">On</span>' : '<span class="chip">Off</span>'}</h2>
        <button class="btn small ${la.on ? "secondary" : ""}" id="lsAutoT">${la.on ? "Turn off" : "Turn on"}</button></div>
      <p class="muted" style="font-size:13px;margin:6px 0 0">Once a month RankScope checks every directory for every office by itself: finds your listings, compares the name, address and phone with your Google profile, and alerts you (🔔 and email) when a listing has wrong details or a new one shows up. It goes ${esc(la.pace)}. Adding or claiming a listing still needs you: each site has its own login and verification. Use <b>📋 Copy details</b> or the <b>⚡ Fill</b> button below to do it in a minute.</p>
      <div style="font-size:13px;margin-top:8px"><b>${la.fresh}</b> of ${la.offices} offices scanned this month${la.last ? ` · last auto-scan ${ago(la.last)}` : ""}${la.on && la.fresh < la.offices && !la.paused ? " · the rest are queued" : ""}</div>
      ${la.paused ? '<div style="font-size:13px;margin-top:8px"><b>⏸ Paused:</b> this month\'s DataForSEO limit is used up. Scans start again by themselves next month, or when you raise the limit in <a href="#/settings">Settings</a>.</div>' : ""}</div>` : ""}
    <div class="kpis">${[["Live & correct", c.live], ["Wrong details", c.fix], ["Found, check details", c.check], ["In progress", c.progress],
      ["To do: not listed", c.todo_missing, "Scanned and not found: add these"], ["To do: check by hand", c.todo_manual, "Sites the scan can't read (Bing, Apple…)"],
      ["Not scanned yet", c.todo_unscanned, la && la.paused ? "Paused until the DataForSEO limit resets" : la && la.on ? "Auto-scan is working through these" : "Turn on Auto-scan above"]].map(([l, n, h]) => `<div class="card kpi"><div class="label">${l}</div><div class="value">${n || 0}</div>${h ? `<div class="muted" style="font-size:11px">${h}</div>` : ""}</div>`).join("")}</div>
    ${d.next.length ? `<div class="card" style="margin-bottom:14px"><h2 style="margin:0 0 6px">👉 Do next</h2><p class="muted" style="font-size:12px;margin:0 0 8px">Wrong details first (they send customers to the wrong place), then listings in progress, then ones to check, then the most important missing ones.</p>
      ${d.next.map((x) => `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:6px 0;border-top:1px solid var(--border,#eee)"><span class="chip ${x.status === "fix" ? "error" : x.status === "todo" ? "" : x.status === "check" ? "informational" : "warning"}">${esc(x.label)}</span><b>${esc(x.directory)}</b><span class="chip">${esc(x.office)}</span><span class="muted" style="font-size:12px;flex:1;min-width:180px">${esc(x.why || "")}</span>
        ${x.url ? `<a class="btn secondary small" href="${esc(x.url)}" target="_blank" rel="noopener">Listing ↗</a>` : ""}<button class="btn secondary small" data-kit="${x.office_id}" title="Copy this office's exact name, address, phone, website, hours and description">📋 Copy details</button><a class="btn secondary small" href="${esc(x.add_url)}" target="_blank" rel="noopener">${x.url ? "Claim / edit" : "Add"} ↗</a><button class="btn small" data-o="${x.office_id}" data-d="${esc(x.directory)}">Update</button></div>`).join("")}</div>` : ""}
    <div id="lsEdit"></div>
    <div class="card" style="margin-bottom:6px;padding-bottom:6px"><div class="card-head" style="margin:0"><h2 style="margin:0">🧱 Citation builder</h2><div style="display:flex;gap:6px;flex-wrap:wrap">${d.offices.map((o, i) => `<button class="btn ${i ? "secondary " : ""}small" data-cb="${o.id}">${esc(o.city)}</button>`).join("")}</div></div>
      <p class="muted" style="font-size:12px;margin:4px 0 0">Pick an office: copy its exact details, or drag its <b>⚡ Fill</b> button to your bookmarks bar once and click it on any directory's sign-up form to type everything in.</p></div>
    <div id="lsCB" style="margin-bottom:14px"></div>
    <div class="card" style="margin-bottom:14px"><div class="card-head"><h2>🔑 Accounts &amp; dashboards</h2><label style="font-size:12px"><input type="checkbox" id="lsAll"> Show all directories</label></div>
      <p class="muted" style="font-size:12px;margin:0 0 8px">One click opens each site's owner dashboard. Save which email the account uses and whether it's verified. <b>Never save passwords here</b>: keep them in your password manager.</p>
      <div id="lsAcc"></div></div>
    <div class="card" style="overflow-x:auto"><div class="card-head"><h2>Directories × offices</h2><span style="display:flex;gap:6px"><button class="btn small" id="lsFindAll">🔎 Find all listing URLs</button><button class="btn secondary small" id="lsScan">Re-scan all offices</button></span></div>
      <p class="muted" style="font-size:12px;margin:0 0 8px">${Object.entries(COL).filter(([k]) => k !== "skip").map(([k, [col, sym]]) => `<span style="display:inline-block;width:14px;height:14px;border-radius:3px;background:${col};color:#fff;font-size:10px;text-align:center;vertical-align:middle">${sym}</span> ${esc(d.statuses[k])}`).join(" &nbsp; ")}</p>
      <table class="tbl" style="min-width:560px"><thead><tr><th>Directory</th>${d.offices.map((o) => `<th style="text-align:center;font-size:12px">${esc(o.city)}</th>`).join("")}</tr></thead><tbody>
      ${groups.map((g) => `<tr><td colspan="${d.offices.length + 1}" style="font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);padding-top:12px">${esc(g)}</td></tr>` +
        d.dirs.filter((x) => x.group === g).map((x) => `<tr><td><a href="${esc(x.add_url)}" target="_blank" rel="noopener">${esc(x.name)}</a></td>${d.offices.map((o) => `<td style="text-align:center">${chip(o.id, x.name)}</td>`).join("")}</tr>`).join("")).join("")}
      </tbody></table>
      <p class="muted" style="font-size:12px">Last scans: ${d.offices.map((o) => `${esc(o.city)} ${o.scanned ? ago(o.scanned) : "never"}`).join(" · ")}. A scan uses about 35 searches per office.</p></div>`;
  const copyKit = async (oid) => {
    try { const p = await api(`/api/local/businesses/${oid}/citation-pack`);
      copyText([p.name, [p.street, p.street2].filter(Boolean).join(", "), `${p.city}, ${p.state} ${p.zip}`, p.phone, p.website, p.email, p.category, p.hours_text ? "Hours: " + p.hours_text : "", p.description_short].filter(Boolean).join("\n"));
    } catch (e) { toast(e.message, true); } };
  view.querySelectorAll("[data-kit]").forEach((b) => (b.onclick = () => copyKit(b.dataset.kit)));
  if ($("#lsAutoT")) $("#lsAutoT").onclick = async () => {
    try { await api("/api/listings/auto", { method: "POST", body: { on: !la.on } }); toast(la.on ? "Auto-scan is off." : "Auto-scan is on. The first offices are scanned within the next few runs."); views.listings(); }
    catch (e) { toast(e.message, true); } };
  $("#lsFindAll").onclick = async () => {
    if (STATUS.dfs && !confirm(`Search now for every office? Instant searches cost up to about $1 per office (${d.offices.length} offices) in DataForSEO. The monthly auto-scan does this for much less.`)) return;
    const b = $("#lsFindAll"); b.disabled = true; let n = 0;
    try {
      for (const [i, o] of d.offices.entries()) {
        b.textContent = `Searching ${o.city} (${i + 1}/${d.offices.length})…`;
        const r = await api(`/api/listings/${o.id}/find-all`, { method: "POST" });
        n += Object.keys(r.found).length;
      }
      toast(`Found ${n} listing address${n === 1 ? "" : "es"}. The rest aren't listed yet, or need “Search” by hand.`); views.listings();
    } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "🔎 Find all listing URLs"; }
  };
  const edit = async (oid, dn) => {
    const o = d.offices.find((x) => String(x.id) === String(oid)), x = d.cells[oid][dn], dir = d.dirs.find((z) => z.name === dn);
    $("#lsEdit").innerHTML = `<div class="card" style="border:2px solid var(--accent,#1a73e8);margin-bottom:14px"><div class="card-head"><h2>${esc(dn)} · ${esc(o.city)}</h2><button class="btn secondary small" id="lsX">Close</button></div>
      <p class="muted" style="font-size:12px;margin:0 0 8px">Automatic scan: ${esc(x.scan)}</p>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px">
        <label style="font-size:12px">Status<select id="lsSt">${Object.entries(d.statuses).map(([k, v]) => `<option value="${k}"${k === x.status ? " selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
        <label style="font-size:12px">Listing address<input id="lsUrl" value="${esc(x.url || "")}" placeholder="https://…"></label>
        <label style="font-size:12px">What's wrong<input id="lsIss" value="${esc(x.issue || "")}" placeholder="e.g. wrong phone, no website link"></label></div>
      <label style="font-size:12px;display:block;margin-top:8px">Notes (login email, how it was verified, next step)<textarea id="lsNotes" rows="2" style="width:100%">${esc(x.notes || "")}</textarea></label>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px"><button class="btn small" id="lsSave">Save</button>
        ${x.url ? `<a class="btn secondary small" href="${esc(x.url)}" target="_blank" rel="noopener">Open listing ↗</a>` : `<button class="btn secondary small" id="lsFind">🔎 Find listing URL</button>`}
        ${x.search_url ? `<a class="btn secondary small" href="${esc(x.search_url)}" target="_blank" rel="noopener">Search ${esc(dn)} ↗</a>` : ""}<a class="btn secondary small" href="${esc(dir.add_url)}" target="_blank" rel="noopener">${x.url ? "Claim / edit" : "Add listing"} ↗</a>
        <a class="btn secondary small" href="${esc(dir.dash_url)}" target="_blank" rel="noopener">Open dashboard ↗</a>${d.accounts[dn] && d.accounts[dn].email ? `<span class="muted" style="font-size:12px;align-self:center">login: ${esc(d.accounts[dn].email)}${d.accounts[dn].verified ? " ✓ verified" : ""}</span>` : ""}
        <button class="btn secondary small" id="lsCopy">Copy ${esc(o.city)} details</button><button class="btn secondary small" id="lsCB2">⚡ ${esc(o.city)} fill button</button></div></div>`;
    $("#lsEdit").scrollIntoView({ behavior: "smooth", block: "start" });
    $("#lsX").onclick = () => { $("#lsEdit").innerHTML = ""; };
    const fb = $("#lsFind");
    if (fb) fb.onclick = async () => {
      fb.disabled = true; fb.textContent = "Searching…";
      try { const r = await api(`/api/listings/${oid}/find`, { method: "POST", body: { directory: dn } });
        if (r.url) { $("#lsUrl").value = r.url; toast("Found it and saved the address."); views.listings(); }
        else { fb.textContent = "Not found"; toast(`No ${dn} listing found for ${o.city}. Use “Search ${dn}” to look by hand, then paste the address.`); }
      } catch (e) { toast(e.message, true); fb.disabled = false; fb.textContent = "🔎 Find listing URL"; } };
    $("#lsCB2").onclick = () => { cbShow(oid); $("#lsCB").scrollIntoView({ behavior: "smooth", block: "start" }); };
    $("#lsCopy").onclick = () => copyKit(oid);
    $("#lsSave").onclick = async () => {
      try { await api(`/api/listings/${oid}`, { method: "POST", body: { directory: dn, status: $("#lsSt").value, url: $("#lsUrl").value.trim(), issue: $("#lsIss").value.trim(), notes: $("#lsNotes").value.trim() } });
        toast("Saved"); views.listings(); } catch (e) { toast(e.message, true); } };
  };
  const accRows = (all) => {
    const used = (dn) => d.offices.some((o) => !["todo", "skip"].includes(d.cells[o.id][dn].status)) || d.accounts[dn];
    const list = d.dirs.filter((x) => all || used(x.name));
    $("#lsAcc").innerHTML = list.length ? `<table class="tbl"><thead><tr><th>Directory</th><th>Dashboard</th><th>Login email</th><th>Verified</th><th>Notes</th><th></th></tr></thead><tbody>${list.map((x) => { const a = d.accounts[x.name] || {};
      return `<tr><td><b>${esc(x.name)}</b><div class="muted" style="font-size:11px">${d.offices.filter((o) => d.cells[o.id][x.name].status === "live").length}/${d.offices.length} offices live</div></td>
        <td><a class="btn small" href="${esc(x.dash_url)}" target="_blank" rel="noopener">Open dashboard ↗</a></td>
        <td><input data-ae="${esc(x.name)}" value="${esc(a.email || "")}" placeholder="login email" style="min-width:180px"></td>
        <td style="text-align:center"><input type="checkbox" data-av="${esc(x.name)}"${a.verified ? " checked" : ""}></td>
        <td><input data-an="${esc(x.name)}" value="${esc(a.notes || "")}" placeholder="e.g. verified by email Dec 5" style="min-width:160px"></td>
        <td><button class="btn secondary small" data-as="${esc(x.name)}">Save</button></td></tr>`; }).join("")}</tbody></table>`
      : '<p class="muted" style="font-size:13px">No accounts yet. Tick "Show all directories" to add one.</p>';
    view.querySelectorAll("[data-as]").forEach((b) => (b.onclick = async () => { const n = b.dataset.as, q = (k) => view.querySelector(`[data-${k}="${CSS.escape(n)}"]`);
      try { await api("/api/listings/account", { method: "POST", body: { directory: n, email: q("ae").value.trim(), verified: q("av").checked, notes: q("an").value.trim() } });
        d.accounts[n] = { email: q("ae").value.trim(), verified: q("av").checked, notes: q("an").value.trim() }; toast("Saved"); } catch (e) { toast(e.message, true); } }));
  };
  accRows(false);
  const cbShow = (oid) => { view.querySelectorAll("[data-cb]").forEach((b) => b.classList.toggle("secondary", b.dataset.cb !== String(oid))); citeBuilder({ id: oid }, $("#lsCB")); };
  view.querySelectorAll("[data-cb]").forEach((b) => (b.onclick = () => cbShow(b.dataset.cb)));
  if (d.offices.length) cbShow(d.offices[0].id);
  $("#lsAll").onchange = () => accRows($("#lsAll").checked);
  view.querySelectorAll("[data-o][data-d]").forEach((b) => (b.onclick = () => edit(b.dataset.o, b.dataset.d)));
  $("#lsScan").onclick = async () => {
    if (!confirm(STATUS.dfs ? `Re-scan every office now? Instant searches cost up to about $1 per office (${d.offices.length} offices) in DataForSEO. The monthly auto-scan does this for much less.` : "Re-scan every office? This takes a minute or two.")) return;
    const btn = $("#lsScan"); btn.disabled = true;
    const seq = navSeq;
    for (const o of d.offices) { btn.textContent = `Scanning ${o.city}…`; try { await api(`/api/local/businesses/${o.id}/citations?refresh=1`); } catch (e) { toast(`${o.city}: ${e.message}`, true); } }
    if (seq === navSeq) views.listings();
  };
};


// ---------- Map report: every 2 weeks, how each office moves on Google Maps for its tracked keywords ----------
views.mapreport = async () => {
  view.innerHTML = loading("Loading…");
  let r; try { r = await api("/api/mapreport"); } catch (e) { view.innerHTML = errorBox(e); return; }
  const COLORS = ["#2f6fec", "#1a9e5c", "#ff642d", "#9b51e0", "#e8a400", "#d93f3f"];
  if (!r.offices.length) { view.innerHTML = `<div class="page-head"><h1>Map report</h1></div><div class="card">No tracked keywords yet. Open an office in Local SEO → Map Rank Tracker and choose its weekly keywords.</div>`; return; }
  const weeks = [...new Set(r.offices.flatMap((o) => o.trend.map((t) => t.week)))].sort();
  const chg = (v) => v == null ? '<span class="muted">–</span>' : v > 0 ? `<b style="color:var(--good)">▲ ${v}</b>` : v < 0 ? `<b style="color:var(--bad)">▼ ${-v}</b>` : '<span class="muted">=</span>';
  view.innerHTML = `<div class="page-head"><h1>Map report</h1><p class="muted">Your Google Maps position for each office's tracked keywords, scanned every week. A new report is ready every 2 weeks (you get an alert). Lower rank is better: 1–3 is the map pack, 20+ means not found.</p></div>
    <div class="kpis section">${r.offices.map((o) => kpi(esc(o.city), o.avg ?? "–", o.avg_before != null ? `average map rank · was ${o.avg_before}` : "average map rank", o.avg != null && o.avg <= 5)).join("")}</div>
    <div class="card"><h2>Improvement over time (average rank of all tracked keywords)</h2>${weeks.length > 1 ? '<div style="height:300px"><canvas id="mrAll"></canvas></div>' : '<p class="muted">The chart starts after the second weekly scan. Until then, this shows where each office starts.</p>'}</div>
    ${r.offices.map((o, i) => `<div class="card section"><div class="card-head"><h2>${esc(o.city)}</h2><a class="link-btn" href="#/local?id=${o.id}&tab=map">Open map tracker →</a></div>
      <table class="tbl"><thead><tr><th>Keyword</th><th class="num">Rank now</th><th class="num">2 weeks ago</th><th class="num">Change</th><th class="num">Top 3</th><th class="num">At start</th></tr></thead><tbody>
      ${o.keywords.map((k) => `<tr><td>${esc(k.keyword)}</td><td class="num">${k.now != null ? `<b style="color:${rankColor(Math.round(k.now))}">${k.now}</b>` : "–"}</td><td class="num">${k.before ?? "–"}</td><td class="num">${chg(k.change)}</td><td class="num">${k.top3 != null ? k.top3 + "%" : "–"}</td><td class="num">${k.first ?? "–"}</td></tr>`).join("")}</tbody></table></div>`).join("")}`;
  if (weeks.length > 1 && window.Chart) {
    charts.push(new Chart($("#mrAll"), { type: "line", data: { labels: weeks, datasets: r.offices.map((o, i) => ({ label: o.city, data: weeks.map((w) => (o.trend.find((t) => t.week === w) || {}).avg ?? null),
      borderColor: COLORS[i % COLORS.length], backgroundColor: COLORS[i % COLORS.length], tension: .3, spanGaps: true, pointRadius: 3 })) },
      options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: average rank ${c.parsed.y}` } } },
        scales: { y: { reverse: true, min: 1, suggestedMax: 21, title: { display: true, text: "Average map rank (1 = top)" } } } } }));
  }
};
