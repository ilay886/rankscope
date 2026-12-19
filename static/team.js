// ===== Settings: Team (invite people, roles) + backup =====
const _settingsViewTeam = views.settings;
views.settings = async (p) => {
  await _settingsViewTeam(p);
  const u = STATUS.user;
  const card = document.createElement("div");
  card.className = "card section";
  card.id = "teamSettings";
  view.insertBefore(card, view.children[2] || null);
  if (!u.is_admin) {
    card.innerHTML = `<h2>👥 Team</h2><p class="muted" style="margin:0">You're a <b>team member</b>: you see and work on all the team's projects. Connecting Google, your website, API keys and adding people is done by the account owner.</p>`;
    return;
  }
  const draw = async () => {
    let r;
    try { r = await api("/api/users"); } catch (e) { card.innerHTML = errorBox(e); return; }
    card.innerHTML = `<div class="card-head"><h2>👥 Team</h2><span class="muted" style="font-size:12px">Everyone here sees the same projects</span></div>
      <div id="tmList">${r.items.map((m) => `<div class="list-row"><span class="avatar" style="width:30px;height:30px;font-size:13px">${esc((m.name || m.email)[0].toUpperCase())}</span>
        <div class="grow"><b>${esc(m.name || m.email)}</b> <span class="chip ${m.role === "owner" ? "transactional" : ""}">${m.role === "owner" ? "Owner" : "Member"}</span>
          <div class="muted" style="font-size:12px">${esc(m.email)} · ${m.last_login ? "last login " + ago(m.last_login) : "hasn't logged in yet"}</div></div>
        ${m.role === "member" ? `${m.two_step ? `<button class="btn secondary small" data-2s="${m.id}" data-n="${esc(m.name || m.email)}" title="For someone who lost their phone">Turn off two-step</button>` : ""}<button class="btn secondary small" data-pw="${m.id}">Set password</button><button class="btn danger small" data-rm="${m.id}" data-n="${esc(m.name || m.email)}">Remove</button>` : ""}</div>`).join("")}</div>
      <form id="tmInv" class="form-grid" style="max-width:none;margin-top:14px;grid-template-columns:1fr auto;align-items:end">
        <label>Invite someone (their email, optional)<input type="email" id="tmEmail" placeholder="name@example.com"></label>
        <div><button class="btn">Create invite link</button></div></form>
      <div id="tmLink"></div>
      ${r.invites.length ? `<p class="muted" style="font-size:12px;margin:10px 0 0">${r.invites.length} invite link${r.invites.length > 1 ? "s" : ""} not used yet${r.invites.some((i) => i.email) ? " (" + r.invites.filter((i) => i.email).map((i) => esc(i.email)).join(", ") + ")" : ""}. <a href="#" id="tmClear">Cancel them</a></p>` : ""}
      <p class="muted" style="font-size:12px;margin:12px 0 0"><b>Members</b> can use every tool and project. Only you (the <b>owner</b>) can connect Google and websites, change API keys and email, delete projects, and manage the team.</p>`;
    card.querySelector("#tmInv").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const x = await api("/api/invites", { method: "POST", body: { email: $("#tmEmail").value } });
        $("#tmLink").innerHTML = `<div class="ok-box" style="margin-top:10px">Send this link to them (text, WhatsApp or email). It works once and expires in ${x.days} days.
          <div class="copy-field" style="margin-top:8px"><input type="text" readonly value="${esc(x.url)}"><button type="button" class="btn secondary small" id="tmCopy">Copy</button></div></div>`;
        $("#tmCopy").onclick = () => copyText(x.url);
      } catch (err) { toast(err.message, true); }
    };
    if (card.querySelector("#tmClear")) card.querySelector("#tmClear").onclick = async (e) => { e.preventDefault(); await api("/api/invites", { method: "DELETE" }); draw(); };
    card.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = async () => {
      if (!confirm(`Remove ${b.dataset.n} from your team? They'll be logged out right away.`)) return;
      try { await api(`/api/users/${b.dataset.rm}`, { method: "DELETE" }); draw(); } catch (err) { toast(err.message, true); }
    }));
    card.querySelectorAll("[data-2s]").forEach((b) => (b.onclick = async () => {
      if (!confirm(`Turn off two-step sign-in for ${b.dataset.n}? They will log in with only their password until they turn it on again.`)) return;
      try { await api(`/api/users/${b.dataset["2s"]}/two-step/off`, { method: "POST" }); toast("Two-step sign-in is off for them."); draw(); } catch (err) { toast(err.message, true); }
    }));
    card.querySelectorAll("[data-pw]").forEach((b) => (b.onclick = async () => {
      const pw = prompt("New password for this person (8+ characters). Tell it to them; they can change it in Settings.");
      if (!pw) return;
      try { await api(`/api/users/${b.dataset.pw}/password`, { method: "POST", body: { password: pw } }); toast("Password changed."); } catch (err) { toast(err.message, true); }
    }));
  };
  await draw();

  const bk = document.createElement("div");
  bk.className = "card section";
  bk.innerHTML = `<h2>💾 Backup</h2><p class="muted" style="margin-top:0">One file with everything: projects, history, settings and logins. Use it to move RankScope to a server or another computer, or just keep a copy.</p>
    <a class="btn secondary" href="/api/admin/backup" download>Download backup</a>
    <p class="muted" style="font-size:12px;margin:14px 0 6px"><b>Secret key.</b> Your saved passwords and API keys are encrypted with this key, which isn't in the backup file.
      When you restore the backup on a server or another computer, paste this key too. Keep it private and store it apart from the backup.</p>
    <div class="copy-field"><input type="password" id="bkKey" readonly value="" placeholder="••••••••••••••••"><button type="button" class="btn secondary small" id="bkShow">Show</button><button type="button" class="btn secondary small" id="bkCopy">Copy</button></div>`;
  bk.insertAdjacentHTML("beforeend", `<div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--line, #e5e7eb)">
      <b>Restore a backup</b><p class="muted" style="font-size:12px;margin:4px 0 8px">Replaces <b>everything</b> here (projects, settings and logins) with the backup.
      Afterwards, log in with the email and password from the backup.</p>
      <div class="form-grid" style="max-width:none;grid-template-columns:1fr 1fr auto;align-items:end">
        <label>Backup file<input type="file" id="rbFile" accept=".db"></label>
        <label>Its secret key<input type="password" id="rbKey" placeholder="Secret key from the other RankScope" autocomplete="off"></label>
        <div><button type="button" class="btn danger" id="rbBtn">Restore</button></div></div></div>`);
  card.after(bk);
  $("#rbBtn").onclick = async () => {
    const f = $("#rbFile").files[0];
    if (!f) return toast("Choose the backup file first.", true);
    if (!confirm("Replace everything in this RankScope with the backup? You'll be logged out.")) return;
    $("#rbBtn").disabled = true; $("#rbBtn").textContent = "Restoring…";
    try {
      const r = await fetch("/api/admin/restore", { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream", "X-Secret-Key": $("#rbKey").value.trim() } });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `Restore failed (${r.status})`);
      alert("Restored. Log in with the email and password from your backup.");
      location.href = "/";
    } catch (err) { toast(err.message, true); $("#rbBtn").disabled = false; $("#rbBtn").textContent = "Restore"; }
  };
  const loadKey = async () => {
    if (!$("#bkKey").value) $("#bkKey").value = (await api("/api/admin/secret-key")).key;
    return $("#bkKey").value;
  };
  $("#bkShow").onclick = async () => {
    try { await loadKey(); const k = $("#bkKey"); k.type = k.type === "password" ? "text" : "password"; $("#bkShow").textContent = k.type === "password" ? "Show" : "Hide"; }
    catch (err) { toast(err.message, true); }
  };
  $("#bkCopy").onclick = async () => { try { copyText(await loadKey()); } catch (err) { toast(err.message, true); } };
};
