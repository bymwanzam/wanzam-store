/* Signed-in idle timeout: a warning popup after IDLE_WARNING_SECONDS without activity, sign-out at IDLE_LOGOUT_SECONDS.
   Open tabs share one timer through localStorage, so working in one tab keeps the others signed in too.
   While the person is active, the server is told about once a minute, so a long form being typed doesn't expire.
   The server signs out on its own as well (core/middleware.py), for pages where this script can't run. */
(function () {
  var cfg = document.getElementById("idle-timeout");
  if (!cfg || !window.fetch) return;
  var d = cfg.dataset;
  var WARN = (+d.warn || 480) * 1000, OUT = (+d.logout || 600) * 1000, PING_EVERY = 60 * 1000;
  var KEY = "wz-idle-last", OUT_KEY = "wz-idle-out";
  var RING = 2 * Math.PI * 52;
  var store = (function () {
    try { localStorage.setItem("wz-idle-test", "1"); localStorage.removeItem("wz-idle-test"); return localStorage; }
    catch (e) { return null; }
  })();
  var loadedAt = Date.now(), mem = loadedAt, lastPing = loadedAt, warned = false, done = false;
  var dialog, timeEls, ring, stayBtn, returnFocus, pageTitle = document.title;

  function read(key) { return store ? +store.getItem(key) || 0 : 0; }
  function write(key, value) { if (store) try { store.setItem(key, String(value)); } catch (e) {} }
  function lastActive() { return Math.max(mem, read(KEY)); }

  function csrf() {
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);  // current even after signing in elsewhere
    return m ? decodeURIComponent(m[1]) : d.csrf;
  }
  function post(url) {
    return fetch(url, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": csrf(), Accept: "application/json" } });
  }

  function ping() {
    lastPing = Date.now();
    post(d.pingUrl).then(function (r) { if (r.status === 401) leave(true); }).catch(function () {});
  }

  function activity() {
    if (done || warned) return;  // while the warning is up, only its buttons count
    var now = Date.now();
    if (now - mem < 1000) return;
    mem = now;
    write(KEY, now);
    if (now - lastPing >= PING_EVERY) ping();
  }

  function stay() {
    mem = Date.now();
    write(KEY, mem);
    ping();
    hide();
  }

  function leave(withNext) {
    done = true;
    var url = d.loginUrl;
    if (withNext) url += (url.indexOf("?") < 0 ? "?" : "&") + "next=" + encodeURIComponent(location.pathname + location.search);
    location.href = url;
  }

  function signOut(url, withNext) {
    if (done) return;
    done = true;
    write(OUT_KEY, Date.now());  // tells the other tabs
    if (dialog) dialog.classList.add("is-leaving");
    post(url).catch(function () {}).then(function () { leave(withNext); });
  }

  function fmt(ms) {
    var s = Math.max(0, Math.ceil(ms / 1000));
    return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
  }

  function build() {
    dialog = document.createElement("div");
    dialog.className = "wz-pop-backdrop wz-idle";
    dialog.hidden = true;
    dialog.innerHTML =
      '<div class="wz-pop-card" role="alertdialog" aria-modal="true" aria-labelledby="wz-idle-title" aria-describedby="wz-idle-text">' +
        '<div class="wz-idle-ring" aria-hidden="true">' +
          '<svg viewBox="0 0 120 120"><defs><linearGradient id="wz-idle-grad" x1="0" y1="0" x2="1" y2="1">' +
          '<stop offset="0" stop-color="#ec407a"/><stop offset="1" stop-color="#ff9800"/></linearGradient></defs>' +
          '<circle class="wz-idle-track" cx="60" cy="60" r="52"/><circle class="wz-idle-bar" cx="60" cy="60" r="52"/></svg>' +
          '<span class="wz-idle-clock" data-time></span>' +
        '</div>' +
        '<h2 id="wz-idle-title">Are you still there?</h2>' +
        '<p id="wz-idle-text">You haven\'t done anything for a while. To keep your account safe, ' +
          'we\'ll sign you out in <strong data-time></strong>.</p>' +
        '<div class="wz-pop-actions">' +
          '<button type="button" class="wz-pop-btn wz-pop-btn-ghost" data-act="out">Sign out now</button>' +
          '<button type="button" class="wz-pop-btn wz-pop-btn-brand" data-act="stay">Stay signed in</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(dialog);
    timeEls = dialog.querySelectorAll("[data-time]");
    ring = dialog.querySelector(".wz-idle-bar");
    ring.style.strokeDasharray = RING;
    stayBtn = dialog.querySelector('[data-act="stay"]');
    stayBtn.addEventListener("click", stay);
    dialog.querySelector('[data-act="out"]').addEventListener("click", function () { signOut(d.signoutUrl, false); });
    dialog.addEventListener("keydown", function (e) {
      if (e.key === "Escape") { e.preventDefault(); stay(); }
      if (e.key === "Tab") {  // keep focus on the two buttons
        var buttons = dialog.querySelectorAll("button"), first = buttons[0], last = buttons[buttons.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
  }

  function show() {
    if (!dialog) build();
    warned = true;
    returnFocus = document.activeElement;
    dialog.hidden = false;
    document.documentElement.classList.add("wz-pop-open");
    requestAnimationFrame(function () { dialog.classList.add("is-open"); });
    stayBtn.focus();
  }

  function hide() {
    warned = false;
    document.title = pageTitle;
    if (!dialog) return;
    dialog.classList.remove("is-open");
    dialog.hidden = true;
    document.documentElement.classList.remove("wz-pop-open");
    if (returnFocus && returnFocus.focus) returnFocus.focus();
  }

  function update(left) {
    var text = fmt(left);
    for (var i = 0; i < timeEls.length; i++) timeEls[i].textContent = text;
    ring.style.strokeDashoffset = RING * (1 - Math.max(0, left) / (OUT - WARN));
    dialog.classList.toggle("is-urgent", left <= 30 * 1000);
    document.title = "(" + text + ") Still there? · " + pageTitle;
  }

  function tick() {
    if (done) return;
    if (read(OUT_KEY) > loadedAt) return leave(true);  // signed out in another tab
    var idle = Date.now() - lastActive();
    if (idle >= OUT) return signOut(d.logoutUrl, true);
    if (idle >= WARN) { if (!warned) show(); update(OUT - idle); }
    else if (warned) hide();  // activity in another tab
  }

  write(KEY, mem);  // opening a page counts as activity
  ["mousedown", "mousemove", "keydown", "wheel", "touchstart", "scroll", "input"].forEach(function (type) {
    document.addEventListener(type, activity, { capture: true, passive: true });
  });
  document.addEventListener("visibilitychange", tick);
  window.addEventListener("focus", tick);
  window.addEventListener("pageshow", tick);
  if (store) window.addEventListener("storage", function (e) { if (e.key === KEY || e.key === OUT_KEY) tick(); });
  setInterval(tick, 1000);
})();
