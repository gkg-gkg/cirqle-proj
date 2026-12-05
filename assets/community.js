/* ── Cirqle: hand-set counters ──
   1. "people in the Cirqle community": fills every [data-community] element
      and rolls it up to COUNT once, after the visitor scrolls (see below).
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

  // Community count. Rests at COUNT - 2, then rolls COUNT - 2 → COUNT - 1 →
  // COUNT once: only after the visitor has scrolled AND the card is in view.
  // It never replays (a reload starts it again) and always lands on the real
  // figure, never above it.
  var els = document.querySelectorAll('[data-community]');
  if (!els.length) return;

  var still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function fmt(n) { return Math.round(n).toLocaleString('en-GB'); }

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

  var animate = !still && COMMUNITY_COUNT >= 2;
  var scrolled = false, cards = [];

  function maybeRun(card) {
    if (card.done || !card.inView || !scrolled) return;
    card.done = true;
    roll(card.num, COMMUNITY_COUNT - 1);
    setTimeout(function () { roll(card.num, COMMUNITY_COUNT); }, 750);
  }

  els.forEach(function (el) {
    var card = { num: el.querySelector('[data-community-num]'), inView: false, done: !animate };
    card.num.textContent = fmt(animate ? COMMUNITY_COUNT - 2 : COMMUNITY_COUNT);
    el.hidden = false;
    cards.push(card);
    if (!animate) return;
    new IntersectionObserver(function (entries) {
      card.inView = entries[0].isIntersecting;
      maybeRun(card);
    }, { threshold: 0.6 }).observe(el);
  });

  if (animate) {
    window.addEventListener('scroll', function onScroll() {
      scrolled = true;
      cards.forEach(maybeRun);
      if (cards.every(function (c) { return c.done; })) window.removeEventListener('scroll', onScroll);
    }, { passive: true });
  }
})();
