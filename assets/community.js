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

  // Odometer: each digit sits in its own window, and a step scrolls only the
  // digits that change (85 -> 86: the 5 slides up and the 6 comes in from
  // below; 89 -> 90 rolls both). The number's gradient fill moves onto each
  // digit, because a fill clipped to the whole number can't follow moving parts.
  var style = document.createElement('style');
  style.textContent = [
    '.cc-dig{display:inline-block;height:1em;overflow:hidden;vertical-align:top}',
    '.cc-strip{display:block}',
    '.cc-strip.cc-go{transition:transform .65s cubic-bezier(.2,.7,.3,1);transform:translateY(-1em)}',
    '.cc-g{display:block;height:1em;line-height:1em;-webkit-background-clip:text;background-clip:text}'
  ].join('');
  document.head.appendChild(style);

  function glyph(ch, fill) {
    var g = document.createElement('span');
    g.className = 'cc-g';
    g.textContent = ch;
    if (fill) { g.style.backgroundImage = fill; g.style.color = 'transparent'; }
    return g;
  }

  // Draws `text` as digit windows. With `from`, changed digits start on the
  // old value and scroll up to the new one.
  function draw(numEl, text, from) {
    var fill = numEl._ccFill;
    if (fill === undefined) {
      var bg = getComputedStyle(numEl).backgroundImage;
      fill = numEl._ccFill = (bg && bg !== 'none') ? bg : '';
      if (fill) { numEl.style.backgroundImage = 'none'; numEl.style.color = 'inherit'; }
    }
    if (from) from = from.length < text.length
      ? new Array(text.length - from.length + 1).join(' ') + from : from;
    numEl.setAttribute('aria-label', text);
    numEl.textContent = '';
    var moving = [];
    for (var i = 0; i < text.length; i++) {
      var dig = document.createElement('span');
      dig.className = 'cc-dig';
      dig.setAttribute('aria-hidden', 'true');
      var strip = document.createElement('span');
      strip.className = 'cc-strip';
      if (from && from[i] !== text[i]) {
        strip.appendChild(glyph(from[i] === ' ' ? '\u00a0' : from[i], fill));
        moving.push(strip);
      }
      strip.appendChild(glyph(text[i], fill));
      dig.appendChild(strip);
      numEl.appendChild(dig);
    }
    if (!moving.length) return;
    void numEl.offsetWidth; // start from the old digit
    moving.forEach(function (strip) {
      strip.classList.add('cc-go');
      strip.addEventListener('transitionend', function () {
        strip.classList.remove('cc-go');
        if (strip.children.length > 1) strip.removeChild(strip.firstChild);
      }, { once: true });
    });
  }

  function roll(numEl, from, to) { draw(numEl, fmt(to), fmt(from)); }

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
    var shown = start;      // the step reached
    var onScreen = start;   // what the card displays; catches up while in view
    var seen = false;       // was well in view since the last step
    var wait = null;        // pending catch-up roll
    el.hidden = false;
    draw(numEl, fmt(shown));
    if (!animate || shown >= COMMUNITY_COUNT) return;
    var io = new IntersectionObserver(function (entries) {
      var r = entries[0].intersectionRatio;
      if (r >= 0.6) {
        seen = true;
        // Back in view with a step it hasn't shown yet: hold the old number
        // for a second so the visitor sees it, then roll up.
        if (onScreen < shown && !wait) wait = setTimeout(function () {
          wait = null;
          roll(numEl, onScreen, shown);
          onScreen = shown;
          if (onScreen >= COMMUNITY_COUNT) io.disconnect();
        }, 1000);
        return;
      }
      if (wait) { clearTimeout(wait); wait = null; }   // left before it rolled
      if (!seen || !scrolled) return;   // only a real scroll past counts
      seen = false;                      // leaving view: one step up
      if (shown < COMMUNITY_COUNT) { shown += 1; saveStep(shown); }
    }, { threshold: [0, 0.6] });
    io.observe(el);
  });
})();
