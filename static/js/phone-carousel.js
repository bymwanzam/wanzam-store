// Contact numbers: the top-bar ticker and the contact page carousel.
// Both stop moving while hovered or focused, and never move for people who ask for less motion.
(function () {
  var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Top bar: one number at a time, the next slides up every few seconds.
  document.querySelectorAll("[data-ticker]").forEach(function (ticker) {
    var items = ticker.querySelectorAll("li"), i = 0, paused = false;
    if (items.length < 2) return;
    items.forEach(function (li, n) { li.querySelector("a").tabIndex = n === 0 ? 0 : -1; });
    ["mouseenter", "focusin"].forEach(function (e) { ticker.addEventListener(e, function () { paused = true; }); });
    ["mouseleave", "focusout"].forEach(function (e) { ticker.addEventListener(e, function () { paused = false; }); });
    if (still) return;
    setInterval(function () {
      if (paused || document.hidden) return;
      var current = items[i];
      i = (i + 1) % items.length;
      current.classList.add("is-leaving");
      current.querySelector("a").tabIndex = -1;
      setTimeout(function () { current.classList.remove("is-leaving"); current.classList.add("is-hidden"); }, 400);
      items[i].classList.remove("is-hidden");
      items[i].querySelector("a").tabIndex = 0;
    }, 3500);
  });

  // Contact page: cards in a row that scrolls, with arrows, dots and gentle auto-advance.
  document.querySelectorAll("[data-carousel]").forEach(function (box) {
    var track = box.querySelector("[data-track]"), slides = track.children, dots = box.querySelector("[data-dots]");
    var prev = box.querySelector("[data-prev]"), next = box.querySelector("[data-next]"), paused = false, index = 0;
    if (!slides.length) return;

    function perView() { return Math.max(1, Math.round(track.clientWidth / slides[0].getBoundingClientRect().width)); }
    function pages() { return Math.max(1, slides.length - perView() + 1); }
    function go(n, smooth) {
      index = (n + pages()) % pages();
      track.scrollTo({ left: slides[index].offsetLeft - track.offsetLeft, behavior: smooth === false || still ? "auto" : "smooth" });
      update();
    }
    function update() {
      var count = pages();
      box.classList.toggle("is-static", count < 2);
      if (!dots) return;
      if (dots.children.length !== count) {
        dots.innerHTML = "";
        for (var d = 0; d < count; d++) {
          var b = document.createElement("button");
          b.type = "button";
          b.setAttribute("aria-label", "Show number " + (d + 1));
          b.addEventListener("click", (function (n) { return function () { go(n); }; })(d));
          dots.appendChild(b);
        }
      }
      Array.prototype.forEach.call(dots.children, function (b, n) {
        b.classList.toggle("active", n === index);
        b.setAttribute("aria-current", n === index ? "true" : "false");
      });
    }
    prev && prev.addEventListener("click", function () { go(index - 1); });
    next && next.addEventListener("click", function () { go(index + 1); });
    track.addEventListener("scroll", function () {
      clearTimeout(track._t);
      track._t = setTimeout(function () {
        var left = track.scrollLeft, best = 0;
        Array.prototype.forEach.call(slides, function (s, n) {
          if (Math.abs(s.offsetLeft - track.offsetLeft - left) < Math.abs(slides[best].offsetLeft - track.offsetLeft - left)) best = n;
        });
        index = Math.min(best, pages() - 1);
        update();
      }, 80);
    });
    ["mouseenter", "focusin"].forEach(function (e) { box.addEventListener(e, function () { paused = true; }); });
    ["mouseleave", "focusout"].forEach(function (e) { box.addEventListener(e, function () { paused = false; }); });
    window.addEventListener("resize", function () { update(); });
    update();
    if (!still) setInterval(function () { if (!paused && !document.hidden && pages() > 1) go(index + 1); }, 4500);
  });
})();
