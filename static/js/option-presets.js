// Product options: tick ready-made values (S, M, L... or Black, White...) instead of typing each row.
// Works on the seller's product form and on the admin product page. Ticking adds rows; unticking removes them
// (an option that's already saved is marked for removal, and goes when the product is saved).
// For "Size / Colour" there are two sets of boxes, and every size is combined with every colour.
// The shop lists the options in the standard order whatever order they're ticked in (see order_variants).
(function () {
  function start() {
    var select = document.querySelector("select.vl-select");
    var other = document.querySelector("input.vl-other");
    if (!select) return;
    var presets = JSON.parse(select.getAttribute("data-presets") || "{}");

    // ---- The option rows: the seller's table, or the admin's inline table ----
    var sellerTable = document.querySelector("[data-option-rows]");
    var adminGroup = document.getElementById("variants-group");
    if (!sellerTable && !adminGroup) return;

    function rowElements() {
      if (sellerTable) return Array.prototype.slice.call(sellerTable.querySelectorAll("tbody > tr"));
      return Array.prototype.slice.call(adminGroup.querySelectorAll("tr.form-row:not(.empty-form)"));
    }

    function rowInfo(tr) {
      var id = tr.querySelector('input[name$="-id"]');
      return {
        tr: tr,
        name: tr.querySelector('input[name$="-name"]'),
        del: tr.querySelector('input[name$="-DELETE"]'),
        saved: !!(id && id.value),
      };
    }

    function rows() { return rowElements().map(rowInfo).filter(function (r) { return r.name; }); }

    function addRow() {
      if (sellerTable) {
        var total = document.querySelector('input[name="' + sellerTable.getAttribute("data-prefix") + '-TOTAL_FORMS"]');
        var template = document.getElementById("option-row-template");
        var index = parseInt(total.value, 10);
        var holder = document.createElement("tbody");
        holder.innerHTML = template.innerHTML.replace(/__prefix__/g, index);
        var tr = holder.querySelector("tr");
        sellerTable.querySelector("tbody").appendChild(tr);
        total.value = index + 1;
        return rowInfo(tr);
      }
      var link = adminGroup.querySelector(".add-row a");
      if (!link) return null;
      link.click();
      var all = rowElements();
      return rowInfo(all[all.length - 1]);
    }

    // ---- What the label asks for ----
    function label() { return select.value === "__other__" ? (other ? other.value : "") : select.value; }

    function groupsFor(text) {
      var parts = text.split("/").map(function (p) { return p.trim(); }).filter(Boolean);
      if (!parts.length) return null;
      var groups = [];
      for (var i = 0; i < parts.length; i++) {
        var key = Object.keys(presets).filter(function (k) { return k.toLowerCase() === parts[i].toLowerCase(); })[0];
        if (!key) return null;
        groups.push({ name: key, values: presets[key] });
      }
      return groups;
    }

    // "m / black" -> ["M", "Black"] when every part is a preset of the matching group, else null.
    function parse(name, groups) {
      var parts = (name || "").split("/").map(function (p) { return p.trim().toLowerCase(); });
      if (parts.length !== groups.length) return null;
      var out = [];
      for (var i = 0; i < parts.length; i++) {
        var hit = groups[i].values.filter(function (v) { return v.toLowerCase() === parts[i]; })[0];
        if (!hit) return null;
        out.push(hit);
      }
      return out;
    }

    // ---- The tick-boxes ----
    var panel = document.createElement("div");
    panel.className = "op-presets";
    (other || select).insertAdjacentElement("afterend", panel);
    var datalist = document.createElement("datalist");
    datalist.id = "option-preset-values";
    document.body.appendChild(datalist);

    var groups = null;

    // When the type changes (Size -> Colour), rows ticked for the old type no longer make sense: remove them.
    function dropOldRows(oldGroups, newGroups) {
      if (!oldGroups) return;
      rows().forEach(function (r) {
        if (!parse(r.name.value, oldGroups) || (newGroups && parse(r.name.value, newGroups))) return;
        if (r.saved && r.del) { r.del.checked = true; r.tr.classList.add("op-removed"); }
        else if (!r.saved) { r.name.value = ""; }
      });
    }

    function render(event) {
      var oldGroups = groups;
      groups = groupsFor(label());
      if (event) dropOldRows(oldGroups, groups);
      panel.innerHTML = "";
      panel.hidden = !groups;
      datalist.innerHTML = "";
      if (!groups) return;
      // Tick what the rows already have.
      var ticked = groups.map(function () { return {}; });
      rows().forEach(function (r) {
        if (r.del && r.del.checked) return;
        var parts = parse(r.name.value, groups);
        if (parts) parts.forEach(function (p, i) { ticked[i][p] = true; });
      });
      groups.forEach(function (g, gi) {
        var box = document.createElement("fieldset");
        box.className = "op-group";
        var legend = document.createElement("legend");
        legend.textContent = (groups.length > 1 ? g.name : "Quick pick") + ": tick the ones you sell";
        box.appendChild(legend);
        g.values.forEach(function (v) {
          var chip = document.createElement("label");
          chip.className = "op-chip";
          var input = document.createElement("input");
          input.type = "checkbox";
          input.value = v;
          input.checked = !!ticked[gi][v];
          input.setAttribute("data-group", gi);
          input.addEventListener("change", sync);
          chip.appendChild(input);
          chip.appendChild(document.createTextNode(" " + v));
          box.appendChild(chip);
        });
        panel.appendChild(box);
      });
      if (groups.length === 1) {
        groups[0].values.forEach(function (v) { var o = document.createElement("option"); o.value = v; datalist.appendChild(o); });
      }
      rows().forEach(function (r) { r.name.setAttribute("list", datalist.id); });
      var hint = document.createElement("p");
      hint.className = "op-hint";
      hint.textContent = groups.length > 1
        ? "Every " + groups[0].name.toLowerCase() + " is combined with every " + groups[1].name.toLowerCase() + ". Then fill in each option's stock below."
        : "Ticked values appear as options below. Fill in the stock for each, and a price if it's different.";
      panel.appendChild(hint);
    }

    function sync() {
      var picked = groups.map(function (g, gi) {
        return g.values.filter(function (v) {
          var box = panel.querySelector('input[data-group="' + gi + '"][value="' + v.replace(/"/g, '\\"') + '"]');
          return box && box.checked;
        });
      });
      // Every combination, in the standard order.
      var wanted = picked.reduce(function (acc, values) {
        var out = [];
        acc.forEach(function (a) { values.forEach(function (v) { out.push(a.concat([v])); }); });
        return out;
      }, [[]]).map(function (parts) { return parts.join(" / "); });
      if (picked.some(function (values) { return !values.length; })) wanted = [];

      var have = {};
      rows().forEach(function (r) {
        var parts = parse(r.name.value, groups);
        if (!parts) return;  // typed by hand: leave it alone
        var name = parts.join(" / ");
        if (wanted.indexOf(name) === -1) {
          if (r.saved && r.del) { r.del.checked = true; r.tr.classList.add("op-removed"); }
          else if (!r.saved) { r.name.value = ""; }
        } else {
          if (r.del) { r.del.checked = false; r.tr.classList.remove("op-removed"); }
          r.name.value = name;
          have[name] = r;
        }
      });
      wanted.forEach(function (name) {
        if (have[name]) return;
        var empty = rows().filter(function (r) { return !r.name.value.trim() && !(r.del && r.del.checked); })[0] || addRow();
        if (!empty) return;
        empty.name.value = name;
        empty.name.setAttribute("list", datalist.id);
        have[name] = empty;
      });
      // Show the rows in the order customers will see them: ticked values first, then hand-typed ones, then blanks.
      var tbody = rowElements()[0] && rowElements()[0].parentNode;
      if (!tbody) return;
      var ordered = wanted.map(function (n) { return have[n].tr; });
      rowElements().forEach(function (tr) {
        if (ordered.indexOf(tr) === -1 && rowInfo(tr).name.value.trim()) ordered.push(tr);
      });
      rowElements().forEach(function (tr) { if (ordered.indexOf(tr) === -1) ordered.push(tr); });
      var anchor = adminGroup ? adminGroup.querySelector("tr.empty-form, tr.add-row") : null;
      ordered.forEach(function (tr) { anchor ? tbody.insertBefore(tr, anchor) : tbody.appendChild(tr); });
    }

    select.addEventListener("change", render);
    if (other) other.addEventListener("input", render);
    var addButton = document.querySelector("[data-add-option]");
    if (addButton) addButton.addEventListener("click", function () {
      var r = addRow();
      if (r) { r.name.setAttribute("list", datalist.id); r.name.focus(); }
    });
    render();
  }

  // The admin builds its inline rows on page load, so wait for it.
  if (document.readyState === "complete") start();
  else window.addEventListener("load", start);
})();
