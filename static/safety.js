// ===== Safety: two-step sign-in (Settings), unsaved text, and "Loading…" that never ends =====

// ---------- Settings: two-step sign-in ----------
const _settingsViewSafety = views.settings;
views.settings = async (p) => {
  await _settingsViewSafety(p);
  const anchor = $("#af") && $("#af").closest(".grid");
  if (!anchor || $("#twoStep")) return;
  const card = document.createElement("div");
  card.className = "card section";
  card.id = "twoStep";
  anchor.after(card);
  const head = (on) => `<div class="card-head"><h2>🔐 Two-step sign-in ${on ? '<span class="chip transactional">On</span>' : ""}</h2></div>`;
  const fail = (err) => { const b = card.querySelector(".ts-err"); if (b) { b.textContent = err.message; b.classList.remove("hidden"); } else toast(err.message, true); };
  const errBox = `<div class="error-box hidden ts-err" style="margin:0"></div>`;
  const showCodes = (codes) => {
    card.innerHTML = `${head(true)}<div class="ok-box">Two-step sign-in is on.</div>
      <p style="margin:12px 0 6px"><b>Save these backup codes now.</b> Each one works once, when you don't have your phone. You will not see them again.</p>
      <pre id="tsCodes" style="font-size:15px;line-height:1.7;background:#f6f7fb;border:1px solid var(--line,#e5e7eb);border-radius:8px;padding:10px 14px;margin:0 0 10px;columns:2;max-width:340px">${codes.map(esc).join("\n")}</pre>
      <div style="display:flex;gap:8px"><button type="button" class="btn secondary" id="tsCopy">Copy</button><button type="button" class="btn" id="tsDone">I saved them</button></div>`;
    $("#tsCopy").onclick = () => copyText(codes.join("\n"));
    $("#tsDone").onclick = draw;
  };
  const draw = async () => {
    let s;
    try { s = await api("/api/account/two-step"); } catch (e) { card.innerHTML = head(false) + errorBox(e); return; }
    STATUS.user.two_step = s.on;
    if (!s.on) {
      card.innerHTML = `${head(false)}<p class="muted" style="margin-top:0">Add a second step when you log in: your password, then a 6-digit code from an app on your phone. Someone who learns your password still can't get in.</p>
        <form id="tsStart" class="form-grid"><label>Your password<input type="password" id="tsPw" autocomplete="current-password" required></label>
          ${errBox}<div><button class="btn">Turn on</button></div></form>`;
      $("#tsStart").onsubmit = async (e) => {
        e.preventDefault();
        try { setup(await api("/api/account/two-step/start", { method: "POST", body: { password: $("#tsPw").value } })); } catch (err) { fail(err); }
      };
      return;
    }
    card.innerHTML = `${head(true)}<p class="muted" style="margin-top:0">You log in with your password and a code from your phone. Backup codes left: <b>${s.backup_left}</b>${s.backup_left < 3 ? " — make new ones soon." : "."}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="btn secondary" id="tsNew">New backup codes</button><button type="button" class="btn danger" id="tsOff">Turn off</button></div>
      <div id="tsAsk"></div>`;
    const ask = (title, btn, url, after) => {
      $("#tsAsk").innerHTML = `<form id="tsForm" class="form-grid" style="margin-top:14px"><b>${title}</b>
        <label>Your password<input type="password" id="tsPw" autocomplete="current-password" required></label>
        <label>Code from your app (or a backup code)<input type="text" id="tsCode" autocomplete="one-time-code" maxlength="20" required></label>
        ${errBox}<div><button class="btn">${btn}</button></div></form>`;
      $("#tsPw").focus();
      $("#tsForm").onsubmit = async (e) => {
        e.preventDefault();
        try { after(await api(url, { method: "POST", body: { password: $("#tsPw").value, code: $("#tsCode").value.trim() } })); } catch (err) { fail(err); }
      };
    };
    $("#tsNew").onclick = () => ask("Make new backup codes. The old ones stop working.", "Make new codes", "/api/account/two-step/backup-codes", (r) => showCodes(r.backup_codes));
    $("#tsOff").onclick = () => ask("Turn off two-step sign-in.", "Turn off", "/api/account/two-step/off", () => { toast("Two-step sign-in is off."); draw(); });
  };
  const setup = (r) => {
    let qr = "";
    if (window.qrcode) { const q = qrcode(0, "M"); q.addData(r.uri); q.make(); qr = q.createImgTag(4, 10); }
    card.innerHTML = `${head(false)}<ol style="padding-left:18px;margin:0 0 10px"><li>On your phone, open an authenticator app (Google Authenticator, Microsoft Authenticator, Authy…).</li>
        <li>Scan this picture with the app. Can't scan? Type this key into the app: <code style="user-select:all">${esc(r.secret.replace(/(.{4})/g, "$1 ").trim())}</code></li>
        <li>Type the 6-digit code the app shows.</li></ol>
      <div style="margin:0 0 12px">${qr}</div>
      <form id="tsConfirm" class="form-grid"><label>6-digit code<input type="text" id="tsCode" inputmode="numeric" autocomplete="one-time-code" maxlength="10" required></label>
        ${errBox}<div style="display:flex;gap:8px"><button class="btn">Confirm</button><button type="button" class="btn secondary" id="tsCancel">Cancel</button></div></form>`;
    $("#tsCode").focus();
    $("#tsCancel").onclick = async () => { try { await api("/api/account/two-step/off", { method: "POST", body: {} }); } catch {} draw(); };
    $("#tsConfirm").onsubmit = async (e) => {
      e.preventDefault();
      try { showCodes((await api("/api/account/two-step/confirm", { method: "POST", body: { code: $("#tsCode").value.trim() } })).backup_codes); } catch (err) { fail(err); }
    };
  };
  await draw();
};

