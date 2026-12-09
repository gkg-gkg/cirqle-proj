/* ── Cirqle shared UI behaviours (loaded site-wide) ──
   Self-contained & idempotent: injects its own elements, so no
   per-page markup is required. Heavy effects are skipped on touch
   devices and when the user prefers reduced motion. */
(function () {
  'use strict';

  // ── Site views: count this page load (admin "Site views") ──
  var pv = document.createElement('script');
  pv.src = '/assets/pageview.js?v=1';
  pv.async = true;
  document.head.appendChild(pv);

  var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ── Scroll progress bar ──
  var bar = document.getElementById('scrollProgress');
  if (!bar) {
    bar = document.createElement('div');
    bar.className = 'scroll-progress';
    bar.id = 'scrollProgress';
    document.body.appendChild(bar);
  }
  function onScroll() {
    var max = document.documentElement.scrollHeight - window.innerHeight;
    bar.style.width = (max > 0 ? (window.scrollY / max) * 100 : 0) + '%';
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();

  // ── Nav: hairline + shadow once the page scrolls ──
  var nav = document.querySelector('.nav');
  if (nav) {
    var onNavScroll = function () {
      nav.classList.toggle('scrolled', window.scrollY > 8);
    };
    window.addEventListener('scroll', onNavScroll, { passive: true });
    onNavScroll();
  }

  // ── Current page + session ──
  // Pages are addressed without .html (GitHub Pages serves /browse from
  // browse.html), and an old .html link still arrives here — so strip it.
  var here = (location.pathname.split('/').pop() || 'index').replace(/\.html$/, '');
  if (/\.html$/.test(location.pathname) && history.replaceState) {
    history.replaceState(null, '', location.pathname.replace(/(index)?\.html$/, '') + location.search + location.hash);
  }
  // Links to the home page are "/"; compare every link by bare page name.
  var pageOf = function (href) { var h = (href || '').split(/[?#]/)[0].replace(/^\//, '').replace(/\.html$/, ''); return h || 'index'; };
  var session = null;
  try {
    session = JSON.parse(
      localStorage.getItem('cirqle_session') ||
      sessionStorage.getItem('cirqle_session') || 'null'
    );
  } catch (e) { /* ignore malformed session */ }

  // ── Consistent top banner across the main site ──
  // Centre = Browse deals + the audience pair, For customers / For brands;
  // right = My Account / Dashboard chips. "For customers" points at the home
  // page, because the home page IS the customer side — so on index.html it
  // marks itself as current, and anyone who wandered into for-brands.html has
  // a visible way back.
  // How it works is deliberately NOT here: it hangs off the "How it works"
  // buttons in the page body, and nowhere else.
  // The chip for the page you're on is hidden, and there's no sign-out chip
  // (sign-out lives on the account page). Skipped on the auth pages + merchant
  // portal, which keep their own navs.
  var SPECIAL_NAV = { 'signin': 1, 'signup': 1, 'merchant': 1, 'reset-password': 1 };
  if (nav && !SPECIAL_NAV[here]) {
    var navLinks = nav.querySelector('.nav-links');
    if (!navLinks) {
      navLinks = document.createElement('ul');
      navLinks.className = 'nav-links';
      var logoEl = nav.querySelector('.logo');
      if (logoEl) logoEl.insertAdjacentElement('afterend', navLinks);
      else nav.insertBefore(navLinks, nav.firstChild);
    }
    navLinks.innerHTML =
      '<li><a href="browse">Browse deals</a></li>' +
      '<li><a href="/">For customers</a></li>' +
      '<li><a href="for-brands">For brands</a></li>';

    var cta = nav.querySelector('.nav-cta');
    if (!cta) { cta = document.createElement('div'); cta.className = 'nav-cta'; nav.appendChild(cta); }
    // Pages with their own hand-built avatar+name block (feed/dashboard/account/
    // receipt) own their .nav-cta already — don't blow it away from under them.
    if (!cta.querySelector('.nav-user')) {
      if (session) {
        var chips = '';
        if (here !== 'dashboard') chips += '<a href="dashboard" class="btn btn-sm">My Account</a>';
        if (here !== 'feed')      chips += '<a href="feed" class="btn btn-sm btn-ink">Dashboard</a>';
        cta.innerHTML = chips;
      } else {
        // Signed out: neither chip has anywhere real to go (both just bounce
        // to sign-in), so showing "My Account" / "Dashboard" was promising
        // pages that don't exist yet for this visitor. One honest button.
        cta.innerHTML = '<a href="signin" class="btn btn-sm">Sign In</a>';
      }
    }
  }

  // ── Mark the current page's centre link ──
  document.querySelectorAll('.nav-links a').forEach(function (a) {
    if (pageOf(a.getAttribute('href')) === here) a.setAttribute('aria-current', 'page');
  });

  // ── Auth-aware nav (for pages keeping their own data-auth chips) ──
  document.querySelectorAll('[data-auth="out"]').forEach(function (el) {
    if (session) el.style.display = 'none';
  });
  document.querySelectorAll('[data-auth="in"]').forEach(function (el) {
    el.style.display = session ? '' : 'none';
  });

  // ── Mobile menu: burger + dropdown injected into the nav ──
  // .nav-links is hidden under 900px, so phones get a proper menu with the
  // core site links plus auth-aware account links. Idempotent + self-contained.
  if (nav && !document.getElementById('navBurger')) {
    var burger = document.createElement('button');
    burger.className = 'nav-burger';
    burger.id = 'navBurger';
    burger.type = 'button';
    burger.setAttribute('aria-label', 'Open menu');
    burger.setAttribute('aria-expanded', 'false');
    burger.innerHTML = '<span></span>';
    nav.appendChild(burger);

    var menu = document.createElement('div');
    menu.className = 'nav-menu';
    menu.id = 'navMenu';
    // Two groups, split by a divider: where to go, then about us.
    var links = [
      ['browse', 'Browse deals'],
      ['/', 'For customers'],
      ['for-brands', 'For brands'],
    ];
    var infoLinks = [
      ['about', 'About'],
      ['help', 'Help centre'],
    ];
    var authLinks = session
      ? [['dashboard', 'My Account'], ['feed', 'Dashboard'], ['account', 'Account details']]
      : [['signin', 'Sign in'], ['signup', 'Sign up']];
    menu.innerHTML =
      links.map(function (l) { return '<a href="' + l[0] + '">' + l[1] + '</a>'; }).join('') +
      '<div class="nav-menu-divider"></div>' +
      infoLinks.map(function (l) { return '<a href="' + l[0] + '">' + l[1] + '</a>'; }).join('') +
      '<div class="nav-menu-divider"></div>' +
      authLinks.map(function (l) { return '<a href="' + l[0] + '">' + l[1] + '</a>'; }).join('') +
      (session ? '<a href="#" id="menuSignOut">Sign out</a>' : '');
    document.body.appendChild(menu);

    var so = document.getElementById('menuSignOut');
    if (so) {
      so.addEventListener('click', function (e) {
        e.preventDefault();
        localStorage.removeItem('cirqle_session');
        sessionStorage.removeItem('cirqle_session');
        window.location.href = '/';
      });
    }

    // mark the current page in the menu
    menu.querySelectorAll('a').forEach(function (a) {
      if (pageOf(a.getAttribute('href')) === here) {
        a.setAttribute('aria-current', 'page');
      }
    });

    var closeMenu = function () {
      menu.classList.remove('open');
      burger.classList.remove('open');
      burger.setAttribute('aria-expanded', 'false');
    };
    burger.addEventListener('click', function (e) {
      e.stopPropagation();
      var open = menu.classList.toggle('open');
      burger.classList.toggle('open', open);
      burger.setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('click', function (e) {
      if (menu.classList.contains('open') && !menu.contains(e.target)) closeMenu();
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeMenu();
    });
  }

  // ── Site footer: one structure on every page, built here like the nav ──
  // Grouped by who it's for (shoppers / brands), then the company, then the
  // account; legal sits in the bottom bar. Portal, admin and one-off email-link
  // pages keep a bare layout.
  var NO_FOOTER = { 'admin': 1, 'merchant': 1, 'merchant-set-password': 1, 'reset-password': 1, 'verify-email': 1 };
  if (!NO_FOOTER[here]) {
    var footer = document.querySelector('footer.footer');
    if (!footer) { footer = document.createElement('footer'); footer.className = 'footer'; document.body.appendChild(footer); }
    var col = function (title, items) {
      return '<div class="footer-col"><h4>' + title + '</h4><ul class="footer-links">' +
        items.map(function (l) { return '<li><a href="' + l[0] + '">' + l[1] + '</a></li>'; }).join('') +
        '</ul></div>';
    };
    footer.innerHTML =
      '<div class="footer-inner"><div class="footer-top">' +
        '<div><a href="/" class="footer-logo">cirqle</a>' +
        '<p class="footer-desc">Cashback for sharing what you buy with your friends, on Instagram or in&#8209;person.</p>' +
        '<div class="footer-social"><a class="social-link" href="https://www.instagram.com/cirqle.co.uk/" target="_blank" rel="noopener" aria-label="Cirqle on Instagram"><i class="ico ico-instagram"></i></a></div></div>' +
        col('For shoppers', [['how-it-works', 'How it works'], ['browse', 'Browse deals'], ['receipt', 'Upload a receipt'], ['affiliates', 'Referrals'], ['leaderboard', 'Leaderboard']]) +
        col('For brands', [['for-brands', 'Cirqle for brands'], ['for-brands-verification', 'How we check receipts'], ['contact', 'Apply to partner'], ['merchant', 'Merchant sign in']]) +
        col('Company', [['about', 'About us'], ['help', 'Help centre &amp; FAQ'], ['mailto:hello@cirqle.co.uk', 'Contact us']]) +
        col('Your account', session
          ? [['dashboard', 'My account'], ['feed', 'Dashboard'], ['account', 'Account details']]
          : [['signup', 'Sign up'], ['signin', 'Sign in']]) +
      '</div><div class="footer-bottom">' +
        '<p>&copy; ' + new Date().getFullYear() + ' Cirqle. All rights reserved. Made in London.</p>' +
        '<div class="footer-legal"><a href="privacy">Privacy</a><a href="terms">Terms</a><a href="cookies">Cookies</a></div>' +
      '</div></div>';
  }

  // ── "Example listings" warnings: tap the headline to show the detail ──
  document.querySelectorAll('.preview-note-head').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var open = btn.getAttribute('aria-expanded') === 'true';
      btn.setAttribute('aria-expanded', String(!open));
      btn.closest('.preview-note').classList.toggle('open', !open);
    });
  });

  // ── Scroll reveal ──
  var revealEls = document.querySelectorAll('.reveal');
  if (revealEls.length) {
    if (reduceMotion || !('IntersectionObserver' in window)) {
      revealEls.forEach(function (el) { el.classList.add('visible'); });
    } else {
      var obs = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (e.isIntersecting) { e.target.classList.add('visible'); obs.unobserve(e.target); }
        });
      }, { threshold: 0.12, rootMargin: '0px 0px -40px 0px' });
      revealEls.forEach(function (el) { obs.observe(el); });
    }
  }

  // ── Back to top — floating ring, appears after two screens ──
  var topBtn = document.getElementById('backTop');
  if (!topBtn) {
    topBtn = document.createElement('button');
    topBtn.className = 'back-top';
    topBtn.id = 'backTop';
    topBtn.type = 'button';
    topBtn.setAttribute('aria-label', 'Back to top');
    topBtn.innerHTML = '&#8593;';
    document.body.appendChild(topBtn);
    topBtn.addEventListener('click', function () {
      window.scrollTo({ top: 0, behavior: reduceMotion ? 'auto' : 'smooth' });
    });
  }
  var onTopScroll = function () {
    topBtn.classList.toggle('show', window.scrollY > window.innerHeight * 1.5);
  };
  window.addEventListener('scroll', onTopScroll, { passive: true });
  onTopScroll();

  // ── Global toast helper ──
  window.cirqleToast = function (msg) {
    var t = document.getElementById('toast');
    if (!t) {
      t = document.createElement('div');
      t.className = 'toast';
      t.id = 'toast';
      t.setAttribute('role', 'status');
      document.body.appendChild(t);
    }
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(t._timer);
    t._timer = setTimeout(function () { t.classList.remove('show'); }, 3000);
  };

  // ── Pointer-driven polish (skip on touch / reduced motion) ──
  var finePointer = window.matchMedia('(pointer: fine)').matches;
  if (!finePointer || reduceMotion) return;

  // Card spotlight: feed cursor position to CSS (--mx / --my) so the
  // wash + lit border ring in cirqle.css track the pointer. Delegated
  // so cards injected later (deals grids, feeds) work automatically.
  document.addEventListener('pointermove', function (e) {
    var el = e.target && e.target.closest
      ? e.target.closest('.card-hover, .spot')
      : null;
    if (!el) return;
    var r = el.getBoundingClientRect();
    el.style.setProperty('--mx', (e.clientX - r.left) + 'px');
    el.style.setProperty('--my', (e.clientY - r.top) + 'px');
  }, { passive: true });

  // Sticker lift on hover
  document.querySelectorAll('.sticker').forEach(function (s) {
    s.addEventListener('mouseenter', function () {
      s.style.transition = 'transform .3s cubic-bezier(.34,1.56,.64,1)';
      s.style.transform = 'scale(1.06)';
    });
    s.addEventListener('mouseleave', function () { s.style.transform = ''; });
  });

  // Coin flip on hover
  document.querySelectorAll('.coin').forEach(function (c) {
    c.addEventListener('mouseenter', function () {
      c.style.transition = 'transform .5s cubic-bezier(.34,1.56,.64,1)';
      c.style.transform = 'rotateY(360deg)';
      setTimeout(function () { c.style.transform = ''; }, 520);
    });
  });
})();
