// Live countdowns: <span data-countdown="2026-12-09T18:00:00+00:00"></span>
// Add data-countdown-style="boxes" and child [data-unit="h|m|s"] elements for the big timer.
(() => {
  const els = document.querySelectorAll("[data-countdown]");
  if (!els.length) return;
  const pad = (n) => String(n).padStart(2, "0");

  function tick() {
    const now = Date.now();
    els.forEach((el) => {
      const left = Math.max(0, Math.floor((Date.parse(el.dataset.countdown) - now) / 1000));
      const d = Math.floor(left / 86400), h = Math.floor(left / 3600), m = Math.floor((left % 3600) / 60), s = left % 60;
      if (el.dataset.countdownStyle === "boxes") {
        el.querySelector('[data-unit="h"]').textContent = pad(h);
        el.querySelector('[data-unit="m"]').textContent = pad(m);
        el.querySelector('[data-unit="s"]').textContent = pad(s);
      } else {
        el.textContent = left === 0 ? "now" : d > 0 ? `${d}d ${h % 24}h` : `${pad(h)}:${pad(m)}:${pad(s)}`;
      }
      if (left > 0) el.dataset.running = "1";
      // Only reload for a countdown we watched reach zero (a wrong device clock can't cause a reload loop).
      if (left === 0 && el.dataset.running && !el.dataset.done) {
        el.dataset.done = "1";
        // Prices change when a sale starts or ends: refresh once so the page shows the right price.
        setTimeout(() => location.reload(), 1500);
      }
    });
  }
  tick();
  setInterval(tick, 1000);
})();
