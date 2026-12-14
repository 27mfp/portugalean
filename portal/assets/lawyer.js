// Filters the rows already on the changes, definitions and time limits pages. Nothing is
// fetched and nothing leaves the browser; without this script the page shows the full list.
(function () {
  function start() {
    var box = document.getElementById("lw-filter");
    if (!box) return;
    box.hidden = false;
    var q = document.getElementById("lw-q"), code = document.getElementById("lw-code"),
      unit = document.getElementById("lw-unit"), n = document.getElementById("lw-n");
    var rows = Array.prototype.slice.call(document.querySelectorAll("[data-row]"));
    // Innermost groups first, so an outer group sees whether its inner ones are hidden.
    var groups = Array.prototype.slice.call(document.querySelectorAll("[data-group]")).reverse();
    var fold = function (s) { return s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); };
    var texts = rows.map(function (r) { return fold(r.textContent); });
    if (code && location.hash.length > 1) {
      var h = decodeURIComponent(location.hash.slice(1));
      if (Array.prototype.some.call(code.options, function (o) { return o.value === h; })) code.value = h;
    }
    function run() {
      var words = q ? fold(q.value).split(/\s+/).filter(Boolean) : [], shown = 0;
      rows.forEach(function (r, i) {
        var ok = (!code || !code.value || r.getAttribute("data-code") === code.value)
          && (!unit || !unit.value || r.getAttribute("data-unit") === unit.value)
          && words.every(function (w) { return texts[i].indexOf(w) !== -1; });
        r.hidden = !ok;
        if (ok) shown++;
      });
      groups.forEach(function (g) { g.hidden = !g.querySelector("[data-row]:not([hidden])"); });
      if (n) n.textContent = shown === rows.length ? "" : shown + " de " + rows.length;
    }
    [q, code, unit].forEach(function (el) { if (el) el.addEventListener("input", run); });
    run();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
