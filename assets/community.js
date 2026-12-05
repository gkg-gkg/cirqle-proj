/* ── Cirqle: hand-set counters ──
   1. "people in the Cirqle community": fills every [data-community] element
      with COMMUNITY_COUNT and counts it up from zero once it scrolls into view.
   2. Founding brands: fills [data-founding-taken], [data-founding-spots] and
      the [data-founding-bar] progress bars from the two numbers below. */

// ▼ Update these by hand, then bump community.js?v=N on every page that loads
//   it (index, for-brands, browse, for/*-demo via the generator) and push.
var COMMUNITY_COUNT = 87;   // total sign-ups, from the Cirqle sign-up spreadsheet
var FOUNDING_TAKEN = 3;     // founding brands onboarded so far
var FOUNDING_SPOTS = 50;    // founding spots on offer (first 12 months free)

(function () {
  'use strict';

  // Founding brands
  document.querySelectorAll('[data-founding-taken]').forEach(function (el) { el.textContent = FOUNDING_TAKEN; });
  document.querySelectorAll('[data-founding-spots]').forEach(function (el) { el.textContent = FOUNDING_SPOTS; });
  document.querySelectorAll('[data-founding-bar]').forEach(function (el) {
    el.setAttribute('aria-valuenow', FOUNDING_TAKEN);
    el.setAttribute('aria-valuemax', FOUNDING_SPOTS);
    el.querySelector('i').style.width = Math.min(100, FOUNDING_TAKEN / FOUNDING_SPOTS * 100) + '%';
  });

  // Community count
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
