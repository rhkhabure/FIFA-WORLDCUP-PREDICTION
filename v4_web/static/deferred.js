// Sections that load after the page (player page plan F2/F3): an element
// with data-defer-src is replaced by the HTML fragment at that address. The
// server starts fetching the data in the background while building the page,
// so the request usually finds it ready.
(function () {
  "use strict";
  function load(box, tries) {
    fetch(box.dataset.deferSrc, { credentials: "same-origin", headers: { "Accept": "text/html" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.text();
      })
      .then(function (html) { box.innerHTML = html; box.removeAttribute("data-defer-src"); })
      .catch(function () {
        if (tries < 3) {
          window.setTimeout(function () { load(box, tries + 1); }, 2000 * tries);
        } else {
          box.innerHTML = '<p class="pp-empty">This section is unavailable right now. Please refresh later.</p>';
        }
      });
  }
  document.querySelectorAll("[data-defer-src]").forEach(function (box) { load(box, 1); });
})();
