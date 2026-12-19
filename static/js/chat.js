// Website chat window: send messages, and check for the team's replies.
(function () {
  var root = document.getElementById("wc");
  if (!root) return;
  root.hidden = false;
  var panel = document.getElementById("wc-panel"), body = document.getElementById("wc-body"),
      form = document.getElementById("wc-form"), intro = document.getElementById("wc-intro"),
      error = document.getElementById("wc-error"), badge = document.getElementById("wc-badge"),
      launch = root.querySelector(".wc-launch"), text = form.querySelector("textarea");
  var started = root.dataset.started === "1", last = 0, timer = null, busy = false;
  var OPEN_EVERY = 4000, CLOSED_EVERY = 30000;

  function isOpen() { return !panel.hidden; }

  function time(iso) {
    var d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function add(m) {
    if (m.id <= last) return;
    last = m.id;
    var div = document.createElement("div");
    div.className = "wc-msg " + (m.staff ? "staff" : "me");
    var p = document.createElement("p");
    p.textContent = m.body;
    var meta = document.createElement("small");
    meta.textContent = (m.staff ? m.who + " · " : "") + time(m.at);
    div.appendChild(p);
    div.appendChild(meta);
    body.appendChild(div);
    body.scrollTop = body.scrollHeight;
  }

  function schedule() {
    clearTimeout(timer);
    if (!started) return;
    timer = setTimeout(poll, isOpen() ? OPEN_EVERY : CLOSED_EVERY);
  }

  function poll() {
    if (document.hidden) { schedule(); return; }
    fetch(root.dataset.messages + "?after=" + last + (isOpen() ? "&open=1" : ""), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        data.messages.forEach(add);
        badge.hidden = !data.unread;
        badge.textContent = data.unread || "";
      })
      .catch(function () {})
      .then(schedule);
  }

  function toggle() {
    var open = panel.hidden;
    panel.hidden = !open;
    root.classList.toggle("is-open", open);
    launch.setAttribute("aria-expanded", open);
    if (open) {
      badge.hidden = true;
      text.focus();
      if (started) poll();
    } else {
      schedule();
    }
  }

  root.querySelectorAll("[data-wc-toggle]").forEach(function (b) { b.addEventListener("click", toggle); });
  // Links like "Live chat" in the Help menu open the window instead of the contact page.
  document.addEventListener("click", function (e) {
    var link = e.target.closest && e.target.closest("[data-open-chat]");
    if (!link) return;
    e.preventDefault();
    if (panel.hidden) toggle();
  });

  text.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit ? form.requestSubmit() : form.dispatchEvent(new Event("submit")); }
  });
  text.addEventListener("input", function () {
    text.style.height = "auto";
    text.style.height = Math.min(text.scrollHeight, 120) + "px";
  });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (busy || !text.value.trim()) return;
    if (!intro.hidden && !form.elements.name.value.trim()) {
      error.textContent = "Please tell us your name.";
      error.hidden = false;
      form.elements.name.focus();
      return;
    }
    busy = true;
    error.hidden = true;
    var data = new FormData(form);
    data.append("page", location.pathname);
    fetch(root.dataset.send, { method: "POST", body: data, credentials: "same-origin",
                               headers: { "X-CSRFToken": form.elements.csrfmiddlewaretoken.value } })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (res) {
        if (!res.ok) { error.textContent = res.j.error || "Couldn't send. Please try again."; error.hidden = false; return; }
        add(res.j.message);
        text.value = "";
        text.style.height = "auto";
        intro.hidden = true;
        if (!started) { started = true; }
        schedule();
      })
      .catch(function () { error.textContent = "No connection. Please try again."; error.hidden = false; })
      .then(function () { busy = false; });
  });

  if (started) poll();
})();
