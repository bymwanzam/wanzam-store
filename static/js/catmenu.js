// Category menu: drop-down panels on the category bar (mouse and keyboard), scroll arrows, and the phone menu.
(function () {
  var nav = document.querySelector("[data-catnav]");
  if (nav) {
    var track = nav.querySelector("[data-track]");
    var prev = nav.querySelector(".catnav-arrow.prev");
    var next = nav.querySelector(".catnav-arrow.next");
    var openLink = null, openTimer = null, closeTimer = null;
    var canHover = window.matchMedia("(hover: hover) and (pointer: fine)");

    function panelFor(link) { return link && document.getElementById(link.getAttribute("aria-controls")); }

    function show(link) {
      if (link === openLink) return;
      hide();
      var panel = panelFor(link);
      if (!panel) return;
      panel.hidden = false;
      link.setAttribute("aria-expanded", "true");
      link.classList.add("open");
      openLink = link;
    }

    function hide() {
      if (!openLink) return;
      var panel = panelFor(openLink);
      if (panel) panel.hidden = true;
      openLink.setAttribute("aria-expanded", "false");
      openLink.classList.remove("open");
      openLink = null;
    }

    function later(fn, ms) { clearTimeout(openTimer); clearTimeout(closeTimer); return setTimeout(fn, ms); }

    nav.querySelectorAll("[data-mega]").forEach(function (link) {
      // A short pause before opening, so sweeping the mouse across the bar doesn't flash every panel.
      link.addEventListener("mouseenter", function () {
        if (!canHover.matches) return;
        openTimer = later(function () { show(link); }, openLink ? 60 : 160);
      });
      link.addEventListener("focus", function () { if (canHover.matches) show(link); });
    });
    nav.querySelectorAll(".catnav-track > a:not([aria-controls])").forEach(function (link) {
      link.addEventListener("mouseenter", function () { closeTimer = later(hide, 160); });
      link.addEventListener("focus", hide);
    });
    nav.addEventListener("mouseleave", function () { closeTimer = later(hide, 220); });
    nav.addEventListener("mouseenter", function () { clearTimeout(closeTimer); });
    nav.addEventListener("focusout", function (e) { if (!nav.contains(e.relatedTarget)) hide(); });
    nav.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && openLink) { var l = openLink; hide(); l.focus(); }
      // Down arrow on a category moves into its panel.
      if (e.key === "ArrowDown" && e.target.hasAttribute("data-mega")) {
        show(e.target);
        var first = panelFor(e.target) && panelFor(e.target).querySelector("a");
        if (first) { e.preventDefault(); first.focus(); }
      }
    });

    // Arrows appear only when the bar is wider than the screen.
    function arrows() {
      var max = track.scrollWidth - track.clientWidth;
      prev.hidden = track.scrollLeft <= 2;
      next.hidden = track.scrollLeft >= max - 2;
    }
    prev.addEventListener("click", function () { track.scrollBy({ left: -track.clientWidth * 0.7, behavior: "smooth" }); });
    next.addEventListener("click", function () { track.scrollBy({ left: track.clientWidth * 0.7, behavior: "smooth" }); });
    track.addEventListener("scroll", function () { hide(); arrows(); }, { passive: true });
    window.addEventListener("resize", arrows);
    arrows();
    var active = track.querySelector("a.active");
    if (active && active.offsetLeft + active.offsetWidth > track.clientWidth) {
      track.scrollLeft = active.offsetLeft - 40;
    }
  }

  // ---- Header drop-downs (Help, account): one open at a time; a click elsewhere or Escape closes them ----
  var dropdowns = document.querySelectorAll(".header details.user-menu");
  dropdowns.forEach(function (d) {
    d.addEventListener("toggle", function () {
      if (d.open) dropdowns.forEach(function (o) { if (o !== d) o.open = false; });
    });
  });
  document.addEventListener("click", function (e) {
    dropdowns.forEach(function (d) { if (d.open && !d.contains(e.target)) d.open = false; });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    dropdowns.forEach(function (d) { if (d.open) { d.open = false; d.querySelector("summary").focus(); } });
  });

  // ---- Phone menu ----
  var drawer = document.querySelector("[data-drawer]");
  var toggle = document.querySelector("[data-drawer-open]");
  if (!drawer || !toggle) return;
  var panel = drawer.querySelector(".drawer-panel");
  var lastFocus = null;

  function view(name) {
    drawer.querySelectorAll("[data-view]").forEach(function (v) { v.hidden = v.getAttribute("data-view") !== name; });
    drawer.querySelector(".drawer-body").scrollTop = 0;
    var shown = drawer.querySelector('[data-view="' + name + '"]');
    var first = shown && shown.querySelector("button, a");
    if (first) first.focus();
  }

  function open() {
    lastFocus = document.activeElement;
    drawer.hidden = false;
    document.body.classList.add("drawer-open");
    toggle.setAttribute("aria-expanded", "true");
    requestAnimationFrame(function () { drawer.classList.add("in"); });
    view("root");
  }

  function close() {
    drawer.classList.remove("in");
    document.body.classList.remove("drawer-open");
    toggle.setAttribute("aria-expanded", "false");
    setTimeout(function () { drawer.hidden = true; }, 200);
    if (lastFocus) lastFocus.focus();
  }

  toggle.addEventListener("click", open);
  drawer.addEventListener("click", function (e) {
    var t = e.target.closest("[data-drawer-close], [data-view-open], [data-view-back]");
    if (!t) return;
    if (t.hasAttribute("data-drawer-close")) close();
    else if (t.hasAttribute("data-view-open")) view(t.getAttribute("data-view-open"));
    else {
      var from = t.closest("[data-view]").getAttribute("data-view");
      view("root");
      var back = drawer.querySelector('[data-view-open="' + from + '"]');
      if (back) back.focus();
    }
  });
  drawer.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { close(); return; }
    if (e.key !== "Tab") return;
    // Keep Tab inside the open menu.
    var items = Array.prototype.filter.call(panel.querySelectorAll("button, a"), function (el) { return el.offsetParent !== null; });
    if (!items.length) return;
    var first = items[0], last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
})();
