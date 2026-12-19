/* Weekly ranking alerts: one notice and one email per site with the keywords that moved. */
const RA_GROUPS = [["down", "Went down"], ["lost", "No longer in the results"], ["up", "Went up"], ["new", "New in the results"]];
const RA_TAGS = { in_top3: "now in the top 3", in_top10: "now in the top 10", out_top3: "left the top 3", out_top10: "left the top 10" };
const raPos = (v) => (v == null ? "not in the results" : "#" + v);

// One list of changes, grouped. Used here and on the Wins and losses page.
function raChanges(items, empty = "No changes.") {
  if (!items.length) return `<p class="muted" style="margin:6px 0">${esc(empty)}</p>`;
  return RA_GROUPS.map(([g, label]) => {
    const rows = items.filter((i) => i.group === g);
    if (!rows.length) return "";
    return `<div class="ra-group"><b class="${g === "up" || g === "new" ? "up" : "down"}">${label} (${rows.length})</b>${rows.map((i) => `<div class="ra-row"><span class="ra-kw">${esc(i.keyword)}</span>
      <span class="ra-move">${raPos(i.was)} → <b>${raPos(i.now)}</b>${i.change ? ` <span class="${i.change > 0 ? "up" : "down"}">${i.change > 0 ? "▲" : "▼"}${Math.abs(i.change)}</span>` : ""}</span>
      ${i.tags.map((t) => `<span class="chip ${t.startsWith("in_") ? "transactional" : "error"}" style="text-transform:none">${RA_TAGS[t]}</span>`).join("")}</div>`).join("")}</div>`;
  }).join("");
}
const raCount = (c) => [c.up ? `${c.up} up` : "", c.down ? `${c.down} down` : "", c.new ? `${c.new} new` : "", c.lost ? `${c.lost} lost` : ""].filter(Boolean).join(", ") || "no changes";

views.rankalerts = async (p) => {
  view.innerHTML = `<h1>Weekly ranking alerts</h1><p class="sub">Once a week, after your rankings are checked, RankScope sends one message per site: which keywords went up or down, which got into or fell out of the top 3 and top 10, and which are new or lost. Each change is sent once.</p><div id="out">${loading()}</div>`;
  let r;
  try { r = await api("/api/rank-alerts"); } catch (e) { $("#out").innerHTML = errorBox(e); return; }
  if (!r.items.length) { $("#out").innerHTML = toolNoProjects("its ranking changes show up here every week."); return; }
  const mail = !r.email_ready ? `<div class="card section ra-note">Email is not set up, so you only get the notice under the bell 🔔. <a href="#/settings">Set up email in Settings</a> to also get it by email.</div>`
    : !r.email_alerts ? `<div class="card section ra-note">Alert emails are turned off for your account, so you only get the notice under the bell 🔔. <a href="#/settings">Turn them on in Settings</a>.</div>` : "";
  $("#out").innerHTML = mail + r.items.map((x) => `<div class="card section ra-card" data-id="${x.id}" id="ra${x.id}">
      <div class="card-head"><h2>${esc(x.name)} <span class="muted" style="font-weight:400;font-size:13px">${esc(x.domain)}</span></h2>
        <label class="ra-switch"><input type="checkbox" data-on ${x.enabled ? "checked" : ""}><span>Send weekly changes</span></label></div>
      <div class="ra-opts">
        <label>Tell me when a keyword moves by at least <select data-th>${[1, 2, 3, 5, 10, 20].concat([1, 2, 3, 5, 10, 20].includes(x.threshold) ? [] : [x.threshold]).sort((a, b) => a - b).map((n) => `<option value="${n}" ${n === x.threshold ? "selected" : ""}>${n} place${n > 1 ? "s" : ""}</option>`).join("")}</select></label>
        <label class="ra-switch"><input type="checkbox" data-mail ${x.email ? "checked" : ""}><span>Also by email</span></label></div>
      <p class="muted ra-state">${x.keywords ? `${x.keywords} keywords followed. Last ranking check: ${ago(x.last_checked)}.` : "No keywords followed yet. Add some in the project, and changes show up here."}
        ${x.enabled ? (x.last_run ? " Next message: after the next weekly ranking check, if something moved." :(x.keywords ? " The first run only saves where each keyword stands. Changes are sent from the check after that." : "")) : " Turned off: you get the older instant drop alerts instead."}</p>
      <div class="ra-last">${x.last ? `<b>Last message, ${new Date(x.last.ts * 1000).toLocaleDateString()}: ${raCount(x.last.counts)}</b>${raChanges(x.last.items)}` : `<span class="muted">No message sent yet.</span>`}</div>
      <div class="task-actions"><button class="btn secondary small" data-prev>See changes since the last message</button><button class="btn secondary small" data-send>Send now</button><a class="btn secondary small" href="#/project?id=${x.id}&tab=rankings">Open rankings</a></div>
      <div class="ra-prev"></div></div>`).join("");
  view.querySelectorAll(".ra-card").forEach((card) => {
    const id = card.dataset.id;
    const save = async (body, el) => {
      el.disabled = true;
      try { await api(`/api/rank-alerts/${id}`, { method: "POST", body }); toast("Saved."); }
      catch (e) { toast(e.message, true); if (el.type === "checkbox") el.checked = !el.checked; }
      el.disabled = false;
    };
    card.querySelector("[data-on]").onchange = (e) => save({ enabled: e.target.checked }, e.target);
    card.querySelector("[data-mail]").onchange = (e) => save({ email: e.target.checked }, e.target);
    card.querySelector("[data-th]").onchange = (e) => save({ threshold: Number(e.target.value) }, e.target);
    const box = card.querySelector(".ra-prev");
    card.querySelector("[data-prev]").onclick = async () => {
      box.innerHTML = loading("Looking at the newest check…");
      try {
        const v = await api(`/api/rank-alerts/${id}/preview`);
        box.innerHTML = `<div class="ra-box"><b>Waiting for the next message</b>${raChanges(v.items, !v.keywords ? "No keyword has been checked yet." : !v.started ? "The starting positions are not saved yet. That happens on the first run." : `Nothing moved by ${v.threshold} places or more since the last message.`)}</div>`;
      } catch (e) { box.innerHTML = errorBox(e); }
    };
    card.querySelector("[data-send]").onclick = async (e) => {
      const b = e.target;
      if (!confirm("Send the changes since the last message now? They will not be sent again in the weekly message.")) return;
      b.disabled = true; b.textContent = "Sending…";
      try {
        const v = await api(`/api/rank-alerts/${id}/send-now`, { method: "POST" });
        toast(v.status === "sent" ? `Sent: ${v.count} change${v.count === 1 ? "" : "s"}. Look under the bell.` : v.status === "started" ? "Starting positions saved. Changes are sent from the next check." : v.status === "no_data" ? "No keyword has been checked yet." : "Nothing new to send.");
        if (v.status === "sent") return views.rankalerts({ pid: id });
      } catch (err) { toast(err.message, true); }
      b.disabled = false; b.textContent = "Send now";
    };
  });
  if (p.pid && $("#ra" + p.pid)) $("#ra" + p.pid).scrollIntoView({ block: "start" });
};
