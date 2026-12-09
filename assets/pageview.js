/* ── Site views ──
   Counts one page load anywhere on the site for the admin page's
   "Site views" number. Anonymous: only the path is sent. Loaded by
   enhance.js on every page, and directly by pages without it. */
(function () {
  'use strict';
  if (window.__cirqlePageview) return;   // never count a page twice
  window.__cirqlePageview = true;
  var base = window.CIRQLE_API_BASE ||
    ((location.hostname === 'localhost' || location.hostname === '127.0.0.1')
      ? 'http://localhost:8000' : 'https://api.cirqle.co.uk');
  try {
    fetch(base + '/events/pageview', {
      method: 'POST', keepalive: true,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: location.pathname })
    }).catch(function () {});
  } catch (_) { /* counting must never break the page */ }
})();
