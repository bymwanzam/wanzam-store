/* Product form: with options, the product's stock is the total of the options' stock (the server works
   it out the same way when saving). Lock the main Stock box then and show the live total, so a number
   typed there isn't silently replaced. */
(function () {
  "use strict";
  var stock = document.getElementById("id_stock");
  var table = document.querySelector("table[data-option-rows]");
  if (!stock || !table) return;

  var note = document.createElement("div");
  note.className = "help stock-total-note";
  note.hidden = true;
  note.textContent = "This product has options, so its stock is the total of the options' stock. " +
    "Change each option's stock in the Options table below.";
  stock.insertAdjacentElement("afterend", note);
  var hint = note.nextElementSibling && note.nextElementSibling.classList.contains("help") ? note.nextElementSibling : null;

  var own = stock.value; // what the seller typed while there were no options

  function field(tr, suffix) { return tr.querySelector('[name$="-' + suffix + '"]'); }

  function update() {
    var any = false, total = 0;
    table.querySelectorAll("tbody tr").forEach(function (tr) {
      var name = field(tr, "name"), del = field(tr, "DELETE"), on = field(tr, "is_active"), qty = field(tr, "stock");
      if (!name || !name.value.trim() || (del && del.checked)) return;
      any = true;
      if (!on || on.checked) total += Math.max(0, parseInt(qty && qty.value, 10) || 0);
    });
    if (any) {
      if (!stock.readOnly) own = stock.value;
      stock.readOnly = true;
      stock.value = total;
    } else if (stock.readOnly) {
      stock.readOnly = false;
      stock.value = own;
    }
    stock.classList.toggle("is-computed", any);
    note.hidden = !any;
    if (hint) hint.hidden = any; // the shorter hint says the same thing
  }

  document.addEventListener("input", update);
  document.addEventListener("change", update);
  document.addEventListener("click", function () { setTimeout(update, 0); });
  setInterval(update, 600); // option names filled in by the presets don't raise events
  update();
})();
