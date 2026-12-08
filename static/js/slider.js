// Banner slider: autoplay, arrows, dots, swipe, keyboard, pause. Respects "reduce motion".
(() => {
  document.querySelectorAll("[data-slider]").forEach((root) => {
    const track = root.querySelector(".slider-track");
    const slides = [...root.querySelectorAll(".slide")];
    const dots = [...root.querySelectorAll("[data-dot]")];
    const pauseBtn = root.querySelector("[data-pause]");
    if (slides.length < 2) return;

    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const interval = Number(root.dataset.interval) || 6000;
    let index = 0, timer = null, paused = reduceMotion, hovering = false;

    function go(i, fromUser) {
      index = (i + slides.length) % slides.length;
      track.style.transform = `translateX(-${index * 100}%)`;
      slides.forEach((s, n) => {
        const hidden = n !== index;
        s.toggleAttribute("inert", hidden);
        s.setAttribute("aria-hidden", hidden ? "true" : "false");
      });
      dots.forEach((d, n) => d.toggleAttribute("aria-current", n === index));
      if (fromUser) restart();
    }
    function restart() {
      clearInterval(timer);
      if (!paused && !hovering && !document.hidden) timer = setInterval(() => go(index + 1), interval);
    }
    function setPaused(value) {
      paused = value;
      root.classList.toggle("is-paused", paused);
      pauseBtn.setAttribute("aria-label", paused ? "Play slides" : "Pause slides");
      restart();
    }

    root.querySelector("[data-prev]").addEventListener("click", () => go(index - 1, true));
    root.querySelector("[data-next]").addEventListener("click", () => go(index + 1, true));
    dots.forEach((d) => d.addEventListener("click", () => go(Number(d.dataset.dot), true)));
    pauseBtn.addEventListener("click", () => setPaused(!paused));

    // Stop moving while someone is reading or using it.
    root.addEventListener("mouseenter", () => { hovering = true; restart(); });
    root.addEventListener("mouseleave", () => { hovering = false; restart(); });
    root.addEventListener("focusin", () => { hovering = true; restart(); });
    root.addEventListener("focusout", (e) => { if (!root.contains(e.relatedTarget)) { hovering = false; restart(); } });
    document.addEventListener("visibilitychange", restart);
    root.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") go(index - 1, true);
      if (e.key === "ArrowRight") go(index + 1, true);
    });

    // Swipe on touch screens.
    let startX = null;
    track.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse") startX = e.clientX; });
    track.addEventListener("pointerup", (e) => {
      if (startX === null) return;
      const dx = e.clientX - startX;
      startX = null;
      if (Math.abs(dx) > 40) go(index + (dx < 0 ? 1 : -1), true);
    });

    root.classList.add("is-ready");
    setPaused(paused);
  });
})();
