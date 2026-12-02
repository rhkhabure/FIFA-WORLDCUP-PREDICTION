// Sections loaded or refreshed after the page (player page plan F2/F3 and
// the match centre).
//   data-defer-src    load this fragment once, now (it was not cached yet)
//   data-poll-src     reload this fragment every data-poll-seconds while the
//                     tab is visible; each fragment may change the interval
//                     with <span hidden data-poll-seconds="N"> (0 stops it)
(function () {
  "use strict";

  function fetchInto(box, url) {
    return fetch(url, { credentials: "same-origin", headers: { "Accept": "text/html" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.text();
      })
      .then(function (html) {
        box.innerHTML = html;
        var marker = box.querySelector("[data-poll-seconds]");
        if (marker && box.dataset.pollSrc) box.dataset.pollSeconds = marker.dataset.pollSeconds;
      });
  }

  function loadOnce(box, tries) {
    fetchInto(box, box.dataset.deferSrc)
      .then(function () { box.removeAttribute("data-defer-src"); schedule(box); })
      .catch(function () {
        if (tries < 3) {
          window.setTimeout(function () { loadOnce(box, tries + 1); }, 2000 * tries);
        } else {
          box.innerHTML = '<p class="pp-empty">This section is unavailable right now. Please refresh later.</p>';
        }
      });
  }

  function schedule(box) {
    var seconds = parseInt(box.dataset.pollSeconds || "0", 10);
    if (!box.dataset.pollSrc || !(seconds > 0)) return;
    window.setTimeout(function () {
      if (document.hidden) { schedule(box); return; }
      fetchInto(box, box.dataset.pollSrc).catch(function () {}).then(function () { schedule(box); });
    }, seconds * 1000);
  }

  document.querySelectorAll("[data-defer-src]").forEach(function (box) { loadOnce(box, 1); });
  document.querySelectorAll("[data-poll-src]:not([data-defer-src])").forEach(schedule);
})();
