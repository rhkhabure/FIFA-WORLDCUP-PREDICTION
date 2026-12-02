// Football player page: load the career section when it was not cached yet
// (player page plan F2). The server starts fetching it in the background as
// the page is built, so this request usually finds it ready.
(function () {
  "use strict";
  var box = document.getElementById("pp-career");
  if (!box || !box.dataset.src) return;
  var tries = 0;

  function load() {
    tries += 1;
    fetch(box.dataset.src, { credentials: "same-origin", headers: { "Accept": "text/html" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.text();
      })
      .then(function (html) { box.innerHTML = html; })
      .catch(function () {
        if (tries < 3) {
          window.setTimeout(load, 2000 * tries);
        } else {
          box.innerHTML = '<p class="pp-empty">Career history is unavailable right now. Please refresh later.</p>';
        }
      });
  }

  load();
})();
