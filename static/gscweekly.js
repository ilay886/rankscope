/* Weekly Search Console report: every Monday, all your Search Console sites, this week vs. last (app/gscweekly.py). */
const gwDay = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric" });

views.gscweekly = async (p) => {
  view.innerHTML = loading("Opening your weekly reports…");
  const r = await api("/api/gsc-weekly");
  const open = r.items.find((x) => x.id === Number(p.id)) || r.items[0];
  view.innerHTML = `<div class="sr-top"><h1>Weekly Search Console report</h1><p class="sub">Every Monday: clicks, impressions, CTR and position for every site in your Search Console, compared with the week before, plus the searches and pages that gained or lost the most. Emailed to you when email is set up (Settings → Email).</p></div>
    <div class="filters sr-bar">
      ${r.items.length ? `<select id="gwPick" aria-label="Choose a week">${r.items.map((x) => `<option value="${x.id}" ${x === open ? "selected" : ""}>${esc(x.title)}</option>`).join("")}</select>` : ""}
      <button class="btn ${r.items.length ? "secondary" : ""} small" id="gwNew" ${r.running || !r.connected ? "disabled" : ""}>${r.running ? "Making the report…" : "Make it now"}</button>
      ${open ? `<button class="btn secondary small" id="gwPdf">Save as PDF</button><button class="link-btn" id="gwDel">Delete</button>` : ""}
      <label class="sr-auto"><input type="checkbox" id="gwAuto" ${r.on ? "checked" : ""}> Every Monday</label>
      <span class="muted" style="font-size:12px">${r.on && r.connected ? `Next: ${gwDay(r.next)}` : ""}</span></div>
    ${!r.connected ? `<div class="error-box">Connect Search Console first: <a href="#/settings">Settings → Google</a>.</div>` : ""}
    ${r.error ? `<div class="error-box">The last report couldn't be made: ${esc(r.error)}</div>` : ""}<div id="gwDoc"></div>`;
  $("#gwNew").onclick = async () => {
    const b = $("#gwNew"); b.disabled = true; b.textContent = "Making the report…";
    try { await api("/api/gsc-weekly/run", { method: "POST" }); toast("Making the report. This takes about a minute."); gwWait(open?.id); }
    catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "Make it now"; }
  };
  $("#gwAuto").onchange = async (e) => {
    try { await api("/api/gsc-weekly/auto", { method: "POST", body: { on: e.target.checked } }); toast(e.target.checked ? "You'll get this report every Monday." : "Weekly reports are off."); }
    catch (er) { toast(er.message, true); e.target.checked = !e.target.checked; }
  };
  if (r.running) gwWait(open?.id);
  if (!open) {
    $("#gwDoc").innerHTML = `<div class="card empty">No reports yet. ${r.connected ? "Press <b>Make it now</b>, or wait for Monday." : ""}</div>`;
    return;
  }
  $("#gwPick").onchange = (e) => { location.hash = `#/gscweekly?id=${e.target.value}`; };
  $("#gwDel").onclick = async () => {
    if (!confirm("Delete this weekly report?")) return;
    try { await api(`/api/gsc-weekly/${open.id}`, { method: "DELETE" }); if (p.id) location.hash = "#/gscweekly"; else views.gscweekly({}); } catch (e) { toast(e.message, true); }
  };
  const seq = navSeq, box = $("#gwDoc");
  box.innerHTML = loading("Opening the report…");
  let d;
  try { d = await api(`/api/gsc-weekly/${open.id}`); } catch (e) { if (seq === navSeq) box.innerHTML = errorBox(e); return; }
  if (seq !== navSeq) return;
  // the report is a self-contained styled page (same as the email): show it in a frame with no scripts
  const f = document.createElement("iframe");
  f.setAttribute("sandbox", "allow-same-origin allow-modals");  // no scripts; modals only so "Save as PDF" can print it
  f.className = "card"; f.title = "Weekly Search Console report";
  f.style.cssText = "width:100%;border:0;background:#fff;min-height:400px";
  f.srcdoc = `<!doctype html><meta charset="utf-8"><body style="margin:16px">${d.html}</body>`;
  f.onload = () => { try { f.style.height = f.contentDocument.documentElement.scrollHeight + 20 + "px"; } catch { /* sized by min-height */ } };
  box.innerHTML = ""; box.appendChild(f);
  $("#gwPdf").onclick = () => { try { f.contentWindow.print(); } catch { window.print(); } };
};

function gwWait(had) {
  const seq = navSeq;
  const tick = async () => {
    if (seq !== navSeq) return;
    try {
      const r = await api("/api/gsc-weekly");
      if (r.running) return void setTimeout(tick, 4000);
      const b = $("#gwNew");
      if (r.error || !r.items.length || r.items[0].id === had) {
        if (r.error) toast(r.error, true);
        if (b) { b.disabled = false; b.textContent = "Make it now"; }
        return;
      }
      toast("Your weekly report is ready.");
      location.hash = `#/gscweekly?id=${r.items[0].id}`;
    } catch (e) { if (e.message !== "__stale__") setTimeout(tick, 8000); }
  };
  setTimeout(tick, 3000);
}
