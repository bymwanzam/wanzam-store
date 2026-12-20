/* Vendor point of sale: build a ticket from the store's products and post it as JSON.
   Prices and stock shown here are a guide; the server checks both again when the sale is saved. */
(function () {
  "use strict";
  var products = JSON.parse(document.getElementById("pos-products").textContent);
  var start = JSON.parse(document.getElementById("pos-start").textContent);
  var cur = window.POS_CURRENCY || "";
  var byId = {}, byCode = {};
  function norm(code) { return String(code || "").replace(/\s+/g, ""); }
  products.forEach(function (p) {
    byId[p.id] = p;
    // An option's own code wins over its product's code (the product's code alone can't say which option).
    if (p.barcode && !byCode[norm(p.barcode)]) byCode[norm(p.barcode)] = { product: p.id, variant: null };
    p.variants.forEach(function (v) { if (v.barcode) byCode[norm(v.barcode)] = { product: p.id, variant: v.id }; });
  });

  var $ = function (id) { return document.getElementById(id); };
  var grid = $("pos-grid"), search = $("pos-search"), linesEl = $("pos-lines"), form = $("pos-form");
  var discountEl = $("pos-discount"), tenderedEl = $("pos-tendered"), changeEl = $("pos-change");
  var cart = []; // {product, variant, qty}

  function money(n) {
    return cur + " " + (Math.round(n * 100) / 100).toLocaleString("en-GH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function info(line) {
    var p = byId[line.product];
    if (!p) return null;
    if (line.variant) {
      var v = p.variants.filter(function (x) { return x.id === line.variant; })[0];
      if (!v) return null;
      return { name: p.name + " (" + v.name + ")", price: parseFloat(v.price), stock: v.stock };
    }
    return { name: p.name, price: parseFloat(p.price), stock: p.stock };
  }
  function inCart(productId, variantId) {
    return cart.filter(function (l) { return l.product === productId && l.variant === variantId; })[0];
  }

  // Returns the item's name if one more was added, or a reason it wasn't.
  function add(productId, variantId) {
    var line = inCart(productId, variantId), i = info({ product: productId, variant: variantId });
    if (!i) return { error: "That item can't be sold here." };
    if ((line ? line.qty : 0) >= i.stock) {
      return { error: i.stock ? "Only " + i.stock + " of " + i.name + " in stock." : i.name + " is out of stock." };
    }
    if (line) line.qty++;
    else cart.push({ product: productId, variant: variantId, qty: 1 });
    lastHit = productId + ":" + (variantId || "");
    render();
    return { name: i.name };
  }

  function tap(productId, variantId) {
    var r = add(productId, variantId);
    if (r.error) flash(r.error, true);
  }

  // ---- Barcodes ---------------------------------------------------------------------------
  var flashEl = $("pos-flash"), flashTimer = null, lastHit = null, audio = null;

  function flash(text, bad) {
    flashEl.textContent = text;
    flashEl.classList.toggle("is-bad", !!bad);
    flashEl.hidden = false;
    clearTimeout(flashTimer);
    flashTimer = setTimeout(function () { flashEl.hidden = true; }, bad ? 6000 : 2500);
  }

  function beep(ok) {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      var o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = ok ? 1250 : 320;
      g.gain.value = 0.08;
      o.connect(g); g.connect(audio.destination);
      o.start(); o.stop(audio.currentTime + (ok ? 0.09 : 0.3));
    } catch (e) { /* no sound is fine */ }
  }

  // A scanned code: add the item, or say why not. Returns true if something was added.
  function scan(raw) {
    var code = norm(raw);
    if (!code) return false;
    var hit = byCode[code];
    if (!hit) {
      beep(false);
      flash("No product has barcode " + code + ". Add it to a product in Products › Edit.", true);
      return false;
    }
    var p = byId[hit.product];
    if (!hit.variant && p.variants.length) {
      beep(false);
      search.value = p.name;
      showProducts();
      flash("Choose an option for " + p.name + ".", true);
      return false;
    }
    var r = add(hit.product, hit.variant);
    beep(!r.error);
    flash(r.error || "Added " + r.name, !!r.error);
    return !r.error;
  }

  function tile(p) {
    var hasOptions = p.variants.length > 0;
    var t = el(hasOptions ? "div" : "button", "pos-tile" + (p.stock > 0 ? "" : " is-out"));
    if (!hasOptions) {
      t.type = "button";
      t.disabled = p.stock <= 0;
      t.addEventListener("click", function () { tap(p.id, null); });
    }
    var img = el("span", "pos-tile-img");
    if (p.image) { var im = el("img"); im.src = p.image; im.alt = ""; im.loading = "lazy"; img.appendChild(im); }
    else img.textContent = p.name.charAt(0);
    t.appendChild(img);
    t.appendChild(el("strong", "pos-tile-name", p.name));
    t.appendChild(el("span", "pos-tile-meta", hasOptions ? p.category : money(parseFloat(p.price)) + " · " + (p.stock > 0 ? p.stock + " left" : "Out of stock")));
    if (hasOptions) {
      var opts = el("span", "pos-opts");
      p.variants.forEach(function (v) {
        var b = el("button", "pos-opt", v.name + " · " + money(parseFloat(v.price)));
        b.type = "button";
        b.disabled = v.stock <= 0;
        b.title = v.stock > 0 ? v.stock + " left" : "Out of stock";
        b.addEventListener("click", function () { tap(p.id, v.id); });
        opts.appendChild(b);
      });
      t.appendChild(opts);
    }
    return t;
  }

  function showProducts() {
    var q = search.value.trim().toLowerCase();
    grid.innerHTML = "";
    var shown = 0;
    products.forEach(function (p) {
      var codes = [p.barcode].concat(p.variants.map(function (v) { return v.barcode; })).join(" ");
      if (q && (p.name + " " + p.category + " " + codes).toLowerCase().indexOf(q) === -1) return;
      grid.appendChild(tile(p));
      shown++;
    });
    $("pos-none").hidden = shown > 0 || !products.length;
  }

  function totals() {
    var sub = cart.reduce(function (s, l) { var i = info(l); return s + (i ? i.price * l.qty : 0); }, 0);
    var disc = Math.min(parseFloat(discountEl.value) || 0, sub);
    return { sub: sub, total: sub - disc };
  }

  function render() {
    cart = cart.filter(function (l) { return info(l) && l.qty > 0; });
    linesEl.innerHTML = "";
    cart.forEach(function (l) {
      var i = info(l), li = el("li", "pos-line" + (lastHit === l.product + ":" + (l.variant || "") ? " is-hit" : ""));
      var name = el("span", "pos-line-name");
      name.appendChild(el("strong", null, i.name));
      name.appendChild(el("span", "vx-sub", money(i.price) + " each"));
      var qty = el("span", "pos-qty");
      var minus = el("button", "pos-step", "−"), plus = el("button", "pos-step", "+");
      minus.type = plus.type = "button";
      minus.setAttribute("aria-label", "One less " + i.name);
      plus.setAttribute("aria-label", "One more " + i.name);
      var n = el("input");
      n.type = "number"; n.min = 1; n.max = i.stock; n.value = l.qty;
      n.setAttribute("aria-label", "Quantity of " + i.name);
      minus.addEventListener("click", function () { l.qty--; render(); });
      plus.addEventListener("click", function () { if (l.qty < i.stock) { l.qty++; render(); } });
      plus.disabled = l.qty >= i.stock;
      n.addEventListener("change", function () {
        l.qty = Math.max(0, Math.min(i.stock, parseInt(n.value, 10) || 0));
        render();
      });
      qty.appendChild(minus); qty.appendChild(n); qty.appendChild(plus);
      li.appendChild(name);
      li.appendChild(qty);
      li.appendChild(el("span", "pos-line-total", money(i.price * l.qty)));
      linesEl.appendChild(li);
    });
    lastHit = null;
    $("pos-empty").hidden = cart.length > 0;
    $("pos-submit").disabled = cart.length === 0;
    update();
  }

  function method() {
    var m = form.querySelector("input[name=payment_method]:checked");
    return m ? m.value : "cash";
  }

  function update() {
    var t = totals(), cash = method() === "cash";
    $("pos-subtotal").textContent = money(t.sub);
    $("pos-total").textContent = money(t.total);
    $("pos-cash").hidden = !cash;
    $("pos-ref").hidden = cash;
    var given = parseFloat(tenderedEl.value);
    if (cash && !isNaN(given) && cart.length) {
      changeEl.hidden = false;
      changeEl.classList.toggle("is-short", given < t.total);
      changeEl.textContent = given < t.total ? "Short by " + money(t.total - given) : "Change: " + money(given - t.total);
    } else {
      changeEl.hidden = true;
    }
  }

  search.addEventListener("input", showProducts);
  search.addEventListener("keydown", function (e) {
    if (e.key !== "Enter") return;
    e.preventDefault();
    // A scanner types the code then Enter. A known code is added and the box cleared for the next scan.
    if (byCode[norm(search.value)]) {
      scan(search.value);
      search.value = "";
      showProducts();
      return;
    }
    // Otherwise Enter adds the only match, so a typed name works like a scan.
    var tiles = grid.querySelectorAll("button.pos-tile:not([disabled])");
    if (tiles.length === 1 && grid.children.length === 1) { tiles[0].click(); search.select(); }
    else if (/^\d{6,}$/.test(norm(search.value))) { scan(search.value); search.select(); }
  });

  // Scans that arrive while the search box isn't selected (e.g. right after tapping a product).
  // Scanners type much faster than people, so only a quick burst ending in Enter counts.
  var buf = "", lastKey = 0;
  document.addEventListener("keydown", function (e) {
    var t = e.target;
    if (t === search || (t.closest && t.closest("input, textarea, select, [contenteditable]")) || !$("pos-cam").hidden) return;
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    var now = Date.now();
    if (now - lastKey > 80) buf = "";
    lastKey = now;
    if (e.key === "Enter") {
      if (buf.length >= 4) { e.preventDefault(); scan(buf); }
      buf = "";
    } else if (e.key.length === 1) {
      buf += e.key;
    }
  }, true);

  // ---- Camera scanning (browsers with a built-in barcode reader, e.g. Chrome on Android) ----
  var camBtn = $("pos-camera"), cam = $("pos-cam"), video = $("pos-cam-video"), stream = null, detector = null;
  var camLast = { code: "", at: 0 }, camTimer = null;

  function stopCamera() {
    clearTimeout(camTimer);
    if (stream) stream.getTracks().forEach(function (tr) { tr.stop(); });
    stream = null;
    cam.hidden = true;
    search.focus();
  }

  function detectLoop() {
    if (!stream) return;
    detector.detect(video).then(function (found) {
      var now = Date.now();
      found.forEach(function (b) {
        var code = norm(b.rawValue);
        // Holding the same item in view shouldn't ring it up again and again.
        if (!code || (code === camLast.code && now - camLast.at < 2500)) return;
        camLast = { code: code, at: now };
        scan(code);
        $("pos-cam-last").textContent = flashEl.textContent;
      });
    }).catch(function () {}).then(function () { camTimer = setTimeout(detectLoop, 250); });
  }

  if ("BarcodeDetector" in window && navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
    window.BarcodeDetector.getSupportedFormats().then(function (formats) {
      if (!formats.length) return;
      detector = new window.BarcodeDetector({ formats: formats });
      camBtn.hidden = false;
    }).catch(function () {});
  }
  camBtn.addEventListener("click", function () {
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false }).then(function (s) {
      stream = s;
      video.srcObject = s;
      cam.hidden = false;
      $("pos-cam-last").textContent = "";
      return video.play();
    }).then(detectLoop).catch(function () {
      stopCamera();
      flash("The camera couldn't be opened. Allow camera access for this site and try again.", true);
    });
  });
  $("pos-cam-done").addEventListener("click", stopCamera);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !cam.hidden) stopCamera(); });
  [discountEl, tenderedEl].forEach(function (x) { x.addEventListener("input", update); });
  form.addEventListener("change", function (e) { if (e.target.name === "payment_method") update(); });
  $("pos-clear").addEventListener("click", function () {
    if (cart.length && !window.confirm("Clear this sale?")) return;
    cart = []; discountEl.value = ""; tenderedEl.value = ""; render(); search.focus();
  });
  form.addEventListener("submit", function (e) {
    if (!cart.length) { e.preventDefault(); return; }
    $("pos-lines-input").value = JSON.stringify(cart);
    $("pos-submit").disabled = true; // no double sales from a double tap
    $("pos-submit").textContent = "Saving…";
  });

  start.forEach(function (l) {
    if (info(l)) cart.push({ product: l.product, variant: l.variant || null, qty: Math.max(1, l.qty) });
  });
  showProducts();
  render();
})();
