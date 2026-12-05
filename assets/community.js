/* ── Cirqle: hand-set counters ──
   1. "people in the Cirqle community": fills every [data-community] element
      and steps it up to COUNT as the visitor scrolls past (see below).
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

  // Community count. Rests at COUNT - 2 and steps up by ONE each time the
  // visitor scrolls past the card (it was well in view, then leaves): the
  // roll plays as it slides out. COUNT - 2 → COUNT - 1 on the first pass,
  // → COUNT on the second, then it stays. A reload starts again. It always
  // lands on the real figure, never above it.
  // The step reached is kept for the browser tab (sessionStorage), so moving
  // between pages carries it over; a reload or a new tab starts again.
  var els = document.querySelectorAll('[data-community]');
  if (!els.length) return;

  var still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function fmt(n) { return Math.round(n).toLocaleString('en-GB'); }

  // Shared look for every card: the number pulses with a soft glow behind it,
  // a light shimmer sweeps the card now and then, and steps roll in place.
  var style = document.createElement('style');
  style.textContent = [
    '[data-community]::after{content:"";position:absolute;inset:0;pointer-events:none;border-radius:inherit;',
    'background:linear-gradient(105deg,transparent 35%,rgba(125,211,252,.28) 50%,transparent 65%);',
    'transform:translateX(-120%);animation:ccSheen 6s ease-in-out 1.5s infinite}',
    '[data-community-num]{position:relative;animation:ccPulse 2.8s ease-in-out infinite}',
    '[data-community-num]::before{content:"";position:absolute;z-index:-1;left:50%;top:50%;width:150%;height:130%;',
    'background:radial-gradient(closest-side,rgba(56,182,255,.6),rgba(56,182,255,0));',
    'transform:translate(-50%,-50%);animation:ccGlow 2.8s ease-in-out infinite;pointer-events:none}',
    '[data-community-num].cc-roll{animation:ccRoll .6s cubic-bezier(.2,.7,.3,1),ccPulse 2.8s ease-in-out .6s infinite}',
    '@keyframes ccPulse{0%,100%{transform:scale(1)}50%{transform:scale(1.06)}}',
    '@keyframes ccGlow{0%,100%{opacity:.35;transform:translate(-50%,-50%) scale(.85)}50%{opacity:1;transform:translate(-50%,-50%) scale(1.08)}}',
    '@keyframes ccSheen{0%{transform:translateX(-120%)}30%,100%{transform:translateX(120%)}}',
    '@keyframes ccRoll{0%{transform:none;opacity:1}45%{transform:translateY(-40%);opacity:0}55%{transform:translateY(40%);opacity:0}100%{transform:none;opacity:1}}',
    '@media (prefers-reduced-motion:reduce){[data-community]::after,[data-community-num],[data-community-num]::before{animation:none}}'
  ].join('');
  document.head.appendChild(style);

  function roll(numEl, to) {
    numEl.classList.remove('cc-roll');
    void numEl.offsetWidth; // restart the animation
    numEl.classList.add('cc-roll');
    setTimeout(function () { numEl.textContent = fmt(to); }, 300); // swap mid-roll
  }

  var animate = !still && COMMUNITY_COUNT >= 2;
  var KEY = 'cirqle_community_seen';

  function savedStep() {
    try {
      var nav = performance.getEntriesByType && performance.getEntriesByType('navigation')[0];
      if (nav && nav.type === 'reload') { sessionStorage.removeItem(KEY); return null; }
      var v = JSON.parse(sessionStorage.getItem(KEY) || 'null');
      // only valid for the current count, and never above it
      if (v && v.count === COMMUNITY_COUNT && v.shown >= COMMUNITY_COUNT - 2 && v.shown <= COMMUNITY_COUNT) return v.shown;
    } catch (e) {}
    return null;
  }
  function saveStep(shown) {
    try { sessionStorage.setItem(KEY, JSON.stringify({ count: COMMUNITY_COUNT, shown: shown })); } catch (e) {}
  }
  var start = animate ? (savedStep() || COMMUNITY_COUNT - 2) : COMMUNITY_COUNT;
  var scrolled = false;
  if (animate) window.addEventListener('scroll', function () { scrolled = true; }, { passive: true });

  els.forEach(function (el) {
    var numEl = el.querySelector('[data-community-num]');
    var shown = start;
    var seen = false; // was well in view since the last step
    numEl.textContent = fmt(shown);
    el.hidden = false;
    if (!animate || shown >= COMMUNITY_COUNT) return;
    var io = new IntersectionObserver(function (entries) {
      var r = entries[0].intersectionRatio;
      if (r >= 0.6) { seen = true; return; }
      if (!seen || !scrolled) return;   // only a real scroll past counts
      seen = false;                      // leaving view: one step up
      shown += 1;
      saveStep(shown);
      roll(numEl, shown);
      if (shown >= COMMUNITY_COUNT) io.disconnect();
    }, { threshold: [0, 0.6] });
    io.observe(el);
  });
})();
