// Parcel tracking map: pickup (teal), destination (pink), the path so far and where the parcel is now.
(function () {
  var box = document.getElementById("parcel-map"), raw = document.getElementById("parcel-map-data");
  if (!box || !raw || !window.L) return;
  var data = JSON.parse(raw.textContent), L = window.L;

  var map = L.map(box, { scrollWheelZoom: false, zoomControl: true, attributionControl: true });
  // Map servers (OpenStreetMap's in particular) block picture requests that don't say which site they come
  // from. The site's referrer policy hides that, so tiles send just our address (no page or tracking number).
  var tiles = L.tileLayer(data.tiles, { maxZoom: 18, attribution: data.attribution, referrerPolicy: "strict-origin-when-cross-origin" }).addTo(map);
  var loaded = 0, failed = 0;
  tiles.on("tileload", function () { loaded++; box.parentNode.classList.remove("is-offline"); });
  tiles.on("tileerror", function () {
    failed++;
    if (!loaded && failed >= 3) box.parentNode.classList.add("is-offline");  // markers and lines still show
  });
  box.addEventListener("click", function () { map.scrollWheelZoom.enable(); });  // zoom with the wheel after a click
  box.addEventListener("mouseleave", function () { map.scrollWheelZoom.disable(); });

  function pin(cls, html, size) {
    size = size || 24;
    return L.divIcon({ className: "pc-pin " + cls, html: html || "", iconSize: [size, size], iconAnchor: [size / 2, size / 2], popupAnchor: [0, -size / 2] });
  }
  function esc(text) { var d = document.createElement("div"); d.textContent = text || ""; return d.innerHTML; }
  var truck = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7h11v9H3zM14 10h4l3 3v3h-7"/><circle cx="7" cy="17.5" r="1.8"/><circle cx="17" cy="17.5" r="1.8"/></svg>';
  var tick = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5 9-10"/></svg>';

  var bounds = [], from = data.from, to = data.to, now = data.current;
  if (from) { bounds.push([from.lat, from.lng]); L.marker([from.lat, from.lng], { icon: pin("pc-pin-from"), keyboard: false }).addTo(map).bindPopup("<strong>From</strong><br>" + esc(from.label)); }
  if (to) { bounds.push([to.lat, to.lng]); L.marker([to.lat, to.lng], { icon: pin("pc-pin-to"), keyboard: false }).addTo(map).bindPopup("<strong>To</strong><br>" + esc(to.label)); }

  // The planned journey, dashed.
  if (from && to) L.polyline([[from.lat, from.lng], [to.lat, to.lng]], { color: "#9aa3ad", weight: 3, dashArray: "6 8", opacity: .8 }).addTo(map);

  // Where it has actually been, solid, with a dot for each update.
  var path = from ? [[from.lat, from.lng]] : [];
  (data.trail || []).forEach(function (p) {
    var last = path[path.length - 1];
    if (!last || last[0] !== p.lat || last[1] !== p.lng) path.push([p.lat, p.lng]);
    bounds.push([p.lat, p.lng]);
    var when = new Date(p.when);
    L.circleMarker([p.lat, p.lng], { radius: 5, color: "#fff", weight: 2, fillColor: "#00a9c0", fillOpacity: 1 })
      .addTo(map).bindPopup("<strong>" + esc(p.status) + "</strong>" + (p.place ? "<br>" + esc(p.place) : "") +
        "<br><small>" + esc(when.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })) + (p.gps ? " · GPS" : "") + "</small>");
  });
  if (now) {
    var lastPoint = path[path.length - 1];
    if (!lastPoint || lastPoint[0] !== now.lat || lastPoint[1] !== now.lng) path.push([now.lat, now.lng]);
  }
  if (path.length > 1) L.polyline(path, { color: "#00a9c0", weight: 5, opacity: .9, lineCap: "round" }).addTo(map);

  if (now) {
    bounds.push([now.lat, now.lng]);
    var done = now.state === "delivered";
    L.marker([now.lat, now.lng], { icon: pin(done ? "pc-pin-now is-done" : "pc-pin-now", done ? tick : truck, 40), zIndexOffset: 1000, keyboard: false })
      .addTo(map).bindPopup("<strong>" + esc(now.status) + "</strong>" + (now.label ? "<br>" + esc(now.label) : ""));
  }

  // The rider's live position (while out for delivery and they're sharing it), refreshed every 30 s.
  var riderIcon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="7" r="3"/><path d="M6 21v-2a6 6 0 0 1 12 0v2"/></svg>';
  var riderMarker = null, note = document.querySelector("[data-live-note]");
  function showLive(live) {
    if (!live) {
      if (riderMarker) { map.removeLayer(riderMarker); riderMarker = null; }
      if (note) note.hidden = true;
      return;
    }
    var at = new Date(live.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    if (!riderMarker) {
      riderMarker = L.marker([live.lat, live.lng], { icon: pin("pc-pin-live", riderIcon, 34), zIndexOffset: 2000, keyboard: false }).addTo(map);
    } else {
      riderMarker.setLatLng([live.lat, live.lng]);
    }
    riderMarker.bindPopup("<strong>Rider</strong><br><small>Updated " + esc(at) + "</small>");
    if (note) { note.hidden = false; note.textContent = "Live: the rider's position, updated " + at + "."; }
  }
  if (data.live) { showLive(data.live); bounds.push([data.live.lat, data.live.lng]); }
  if (data.live_url && window.fetch) {
    setInterval(function () {
      if (document.hidden) return;  // don't poll from a background tab
      fetch(data.live_url, { credentials: "same-origin", headers: { Accept: "application/json", "X-Background": "1" } })  // not activity: see IdleLogoutMiddleware
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { if (d) showLive(d.live); })
        .catch(function () {});
    }, 30000);
  }

  if (bounds.length > 1) map.fitBounds(bounds, { padding: [36, 36], maxZoom: 13 });
  else if (bounds.length) map.setView(bounds[0], 12);
  else map.setView([7.95, -1.03], 6);  // Ghana
})();
