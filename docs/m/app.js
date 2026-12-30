// The phone app. Five tabs (Today, Search, Ask, Saved, More), each its own
// scroll container so a tab keeps its place; a paper view that slides in and
// swipes back; saved papers kept on the phone so they open offline.
//
// Data: /m/feed.json (last 30 days, written by portal.build), monthly.json,
// nber.json and classics.json (lazy, the same files the desktop site reads),
// /api/msearch (keyword search over the whole archive, no model), outside.js
// (OpenAlex, Crossref, Semantic Scholar, arXiv; no model), /api/ask mode 'ingest' (queues
// the ingest workflow), /api/council and /api/routine-key (private KV), and
// /api/saved. Nothing here calls a language model: Ask puts requests on
// the private queue, which a scheduled Claude routine answers on your plan.
(function () {
  'use strict';

  // ---------------------------------------------------------------- basics
  var CATS = ['Tier 1 — top journals', 'Tier 2 — field & practitioner journals',
    'Preprints & working papers', 'Practitioner & blogs'];
  var SLEEVE_FALLBACK = {
    trend_cta: 'Trend / CTA', carry: 'Carry', fx: 'FX', rates_credit: 'Rates & credit',
    commodities: 'Commodities', macro_regime: 'Macro regime', cross_asset: 'Cross-asset',
    vol_options: 'Vol & options', equity_xs: 'Equity cross-section', microstructure: 'Microstructure'
  };
  var PAGE = 40;
  var THREAD = 'phone';          // council thread for questions asked on the phone

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var store = {
    get: function (k, d) { try { var v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set: function (k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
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
  var FEED = { items: [], sleeves: {} };
  var sleeveLabel = function (k) { return (FEED.sleeves && FEED.sleeves[k]) || SLEEVE_FALLBACK[k] || k; };
  var isPrac = function (x) { return String(x.section) === '4'; };
  var fmtN = function (n) { return Number(n || 0).toLocaleString('en-GB'); };
  function fmtDay(iso) {
    var d = new Date(iso + 'T12:00:00');
    if (isNaN(d)) return iso;
    return d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });
  }
  function fmtMonth(ym) {
    var d = new Date(ym + '-15T12:00:00');
    return isNaN(d) ? ym : d.toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
  }
  var toastT = 0;
  function toast(msg, ms) {
    var t = $('toast'); t.textContent = msg; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(function () { t.hidden = true; }, ms || 3800);
  }
  // never fail silently: an unexpected script error shows as a toast
  window.addEventListener('error', function (e) { toast('Something went wrong in the app: ' + String((e && e.message) || 'script error').slice(0, 140), 8000); });
  window.addEventListener('unhandledrejection', function (e) {
    var m = e && e.reason && (e.reason.message || e.reason); toast('Something went wrong in the app: ' + String(m || 'request failed').slice(0, 140), 8000);
  });
  function copy(text) {
    try { if (navigator.clipboard) return navigator.clipboard.writeText(text).catch(function () {}); } catch (e) {}
    return Promise.resolve();
  }

  // ------------------------------------------------------ session and network
  // The whole site sits behind Cloudflare Access. When the session runs out, a
  // fetch is redirected to the Access login on another origin, which the
  // browser reports as a network error (or, for /api/, a 403 from the
  // middleware). An installed app keeps its own cookies, so this happens there
  // more often than in the browser. Say so plainly and offer the one fix.
  var BANNER = '';
  function banner(kind) {
    if (BANNER === kind) return;
    BANNER = kind;
    var b = $('banner');
    if (!kind) { b.hidden = true; b.innerHTML = ''; return; }
    b.innerHTML = kind === 'offline'
      ? '<span>You are offline. Saved papers still open.</span>'
      : '<span>Your sign-in has expired, or the site cannot be reached.</span><button type="button" data-act="signin">Sign in again</button>';
    b.hidden = false;
  }
  function signIn() {
    // A top-level navigation goes through the Access login and comes back here.
    location.replace('/m/?signin=' + Date.now() + (location.hash || ''));
  }
  window.addEventListener('online', function () { if (BANNER === 'offline') banner(''); loadFeed(); });
  window.addEventListener('offline', function () { banner('offline'); });

  // fetch wrapper: same-origin cookies, JSON out, session problems flagged.
  function api(url, opts) {
    opts = opts || {};
    opts.credentials = 'same-origin';
    if (opts.json !== undefined) {
      opts.method = opts.method || 'POST';
      opts.headers = { 'content-type': 'application/json' };
      opts.body = JSON.stringify(opts.json);
      delete opts.json;
    }
    var ctl = null, timer = 0, tmo = opts.timeout;
    if (opts.timeout && window.AbortController) {
      ctl = new AbortController(); opts.signal = ctl.signal;
      timer = setTimeout(function () { ctl.abort(); }, opts.timeout);
    }
    delete opts.timeout;
    return fetch(url, opts).then(function (r) {
      clearTimeout(timer);
      var ct = r.headers.get('content-type') || '';
      if (r.type === 'opaqueredirect' || (r.redirected && ct.indexOf('json') < 0)) {
        banner('session'); throw new Error('signed out');
      }
      return r.text().then(function (t) {
          var j; try { j = JSON.parse(t); } catch (e) { j = r.ok ? { text: t } : { error: t.slice(0, 160) }; }
          return j;
        }).then(function (j) {
          if (r.ok) { if (BANNER === 'session') banner(''); return j; }
          var msg = String((j && j.error) || ('status ' + r.status));
          if (r.status === 401 || (r.status === 403 && /expired|token/i.test(msg))) banner('session');
          var err = new Error(msg); err.status = r.status;
          if (r.status === 403 && /alias|host|preview/i.test(msg)) err.preview = true;
          throw err;
        });
    }, function () {
      clearTimeout(timer);
      if (ctl && ctl.signal.aborted) throw new Error('the server did not answer within ' + Math.round(tmo / 1000) + ' seconds');
      if (navigator.onLine === false) { banner('offline'); throw new Error('offline'); }
      banner('session'); throw new Error('signed out');
    });
  }
  // The API answers only on the main address: _middleware.js refuses every
  // other hostname (branch previews, deployment aliases) on purpose.
  var MAIN_HOST = 'quant-digest-e62.pages.dev';
  var ON_PREVIEW = location.hostname !== MAIN_HOST && /\.pages\.dev$/.test(location.hostname);
  var previewMsg = 'preview links cannot reach the server (it accepts requests only on ' + MAIN_HOST + ', a security rule). Use the main address.';
  function errMsg(e) { return e.preview ? previewMsg : String(e.message || e).slice(0, 160); }

  // ------------------------------------------------------------- papers
  var BYUID = {};
  // lets an answer link a paper it names only by this site's own id
  if (window.QDAnswer) window.QDAnswer.resolve = function (uid) { return BYUID[uid] && BYUID[uid].url; };
  function norm(x) {
    if (!x) return x;
    if (!x.uid) x.uid = x.url ? 'u:' + x.url : 't:' + String(x.title || '').slice(0, 80);
    if (!x.source && x.journal) x.source = 'journal:' + x.journal;
    if (!x.source && x.venue) x.source = x.venue;
    if (!x.summary && x.abstract) x.summary = x.abstract;
    if (!x.date && x.year) x.date = String(x.year);
    return x;
  }
  function remember(x) { norm(x); if (x && x.uid && !BYUID[x.uid]) BYUID[x.uid] = x; return x; }

  // ---- saved: same localStorage key and /api/saved store as the desktop site,
  // so a star on the phone shows up at the desk. The saved copy is the whole
  // record, so a saved paper opens with no network at all.
  var SAVED = store.get('qd_saved_v1', {}) || {};
  Object.keys(SAVED).forEach(function (k) { var v = SAVED[k]; if (!v || typeof v !== 'object' || !v.title) delete SAVED[k]; });
  function persistSaved() {
    store.set('qd_saved_v1', SAVED);
    var n = Object.keys(SAVED).length, b = $('savedN');
    b.textContent = n; b.hidden = !n;
  }
  function pushSaved() {
    api('/api/saved', { json: SAVED }).catch(function () {});
  }
  function pullSaved() {
    api('/api/saved').then(function (remote) {
      // only real records: a stray non-paper value must not end up in the list
      var k, v;
      for (k in remote) {
        v = remote[k];
        if (Object.prototype.hasOwnProperty.call(remote, k) && !SAVED[k] && v && typeof v === 'object' && v.title) SAVED[k] = v;
      }
      persistSaved(); pushSaved();
      if (TAB === 'saved') renderTab('saved');
    }).catch(function () { /* preview host or offline: this phone's copy still works */ });
  }
  var isSaved = function (x) { return !!(x && x.url && SAVED[x.url]); };
  function toggleSave(uid) {
    var x = BYUID[uid]; if (!x || !x.url) { toast('This paper has no link to save it by.'); return; }
    if (SAVED[x.url]) delete SAVED[x.url];
    else { var c = {}, k; for (k in x) c[k] = x[k]; c._savedAt = Date.now(); SAVED[x.url] = c; }
    persistSaved(); pushSaved();
    toast(SAVED[x.url] ? 'Saved — it opens offline too.' : 'Removed from Saved.', 1800);
  }

  // ---- rows
  function row(x, lead) {
    remember(x);
    var s = x.score != null ? Math.round(x.score) : null;
    var top = s != null
      ? '<span class="sc" style="color:' + band(s) + '">' + s + '</span>'
      : x._outside ? '<span class="ntag">not in archive' + (x.cites ? ' · ' + fmtN(x.cites) + ' cites' : '') + '</span>'
      : x.cites ? '<span class="ntag">' + fmtN(x.cites) + ' cites</span>'
      : '<span class="ntag">' + (isPrac(x) ? 'practitioner' : x.wp ? 'NBER ' + esc(x.wp) : 'not scored') + '</span>';
    var cap = [];
    if (x.has_fulltext) cap.push('full text');
    if (x.consensus_n > 1) cap.push(x.consensus_n + '× ' + (x.consensus_agree === false ? 'split' : 'agree'));
    var watch = x.watchlist ? '<span class="wtag">★ ' + esc(x.watchlist_author || 'watched') + '</span>' : '';
    var sl = (x.sleeves || []).filter(function (k) { return k !== 'other'; }).slice(0, 3);
    var chips = sl.map(function (k) {
      return '<span class="chip' + (x.impl ? ' fit' : '') + '">' + esc(sleeveLabel(k)) + '</span>';
    });
    if (x.impl) chips.push('<span class="chip solid">implementable</span>');
    if (x.relevance_category === 'off_topic') chips.push('<span class="chip off">low relevance</span>');
    var who = [src(x), x.year || '', x.authors ? String(x.authors).slice(0, 120) : ''].filter(Boolean);
    var star = x.url ? '<button class="star' + (isSaved(x) ? ' on' : '') + '" data-star="' + esc(x.uid) + '" aria-label="Save">' +
      (isSaved(x) ? '★' : '☆') + '</button>' : '';
    return '<div class="row' + (lead ? ' lead' : '') + '" data-uid="' + esc(x.uid) + '">' +
      '<div class="row-top">' + top +
      (cap.length ? '<span class="meta-cap">' + esc(cap.join(' · ')) + '</span>' : '') + watch +
      '<span class="grow"></span>' + star + '</div>' +
      '<div class="t">' + esc(x.title) + '</div>' +
      (who.length ? '<div class="by"><b>' + esc(who[0]) + '</b>' + (who.length > 1 ? ' · ' + esc(who.slice(1).join(' · ')) : '') + '</div>' : '') +
      (chips.length ? '<div class="chips">' + chips.join('') + '</div>' : '') +
      '</div>';
  }
  function list(items, key, empty) {
    var limit = SHOW[key] || PAGE;
    if (!items.length) return '<div class="note">' + empty + '</div>';
    return items.slice(0, limit).map(function (x) { return row(x); }).join('') +
      (limit < items.length ? '<button class="more-btn" data-more="' + esc(key) + '">Show ' + Math.min(PAGE, items.length - limit) +
        ' more · ' + (items.length - limit) + ' left</button>' : '');
  }
  var SHOW = {};
  var byScore = function (a, b) {
    var sa = a.score == null ? -1 : a.score, sb = b.score == null ? -1 : b.score;
    return sb - sa || day(b).localeCompare(day(a));
  };
  var byDate = function (a, b) { return String(b.date || b.seen || '').localeCompare(String(a.date || a.seen || '')); };

  // ------------------------------------------------------------- Today
  var SEGS = [['recent', 'Recent'], ['desk', 'For the desk'], ['watched', 'Watched'],
    ['prac', 'Practitioners'], ['weekly', 'Weekly digest'], ['monthly', 'Monthly'], ['nber', 'NBER']];
  var SEG = store.get('qd_m_seg', 'recent');
  var SHOW_HIDDEN = false, SHOW_WAITING = false;
  var FEED_STATE = 'loading';     // loading | ok | error
  var LAZY = {};                  // monthly / nber / classics: {state, data}
  var PICK = store.get('qd_m_pick', {}) || {};

  // One Period for Today's lists and for Saved, shared in spirit with the
  // desktop site's picker: "latest" keeps each list's usual window; a month or
  // a year shows the papers dated in it, read from that period's file
  // (/periods.json and /p/, written by portal._write_periods).
  var PERIOD = store.get('qd_m_period', 'latest');
  var PROWS = {};
  var isMonthKey = function (k) { return /^[0-9]{4}-[0-9]{2}$/.test(k); };
  function periodName(k) {
    if (k === 'latest') return 'Latest';
    if (isMonthKey(k)) return fmtMonth(k);
    if (k.slice(0, 2) === 'y:') return 'All of ' + k.slice(2);
    return k === 'pre-2000' ? 'Before 2000' : k === 'nodate' ? 'Undated' : k;
  }
  function recMonth(x) {
    var d = String(x.date || x.seen || x.year || '');
    return d.length >= 7 && d[4] === '-' ? d.slice(0, 7) : d.slice(0, 4);
  }
  function inPeriod(x) {
    var k = PERIOD;
    if (k === 'latest') return true;
    var m = recMonth(x);
    if (!m) return k === 'nodate';
    if (k.slice(0, 2) === 'y:') return m.slice(0, 4) === k.slice(2);
    if (isMonthKey(k)) return m.slice(0, 7) === k;
    if (k === 'pre-2000') return m.slice(0, 4) < '2000';
    return m.slice(0, 4) === k;
  }
  function periodPicker() {
    var L = LAZY.periods;
    if (!L) lazy('periods', function () { renderTab(TAB); });
    var ps = (L && L.state === 'ok' && L.data && L.data.periods) || [];
    var opt = function (v, label) {
      return '<option value="' + esc(v) + '"' + (v === PERIOD ? ' selected' : '') + '>' + esc(label) + '</option>';
    };
    var months = ps.filter(function (p) { return isMonthKey(p.k); });
    var rest = ps.filter(function (p) { return !isMonthKey(p.k); });
    var years = [];
    months.forEach(function (p) { var y = p.k.slice(0, 4); if (years.indexOf(y) < 0) years.push(y); });
    var h = opt('latest', 'Latest');
    years.forEach(function (y) {
      var ms = months.filter(function (p) { return p.k.slice(0, 4) === y; });
      var n = ms.reduce(function (a, p) { return a + p.n; }, 0);
      h += '<optgroup label="' + y + '">' + opt('y:' + y, 'All of ' + y + ' (' + fmtN(n) + ')') +
        ms.map(function (p) { return opt(p.k, fmtMonth(p.k) + ' (' + fmtN(p.n) + ')'); }).join('') + '</optgroup>';
    });
    if (rest.length) h += '<optgroup label="Earlier">' + rest.map(function (p) {
      return opt(p.k, periodName(p.k) + ' (' + fmtN(p.n) + ')');
    }).join('') + '</optgroup>';
    if (PERIOD !== 'latest' && h.indexOf('value="' + PERIOD + '"') < 0) h += opt(PERIOD, periodName(PERIOD));
    return '<label class="picker period">Period<select data-period="1">' + h + '</select></label>';
  }
  // the chosen period's papers, or null while they load ('error' if they could not)
  function periodRows(then) {
    var key = PERIOD, R = PROWS[key];
    if (R) return R.state === 'ok' ? R.data : R.state === 'error' ? 'error' : null;
    var L = LAZY.periods;
    if (!L || L.state === 'loading') { lazy('periods', then); return null; }
    if (L.state === 'error') return 'error';
    var files = (L.data.periods || []).filter(function (p) {
      return key.slice(0, 2) === 'y:' ? (isMonthKey(p.k) && p.k.slice(0, 4) === key.slice(2)) : p.k === key;
    }).map(function (p) { return p.f; });
    PROWS[key] = { state: 'loading' };
    Promise.all(files.map(function (f) { return api('/p/' + f); })).then(function (parts) {
      var rows = [].concat.apply([], parts);
      rows.forEach(function (x) { remember(x); });
      PROWS[key] = { state: 'ok', data: rows }; then();
    }).catch(function (e) { PROWS[key] = { state: 'error', msg: errMsg(e) }; then(); });
    return null;
  }
  function periodNote(r) {
    if (r === 'error') return '<div class="note">Could not load this period. <button class="btn small" data-act="reperiod">Try again</button></div>';
    return '<div class="note"><span class="spin"></span>Loading ' + esc(periodName(PERIOD)) + '…</div>';
  }

  function lazy(name, then) {
    var L = LAZY[name];
    if (L && L.state !== 'error') { if (L.state === 'ok') then(); return; }
    LAZY[name] = { state: 'loading' };
    api('/' + name + '.json', { cache: 'no-cache' }).then(function (j) {
      LAZY[name] = { state: 'ok', data: j }; then();
    }).catch(function (e) { LAZY[name] = { state: 'error', msg: errMsg(e) }; then(); });
  }
  function lazyNote(name) {
    var L = LAZY[name];
    if (!L || L.state === 'loading') return '<div class="note"><span class="spin"></span>Loading…</div>';
    if (L.state === 'error') return '<div class="note">Could not load this list (' + esc(L.msg) + '). <button class="btn small" data-act="retry" data-lazy="' + name + '">Try again</button></div>';
    return '';
  }
  function segBar(segs, cur, attr) {
    return '<div class="seg" role="tablist">' + segs.map(function (s) {
      return '<button type="button" role="tab" data-' + attr + '="' + s[0] + '"' + (s[0] === cur ? ' class="on" aria-selected="true"' : '') + '>' + esc(s[1]) + '</button>';
    }).join('') + '</div>';
  }
  function monthPicker(name, keys) {
    var cur = PICK[name] && keys.indexOf(PICK[name]) >= 0 ? PICK[name] : keys[0];
    return { cur: cur, html: '<label class="picker">Month<select data-pick="' + name + '">' + keys.map(function (k) {
      return '<option value="' + esc(k) + '"' + (k === cur ? ' selected' : '') + '>' + esc(fmtMonth(k)) + '</option>';
    }).join('') + '</select></label>' };
  }
  function feedNote() {
    if (FEED_STATE === 'loading') return '<div class="note"><span class="spin"></span>Loading today’s papers…</div>';
    if (FEED_STATE === 'error') return '<div class="note">Could not load the papers. Saved papers still open offline. ' +
      '<button class="btn small" data-act="reload">Try again</button></div>';
    return '';
  }
  // every practitioner post (m/prac.json), newest first, with a source filter
  function viewPrac() {
    var all;
    if (PERIOD !== 'latest') {
      var pr = periodRows(function () { if (TAB === 'today') renderTab('today'); });
      if (!pr || pr === 'error') return periodNote(pr);
      all = pr.filter(isPrac).sort(byDate);
    } else {
      var L = LAZY['m/prac'];
      if (!L || L.state !== 'ok') { lazy('m/prac', function () { if (TAB === 'today') renderTab('today'); }); return lazyNote('m/prac'); }
      all = L.data;
    }
    var n = {}, cur = PICK.prac || '';
    all.forEach(function (x) { x.year = x.date; var s = src(x); n[s] = (n[s] || 0) + 1; });
    if (!n[cur]) cur = '';
    var rows = cur ? all.filter(function (x) { return src(x) === cur; }) : all;
    return '<label class="picker">Source<select data-pick="prac"><option value="">All sources (' + fmtN(all.length) + ')</option>' +
      Object.keys(n).sort(function (a, b) { return n[b] - n[a] || a.localeCompare(b); }).map(function (s) {
        return '<option value="' + esc(s) + '"' + (s === cur ? ' selected' : '') + '>' + esc(s) + ' (' + fmtN(n[s]) + ')</option>';
      }).join('') + '</select></label>' +
      '<div class="dateline">' + esc(cur || 'Practitioners & blogs') + ' <span>· ' + fmtN(rows.length) + ' posts, newest first</span></div>' +
      list(rows, 'prac:' + PERIOD + ':' + cur, PERIOD === 'latest' ? 'No practitioner posts yet.' : 'No practitioner posts in this period.');
  }
  // every watched-author paper in the archive (m/watched.json), not just the
  // feed's last 30 days; a month filter and newest / top-scored order
  function viewWatched() {
    var all;
    if (PERIOD !== 'latest') {
      var pr = periodRows(function () { if (TAB === 'today') renderTab('today'); });
      if (!pr || pr === 'error') return periodNote(pr);
      all = pr.filter(function (x) {
        return x.watchlist && x.relevance_category && x.relevance_category !== 'off_topic' && !isPrac(x);
      });
    } else {
      var L = LAZY['m/watched'];
      if (!L || L.state !== 'ok') { lazy('m/watched', function () { if (TAB === 'today') renderTab('today'); }); return lazyNote('m/watched'); }
      all = L.data;
    }
    var order = PICK.worder === 'top' ? 'top' : 'new';
    var rows = all.slice().sort(order === 'top' ? byScore : byDate);
    var authors = {};
    rows.forEach(function (x) { if (x.watchlist_author) authors[x.watchlist_author] = 1; });
    return '<label class="picker">Order<select data-pick="worder">' +
      '<option value="new"' + (order === 'new' ? ' selected' : '') + '>Newest first</option>' +
      '<option value="top"' + (order === 'top' ? ' selected' : '') + '>Top scored</option></select></label>' +
      '<div class="dateline">' + esc(PERIOD === 'latest' ? 'Watched authors' : periodName(PERIOD)) + ' <span>· ' + fmtN(rows.length) + ' papers from ' +
      Object.keys(authors).length + ' authors</span></div>' +
      list(rows, 'watched:' + PERIOD + ':' + order, 'No watched-author papers for this period.');
  }
  function viewToday() {
    var html = periodPicker() + segBar(SEGS, SEG, 'seg'), items = FEED.items;
    if (SEG === 'weekly') return html + viewWeekly();
    if (SEG === 'monthly' || SEG === 'nber') {
      var L = LAZY[SEG];
      if (!L || L.state !== 'ok') { lazy(SEG, function () { if (TAB === 'today') renderTab('today'); }); return html + lazyNote(SEG); }
      var keys = Object.keys(L.data).filter(function (k) { return isMonthKey(k) && (L.data[k] || []).length && inPeriod({ date: k }); }).sort().reverse();
      if (!keys.length) return html + '<div class="note">' + (PERIOD === 'latest' ? 'Nothing here yet.' : 'Nothing for ' + esc(periodName(PERIOD)) + '.') + '</div>';
      var p = monthPicker(SEG, keys);
      var rows = (L.data[p.cur] || []).slice();
      if (SEG === 'nber') rows.forEach(function (x) { if (!x.source) x.source = 'NBER' + (x.wp ? ' ' + x.wp : ''); });
      return html + p.html + '<div class="dateline">' + esc(fmtMonth(p.cur)) + ' <span>· ' + rows.length +
        (SEG === 'monthly' ? ' most-cited new journal papers' : ' NBER finance working papers') + '</span></div>' +
        list(rows, SEG + ':' + p.cur, 'Nothing for this month.');
    }
    if (SEG === 'prac') return html + viewPrac();
    if (SEG === 'watched') return html + viewWatched();
    if (PERIOD !== 'latest') {
      var pr = periodRows(function () { if (TAB === 'today') renderTab('today'); });
      if (!pr || pr === 'error') return html + periodNote(pr);
      items = pr;
    }
    if (!items.length) return html + (feedNote() || '<div class="note">No papers in the feed yet.</div>');
    if (SEG === 'desk') {
      var g = items.filter(function (x) { return x.impl; })
        .sort(function (a, b) { return (b.desk_fit || 0) - (a.desk_fit || 0) || byScore(a, b); });
      return html + '<div class="dateline">You could build and test these <span>· ' + (PERIOD === 'latest' ? 'last ' + (FEED.window_days || 30) + ' days' : esc(periodName(PERIOD))) + ' · ' + g.length + '</span></div>' +
        list(g, 'desk:' + PERIOD, 'Nothing implementable rated in this period.');
    }
    // Recent: the last seven days, grouped by tier, best first.
    var latest = items.reduce(function (m, x) { return day(x) > m ? day(x) : m; }, '');
    var cut = new Date(new Date(latest + 'T12:00:00').getTime() - 6 * 864e5).toISOString().slice(0, 10);
    var week = PERIOD === 'latest' ? items.filter(function (x) { return day(x) >= cut; }) : items;
    // Papers nobody has read yet are not listed among the read ones. A watched
    // author's paper is, whatever its state: you trust the person.
    var isWaiting = function (x) { return x.score == null && !isPrac(x) && !x.watchlist; };
    var waiting = week.filter(isWaiting);
    var hidden = week.filter(function (x) { return x.relevance_category === 'off_topic'; });
    var shown = week.filter(function (x) {
      return (SHOW_HIDDEN || x.relevance_category !== 'off_topic') && (SHOW_WAITING || !isWaiting(x));
    });
    html += '<div class="dateline">' + esc(PERIOD === 'latest' ? fmtDay(latest) : periodName(PERIOD)) + ' <span>· ' + (PERIOD === 'latest' ? 'last 7 days · ' : '') + shown.length + ' papers' +
      (hidden.length ? ' · </span><button data-act="hidden">' + (SHOW_HIDDEN ? 'hide ' : 'show ') + hidden.length +
        ' low-relevance</button>' : '</span>') +
      (waiting.length ? ' <button data-act="waiting">' + (SHOW_WAITING ? 'hide ' : 'show ') + waiting.length +
        ' waiting for a score</button>' : '') + '</div>';
    var limit = SHOW.recent || PAGE * 2, n = 0;
    CATS.forEach(function (label, ci) {
      var g2 = shown.filter(function (x) { return catOf(x) === ci; }).sort(ci === 3 ? byDate : byScore);
      if (!g2.length || n >= limit) return;
      var take = g2.slice(0, Math.max(0, limit - n)); n += take.length;
      html += '<div class="group"><span>' + esc(label) + '</span><span>' + g2.length + '</span></div>' +
        take.map(function (x, i) { return row(x, ci === 0 && i === 0); }).join('');
    });
    if (n < shown.length) html += '<button class="more-btn" data-more="recent">Show ' + Math.min(PAGE, shown.length - n) + ' more · ' + (shown.length - n) + ' left</button>';
    return html;
  }

  // The weekly Macro Quant Digest email, one edition at a time (weekly.json,
  // built from the inbox by tools/weekly_digest.py). Papers the archive holds
  // carry its score; the rest show "not in archive" and can be added.
  var WK_SEC = { lead: 'Lead', t1: 'Tier 1', t2: 'Tier 2', t3: 'Tier 3', card: 'Cards', also: 'Also noted' };
  function viewWeekly() {
    var L = LAZY.weekly;
    if (!L || L.state !== 'ok') { lazy('weekly', function () { if (TAB === 'today') renderTab('today'); }); return lazyNote('weekly'); }
    var eds = ((L.data && L.data.editions) || []).filter(function (e) { return inPeriod({ date: e.date }); });
    if (!eds.length) return '<div class="note">' + (PERIOD === 'latest' ? 'No editions yet. They are read from the inbox on the next digest run.' : 'No editions in ' + esc(periodName(PERIOD)) + '.') + '</div>';
    var keys = eds.map(function (e) { return e.date; });
    var cur = PICK.weekly && keys.indexOf(PICK.weekly) >= 0 ? PICK.weekly : keys[0];
    var e = eds[keys.indexOf(cur)];
    var have = e.items.filter(function (x) { return x.in_archive; }).length;
    var html = '<label class="picker">Edition<select data-pick="weekly">' + keys.map(function (k, i) {
      return '<option value="' + esc(k) + '"' + (k === cur ? ' selected' : '') + '>' + esc(k) +
        (eds[i].window ? ' \u00b7 ' + esc(eds[i].window) : '') + '</option>';
    }).join('') + '</select></label>' +
      '<div class="dateline">Macro Quant Digest <span>\u00b7 ' + e.items.length + ' papers \u00b7 ' + have + ' in the archive</span></div>' +
      (e.headline ? '<div class="note" style="padding-bottom:4px"><b>' + esc(e.headline) + '</b></div>' : '');
    ['lead', 't1', 't2', 't3', 'card', 'also'].forEach(function (sec) {
      var g = e.items.filter(function (x) { return x.section === sec; });
      if (!g.length) return;
      html += '<div class="group"><span>' + WK_SEC[sec] + '</span><span>' + g.length + '</span></div>' + g.map(function (x) {
        if (x.in_archive && x.uid && BYUID[x.uid]) return row(BYUID[x.uid]);
        var r = {}, k;
        for (k in x) r[k] = x[k];
        if (x.in_archive) r.section = x.a_section;
        else {
          r._outside = true; r.uid = x.id || ('u:' + x.url);
          r.source = String(x.url || '').replace(/^https?:\/\//, '').split('/')[0];
        }
        return row(r);
      }).join('');
    });
    return html;
  }

  // ------------------------------------------------------------- Search
  var LAST_Q = '', ARCHIVE = null, OUTSIDE = null;   // {state, hits|msg}
  var QUEUED = store.get('qd_m_queued', {}) || {};
  function localSearch(q) {
    var terms = q.toLowerCase().split(/\s+/).filter(function (t) { return t.length > 1; });
    if (!terms.length) return [];
    return FEED.items.filter(function (x) {
      var h = (x.title + ' ' + (x.summary || '') + ' ' + (x.authors || '') + ' ' + (x.source || '') + ' ' + (x.topic || '')).toLowerCase();
      return terms.every(function (t) { return h.indexOf(t) >= 0; });
    }).sort(byScore).slice(0, 50);
  }
  function viewSearch() {
    var html = '<form class="sbox" id="sform" role="search"><input id="q" type="search" enterkeyhint="search" autocomplete="off" ' +
      'placeholder="carry, term premium, trend…" value="' + esc(LAST_Q) + '" aria-label="Search papers">' +
      '<button class="btn primary" type="submit">Search</button></form>';
    if (!LAST_Q) return html + '<div class="note">Searches the last ' + (FEED.window_days || 30) + ' days and the whole archive' +
      (FEED.n_total ? ' (' + fmtN(FEED.n_total) + ' papers)' : '') + ' by keyword. Then look outside the archive ' +
      '(OpenAlex, Crossref, Semantic Scholar, arXiv) and add what is missing. No AI is used here.</div>';
    var hits = localSearch(LAST_Q);
    var seen = {};
    hits.forEach(function (x) { seen[x.uid] = 1; });
    html += '<div class="group"><span>Last ' + (FEED.window_days || 30) + ' days</span><span>' + hits.length + '</span></div>' +
      (hits.length ? hits.map(function (x) { return row(x); }).join('') : '<div class="note">No recent match.</div>');
    html += '<div class="group"><span>Whole archive</span><span>' + (ARCHIVE && ARCHIVE.hits ? ARCHIVE.hits.length : '') + '</span></div>';
    if (!ARCHIVE || ARCHIVE.state === 'loading') html += '<div class="note"><span class="spin"></span>Searching the archive…</div>';
    else if (ARCHIVE.state === 'error') html += '<div class="note">' + esc(ARCHIVE.msg) + '</div>';
    else {
      var ah = ARCHIVE.hits.filter(function (x) { return !seen[x.uid]; });
      html += ah.length ? ah.map(function (x) { return row(x); }).join('') : '<div class="note">No archive match.</div>';
    }
    html += '<div class="group"><span>Outside the archive</span><span>' + (OUTSIDE && OUTSIDE.hits ? OUTSIDE.hits.length : '') + '</span></div>';
    if (!OUTSIDE) html += '<button class="more-btn" data-act="outside">Search outside the archive</button>';
    else if (OUTSIDE.state === 'loading') html += '<div class="note"><span class="spin"></span>Looking outside…</div>';
    else if (OUTSIDE.state === 'error') html += '<div class="note">' + esc(OUTSIDE.msg) + '</div>';
    else html += OUTSIDE.hits.length ? OUTSIDE.hits.map(outsideRow).join('') : '<div class="note">Nothing new found outside.</div>';
    if (OUTSIDE && OUTSIDE.failed && OUTSIDE.failed.length) html += '<div class="note">Did not answer this time: ' + esc(OUTSIDE.failed.join(', ')) + '.</div>';
    return html;
  }
  // One button for every paper from outside, wherever it is shown.
  function addBtn(uid) {
    if (!window.QDOutside || !window.QDOutside.addable(uid)) return '<span class="m">No DOI or arXiv id, so it cannot be added automatically.</span>';
    var q = QUEUED[uid];
    return '<button class="btn small' + (q ? '' : ' primary') + '" data-add="' + esc(uid) + '"' + (q ? ' disabled>Queued' : '>+ Add to archive') + '</button>';
  }
  function outsideRow(x) {
    return row(x).replace(/<\/div>$/, '') + '<div class="acts2" style="margin-top:10px">' + addBtn(x.uid) + '</div></div>';
  }
  function runSearch(q) {
    LAST_Q = q; ARCHIVE = { state: 'loading' }; OUTSIDE = null; SHOW = {};
    renderTab('search');
    api('/api/msearch?q=' + encodeURIComponent(q)).then(function (j) {
      if (q !== LAST_Q) return;
      ARCHIVE = { state: 'ok', hits: (j.results || []).map(function (r) {
        return remember({ uid: r.uid, title: r.title, authors: r.authors, source: r.venue, url: r.url,
          date: r.date, seen: r.date, score: r.score, relevance_category: r.category, topic: r.topic,
          sleeves: r.sleeves, summary: r.summary, has_fulltext: r.has_fulltext });
      }) };
      renderTab('search');
    }).catch(function (e) {
      if (q !== LAST_Q) return;
      ARCHIVE = { state: 'error', msg: e.preview ? 'Whole-archive search answers only on the main site address, not on a preview link.'
        : 'Archive search failed (' + errMsg(e) + ').' };
      renderTab('search');
    });
  }
  function runOutside() {
    var q = LAST_Q; OUTSIDE = { state: 'loading' }; renderTab('search');
    var known = {}, titles = {};
    Object.keys(BYUID).forEach(function (k) {
      if (BYUID[k]._outside) return;                          // found outside before: still not held
      known[k.toLowerCase()] = 1; if (window.QDOutside) titles[window.QDOutside.titleKey(BYUID[k].title)] = 1;
    });
    (window.QDOutside ? window.QDOutside.search(q, { known: function (u) { return known[String(u).toLowerCase()]; }, titles: titles })
      : Promise.reject(new Error('part of the app did not load; reopen it'))).then(function (j) {
      if (q !== LAST_Q) return;
      if (!j.hits.length && j.failed.length >= 4) throw new Error('no source answered');
      OUTSIDE = { state: 'ok', failed: j.failed, hits: j.hits.slice(0, 25).map(function (h) {
        h._outside = true; h.source = h.venue || h.via; h.date = h.year ? String(h.year) : ''; h.summary = h.abstract; return remember(h);
      }) };
      renderTab('search');
    }).catch(function (e) {
      OUTSIDE = { state: 'error', msg: 'Outside search failed (' + errMsg(e) + ').' }; renderTab('search');
    });
  }

  // Adding is a WRITE to the archive, so the phone does not do it: the Function
  // dispatches the repo's ingest workflow, which resolves, scores and dedups.
  function normId(s) {
    s = String(s || '').trim();
    var m;
    if ((m = s.match(/arxiv\.org\/(?:abs|pdf)\/([^?#\s]+?)(?:v\d+)?(?:\.pdf)?$/i))) return 'arxiv:' + m[1];
    if ((m = s.match(/^arxiv:\s*(\S+)$/i))) return 'arxiv:' + m[1].replace(/v\d+$/, '');
    if (/^\d{4}\.\d{4,5}(v\d+)?$/.test(s)) return 'arxiv:' + s.replace(/v\d+$/, '');
    if ((m = s.match(/(?:doi\.org\/|^doi:\s*)(10\.\S+)$/i))) return 'doi:' + m[1].toLowerCase();
    if (/^10\.\d{4,9}\/\S+$/.test(s)) return 'doi:' + s.toLowerCase();
    return '';
  }
  function addPaper(id, btn) {
    if (btn) { btn.disabled = true; btn.textContent = 'Adding…'; }
    // remembered before it is sent, so a second press straight after carries it too
    var ids = window.QDOutside ? window.QDOutside.withRecent(id, QUEUED, function (k) { return BYUID[k] && !BYUID[k]._outside; }) : [id];
    var was = QUEUED[id];
    QUEUED[id] = Date.now(); store.set('qd_m_queued', QUEUED);
    return api('/api/ask', { json: { mode: 'ingest', ids: ids } }).then(function () {
      if (btn) { btn.textContent = 'Queued'; btn.classList.remove('primary'); }
      toast('Queued — it enters the archive on the next ingest run (a few minutes).');
      return true;
    }).catch(function (e) {
      if (was) QUEUED[id] = was; else delete QUEUED[id];
      store.set('qd_m_queued', QUEUED);
      if (btn) { btn.disabled = false; btn.textContent = '+ Add to archive'; }
      toast('Could not add: ' + errMsg(e), 6000);
      return false;
    });
  }

  // ------------------------------------------------------------- Ask
  // The site cannot use a Claude plan -- only an API key, billed per call -- so
  // Ask hands the question to claude.ai (the Quant Digest connector does the
  // searching there), to /council in Claude Code, or to the offline queue that
  // a scheduled routine answers. The prompts match the desktop site's.
  var CLAUDE_COMMON = [
    'Use my Quant Digest connector (search_papers, get_paper, get_passages, related_papers) to work from my research archive.',
    'Search several phrasings before you answer, and read passages from the papers you lean on most.',
    'Cite every paper you use by title, year and uid. Where the archive does not cover something, say so rather than filling in from memory.',
    'Always search outside the archive too, for papers it does not hold: web search, and the alphaXiv and Scite connectors if they are connected. Label every paper you cite [archive] or [new] (check with get_paper), and weigh abstract-only [new] papers below archive papers with full text.',
    'Never add papers yourself: at the end, call suggest_papers once with the [new] papers worth adding (id doi:... or arxiv:..., title, year, why), so I can review them on my site.'];
  var CLAUDE_TASK = {
    analyse: 'Task: answer the question below. Lead with the answer, then the evidence paper by paper, then the caveats and where the papers disagree.',
    council: 'Task: run a research council on the question below with five roles. Round 1, each role states its own view independently, with its own archive searches and cited papers, before reading any other: the Lead Researcher (frames the question, strongest evidence-based case), the Economist (mechanism, risk premium or behavioural story, regime dependence), the Statistician (data snooping, sample length, look-ahead, out-of-sample and post-publication decay) and the Trader (costs, capacity, turnover, crowding, drawdowns, fit with trend and carry). Round 2, each of those four rebuts the others in a short paragraph. Then the Moderator checks the disputed claims in the archive and gives a verdict with confidence, the rulings on each disagreement, open questions and next steps.',
    build: 'Task: write a research note for building what is described below, as a downloadable Markdown document: objective; the papers it rests on; data plan; method and architecture; pseudocode; validation plan; traps and failure modes; open questions.',
    litreview: 'Task: a literature review of the topic below, from the archive and from outside it. Give a ranked list of the most relevant papers grouped by theme, one line each on why it matters (title, year, uid). Then how the themes connect, where the papers disagree, and the gaps the archive does not cover.'
  };
  var MODES = [['analyse', 'Analyse'], ['council', 'Council'], ['build', 'Build'], ['litreview', 'Lit review'], ['pdfqa', 'Ask a PDF']];
  var MODE_HINT = {
    analyse: 'Claude answers from your archive and looks outside it for new papers, citing both.',
    council: 'Five separate agents argue it out, from your archive and new papers outside it, then a moderator rules.',
    build: 'A research note for building it: data, method, pseudocode, validation, traps.',
    litreview: 'A ranked, themed reading list from the archive and outside it, with the gaps.',
    pdfqa: 'Claude answers from the text of the PDF you chose, quoting its sections.'
  };
  var ASK_MODE = store.get('qd_m_askmode', 'analyse');
  var DRAFT = store.get('qd_m_draft', '');
  var CIDX = null;               // {notes, queue, cands, keys} or null while loading
  var CFULL = {};
  var BG_LABEL = { council: 'Council', analyse: 'Analysis', litreview: 'Lit review', build: 'Build note', explain: 'Explain', implement: 'Implement', cvreview: 'CV review', cvprep: 'Interview prep', pdfqa: 'PDF question', ideas: 'Strategy ideas' };
  var CSIG = '', CPOLL = 0, CSTALE = false;
  function busy(q) { return (q || []).some(function (r) { return r.status === 'queued' || r.status === 'running'; }); }
  function loadCouncil(force) {
    if (CIDX && !force && !CSTALE) return;
    CSTALE = false;
    if (!CIDX) CIDX = { loading: true, notes: [], queue: [], cands: [], keys: null };
    var get = function (u, k) { return api(u).then(function (j) { return k ? (j[k] || []) : j; }); };
    Promise.all([get('/api/council', 'notes'), get('/api/council?queue=1', 'queue'), get('/api/council?candidates=1', 'candidates'),
      get('/api/routine-key').then(function (k) { return Array.isArray(k) ? k : null; }, function () { return null; })])
      .then(function (r) { CIDX = { notes: r[0], queue: r[1], cands: r[2], keys: r[3] }; },
        function (e) { CIDX = { notes: [], queue: [], cands: [], keys: null, err: errMsg(e) }; })
      .then(function () {
        var sig = JSON.stringify([CIDX.notes.map(function (n) { return n.id; }), CIDX.queue.map(function (x) { return x.id + x.status; }), CIDX.cands.length, !!CIDX.err]);
        // redraw only when something changed, and never under the user's typing
        var ta = $('askq'), typing = ta && document.activeElement === ta && ta.value;
        if (TAB === 'ask' && sig !== CSIG && !typing) {
          var had = ta && document.activeElement === ta;
          CSIG = sig; renderTab('ask');
          if (had && $('askq')) $('askq').focus();
        } else if (TAB === 'more' && /^(ideas|cv)$/.test(TAB_SUB.more || '') && sig !== CSIG) {
          CSIG = sig; renderTab('more');
        }
        // while a request runs in the background, look again every minute
        clearTimeout(CPOLL);
        if (busy(CIDX.queue)) CPOLL = setTimeout(function () {
          if ((TAB === 'ask' || TAB === 'more') && !document.hidden) loadCouncil(true); else CSTALE = true;
        }, 60000);
      });
  }
  // The result of the last Run in background, shown under the button until the
  // next press: a toast alone can hide behind the phone's keyboard.
  var BGSTAT = null;             // {kind: 'busy'|'ok'|'warn'|'err', text}
  function bgStatHtml() {
    return '<div id="bgstat" class="bgstat' + (BGSTAT ? ' ' + BGSTAT.kind : '') + '" role="status" aria-live="polite"' +
      (BGSTAT ? '' : ' hidden') + '>' + (BGSTAT ? (BGSTAT.kind === 'busy' ? '<span class="spin"></span>' : '') + esc(BGSTAT.text) : '') + '</div>';
  }
  function setBgStat(kind, text) {
    BGSTAT = kind ? { kind: kind, text: text } : null;
    var n = $('bgstat');
    if (n) { n.outerHTML = bgStatHtml(); n = $('bgstat'); if (n && !n.hidden && n.scrollIntoView) n.scrollIntoView({ block: 'nearest' }); }
    if (kind === 'err' || kind === 'warn' || (kind === 'ok' && !n)) toast(text, 8000);   // the paper view has no status line
  }
  function runInBackground(q, mode, el, extra) {
    q = String(q || '').trim();
    if (!q) { setBgStat('err', 'Type a question first.'); return Promise.resolve(false); }
    var ta = $('askq'); if (ta && ta.blur) ta.blur();          // close the keyboard so the status shows
    var label = el ? el.textContent : '';
    if (el) { el.disabled = true; el.textContent = 'Sending…'; }
    setBgStat('busy', 'Sending it to the queue…');
    var done = function () { if (el) { el.disabled = false; el.textContent = label; } };
    return api('/api/council', { json: Object.assign({ question: q, thread_id: THREAD, mode: mode }, extra || {}), timeout: 20000 }).then(function (j) {
      done();
      if (!j || !j.id) throw new Error('the server did not confirm it (' + String((j && (j.error || j.text)) || 'empty reply').slice(0, 80) + ')');
      if (j.started) setBgStat('ok', 'Started: Claude is working on it now. The answer appears below in a few minutes; you can close the app.');
      else setBgStat('warn', 'Queued, but Claude was not started (' + (j.start_note || 'unknown reason') + '). The hourly run will pick it up.');
      loadCouncil(true); return true;
    }).catch(function (e) {
      done();
      setBgStat('err', 'Not sent: ' + errMsg(e) + (e.status ? ' (HTTP ' + e.status + ')' : ''));
      return false;
    });
  }
  function promptFor(q, mode) {
    return CLAUDE_COMMON.join(' ') + '\n\n' + (CLAUDE_TASK[mode] || CLAUDE_TASK.analyse) + '\n\n' + q;
  }
  function openInClaude(q, mode) {
    q = String(q || '').trim();
    if (!q) { toast('Type a question first.'); return; }
    var p = promptFor(q, mode);
    copy(p);
    window.open('https://claude.ai/new?q=' + encodeURIComponent(p), '_blank', 'noopener');
    toast('Opened Claude. If the box is empty, paste: the prompt is on your clipboard.', 6000);
  }
  // CV reviews and strategy ideas have their own pages (More), so Ask lists the rest
  var OWN_PAGE = { ideas: 1, cvreview: 1, cvprep: 1 };
  function viewAsk() {
    var pdfm = ASK_MODE === 'pdfqa';
    var html = segBar(MODES, ASK_MODE, 'mode') + (pdfm ? pdfPicker() : '') +
      '<label class="field"><textarea id="askq" rows="4" placeholder="' +
      (pdfm ? 'A question about the PDF, e.g. what lag does the signal use, and how are positions sized?' : ASK_MODE === 'litreview' ? 'A topic, e.g. time-series momentum in commodities' : 'A question, e.g. does carry survive transaction costs in EM FX?') +
      '" aria-label="Question">' + esc(DRAFT) + '</textarea></label>' +
      '<div class="btns"><button class="btn primary" data-act="bg">' + (pdfm ? 'Ask Claude' : 'Run in background') + '</button></div>' +
      '<div class="hint">' + esc(MODE_HINT[ASK_MODE]) + ' Claude starts within about a minute, on your plan, and the answer appears below; you can close the app. ' +
      (pdfm ? '' : 'To watch it live instead: <a href="#" data-act="claude">open in Claude</a>' +
      (ASK_MODE === 'council' ? ' · <a href="#" data-act="council">copy /council</a>' : '') + '.') + '</div>' + bgStatHtml() +
      (ON_PREVIEW ? '<div class="note bad">You are on a preview link (' + esc(location.hostname) + '). The server refuses requests here on purpose, so Run in background and the answers list cannot work on this link. They work on ' + MAIN_HOST + '.</div>' : '');
    loadCouncil();
    var C = CIDX || { loading: true, notes: [], queue: [], cands: [] };
    if (C.err) html += '<div class="note">Could not load answers (' + esc(C.err) + ').</div>';
    var waiting = C.queue.filter(function (r) { return !OWN_PAGE[r.mode] && (r.status === 'queued' || r.status === 'running'); });
    var notes = C.notes.filter(function (n) { return !OWN_PAGE[n.mode]; });
    if (waiting.length) {
      html += '<div class="sec">Running in the background</div>' +
        (C.keys && !C.keys.length ? '<div class="note">No background routine is set up yet, so these wait until one is (More › Background routine key).</div>' : '') +
        waiting.map(function (r) {
        return '<div class="card"><div class="q"><span class="tag">' + (r.status === 'running' ? 'running now' : 'queued') + '</span>' +
          '<span class="tag">' + esc(BG_LABEL[r.mode] || 'Council') + '</span>' + esc(r.question) + '</div>' +
          '<div class="m">' + esc(String(r.at || '').slice(0, 16).replace('T', ' ')) + '</div>' +
          '<div class="acts2"><button class="btn small danger" data-cdrop="' + esc(r.id) + '">Remove</button></div></div>';
      }).join('');
    }
    if (C.cands.length) {
      html += '<div class="sec">Suggested papers from outside (' + C.cands.length + ')</div>' + C.cands.map(function (x) {
        var url = x.url || (/^doi:/i.test(x.id) ? 'https://doi.org/' + x.id.replace(/^doi:/i, '') : 'https://arxiv.org/abs/' + x.id.replace(/^arxiv:/i, ''));
        return '<div class="card"><div class="q"><a href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(x.title || x.id) + '</a></div>' +
          '<div class="m">' + esc([x.year, x.venue, x.source].filter(Boolean).join(' · ')) + '</div>' +
          (x.why ? '<div class="why">' + esc(x.why) + '</div>' : '') +
          '<div class="acts2"><button class="btn small primary" data-cadd="' + esc(x.id) + '">+ Add to archive</button>' +
          '<button class="btn small" data-cdismiss="' + esc(x.id) + '">Dismiss</button></div></div>';
      }).join('');
    }
    html += '<div class="sec">Answers' + (notes.length ? ' (' + notes.length + ')' : '') + '</div>';
    if (C.loading) html += '<div class="note"><span class="spin"></span>Loading…</div>';
    else if (!notes.length) html += '<div class="note">None yet. Background answers and councils are saved here.</div>';
    else html += notes.map(function (n) { return noteCard(n, false); }).join('');
    return html + '<div class="foot">Nothing on this tab calls an AI model from the site. Answers come from your Claude plan.</div>';
  }
  // Answers are Markdown from the routine: shown formatted, with links, by
  // /m/answer.js (escapes first, keeps only http(s) links). Plain text if that
  // file failed to load.
  function fmt(t) {
    return window.QDAnswer ? '<div class="qdans">' + window.QDAnswer.html(t) + '</div>' : '<div class="ctext">' + esc(t) + '</div>';
  }
  function noteBody(n) {
    var sp = (n.specialists || []).map(function (x) {
      return '<details class="crole"><summary>' + esc(x.role) + '</summary>' + fmt(x.answer) +
        (x.rebuttal ? '<div class="sec">Rebuttal</div>' + fmt(x.rebuttal) : '') + '</details>';
    }).join('');
    var dl = function (f, t) { return '<button class="btn small" data-cdl="' + esc(n.id) + '" data-fmt="' + f + '" aria-label="Download as ' + t + '">' + t + '</button>'; };
    var nw = window.QDAnswer && window.QDAnswer.newPapers ? window.QDAnswer.newPapers(n) : [];
    var news = nw.length ? '<div class="sec">New papers in this answer (' + nw.length + ') · not in your archive</div>' + nw.map(function (x) {
      return '<div class="card"><div class="q">' + (/^https?:/i.test(x.url) ? '<a href="' + esc(x.url) + '" target="_blank" rel="noopener">' + esc(x.title) + '</a>' : esc(x.title)) + '</div>' +
        (x.year ? '<div class="m">' + esc(x.year) + '</div>' : '') + '<div class="acts2">' + addBtn(x.uid) + '</div></div>';
    }).join('') : '';
    // strategy ideas: laid out as cards, with the files offered at the top
    var ideas = n.mode === 'ideas' && window.QDAnswer && window.QDAnswer.note;
    var files = window.QDAnswer ? dl('html', 'HTML') + dl('md', '.md') + dl('pdf', 'PDF') : '';
    return (ideas ? '<div class="acts2 dls">' + files + '</div><div class="qdans">' + window.QDAnswer.note(n) + '</div>' : fmt(n.verdict)) + sp + news +
      '<div class="acts2 dls"><span class="m" style="flex:1 0 100%">' + (n.cited_uids || []).length + ' papers cited' + (files && !ideas ? ' · save a copy:' : '') + '</span>' +
      (ideas ? '' : files) + '<span style="flex:1"></span>' +
      '<button class="btn small danger" data-cdel="' + esc(n.id) + '">Delete</button></div>';
  }

  function noteCard(n, open) {
    return '<details class="card" data-cid="' + esc(n.id) + '"' + (open ? ' open' : '') + '><summary><div class="q"><span class="tag">' + esc(BG_LABEL[n.mode] || 'Council') + '</span>' +
      (n.score != null ? '<span class="tag">' + esc(n.score) + '/100</span>' : '') + esc(n.question) + '</div>' +
      '<div class="m">' + esc(String(n.at || '').slice(0, 16).replace('T', ' ')) + (n.thread_id === THREAD ? ' · asked on the phone' : '') + '</div></summary>' +
      '<div class="cbody">' + (CFULL[n.id] ? noteBody(CFULL[n.id]) : '<div class="note"><span class="spin"></span>Loading…</div>') + '</div></details>';
  }
  function waitingHtml(rs) {
    return rs.map(function (r) {
      return '<div class="card"><div class="q"><span class="tag">' + (r.status === 'running' ? 'running now' : 'queued') + '</span>' + esc(r.question) + '</div>' +
        '<div class="m">' + esc(String(r.at || '').slice(0, 16).replace('T', ' ')) + '</div>' +
        '<div class="acts2"><button class="btn small danger" data-cdrop="' + esc(r.id) + '">Remove</button></div></div>';
    }).join('');
  }
  // ------------------------------------------------------------- My PDFs
  // The private library of papers saved as text (functions/api/pdfs.js). A PDF
  // is read on the phone (pdftext.js); the file never leaves it.
  var MYPDFS = null, MYPDF = store.get('qd_m_pdf', ''), PDF_NOTE = '', PDF_MAX = 400000;
  function rerender() { if (TAB === 'ask' || TAB === 'more') renderTab(TAB); }
  function loadPdfs(force) {
    if (MYPDFS && !force && !MYPDFS.err) return;
    if (!MYPDFS) MYPDFS = { loading: true, list: [] };
    api('/api/pdfs').then(function (j) { MYPDFS = { list: j.pdfs || [] }; },
      function (e) { MYPDFS = { list: [], err: errMsg(e) }; }).then(rerender);
  }
  function fileBtn(label, attr, accept, primary) {
    return '<label class="btn filebtn' + (primary ? ' primary' : '') + '">' + label + '<input type="file" accept="' + accept + '" ' + attr + '="1" hidden></label>';
  }
  function pdfPicker() {
    loadPdfs();
    if (MYPDFS.loading) return '<div class="note"><span class="spin"></span>Loading your saved PDFs…</div>';
    var L = MYPDFS.list, cur = L.filter(function (d) { return d.id === MYPDF; })[0];
    return (MYPDFS.err ? '<div class="note">Could not load your PDFs (' + esc(MYPDFS.err) + ').</div>' : '') +
      (L.length ? '<label class="picker">PDF<select data-pdfsel="1"><option value="">Choose a saved PDF…</option>' + L.map(function (d) {
        return '<option value="' + esc(d.id) + '"' + (cur && cur.id === d.id ? ' selected' : '') + '>' + esc(d.name) + (d.pages ? ' · ' + d.pages + ' p' : '') + '</option>';
      }).join('') + '</select></label>' : '') +
      '<div class="btns" style="margin-top:10px">' + fileBtn('Add a PDF', 'data-pdffile', '.pdf,application/pdf') + '</div>' +
      '<div class="hint" id="pdfnote">' + esc(PDF_NOTE || (cur ? 'Asking about ' + cur.name + ' · ' + Math.round(cur.chars / 1000) + 'K characters, saved ' + String(cur.at || '').slice(0, 10) + '.'
        : 'A PDF is read on this phone and saved as text, so you never upload it again.')) + '</div>';
  }
  function pdfNote(t) { PDF_NOTE = t; var n = $('pdfnote'); if (n) n.textContent = t; }
  function savePdfFile(file) {
    if (!window.QDPdf) { toast('The PDF reader did not load. Refresh the app and try again.', 6000); return; }
    pdfNote('Reading ' + file.name + '…');
    window.QDPdf.paper(file, PDF_MAX, function (p, n) { pdfNote('Reading page ' + p + ' of ' + n + '…'); })
      .then(function (res) {
        pdfNote('Saving…');
        return api('/api/pdfs', { json: { name: file.name.slice(0, 160), pages: res.pages, text: res.text }, timeout: 60000 });
      })
      .then(function (j) {
        if (!j || !j.id) throw new Error((j && j.error) || 'not saved');
        MYPDF = j.id; store.set('qd_m_pdf', MYPDF); PDF_NOTE = '';
        MYPDFS = { list: [j].concat(((MYPDFS && MYPDFS.list) || []).filter(function (d) { return d.id !== j.id; })) };
        toast('Saved: ' + j.name); rerender();
      })
      .catch(function (e) { PDF_NOTE = 'Could not save it: ' + errMsg(e); rerender(); });
  }
  function viewPdfs() {
    loadPdfs();
    var L = MYPDFS.loading ? null : MYPDFS.list;
    return backRow() + '<div class="btns" style="margin-top:12px">' + fileBtn('Add a PDF', 'data-pdffile', '.pdf,application/pdf', true) + '</div>' +
      '<div class="hint" id="pdfnote">' + esc(PDF_NOTE || 'Read on this phone and saved as text, privately, until you delete it. Ask about any of them here or on the Ask tab, or from Claude through your Quant Digest connector.') + '</div>' +
      (MYPDFS.err ? '<div class="note">Could not load your PDFs (' + esc(MYPDFS.err) + ').</div>' : '') +
      (L === null ? '<div class="note"><span class="spin"></span>Loading…</div>' : !L.length ? '<div class="note">No saved PDFs yet.</div>' :
        '<div class="sec">Saved (' + L.length + ')</div>' + L.map(function (d) {
          return '<div class="card"><div class="q">' + esc(d.name) + '</div><div class="m">' + (d.pages ? d.pages + ' pages · ' : '') +
            Math.round(d.chars / 1000) + 'K characters · saved ' + esc(String(d.at || '').slice(0, 10)) + '</div>' +
            '<div class="acts2"><button class="btn small primary" data-pdfask="' + esc(d.id) + '">Ask about it</button>' +
            '<button class="btn small danger" data-pdfdel="' + esc(d.id) + '">Delete</button></div></div>';
        }).join(''));
  }
  // ------------------------------------------------------------- Strategy ideas
  // Written by the strategy scout routine every 6 hours (mode "ideas").
  var IDEA_FOCUS = '';
  function viewIdeas() {
    loadCouncil();
    var C = CIDX || { loading: true, notes: [], queue: [] };
    var notes = C.notes.filter(function (n) { return n.mode === 'ideas'; });
    var waiting = C.queue.filter(function (r) { return r.mode === 'ideas' && (r.status === 'queued' || r.status === 'running'); });
    return backRow() + '<div class="hint">Every 6 hours Claude searches the archive and beyond for five implementable strategies, macro and CTA first, never repeating earlier ones. On your Claude plan.</div>' +
      '<label class="field"><input id="ideafocus" type="text" placeholder="Optional focus, e.g. FX carry timing" value="' + esc(IDEA_FOCUS) + '" aria-label="Focus"></label>' +
      '<div class="btns"><button class="btn primary" data-act="ideasgo">Find 5 ideas now</button></div>' +
      (waiting.length ? '<div class="sec">Running</div>' + waitingHtml(waiting) : '') +
      '<div class="sec">Runs' + (notes.length ? ' (' + notes.length + ')' : '') + '</div>' +
      (C.err ? '<div class="note">Could not load (' + esc(C.err) + ').</div>' : C.loading ? '<div class="note"><span class="spin"></span>Loading…</div>'
        : notes.length ? notes.map(function (n, i) { return noteCard(n, i === 0); }).join('') : '<div class="note">No ideas yet: the next scheduled run puts five here.</div>');
  }
  // ------------------------------------------------------------- CV review
  // As on the desktop CV tab: the text is read on the phone and sent once;
  // it is kept privately until the review is written, then deleted.
  var CV_ROLES = ['Macro / systematic quantitative researcher at a hedge fund', 'Systematic macro / CTA quant researcher',
    'Systematic equity / factor quant researcher', 'Quant researcher at a multi-strategy fund', 'Quant researcher at an asset manager', 'Quant strategist at a bank'];
  var CV = { task: 'cvreview', persp: 'own', role: CV_ROLES[0], text: '', label: '', info: '' };
  var CV_MIN = 200, CV_MAX = 40000;
  var isCvMode = function (m) { return m === 'cvreview' || m === 'cvprep'; };
  function viewCv() {
    loadCouncil();
    var C = CIDX || { loading: true, notes: [], queue: [] };
    var notes = C.notes.filter(function (n) { return isCvMode(n.mode); });
    var waiting = C.queue.filter(function (r) { return isCvMode(r.mode) && (r.status === 'queued' || r.status === 'running'); });
    var prep = CV.task === 'cvprep', n = CV.text.trim().length;
    return backRow() + segBar([['cvreview', 'Review'], ['cvprep', 'Interview prep']], CV.task, 'cvt') +
      (prep ? '' : segBar([['own', 'My CV'], ['candidate', 'A candidate’s CV']], CV.persp, 'cvp')) +
      '<label class="field"><input id="cvrole" type="text" list="cvroles" value="' + esc(CV.role) + '" maxlength="200" aria-label="Target role" placeholder="Target role">' +
      '<datalist id="cvroles">' + CV_ROLES.map(function (x) { return '<option value="' + esc(x) + '">'; }).join('') + '</datalist></label>' +
      '<label class="field"><textarea id="cvtext" rows="8" placeholder="Paste the CV text here, or choose a PDF" aria-label="CV text">' + esc(CV.text) + '</textarea></label>' +
      '<div class="btns">' + fileBtn('Choose a PDF', 'data-cvfile', '.pdf,application/pdf,.txt,.md,text/plain') +
      '<button class="btn primary" data-act="cvgo">' + (prep ? 'Prep in background' : 'Review in background') + '</button></div>' +
      '<div class="hint" id="cvinfo">' + esc(CV.info || (n ? n.toLocaleString() + ' characters' : '')) + '</div>' +
      '<div class="hint">Read on this phone; only the text is sent. Claude reviews it on your plan; the text is kept privately until the review is written, then deleted. Only you see it.</div>' +
      (waiting.length ? '<div class="sec">Running</div>' + waitingHtml(waiting) : '') +
      '<div class="sec">Reviews' + (notes.length ? ' (' + notes.length + ')' : '') + '</div>' +
      (C.loading ? '<div class="note"><span class="spin"></span>Loading…</div>' : notes.length ? notes.map(function (x) { return noteCard(x, false); }).join('') : '<div class="note">Nothing here yet.</div>');
  }
  function cvSubmit(el) {
    var t = $('cvtext'); if (t) CV.text = t.value;
    var ro = $('cvrole'); if (ro) CV.role = ro.value;
    var text = CV.text.trim();
    if (text.length < CV_MIN) { toast('The CV text is too short: paste it, or choose a PDF with selectable text.', 6000); return; }
    if (text.length > CV_MAX) { toast('The CV is over ' + CV_MAX / 1000 + 'K characters; trim it.', 6000); return; }
    el.disabled = true;
    api('/api/council', { json: { mode: CV.task, cv_text: text, perspective: CV.persp, target_role: String(CV.role || '').trim(), label: CV.label, thread_id: 'cv' }, timeout: 20000 })
      .then(function (j) {
        if (!j || !j.id) throw new Error((j && j.error) || 'not queued');
        CV.text = ''; CV.label = ''; CV.info = '';
        toast(j.started ? 'Started: the review appears here in a few minutes.' : 'Queued: the next routine run picks it up.', 6000);
        loadCouncil(true); renderTab('more');
      })
      .catch(function (e) { el.disabled = false; toast('Not sent: ' + errMsg(e), 8000); });
  }
  // ------------------------------------------------------------- Desk sleeves
  var SLEEVE = store.get('qd_m_sleeve', 'trend_cta');
  function viewSleeves() {
    var keys = Object.keys(SLEEVE_FALLBACK);
    if (keys.indexOf(SLEEVE) < 0) SLEEVE = keys[0];
    var html = backRow() + periodPicker() + '<label class="picker">Sleeve<select data-sleeve="1">' + keys.map(function (k) {
      return '<option value="' + k + '"' + (k === SLEEVE ? ' selected' : '') + '>' + esc(sleeveLabel(k)) + '</option>';
    }).join('') + '</select></label>';
    var rows;
    if (PERIOD === 'latest') rows = FEED.items || [];
    else {
      var pr = periodRows(function () { if (TAB === 'more') renderTab('more'); });
      if (pr === null) return html + '<div class="note"><span class="spin"></span>Loading…</div>';
      if (pr === 'error') return html + '<div class="note">Could not load this period. <button class="btn small" data-act="reperiod">Try again</button></div>';
      rows = pr;
    }
    rows = rows.filter(function (x) { return (x.sleeves || []).indexOf(SLEEVE) >= 0; }).slice().sort(byScore);
    return html + '<div class="dateline">' + rows.length + ' papers · ' + esc(sleeveLabel(SLEEVE)) + ' <span>· ' +
      esc(PERIOD === 'latest' ? 'last ' + (FEED.window_days || 30) + ' days' : periodName(PERIOD)) + ', best score first</span></div>' +
      list(rows, 'sleeve:' + SLEEVE + ':' + PERIOD, 'Nothing in this sleeve for this period.');
  }
  // ------------------------------------------------------------- Saved
  var SAVED_SORT = store.get('qd_m_savedsort', 'new');
  function viewSaved() {
    var g = Object.keys(SAVED).map(function (k) { return SAVED[k]; }).filter(inPeriod);
    g.forEach(function (x) { if (!x.uid) x.uid = 'u:' + x.url; remember(x); });
    g.sort(SAVED_SORT === 'score' ? byScore : function (a, b) { return (b._savedAt || 0) - (a._savedAt || 0); });
    return periodPicker() + segBar([['new', 'Newest saved'], ['score', 'Best score']], SAVED_SORT, 'ssort') +
      '<div class="dateline">' + g.length + ' saved' + (PERIOD === 'latest' ? '' : ' · ' + esc(periodName(PERIOD))) + ' <span>· on this phone, opens offline · synced with the desktop site</span></div>' +
      list(g, 'saved', 'Nothing saved yet. Tap ☆ on any paper and it is kept here, readable offline.');
  }

  // ------------------------------------------------------------- More
  var CLASSIC_SEG = 'overall', CLASSIC_PICK = '';
  var KEYS = null, KEY_NEW = '';
  var INSTALL = null;
  window.addEventListener('beforeinstallprompt', function (e) { e.preventDefault(); INSTALL = e; if (TAB === 'more') renderTab('more'); });
  var standalone = function () {
    return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || navigator.standalone === true;
  };
  function themeNow() { try { return localStorage.getItem('qd_m_theme') || 'system'; } catch (e) { return 'system'; } }
  function viewMore(sub) {
    if (sub === 'classics') return viewClassics();
    if (sub === 'add') return viewAdd();
    if (sub === 'routine') return viewRoutine();
    if (sub === 'ideas') return viewIdeas();
    if (sub === 'cv') return viewCv();
    if (sub === 'pdfs') return viewPdfs();
    if (sub === 'sleeves') return viewSleeves();
    var ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
    var install = standalone() ? '' : INSTALL
      ? '<button class="mrow" data-act="install"><span>Install the app</span><em>home screen</em></button>'
      : ios ? '<div class="card">To install: tap <b>Share</b>, then <b>Add to Home Screen</b>.</div>' : '';
    return install +
      '<a class="mrow" href="#/more/ideas"><span>Strategy ideas</span><em>five every 6 hours ›</em></a>' +
      '<a class="mrow" href="#/more/pdfs"><span>My PDFs</span><em>saved papers to ask about ›</em></a>' +
      '<a class="mrow" href="#/more/cv"><span>CV review</span><em>review or interview prep ›</em></a>' +
      '<a class="mrow" href="#/more/sleeves"><span>Desk sleeves</span><em>trend, carry, FX… by period ›</em></a>' +
      '<a class="mrow" href="#/more/classics"><span>Classics</span><em>most-cited finance papers ›</em></a>' +
      '<a class="mrow" href="#/more/add"><span>Add a paper</span><em>DOI or arXiv ›</em></a>' +
      '<a class="mrow" href="#/more/routine"><span>Background routine key</span><em>for the routine ›</em></a>' +
      '<a class="mrow" href="/?desktop=1" data-desktop="1"><span>Map and anchors</span><em>full site ↗</em></a>' +
      '<div class="sec">Theme</div>' + segBar([['system', 'System'], ['light', 'Light'], ['dark', 'Dark']], themeNow(), 'th') +
      '<div class="sec">Account</div>' +
      '<button class="mrow" data-act="refresh"><span>Refresh now</span><em>newest papers and app version</em></button>' +
      '<button class="mrow" data-act="signin"><span>Sign in again</span><em>if papers stop loading</em></button>' +
      '<a class="mrow" href="/?desktop=1" data-desktop="1"><span>Use the desktop site</span><em>remembered</em></a>' +
      '<div class="foot">' + (FEED.built ? 'Feed built ' + esc(String(FEED.built).replace('T', ' ').slice(0, 16)) + ' UTC · ' +
        fmtN(FEED.items.length) + ' papers from the last ' + (FEED.window_days || 30) + ' days · ' + fmtN(FEED.n_total) + ' in the archive.' : '') +
      '<br>Saved papers live on this phone and open offline.</div>';
  }
  function forceRefresh() {
    var b = document.getElementById('refreshBtn');
    if (b) b.classList.add('spin');
    toast('Refreshing…');
    if (window.QDOutside && window.QDOutside.forceRefresh) window.QDOutside.forceRefresh(); else location.reload();
  }
  document.getElementById('refreshBtn').addEventListener('click', forceRefresh);
  function backRow() { return '<a class="mrow" href="#/more"><span style="font-size:15px;color:var(--accent)">‹ More</span></a>'; }
  function viewClassics() {
    var L = LAZY.classics;
    if (!L || L.state !== 'ok') { lazy('classics', function () { if (TAB === 'more') renderTab('more'); }); return backRow() + lazyNote('classics'); }
    var C = L.data, html = backRow() + segBar([['overall', 'All time'], ['modern', 'Modern'], ['topics', 'By topic'], ['journals', 'By journal']], CLASSIC_SEG, 'cseg');
    var rows;
    if (CLASSIC_SEG === 'topics' || CLASSIC_SEG === 'journals') {
      var keys = Object.keys(C[CLASSIC_SEG] || {});
      if (keys.indexOf(CLASSIC_PICK) < 0) CLASSIC_PICK = keys[0] || '';
      html += '<label class="picker">' + (CLASSIC_SEG === 'topics' ? 'Topic' : 'Journal') + '<select data-cpick="1">' + keys.map(function (k) {
        return '<option' + (k === CLASSIC_PICK ? ' selected' : '') + '>' + esc(k) + '</option>';
      }).join('') + '</select></label>';
      rows = (C[CLASSIC_SEG] || {})[CLASSIC_PICK] || [];
    } else rows = C[CLASSIC_SEG] || [];
    return html + list(rows.slice(), 'classics:' + CLASSIC_SEG + ':' + CLASSIC_PICK, 'Nothing here.');
  }
  function viewAdd() {
    return backRow() + '<label class="field"><input id="addid" type="text" inputmode="url" autocapitalize="off" autocomplete="off" spellcheck="false" ' +
      'placeholder="10.1111/jofi.12345 or 2503.05966" aria-label="DOI or arXiv id"></label>' +
      '<div class="btns"><button class="btn primary" data-act="addid">Add to archive</button></div>' +
      '<div class="hint">A DOI, an arXiv id, or a doi.org / arxiv.org link. It goes through the same resolver and daily scoring as every other paper, and shows up after the next ingest run.</div>' +
      addRegister();
  }
  // The register of every add request (added.json, rebuilt on each deploy):
  // added, already in the archive, or not found. Requests from this phone that
  // no deploy has picked up yet are listed first as waiting.
  var ADD_STATUS = { added: 'Added', already: 'Already in the archive', unresolved: 'Not found' };
  function addRegister() {
    var L = LAZY['added'];
    if (!L || L.state !== 'ok') { lazy('added', function () { if (TAB === 'more') renderTab('more'); }); return lazyNote('added'); }
    var reg = Array.isArray(L.data) ? L.data : [], seen = {};
    reg.forEach(function (r) { seen[String(r.id || '').toLowerCase()] = 1; });
    var waiting = Object.keys(QUEUED).filter(function (k) { return !seen[k.toLowerCase()]; })
      .sort(function (a, b) { return QUEUED[b] - QUEUED[a]; });
    var html = '';
    if (waiting.length) html += '<div class="sec">Waiting for the ingest run</div>' + waiting.slice(0, 30).map(function (k) {
      return '<div class="card"><div class="q" style="font-size:14px">' + esc(k) + '</div><div class="m">sent ' +
        esc(new Date(QUEUED[k]).toLocaleString('en-GB')) + '</div></div>';
    }).join('');
    html += '<div class="sec">Register · ' + fmtN(reg.length) + '</div>';
    if (!reg.length) return html + '<div class="note">Nothing added yet.</div>';
    return html + reg.slice(0, SHOW.added || PAGE).map(function (r) {
      var st = '<div class="m">' + esc(ADD_STATUS[r.status] || r.status || '') + ' · ' + esc(r.at || '') + ' · ' + esc(r.id || '') + '</div>';
      if (r.url && r.title && !r.hidden) return st + row(r);
      return '<div class="card"><div class="q" style="font-size:14px">' + esc(r.title || r.id || '') + '</div>' + st + '</div>';
    }).join('') + (reg.length > (SHOW.added || PAGE) ? '<button class="more-btn" data-more="added">Show more · ' +
      (reg.length - (SHOW.added || PAGE)) + ' left</button>' : '');
  }
  function viewRoutine() {
    if (!KEYS) {
      KEYS = { loading: true, list: [] };
      api('/api/routine-key').then(function (j) { KEYS = { list: Array.isArray(j) ? j : [] }; },
        function (e) { KEYS = { list: [], err: errMsg(e) }; }).then(function () { if (TAB === 'more') renderTab('more'); });
    }
    return backRow() + '<div class="note">A scheduled Claude Code routine answers what you run in the background, on your Claude plan, while you are offline. ' +
      'It needs a key to reach the archive: create one and paste it into the routine’s environment as <b>QD_ROUTINE_KEY</b>. ' +
      'The key is shown once and lasts 90 days.</div>' +
      (KEY_NEW ? '<div class="card"><b>New key (copied):</b><div class="key">' + esc(KEY_NEW) + '</div></div>' : '') +
      (KEYS.loading ? '<div class="note"><span class="spin"></span>Loading…</div>' : '') +
      (KEYS.err ? '<div class="note">' + esc(KEYS.err) + '</div>' : '') +
      KEYS.list.map(function (k) {
        return '<div class="card"><div class="q" style="font-size:15px">' + esc(k.label) + '</div><div class="m">created ' +
          esc(String(k.created).slice(0, 10)) + ' · expires ' + esc(new Date(k.exp * 1000).toISOString().slice(0, 10)) + '</div>' +
          '<div class="acts2"><button class="btn small danger" data-rkrevoke="' + esc(k.id) + '">Revoke</button></div></div>';
      }).join('') +
      '<div class="btns" style="margin-top:14px"><button class="btn" data-act="rknew">Create a routine key</button></div>';
  }
  function applyTheme(t) {
    if (t === 'system') delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = t;
    // stored as a bare word: index.html reads it before this script loads
    try { localStorage.setItem('qd_m_theme', t); } catch (e) {}
  }

  // ------------------------------------------------------------- paper view
  function pdfOf(x) {
    var u = String(x.url || ''), m;
    if (x.pdf_url) return x.pdf_url;
    if ((m = u.match(/arxiv\.org\/abs\/([^?#]+)/))) return 'https://arxiv.org/pdf/' + m[1];
    if ((m = u.match(/nber\.org\/papers\/(w\d+)/))) return 'https://www.nber.org/system/files/working_papers/' + m[1] + '/' + m[1] + '.pdf';
    if (/\.pdf($|\?)/i.test(u)) return u;
    return '';
  }
  function rbar(label, val, pct) {
    return '<div class="rbar"><span>' + esc(label) + '</span><b>' + esc(val) + '</b><i><u style="width:' +
      Math.max(0, Math.min(100, pct)) + '%"></u></i></div>';
  }
  var PAPER_UID = '';
  function paperHtml(x) {
    if (!x) return '<div class="pbar"><button data-act="back" aria-label="Back">‹ Back</button></div><div class="pbody"><div class="note">' +
      'That paper is not loaded on the phone. Search for it, or open the full site.</div></div>';
    var lvl = function (v) { return v == null ? '–' : v + '/3'; };
    var pct = function (v) { return v == null ? '–' : Math.round(v * 100) + '%'; };
    var has = x.generality != null || x.contribution != null || x.testability != null || x.relevance_posterior != null;
    var rub = has ? rbar('Relevance', pct(x.relevance_posterior), (x.relevance_posterior || 0) * 100) +
      rbar('Generality', lvl(x.generality), (x.generality || 0) / 3 * 100) +
      rbar('Contribution' + (x.novelty_type && x.novelty_type !== 'none' ? ' (' + x.novelty_type + ')' : ''), lvl(x.contribution), (x.contribution || 0) / 3 * 100) +
      rbar('Testability', lvl(x.testability), (x.testability || 0) / 3 * 100) +
      rbar('Novelty vs history', pct(x.novelty_posterior), (x.novelty_posterior || 0) * 100) +
      rbar('Desk fit', lvl(x.desk_fit), (x.desk_fit || 0) / 3 * 100) : '';
    var pdf = pdfOf(x);
    var sl = (x.sleeves || []).filter(function (k) { return k !== 'other'; })
      .map(function (k) { return '<span class="chip">' + esc(sleeveLabel(k)) + '</span>'; }).join('');
    var kick = [src(x), String(x.date || x.seen || '').slice(0, 10), x.topic].filter(Boolean).join(' · ');
    var canAdd = x._outside && !QUEUED[x.uid] && window.QDOutside && window.QDOutside.addable(x.uid);
    return '<div class="pbar"><button data-act="back" aria-label="Back">‹ Back</button>' +
      (x.url ? '<button class="star' + (isSaved(x) ? ' on' : '') + '" data-star="' + esc(x.uid) + '" aria-label="Save">' + (isSaved(x) ? '★' : '☆') + '</button>' : '') + '</div>' +
      '<div class="pbody"><div class="kick">' + esc(kick) + '</div>' +
      '<h1>' + esc(x.title) + '</h1>' + (x.authors ? '<div class="auth">' + esc(x.authors) + '</div>' : '') +
      '<div class="acts">' +
      (x.url ? '<a class="btn primary" href="' + esc(x.url) + '" target="_blank" rel="noopener">Open paper</a>' : '') +
      (pdf ? '<a class="btn" href="' + esc(pdf) + '" target="_blank" rel="noopener">PDF</a>' : '') +
      (navigator.share && x.url ? '<button class="btn" data-act="share">Share</button>' : '') +
      '<button class="btn" data-act="askabout">Explain (background)</button>' +
      '<button class="btn" data-act="implbg">Implement (background)</button>' +
      (canAdd ? '<button class="btn" data-add="' + esc(x.uid) + '">+ Add to archive</button>' : '') +
      '</div>' +
      (x.summary ? '<p class="lede">' + esc(x.summary) + '</p>' : '') +
      (sl ? '<div class="chips" style="margin-top:14px">' + sl + '</div>' : '') +
      (has ? '<div class="rubric-h"><span>Rubric</span><em>' + (x.score != null ? Math.round(x.score) + ' / 100 rating' : 'unrated') + '</em></div>' + rub : '') +
      '<div class="pfoot">' + (x._outside ? 'Not in your archive yet. Add it and it is resolved and scored like any other paper.'
        : x.score == null ? (isPrac(x) ? 'Practitioner post — listed as-is, not scored.' : 'Not scored.')
        : 'Scores are a rubric judgment — skim, don’t trust blindly.') + '</div></div>';
  }
  function openPaper(uid) {
    PAPER_UID = uid;
    var p = $('paper');
    p.innerHTML = paperHtml(BYUID[uid]);
    p.scrollTop = 0;
    p.setAttribute('aria-hidden', 'false');
    p.classList.add('open');
  }
  function closePaper() {
    var p = $('paper');
    if (!p.classList.contains('open')) return;
    p.classList.remove('open'); p.setAttribute('aria-hidden', 'true'); p.style.transform = '';
    PAPER_UID = '';
  }
  // swipe back from the left edge, as in a native app
  (function () {
    var p = $('paper'), x0 = -1, y0 = 0, dx = 0, live = false;
    p.addEventListener('touchstart', function (e) {
      var t = e.touches[0];
      if (t.clientX > 28) { x0 = -1; return; }
      x0 = t.clientX; y0 = t.clientY; dx = 0; live = false;
    }, { passive: true });
    p.addEventListener('touchmove', function (e) {
      if (x0 < 0) return;
      var t = e.touches[0]; dx = t.clientX - x0;
      if (!live && Math.abs(t.clientY - y0) > Math.abs(dx)) { x0 = -1; return; }
      if (dx > 6) { live = true; p.classList.add('drag'); p.style.transform = 'translateX(' + dx + 'px)'; }
    }, { passive: true });
    p.addEventListener('touchend', function () {
      if (x0 < 0) return;
      p.classList.remove('drag');
      if (live && dx > Math.min(110, window.innerWidth * 0.3)) goBack();
      else p.style.transform = '';
      x0 = -1;
    });
  }());
  function goBack() {
    if (history.length > 1 && /^#\/p\//.test(location.hash) && ENTERED_PAPER_IN_APP) history.back();
    else location.hash = '#/' + TAB + (TAB_SUB[TAB] ? '/' + TAB_SUB[TAB] : '');
  }
  var ENTERED_PAPER_IN_APP = false;

  // ------------------------------------------------------------- tabs, routing
  var TITLES = { today: 'Today', search: 'Search', ask: 'Ask', saved: 'Saved', more: 'More' };
  var VIEWS = { today: viewToday, search: viewSearch, ask: viewAsk, saved: viewSaved, more: function () { return viewMore(TAB_SUB.more); } };
  var TAB = 'today', TAB_SUB = {};
  function renderTab(t) {
    var pane = $('pane-' + t);
    var y = pane.scrollTop;
    var active = document.activeElement, keepId = active && pane.contains(active) ? active.id : '';
    var selS = keepId && active.selectionStart, selE = keepId && active.selectionEnd;
    pane.innerHTML = '<div class="wrap">' + VIEWS[t]() + '</div>';
    pane.scrollTop = y;
    if (keepId && $(keepId)) { var el = $(keepId); el.focus(); try { el.setSelectionRange(selS, selE); } catch (e) {} }
    if (t === 'ask') wireAsk();
    wireNotes(t);
  }
  function wireNotes(t) {
    Array.prototype.forEach.call(document.querySelectorAll('#pane-' + t + ' details[data-cid]'), function (d) {
      d.ontoggle = function () {
        var id = d.getAttribute('data-cid');
        if (!d.open || CFULL[id]) return;
        api('/api/council?id=' + encodeURIComponent(id)).then(function (n) {
          CFULL[id] = n; d.querySelector('.cbody').innerHTML = noteBody(n);
        }).catch(function (e) { d.querySelector('.cbody').innerHTML = '<div class="note">Could not load this note (' + esc(errMsg(e)) + ').</div>'; });
      };
      if (d.open && !CFULL[d.getAttribute('data-cid')]) d.ontoggle();
    });
  }
  function wireAsk() {
    var q = $('askq');
    if (q) q.oninput = function () { DRAFT = q.value; store.set('qd_m_draft', DRAFT); };
  }
  function subtitle() {
    if (TAB === 'today') return FEED.built ? 'updated ' + fmtDay(String(FEED.built).slice(0, 10)) : '';
    if (TAB === 'saved') return Object.keys(SAVED).length + ' papers';
    if (TAB === 'search') return FEED.n_total ? fmtN(FEED.n_total) + ' in the archive' : '';
    return '';
  }
  function route() {
    var h = (location.hash || '#/today').slice(2), parts = h.split('/');
    if (parts[0] === 'p') {
      var uid = decodeURIComponent(h.slice(2));
      if (!$('pane-' + TAB).firstChild) showTab(TAB, TAB_SUB[TAB] || '');
      if (!PAPER_UID || PAPER_UID !== uid) openPaper(uid);
      return;
    }
    closePaper();
    // old phone-site links (#/recent, #/desk, #/watched) land on Today
    if (/^(recent|desk|watched)$/.test(parts[0])) { SEG = parts[0]; parts = ['today']; }
    showTab(TITLES[parts[0]] ? parts[0] : 'today', parts.slice(1).join('/'));
  }
  function showTab(t, sub) {
    var changed = t !== TAB || sub !== (TAB_SUB[t] || '');
    TAB = t; TAB_SUB[t] = sub;
    Array.prototype.forEach.call(document.querySelectorAll('.pane'), function (p) { p.hidden = p.getAttribute('data-tab') !== t; });
    Array.prototype.forEach.call(document.querySelectorAll('#tabbar a'), function (a) {
      var on = a.getAttribute('data-tab') === t;
      a.classList.toggle('on', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    $('barTitle').textContent = TITLES[t];
    $('barSub').textContent = subtitle();
    if (changed || !$('pane-' + t).firstChild) { renderTab(t); if (changed && t === 'more') $('pane-more').scrollTop = 0; }
  }
  window.addEventListener('hashchange', route);

  // tapping the tab you are on scrolls it to the top, as native apps do
  $('tabbar').addEventListener('click', function (ev) {
    var a = ev.target.closest('a[data-tab]'); if (!a) return;
    var t = a.getAttribute('data-tab');
    if (t === TAB && !PAPER_UID) {
      ev.preventDefault();
      if (TAB_SUB[t]) location.hash = '#/' + t;
      else $('pane-' + t).scrollTo({ top: 0, behavior: 'smooth' });
    } else if (PAPER_UID) {
      ev.preventDefault();
      location.replace('#/' + t + (TAB_SUB[t] ? '/' + TAB_SUB[t] : ''));
    }
  });

  // ------------------------------------------------------------- events
  function refreshStars(uid) {
    var on = isSaved(BYUID[uid]);
    Array.prototype.forEach.call(document.querySelectorAll('[data-star="' + CSS.escape(uid) + '"]'), function (b) {
      b.classList.toggle('on', on); b.textContent = on ? '★' : '☆';
    });
    $('barSub').textContent = subtitle();
  }
  document.addEventListener('click', function (ev) {
    var t = ev.target, el, v;
    if ((el = t.closest('[data-star]'))) {
      ev.preventDefault(); ev.stopPropagation();
      v = el.getAttribute('data-star'); toggleSave(v); refreshStars(v);
      if (TAB === 'saved' && !PAPER_UID) renderTab('saved');
      return;
    }
    if ((el = t.closest('[data-add]'))) {
      ev.preventDefault(); ev.stopPropagation();
      addPaper(el.getAttribute('data-add'), el); return;
    }
    if ((el = t.closest('[data-seg]'))) { SEG = el.getAttribute('data-seg'); store.set('qd_m_seg', SEG); renderTab('today'); $('pane-today').scrollTop = 0; return; }
    if ((el = t.closest('[data-mode]'))) {
      var ta = $('askq'); if (ta) { DRAFT = ta.value; store.set('qd_m_draft', DRAFT); }
      ASK_MODE = el.getAttribute('data-mode'); store.set('qd_m_askmode', ASK_MODE); renderTab('ask'); return;
    }
    if ((el = t.closest('[data-ssort]'))) { SAVED_SORT = el.getAttribute('data-ssort'); store.set('qd_m_savedsort', SAVED_SORT); renderTab('saved'); return; }
    if ((el = t.closest('[data-cseg]'))) { CLASSIC_SEG = el.getAttribute('data-cseg'); renderTab('more'); return; }
    if ((el = t.closest('[data-th]'))) { applyTheme(el.getAttribute('data-th')); renderTab('more'); return; }
    if ((el = t.closest('[data-more]'))) {
      v = el.getAttribute('data-more');
      SHOW[v] = (SHOW[v] || (v === 'recent' ? PAGE * 2 : PAGE)) + PAGE; renderTab(TAB); return;
    }
    if ((el = t.closest('[data-pdfdel]'))) {
      v = el.getAttribute('data-pdfdel');
      if (!confirm('Delete this PDF and its saved text?')) return;
      api('/api/pdfs?id=' + encodeURIComponent(v), { method: 'DELETE' }).then(function () {
        if (MYPDF === v) { MYPDF = ''; store.set('qd_m_pdf', ''); }
        loadPdfs(true);
      }, function (e) { toast(errMsg(e)); });
      return;
    }
    if ((el = t.closest('[data-pdfask]'))) {
      MYPDF = el.getAttribute('data-pdfask'); store.set('qd_m_pdf', MYPDF);
      ASK_MODE = 'pdfqa'; store.set('qd_m_askmode', ASK_MODE); PDF_NOTE = '';
      location.hash = '#/ask'; renderTab('ask'); return;
    }
    if ((el = t.closest('[data-cvt]'))) { var ct = $('cvtext'); if (ct) CV.text = ct.value; CV.task = el.getAttribute('data-cvt'); renderTab('more'); return; }
    if ((el = t.closest('[data-cvp]'))) { var cp = $('cvtext'); if (cp) CV.text = cp.value; CV.persp = el.getAttribute('data-cvp'); renderTab('more'); return; }
    if ((el = t.closest('[data-cdrop]'))) {
      api('/api/council?request=' + encodeURIComponent(el.getAttribute('data-cdrop')), { method: 'DELETE' })
        .then(function () { loadCouncil(true); }, function (e) { toast(errMsg(e)); });
      return;
    }
    if ((el = t.closest('[data-cdismiss]'))) {
      api('/api/council?candidate=' + encodeURIComponent(el.getAttribute('data-cdismiss')), { method: 'DELETE' })
        .then(function () { loadCouncil(true); }, function (e) { toast(errMsg(e)); });
      return;
    }
    if ((el = t.closest('[data-cadd]'))) {
      v = el.getAttribute('data-cadd');
      addPaper(v, el).then(function (ok) {
        if (ok) api('/api/council?candidate=' + encodeURIComponent(v), { method: 'DELETE' }).then(function () { loadCouncil(true); }, function () {});
      });
      return;
    }
    if ((el = t.closest('[data-cdl]'))) {
      var dn = CFULL[el.getAttribute('data-cdl')];
      if (dn && window.QDAnswer) window.QDAnswer.press(el, dn, el.getAttribute('data-fmt') || 'html', function (m) { toast(m, 8000); });
      return;
    }
    if ((el = t.closest('[data-cdel]'))) {
      if (!confirm('Delete this saved council?')) return;
      api('/api/council?id=' + encodeURIComponent(el.getAttribute('data-cdel')), { method: 'DELETE' })
        .then(function () { loadCouncil(true); }, function (e) { toast(errMsg(e)); });
      return;
    }
    if ((el = t.closest('[data-rkrevoke]'))) {
      if (!confirm('Revoke this routine key? The routine stops working until it gets a new one.')) return;
      api('/api/routine-key?id=' + encodeURIComponent(el.getAttribute('data-rkrevoke')), { method: 'DELETE' })
        .then(function () { KEY_NEW = ''; KEYS = null; renderTab('more'); }, function (e) { toast(errMsg(e)); });
      return;
    }
    if ((el = t.closest('[data-desktop]'))) { try { localStorage.setItem('qd_desktop', '1'); } catch (e) {} return; }
    if ((el = t.closest('[data-act]'))) {
      var a = el.getAttribute('data-act'), q = $('askq') ? $('askq').value : DRAFT;
      if (a === 'back') goBack();
      else if (a === 'signin') signIn();
      else if (a === 'refresh') forceRefresh();
      else if (a === 'reload') loadFeed();
      else if (a === 'retry') { LAZY[el.getAttribute('data-lazy')] = null; renderTab(TAB); }
      else if (a === 'reperiod') { delete PROWS[PERIOD]; if (LAZY.periods && LAZY.periods.state === 'error') LAZY.periods = null; renderTab(TAB); }
      else if (a === 'waiting') { SHOW_WAITING = !SHOW_WAITING; renderTab('today'); }
      else if (a === 'hidden') { SHOW_HIDDEN = !SHOW_HIDDEN; renderTab('today'); }
      else if (a === 'outside') runOutside();
      else if (a === 'claude') { ev.preventDefault(); openInClaude(q, ASK_MODE); }
      else if (a === 'council') {
        ev.preventDefault();
        q = String(q || '').trim();
        if (!q) { toast('Type a question first.'); return; }
        copy('/council [thread:' + THREAD + '] ' + q);
        window.open('https://claude.ai/code', '_blank', 'noopener');
        toast('Copied /council. Paste it into a Claude Code session on the quant-digest repo; the verdict is saved here.', 7000);
      }
      else if (a === 'ideasgo') {
        var f = String(($('ideafocus') || {}).value || '').trim();
        el.disabled = true; el.textContent = 'Sending…';
        api('/api/council', { json: { question: f ? ('Strategy ideas: ' + f).slice(0, 300) : 'Strategy ideas', mode: 'ideas', thread_id: 'ideas' }, timeout: 20000 })
          .then(function (j) {
            if (!j || !j.id) throw new Error((j && j.error) || 'not queued');
            IDEA_FOCUS = '';
            toast(j.started ? 'Started: five ideas appear here in about 15 minutes.' : 'Queued: the next routine run picks it up.', 6000);
            loadCouncil(true); renderTab('more');
          })
          .catch(function (e) { el.disabled = false; el.textContent = 'Find 5 ideas now'; toast('Not sent: ' + errMsg(e), 8000); });
      }
      else if (a === 'cvgo') cvSubmit(el);
      else if (a === 'bg' && ASK_MODE === 'pdfqa') {
        var cur = MYPDFS && MYPDFS.list && MYPDFS.list.filter(function (d) { return d.id === MYPDF; })[0];
        if (!cur) { setBgStat('err', 'Choose a saved PDF, or add one, first.'); return; }
        runInBackground(q, 'pdfqa', el, { doc_id: cur.id }).then(function (ok) { if (ok) { DRAFT = ''; store.set('qd_m_draft', ''); if ($('askq')) $('askq').value = ''; } });
      }
      else if (a === 'bg') {
        runInBackground(q, ASK_MODE, el).then(function (ok) { if (ok) { DRAFT = ''; store.set('qd_m_draft', ''); if ($('askq')) $('askq').value = ''; } });
      }
      else if (a === 'addid') {
        var raw = $('addid').value, id = normId(raw);
        if (!id) { toast('That does not look like a DOI or an arXiv id.'); return; }
        addPaper(id, el).then(function (ok) { if (ok) { $('addid').value = ''; renderTab('more'); } });
      }
      else if (a === 'rknew') {
        el.disabled = true;
        api('/api/routine-key', { json: { label: 'council routine' } }).then(function (j) {
          KEY_NEW = j.key; copy(j.key); KEYS = null; toast('Key created and copied. It is shown only once.'); renderTab('more');
        }).catch(function (e) { el.disabled = false; toast('Could not create a key: ' + errMsg(e), 6000); });
      }
      else if (a === 'install' && INSTALL) { INSTALL.prompt(); INSTALL = null; }
      else if (a === 'share') {
        var x = BYUID[PAPER_UID]; if (x) navigator.share({ title: x.title, url: x.url }).catch(function () {});
      }
      else if (a === 'askabout') {
        var p = BYUID[PAPER_UID]; if (!p) return;
        runInBackground('Explain the paper "' + p.title + '"' + (p.uid && !/^[ut]:/.test(p.uid) ? ' (uid ' + p.uid + ')' : '') +
          (p.url ? ', ' + p.url : ''), 'explain', el);
      }
      else if (a === 'implbg') {
        var pi = BYUID[PAPER_UID]; if (!pi) return;
        runInBackground('Implement the paper "' + pi.title + '"' + (pi.uid && !/^[ut]:/.test(pi.uid) ? ' (uid ' + pi.uid + ')' : '') +
          (pi.url ? ', ' + pi.url : ''), 'implement', el);
      }
      return;
    }
    if ((el = t.closest('.row'))) {
      ENTERED_PAPER_IN_APP = true;
      location.hash = '#/p/' + encodeURIComponent(el.getAttribute('data-uid'));
    }
  });
  document.addEventListener('change', function (ev) {
    var el = ev.target;
    if (el.hasAttribute('data-period')) {
      PERIOD = el.value; store.set('qd_m_period', PERIOD);
      Object.keys(SHOW).forEach(function (k) { delete SHOW[k]; });
      renderTab(TAB); $('pane-' + TAB).scrollTop = 0;
    }
    else if (el.hasAttribute('data-pick')) { PICK[el.getAttribute('data-pick')] = el.value; store.set('qd_m_pick', PICK); renderTab('today'); $('pane-today').scrollTop = 0; }
    else if (el.hasAttribute('data-cpick')) { CLASSIC_PICK = el.value; renderTab('more'); }
    else if (el.hasAttribute('data-pdfsel')) { MYPDF = el.value; store.set('qd_m_pdf', MYPDF); PDF_NOTE = ''; renderTab(TAB); }
    else if (el.hasAttribute('data-sleeve')) { SLEEVE = el.value; store.set('qd_m_sleeve', SLEEVE); Object.keys(SHOW).forEach(function (k) { delete SHOW[k]; }); renderTab('more'); }
    else if (el.hasAttribute('data-pdffile')) { if (el.files && el.files[0]) savePdfFile(el.files[0]); }
    else if (el.hasAttribute('data-cvfile')) {
      var f = el.files && el.files[0]; if (!f) return;
      var ct = $('cvtext'); if (ct) CV.text = ct.value;
      CV.label = f.name; CV.info = 'Reading ' + f.name + '…'; renderTab('more');
      var isPdf = /pdf$/i.test(f.name) || f.type === 'application/pdf';
      (isPdf ? (window.QDPdf ? window.QDPdf.cv(f) : Promise.reject(new Error('the PDF reader did not load'))) : f.text())
        .then(function (t) {
          CV.text = String(t || '').trim();
          CV.info = CV.text.length < CV_MIN ? f.name + ': almost no text found. If it is a scanned PDF, paste the text instead.' : f.name + ' · ' + CV.text.length.toLocaleString() + ' characters read on this phone';
        }, function (e) { CV.info = 'Could not read ' + f.name + ': ' + errMsg(e); })
        .then(function () { renderTab('more'); });
    }
  });
  document.addEventListener('input', function (ev) {
    var id = ev.target.id;
    if (id === 'cvtext') CV.text = ev.target.value;
    else if (id === 'cvrole') CV.role = ev.target.value;
    else if (id === 'ideafocus') IDEA_FOCUS = ev.target.value;
  });
  document.addEventListener('submit', function (ev) {
    if (ev.target.id !== 'sform') return;
    ev.preventDefault();
    var q = $('q').value.trim();
    if (q) { $('q').blur(); runSearch(q); }
  });

  // ------------------------------------------------------------- boot
  var FEED_AT = 0;
  function loadFeed() {
    if (FEED_STATE !== 'ok') { FEED_STATE = 'loading'; if (TAB === 'today') renderTab('today'); }
    return api('/m/feed.json', { cache: 'no-cache' }).then(function (j) {
      FEED = j; FEED_STATE = 'ok'; FEED_AT = Date.now();
      // the feed's copy of a paper is the freshest, so it replaces any other
      (FEED.items || []).forEach(function (x) { norm(x); BYUID[x.uid] = x; });
      $('barSub').textContent = subtitle();
      renderTab(TAB);
      if (PAPER_UID && BYUID[PAPER_UID]) $('paper').innerHTML = paperHtml(BYUID[PAPER_UID]);
    }).catch(function () {
      if (FEED_STATE !== 'ok') { FEED_STATE = 'error'; renderTab(TAB); }
    });
  }
  // Opening the app after a while away fetches a fresh feed.
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible' && Date.now() - FEED_AT > 30 * 60e3) loadFeed();
    if (document.visibilityState === 'visible' && TAB === 'ask' && (CSTALE || busy(CIDX && CIDX.queue))) loadCouncil(true);
  });

  persistSaved();
  // saved papers are known before the feed arrives, so a #/p/ link to one opens offline
  Object.keys(SAVED).forEach(function (k) { var x = SAVED[k]; if (!x.uid) x.uid = 'u:' + x.url; remember(x); });
  if (navigator.onLine === false) banner('offline');
  if (/[?&]signin=/.test(location.search) && history.replaceState) history.replaceState(null, '', '/m/' + location.hash);
  route();
  loadFeed();
  pullSaved();

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/m/sw.js', { scope: '/m/' }).catch(function () {});
  }
})();
