/* ── Cirqle: "people in the Cirqle community" counter ──
   Fills every [data-community] element with the real follower count of our
   Instagram account, from GET /community (the backend re-scrapes it weekly).
   The element stays hidden until a real figure arrives — no fallback number.
   The figure counts up from zero once it scrolls into view. Needs api.js. */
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

  fetch(window.CIRQLE_API_BASE + '/community')
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (data) {
      var count = data && data.count;
      if (typeof count !== 'number' || count <= 0) return;
      els.forEach(function (el) {
        var numEl = el.querySelector('[data-community-num]');
        numEl.textContent = '0';
        el.hidden = false;
        var io = new IntersectionObserver(function (entries) {
          if (!entries[0].isIntersecting) return;
          io.disconnect();
          countUp(numEl, count);
        });
        io.observe(el);
      });
    })
    .catch(function () { /* stay hidden */ });
})();