// ---------- Unsaved text ----------
// Text typed into a big text box is remembered until it is sent. Leaving the page (or closing the tab) with
// text that was never sent asks first. Pages that save by themselves (they set leaveHook) are left alone.
(() => {
  const typed = new Map();  // box -> the text it had before you started typing
  const text = (el) => (el.isContentEditable ? el.innerText : el.value) || "";
  const isBox = (el) => el && el.nodeType === 1 && (el.tagName === "TEXTAREA" || el.isContentEditable) && view.contains(el);
  const boxOf = (el) => { while (el && el !== view && !(el.tagName === "TEXTAREA" || el.contentEditable === "true")) el = el.parentElement; return isBox(el) ? el : null; };
  const unsaved = () => {
    if (leaveHook) return false;
    for (const [el, was] of typed) {
      if (!el.isConnected) { typed.delete(el); continue; }
      const now = text(el).trim();
      if (now !== was.trim() && now.length >= 10) return true;
    }
    return false;
  };
  view.addEventListener("focusin", (e) => { const b = boxOf(e.target); if (b && !typed.has(b)) typed.set(b, text(b)); });
  view.addEventListener("input", (e) => { const b = boxOf(e.target); if (b && !typed.has(b)) typed.set(b, ""); });
  // Pressing a button (or Enter) in the same form or card as a box means its text is being used: Save, Send,
  // Search… From then on only newer typing counts. A save that works clears the boxes around it as well.
  let act = null;
  const scopeOf = (el) => (el && el.isConnected ? el.closest("form") || el.closest(".card") || view : view);
  const used = (scope) => { for (const el of [...typed.keys()]) { if (!el.isConnected) typed.delete(el); else if (scope.contains(el)) typed.set(el, text(el)); } };
  view.addEventListener("click", (e) => { if (e.target.closest("button, .btn, input[type=submit]")) { act = e.target; used(scopeOf(act)); } }, true);
  view.addEventListener("submit", (e) => { act = e.target; used(scopeOf(act)); }, true);
  document.addEventListener("rs:saved", () => used(scopeOf(act)));
  const ASK = "You typed text on this page that was not saved. Leave anyway?";
  window.addEventListener("beforeunload", (e) => { if (unsaved()) { e.preventDefault(); e.returnValue = ""; } });
  // Runs before the app's own page-change handler (that one is added later, after log in).
  window.addEventListener("hashchange", (e) => {
    if (!STATUS || !unsaved() || confirm(ASK)) { typed.clear(); return; }
    e.stopImmediatePropagation();  // stay: the page is not redrawn, and the address goes back to this page
    if (e.oldURL && e.oldURL !== location.href) history.replaceState(null, "", e.oldURL);
  });
})();

// ---------- "Loading…" that never ends ----------
// A request failed and nothing on the page handled it: once no request is on its way any more, a
// "Loading…" that is still showing will never finish. Say so, with a way to try again.
window.addEventListener("unhandledrejection", (e) => {
  const m = e.reason?.message || "";
  if (m === "__stale__" || m === "Please log in") return;
  const seq = navSeq, stuck = [...view.querySelectorAll(".loading")];
  if (!stuck.length) return;
  const check = (n) => setTimeout(() => {
    if (seq !== navSeq) return;
    if (apiBusy > 0 && n < 120) return check(n + 1);
    stuck.filter((el) => el.isConnected && el.classList.contains("loading")).forEach((el) => {
      el.className = "error-box";
      el.innerHTML = `This didn't load. <button type="button" class="link-btn" data-reload-view>Try again</button>`;
    });
  }, 500);
  check(0);
});
document.addEventListener("click", (e) => { if (e.target.closest && e.target.closest("[data-reload-view]")) route(); });
