// The act pages: switch between the redline and the side-by-side view, and open or close the
// unchanged units. Nothing is fetched; without this script the page shows the redline with
// the unchanged units folded, and the buttons stay hidden.
(function () {
  function start() {
    var bar = document.getElementById("am-bar");
    if (!bar) return;
    bar.hidden = false;
    var buttons = bar.querySelectorAll("[data-set-view]");
    function set(view) {
      document.body.setAttribute("data-view", view);
      Array.prototype.forEach.call(buttons, function (b) {
        b.setAttribute("aria-pressed", b.getAttribute("data-set-view") === view ? "true" : "false");
      });
    }
    Array.prototype.forEach.call(buttons, function (b) {
      b.addEventListener("click", function () { set(b.getAttribute("data-set-view")); });
    });
    var all = document.getElementById("am-open-all");
    if (all) all.addEventListener("click", function () {
      var folds = document.querySelectorAll("details.am-same");
      var any = Array.prototype.some.call(folds, function (d) { return !d.open; });
      Array.prototype.forEach.call(folds, function (d) { d.open = any; });
      all.textContent = any ? "Recolher o que não mudou" : "Mostrar o que não mudou";
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
