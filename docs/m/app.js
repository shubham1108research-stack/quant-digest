// The phone site. Reads /m/feed.json (a trimmed recent window written by
// portal.build), keeps Saved in the same localStorage key and /api/saved store
// as the desktop portal so a star on the phone shows up at the desk, and asks
// /api/msearch for whole-archive keyword search. Nothing here calls a model.
(function () {
  'use strict';

  var CATS = ['Tier 1 — top journals', 'Tier 2 — field & practitioner journals',
    'Preprints & working papers', 'Practitioner & blogs'];
  var SLEEVE_FALLBACK = {
    trend_cta: 'Trend / CTA', carry: 'Carry', fx: 'FX', rates_credit: 'Rates & credit',
    commodities: 'Commodities', macro_regime: 'Macro regime', cross_asset: 'Cross-asset',
    vol_options: 'Vol & options', equity_xs: 'Equity cross-section', microstructure: 'Microstructure'
  };
  var PAGE = 40;

  var FEED = { items: [], sleeves: {} };
  var BYUID = {};
  var SAVED = {};
  var SHOW = {};               // per-view "show more" counters
  var SHOW_HIDDEN = false;     // reveal off-topic rows in Recent
  var LAST_Q = '', ARCHIVE_HITS = null, ARCHIVE_MSG = '';
  var LIST_SCROLL = 0;

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var day = function (x) { return String(x.seen || x.date || '').slice(0, 10); };
  var catOf = function (x) {
    return x.tier === 'T1' ? 0 : x.tier === 'T2' ? 1 : String(x.section) === '4' ? 3 : 2;
  };
  var band = function (s) { return s >= 70 ? 'var(--strong)' : s >= 45 ? 'var(--medium)' : 'var(--low)'; };
  // A paper found by several feeds carries them all ("SSRN (via OpenAlex),journal:
  // Journal of Finance"); the journal is the one worth showing.
  var src = function (x) {
    var parts = String(x.source || '').split(',').map(function (s) { return s.trim(); }).filter(Boolean);
    var j = parts.filter(function (s) { return s.indexOf('journal:') === 0; })[0];
    var s = j || parts[0] || '';
    return s.replace(/^journal:/, '').replace(/^topic:/, 'topic · ');
  };
  var sleeveLabel = function (k) { return (FEED.sleeves && FEED.sleeves[k]) || SLEEVE_FALLBACK[k] || k; };
  var isPrac = function (x) { return String(x.section) === '4'; };

  // ---- saved (shared with the desktop portal) -------------------------------
  try { SAVED = JSON.parse(localStorage.getItem('qd_saved_v1') || '{}'); } catch (e) { SAVED = {}; }
  function persistSaved() {
    try { localStorage.setItem('qd_saved_v1', JSON.stringify(SAVED)); } catch (e) {}
    $('savedN').textContent = Object.keys(SAVED).length;
  }
  function pushSaved() {
    fetch('/api/saved', { method: 'POST', credentials: 'same-origin',
      headers: { 'content-type': 'application/json' }, body: JSON.stringify(SAVED) }).catch(function () {});
  }
  function pullSaved() {
    fetch('/api/saved', { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (remote) {
      var k; for (k in remote) if (Object.prototype.hasOwnProperty.call(remote, k)) SAVED[k] = remote[k];
      persistSaved(); pushSaved();
      if (view() === 'saved') render();
    }).catch(function () { /* preview host or offline: this browser's copy still works */ });
  }
  function toggleSave(uid) {
    var x = BYUID[uid]; if (!x || !x.url) return;
    if (SAVED[x.url]) delete SAVED[x.url];
    else { var c = {}, k; for (k in x) c[k] = x[k]; c._savedAt = Date.now(); SAVED[x.url] = c; }
    persistSaved(); pushSaved();
  }
  var isSaved = function (x) { return !!(x && x.url && SAVED[x.url]); };

  // ---- rows ------------------------------------------------------------------
  function remember(x) { if (x && x.uid && !BYUID[x.uid]) BYUID[x.uid] = x; return x; }
  function row(x, lead) {
    remember(x);
    var s = x.score != null ? Math.round(x.score) : null;
    var top = s != null
      ? '<span class="sc" style="color:' + band(s) + '">' + s + '</span>'
      : '<span class="ntag">' + (isPrac(x) ? 'practitioner' : 'not yet scored') + '</span>';
    var cap = [];
    if (x.has_fulltext) cap.push('full text');
    if (x.consensus_n > 1) cap.push(x.consensus_n + '× ' + (x.consensus_agree === false ? 'split' : 'agree'));
    var watch = x.watchlist ? '<span class="wtag">★ ' + esc(x.watchlist_author || 'watched') + '</span>' : '';
    var sl = (x.sleeves || []).filter(function (k) { return k !== 'other'; }).slice(0, 3);
    var chips = sl.map(function (k) {
      return '<span class="chip' + ((x.desk_fit || 0) >= 2 ? ' fit' : '') + '">' + esc(sleeveLabel(k)) + '</span>';
    });
    if ((x.desk_fit || 0) >= 2) chips.push('<span class="chip solid">desk ' + x.desk_fit + '/3</span>');
    return '<div class="row' + (lead ? ' lead' : '') + '" data-uid="' + esc(x.uid) + '">' +
      '<div class="row-top">' + top +
      (cap.length ? '<span class="meta-cap">' + esc(cap.join(' · ')) + '</span>' : '') + watch +
      '<span class="grow"></span>' +
      '<button class="star' + (isSaved(x) ? ' on' : '') + '" data-star="' + esc(x.uid) + '" aria-label="Save">' +
      (isSaved(x) ? '★' : '☆') + '</button></div>' +
      '<div class="t">' + esc(x.title) + '</div>' +
      '<div class="by"><b>' + esc(src(x)) + '</b>' + (x.authors ? ' · ' + esc(String(x.authors).slice(0, 120)) : '') + '</div>' +
      (chips.length ? '<div class="chips">' + chips.join('') + '</div>' : '') +
      '</div>';
  }
  function moreButton(v, shown, total) {
    return shown < total
      ? '<button class="more-btn" data-more="' + v + '">Show ' + Math.min(PAGE, total - shown) + ' more · ' + (total - shown) + ' left</button>'
      : '';
  }
  var byScore = function (a, b) {
    var sa = a.score == null ? -1 : a.score, sb = b.score == null ? -1 : b.score;
    return sb - sa || day(b).localeCompare(day(a));
  };
  var byDate = function (a, b) { return String(b.date || b.seen || '').localeCompare(String(a.date || a.seen || '')); };
  function fmtDay(iso) {
    var d = new Date(iso + 'T12:00:00');
    if (isNaN(d)) return iso;
    return d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });
  }

  // ---- views -----------------------------------------------------------------
  function viewRecent() {
    var items = FEED.items;
    if (!items.length) return '<div class="note">No papers in the feed yet.</div>';
    var latest = items.reduce(function (m, x) { return day(x) > m ? day(x) : m; }, '');
    var cut = new Date(new Date(latest + 'T12:00:00').getTime() - 6 * 864e5).toISOString().slice(0, 10);
    var week = items.filter(function (x) { return day(x) >= cut; });
    var hidden = week.filter(function (x) { return x.relevance_category === 'off_topic'; });
    var shown = SHOW_HIDDEN ? week : week.filter(function (x) { return x.relevance_category !== 'off_topic'; });
    var html = '<div class="dateline">' + esc(fmtDay(latest)) + ' <span>· last 7 days · ' + shown.length + ' papers' +
      (hidden.length ? ' · </span><button data-act="hidden">' + (SHOW_HIDDEN ? 'hide ' : 'show ') + hidden.length +
        ' low-relevance</button>' : '</span>') + '</div>';
    var limit = SHOW.recent || PAGE * 2, n = 0;
    CATS.forEach(function (label, ci) {
      var g = shown.filter(function (x) { return catOf(x) === ci; }).sort(ci === 3 ? byDate : byScore);
      if (!g.length || n >= limit) return;
      var take = g.slice(0, Math.max(0, limit - n)); n += take.length;
      html += '<div class="group"><span>' + esc(label) + '</span><span>' + g.length + '</span></div>' +
        take.map(function (x, i) { return row(x, ci === 0 && i === 0); }).join('');
    });
    return html + moreButton('recent', n, shown.length);
  }
  function viewDesk() {
    var g = FEED.items.filter(function (x) { return (x.desk_fit || 0) >= 2; })
      .sort(function (a, b) { return (b.desk_fit || 0) - (a.desk_fit || 0) || byScore(a, b); });
    var limit = SHOW.desk || PAGE;
    return '<div class="dateline">For the desk <span>· desk fit 2–3 · last ' + (FEED.window_days || 30) + ' days · ' + g.length + '</span></div>' +
      (g.length ? g.slice(0, limit).map(function (x) { return row(x); }).join('') : '<div class="note">Nothing rated for the desk in this window.</div>') +
      moreButton('desk', Math.min(limit, g.length), g.length);
  }
  function viewWatched() {
    var g = FEED.items.filter(function (x) { return x.watchlist; }).sort(byDate);
    var limit = SHOW.watched || PAGE;
    return '<div class="dateline">Watched authors <span>· ' + g.length + '</span></div>' +
      (g.length ? g.slice(0, limit).map(function (x) { return row(x); }).join('') : '<div class="note">No watched authors in this window.</div>') +
      moreButton('watched', Math.min(limit, g.length), g.length);
  }
  function viewSaved() {
    var g = Object.keys(SAVED).map(function (k) { return SAVED[k]; })
      .sort(function (a, b) { return (b._savedAt || 0) - (a._savedAt || 0); });
    g.forEach(function (x) { if (!x.uid) x.uid = 'url:' + x.url; remember(x); });
    return '<div class="dateline">Saved <span>· ' + g.length + ' · shared with the desktop site</span></div>' +
      (g.length ? g.map(function (x) { return row(x); }).join('') : '<div class="note">Nothing saved yet — tap ☆ on any paper.</div>');
  }
  function localSearch(q) {
    var terms = q.toLowerCase().split(/\s+/).filter(function (t) { return t.length > 1; });
    if (!terms.length) return [];
    return FEED.items.filter(function (x) {
      var h = (x.title + ' ' + (x.summary || '') + ' ' + (x.authors || '') + ' ' + (x.source || '') + ' ' + (x.topic || '')).toLowerCase();
      return terms.every(function (t) { return h.indexOf(t) >= 0; });
    }).sort(byScore).slice(0, 50);
  }
  function viewSearch() {
    var html = '<form class="sbox" id="sform"><input id="q" type="search" enterkeyhint="search" autocomplete="off" ' +
      'placeholder="carry, term premium, trend…" value="' + esc(LAST_Q) + '"><button type="submit">Search</button></form>';
    if (!LAST_Q) return html + '<div class="note">Searches the last ' + (FEED.window_days || 30) + ' days instantly. ' +
      'Then tap “Search all” for the whole archive (keyword search, no AI).</div>';
    var hits = localSearch(LAST_Q);
    html += '<div class="group"><span>Last ' + (FEED.window_days || 30) + ' days</span><span>' + hits.length + '</span></div>' +
      (hits.length ? hits.map(function (x) { return row(x); }).join('') : '<div class="note">No recent match.</div>');
    if (ARCHIVE_HITS) {
      html += '<div class="group"><span>Whole archive</span><span>' + ARCHIVE_HITS.length + '</span></div>' +
        (ARCHIVE_HITS.length ? ARCHIVE_HITS.map(function (x) { return row(x); }).join('') : '<div class="note">No archive match.</div>');
    } else {
      html += ARCHIVE_MSG ? '<div class="note">' + esc(ARCHIVE_MSG) + '</div>'
        : '<button class="more-btn" data-act="archive">Search all ' + (FEED.n_total ? FEED.n_total.toLocaleString('en-GB') + ' ' : '') + 'papers</button>';
    }
    return html;
  }
  function searchArchive() {
    ARCHIVE_MSG = 'Searching the archive…'; render();
    fetch('/api/msearch?q=' + encodeURIComponent(LAST_Q), { credentials: 'same-origin' })
      .then(function (r) {
        if (r.status === 403) throw new Error('host');
        if (!r.ok) throw new Error('status ' + r.status);
        return r.json();
      }).then(function (j) {
        ARCHIVE_MSG = '';
        ARCHIVE_HITS = (j.results || []).map(function (r) {
          return { uid: r.uid, title: r.title, authors: r.authors, source: r.venue, url: r.url,
            date: r.date, seen: r.date, score: r.score, relevance_category: r.category, topic: r.topic,
            sleeves: r.sleeves, summary: r.summary, has_fulltext: r.has_fulltext, _fromArchive: true };
        });
        render();
      }).catch(function (e) {
        ARCHIVE_HITS = null;
        ARCHIVE_MSG = String(e.message) === 'host'
          ? 'Whole-archive search answers only on the main site address, not on a preview link.'
          : 'Archive search failed (' + e.message + '). If you were away a while, reload to sign in again.';
        render();
      });
  }

  // ---- paper view ------------------------------------------------------------
  function pdfOf(x) {
    var u = String(x.url || ''), m;
    if (x.pdf_url) return x.pdf_url;
    if ((m = u.match(/arxiv\.org\/abs\/([^?#]+)/))) return 'https://arxiv.org/pdf/' + m[1];
    if ((m = u.match(/nber\.org\/papers\/(w\d+)/))) return 'https://www.nber.org/system/files/working_papers/' + m[1] + '/' + m[1] + '.pdf';
    if (/\.pdf($|\?)/i.test(u)) return u;
    return '';
  }
  function bar(label, val, pct) {
    return '<div class="bar"><span>' + esc(label) + '</span><b>' + esc(val) + '</b><i><u style="width:' +
      Math.max(0, Math.min(100, pct)) + '%"></u></i></div>';
  }
  function showPaper(uid) {
    var x = BYUID[uid];
    var p = $('paper');
    if (!x) {
      p.innerHTML = '<div class="pbar"><button data-act="back">‹ Back</button></div><div class="pbody"><div class="note">' +
        'That paper is not in the phone feed. Search for it, or open the full site.</div></div>';
      p.hidden = false; return;
    }
    var lvl = function (v) { return v == null ? '–' : v + '/3'; };
    var pct = function (v) { return v == null ? '–' : Math.round(v * 100) + '%'; };
    var has = x.generality != null || x.contribution != null || x.testability != null || x.relevance_posterior != null;
    var rub = has ? bar('Relevance (vs history)', pct(x.relevance_posterior), (x.relevance_posterior || 0) * 100) +
      bar('Generality', lvl(x.generality), (x.generality || 0) / 3 * 100) +
      bar('Contribution' + (x.novelty_type && x.novelty_type !== 'none' ? ' (' + x.novelty_type + ')' : ''), lvl(x.contribution), (x.contribution || 0) / 3 * 100) +
      bar('Testability', lvl(x.testability), (x.testability || 0) / 3 * 100) +
      bar('Novelty vs history', pct(x.novelty_posterior), (x.novelty_posterior || 0) * 100) +
      bar('Desk fit', lvl(x.desk_fit), (x.desk_fit || 0) / 3 * 100) : '';
    var pdf = pdfOf(x);
    var sl = (x.sleeves || []).filter(function (k) { return k !== 'other'; })
      .map(function (k) { return '<span class="chip">' + esc(sleeveLabel(k)) + '</span>'; }).join('');
    var kick = [src(x), String(x.date || x.seen || '').slice(0, 10), x.topic].filter(Boolean).join(' · ');
    p.innerHTML = '<div class="pbar"><button data-act="back">‹ Back</button>' +
      '<button class="star' + (isSaved(x) ? ' on' : '') + '" data-star="' + esc(x.uid) + '" aria-label="Save">' + (isSaved(x) ? '★' : '☆') + '</button></div>' +
      '<div class="pbody"><div class="kick">' + esc(kick) + '</div>' +
      '<h1>' + esc(x.title) + '</h1>' + (x.authors ? '<div class="auth">' + esc(x.authors) + '</div>' : '') +
      '<div class="acts">' +
      (x.url ? '<a class="btn primary" href="' + esc(x.url) + '" target="_blank" rel="noopener">Open paper</a>' : '') +
      (pdf ? '<a class="btn" href="' + esc(pdf) + '" target="_blank" rel="noopener">PDF</a>' : '') +
      '<a class="btn" href="/?desktop=1">Full site</a></div>' +
      (x.summary ? '<p class="lede">' + esc(x.summary) + '</p>' : '') +
      (sl ? '<div class="chips" style="margin-top:14px">' + sl + '</div>' : '') +
      (has ? '<div class="rubric-h"><span>Rubric</span><em>' + (x.score != null ? Math.round(x.score) + ' / 100 rating' : 'unrated') + '</em></div>' + rub : '') +
      '<div class="pfoot">' + (x.score == null ? (isPrac(x) ? 'Practitioner post — listed as-is, not scored.' : 'Not scored yet — it is in the daily scoring queue.')
        : 'Scores are a rubric judgment — skim, don’t trust blindly.') + '</div></div>';
    p.hidden = false; p.scrollTop = 0;
  }

  // ---- routing ---------------------------------------------------------------
  function route() { return (location.hash || '#/recent').slice(2); }
  function view() { var r = route(); return r.indexOf('p/') === 0 ? 'paper' : (r || 'recent'); }
  var VIEWS = { recent: viewRecent, desk: viewDesk, watched: viewWatched, search: viewSearch, saved: viewSaved };
  function render() {
    var r = route();
    if (r.indexOf('p/') === 0) { showPaper(decodeURIComponent(r.slice(2))); return; }
    var wasPaper = !$('paper').hidden;
    $('paper').hidden = true;
    var v = VIEWS[r] ? r : 'recent';
    Array.prototype.forEach.call(document.querySelectorAll('#tabs a'), function (a) {
      a.classList.toggle('on', a.getAttribute('data-v') === v);
    });
    $('list').innerHTML = VIEWS[v]();
    if (wasPaper) window.scrollTo(0, LIST_SCROLL);
    if (v === 'search' && !LAST_Q) { var q = $('q'); if (q) q.focus(); }
  }
  window.addEventListener('hashchange', render);

  document.addEventListener('click', function (ev) {
    var t = ev.target, el;
    if ((el = t.closest('[data-star]'))) {
      ev.preventDefault(); ev.stopPropagation();
      var uid = el.getAttribute('data-star'); toggleSave(uid);
      var on = isSaved(BYUID[uid]);
      Array.prototype.forEach.call(document.querySelectorAll('[data-star="' + CSS.escape(uid) + '"]'), function (b) {
        b.classList.toggle('on', on); b.textContent = on ? '★' : '☆';
      });
      if (view() === 'saved' && !on) render();
      return;
    }
    if ((el = t.closest('[data-act]'))) {
      var a = el.getAttribute('data-act');
      if (a === 'back') { if (history.length > 1) history.back(); else location.hash = '#/recent'; }
      else if (a === 'hidden') { SHOW_HIDDEN = !SHOW_HIDDEN; render(); }
      else if (a === 'archive') searchArchive();
      return;
    }
    if ((el = t.closest('[data-more]'))) {
      var v = el.getAttribute('data-more');
      SHOW[v] = (SHOW[v] || (v === 'recent' ? PAGE * 2 : PAGE)) + PAGE; render(); return;
    }
    if ((el = t.closest('.row'))) {
      LIST_SCROLL = window.scrollY;
      location.hash = '#/p/' + encodeURIComponent(el.getAttribute('data-uid'));
      return;
    }
    if (t.id === 'moreBtn') { $('sheet').hidden = false; return; }
    if (t.id === 'sheet') { $('sheet').hidden = true; return; }
  });
  document.addEventListener('submit', function (ev) {
    if (ev.target.id !== 'sform') return;
    ev.preventDefault();
    LAST_Q = $('q').value.trim(); ARCHIVE_HITS = null; ARCHIVE_MSG = '';
    render();
  });

  // "Use the desktop site" is remembered, so a phone that chose it is not
  // bounced back here by the redirect on the desktop page.
  Array.prototype.forEach.call(document.querySelectorAll('a[href="/?desktop=1"]'), function (a) {
    a.addEventListener('click', function () { try { localStorage.setItem('qd_desktop', '1'); } catch (e) {} });
  });

  // ---- theme -----------------------------------------------------------------
  function isDark() {
    var t = document.documentElement.dataset.theme;
    return t ? t === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches;
  }
  function paintThemeBtn() { $('themeBtn').textContent = isDark() ? 'Light' : 'Dark'; }
  $('themeBtn').addEventListener('click', function () {
    var next = isDark() ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('qd_m_theme', next); } catch (e) {}
    paintThemeBtn();
  });
  paintThemeBtn();

  // ---- boot ------------------------------------------------------------------
  persistSaved();
  render();
  fetch('/m/feed.json', { credentials: 'same-origin', cache: 'no-cache' })
    .then(function (r) {
      if (!r.ok) throw new Error('status ' + r.status);
      return r.json();
    }).then(function (j) {
      FEED = j; BYUID = {};
      FEED.items.forEach(remember);
      $('nTotal').textContent = (j.n_total || 0).toLocaleString('en-GB') + ' papers';
      $('built').textContent = 'Feed built ' + String(j.built || '').replace('T', ' ').slice(0, 16) + ' UTC · ' +
        FEED.items.length + ' papers from the last ' + (j.window_days || 30) + ' days.';
      render();
    }).catch(function (e) {
      // An expired Access session turns this fetch into a cross-origin login
      // redirect, which surfaces as a network error rather than a status.
      $('list').innerHTML = '<div class="note">Could not load the papers (' + esc(e.message) + '). ' +
        'If you were away a while, <a href="/m/">reload</a> to sign in again.</div>';
    });
  pullSaved();

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/m/sw.js', { scope: '/m/' }).catch(function () {});
  }
})();
