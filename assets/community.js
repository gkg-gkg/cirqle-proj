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

  // Every later time the card scrolls back into view, the number rolls up
  // COUNT - 2 → COUNT - 1 → COUNT. It always lands on the real figure, never above.
  var style = document.createElement('style');
  style.textContent = '@keyframes ccRoll{0%{transform:none;opacity:1}45%{transform:translateY(-40%);opacity:0}' +
    '55%{transform:translateY(40%);opacity:0}100%{transform:none;opacity:1}}' +
    '[data-community-num].cc-roll{animation:ccRoll .6s cubic-bezier(.2,.7,.3,1)}';
  document.head.appendChild(style);

  function roll(numEl, to) {
    numEl.classList.remove('cc-roll');
    void numEl.offsetWidth; // restart the animation
    numEl.classList.add('cc-roll');
    setTimeout(function () { numEl.textContent = fmt(to); }, 300); // swap mid-roll
  }

  function tick(numEl) {
    if (still || COMMUNITY_COUNT < 2) return;
    numEl.textContent = fmt(COMMUNITY_COUNT - 2);
    setTimeout(function () { roll(numEl, COMMUNITY_COUNT - 1); }, 250);
    setTimeout(function () { roll(numEl, COMMUNITY_COUNT); }, 1000);
  }

  els.forEach(function (el) {
    var numEl = el.querySelector('[data-community-num]');
    var seen = false, inView = false;
    numEl.textContent = '0';
    el.hidden = false;
    new IntersectionObserver(function (entries) {
      if (!entries[0].isIntersecting) { inView = false; return; }
      if (inView) return;
      inView = true;
      if (!seen) { seen = true; countUp(numEl, COMMUNITY_COUNT); }
      else tick(numEl);
    }, { threshold: 0.6 }).observe(el);
  });
})();
