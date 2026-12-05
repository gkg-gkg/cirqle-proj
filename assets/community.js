/* ── Cirqle: "people in the Cirqle community" counter ──
   Fills every [data-community] element with COMMUNITY_COUNT below and counts
   it up from zero once it scrolls into view. */

// ▼ Update this by hand: total sign-ups from the Cirqle sign-up spreadsheet.
//   Then bump community.js?v=N on the pages that load it, and push.
var COMMUNITY_COUNT = 87;

(function () {
  'use strict';

  var els = document.querySelectorAll('[data-community]');
  if (!els.length) return;

  var still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function fmt(n) { return Math.round(n).toLocaleString('en-GB'); }

  function countUp(numEl, target) {
    if (still) { numEl.textContent = fmt(target); return; }
    var start = null, ms = 1600;
    function step(t) {
      if (start === null) start = t;
      var p = Math.min((t - start) / ms, 1);
      numEl.textContent = fmt(target * (1 - Math.pow(1 - p, 3))); // ease-out
      if (p < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  els.forEach(function (el) {
    var numEl = el.querySelector('[data-community-num]');
    numEl.textContent = '0';
    el.hidden = false;
    var io = new IntersectionObserver(function (entries) {
      if (!entries[0].isIntersecting) return;
      io.disconnect();
      countUp(numEl, COMMUNITY_COUNT);
    });
    io.observe(el);
  });
})();
