// Looking outside the archive, shared by the phone app (/m/) and the desktop
// Ask tab. Four free sources, no key and no AI model:
//   OpenAlex (best match, and best match of the last three years), Crossref,
//   Semantic Scholar, arXiv.
//
// The first three are called straight from the browser. They meter keyless use
// per IP address, and a Cloudflare Function shares its address with strangers,
// so from there the allowance is often already spent. arXiv allows no browser
// calls, so it goes through /api/ask (mode 'outside'), which is also the second
// try for OpenAlex, and for Semantic Scholar if the server holds its free key. One source failing never hides the others: `failed` names
// it and the page says so.
(function () {
  'use strict';
  var PER = 15;                  // asked of each source
  var WAIT = 12000;              // ms before a source is given up on

  var STOP = {};
  ('a an and any are as at be been being but by can could did do does done for from get give had has have how i if in into is it its ' +
   'just literature may me might more most much my new no not now of on or our out over paper papers please question research review should ' +
   'so some still study studies such than that the their them then there these they this those to up us use used using was we were what ' +
   'when where whether which while who why will with would work works you your about after before across between during versus vs tell ' +
   'show evidence say says find build building implement explain best good well make makes survive work strategy strategies')
    .split(' ').forEach(function (w) { STOP[w] = 1; });

  // desk shorthand that titles and abstracts spell out
  var DESK = { fx: 'currency', em: 'emerging', vol: 'volatility', cb: 'central-bank', tsmom: 'time-series-momentum', gnn: 'graph-neural-network', gnns: 'graph-neural-network' };
  // The words worth searching for. A whole question, sent as typed, matches on
  // "does" and "after" as hard as on "momentum".
  function terms(q) {
    var seen = {}, out = [];
    String(q || '').toLowerCase().replace(/[‘’]/g, "'").split(/[^a-z0-9'À-ɏ-]+/).forEach(function (w) {
      w = w.replace(/'s$/, '').replace(/^['-]+|['-]+$/g, '');
      w = DESK[w] || w;
      if (w.length < 2 || STOP[w] || seen[w]) return;
      seen[w] = 1; out.push(w);
    });
    return out.slice(0, 9);
  }
  var stem = function (w) { return w.length > 6 ? w.slice(0, w.length - 2) : w.length > 4 ? w.replace(/(es|s)$/, '') : w; };
  var titleKey = function (t) { return String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, ''); };

  function plain(s) {
    var ent = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };
    var dec = function (x) {
      return x.replace(/&(amp|lt|gt|quot|apos|nbsp);/g, function (_, k) { return ent[k]; })
        .replace(/&#(\d{1,6});/g, function (all, n) { return +n < 1114112 ? String.fromCodePoint(+n) : all; });
    };
    // publishers double-encode; a tag needs a letter or slash, so "x < y" stays
    return dec(dec(String(s || ''))).replace(/<\/?[a-z][^<>]*>/gi, ' ').replace(/\s+/g, ' ').trim();
  }

  // One identity per paper. arXiv's own DOI is the arXiv id.
  function uidOf(doi, arxiv) {
    var d = String(doi || '').trim().toLowerCase().replace(/^https?:\/\/(dx\.)?doi\.org\//, '');
    var m = /^10\.48550\/arxiv\.(.+)$/.exec(d);
    var a = m ? m[1] : String(arxiv || '').trim();
    if (a && (m || !d)) return 'arxiv:' + a.replace(/v\d+$/, '');
    return d ? 'doi:' + d : '';
  }
  // What the add-paper workflow accepts (the same test as functions/api/ask.js).
  var ADDABLE = /^(doi:10\.\d{4,9}\/[\w.\/:+()<>;-]+|arxiv:[\w.\/-]+)$/i;
  function addable(uid) { return ADDABLE.test(String(uid || '')) && String(uid).length <= 200; }

  function getJson(url, retry) {
    var ctl = window.AbortController ? new AbortController() : null;
    var t = setTimeout(function () { if (ctl) ctl.abort(); }, WAIT);
    return fetch(url, { credentials: 'omit', referrerPolicy: 'no-referrer', signal: ctl ? ctl.signal : undefined }).then(function (r) {
      if (!r.ok) throw new Error('status ' + r.status);
      return r.json();
    }).then(function (j) { clearTimeout(t); return j; }, function (e) {
      clearTimeout(t);
      if (!retry) throw e;
      return new Promise(function (ok) { setTimeout(ok, 1600); }).then(function () { return getJson(url, false); });
    });
  }

  function deInvert(idx) {
    var out = [];
    Object.keys(idx || {}).forEach(function (w) { idx[w].forEach(function (p) { out[p] = w; }); });
    return out.join(' ');
  }
  function fromOpenAlex(ts, recent) {
    // fields/20 is Economics, Econometrics and Finance: unfiltered, "momentum"
    // is a physics word
    var f = 'has_abstract:true,primary_topic.field.id:fields/20,type:article|preprint' +
      (recent ? ',from_publication_date:' + (new Date().getFullYear() - 3) + '-01-01' : '');
    return getJson('https://api.openalex.org/works?per_page=' + PER + '&filter=' + encodeURIComponent(f) +
      '&select=id,doi,title,authorships,publication_year,primary_location,cited_by_count,open_access,abstract_inverted_index' +
      '&search=' + encodeURIComponent(ts.join(' '))).then(function (j) {
      return (j.results || []).map(function (w) {
        var loc = w.primary_location || {}, uid = uidOf(w.doi);
        return { uid: uid || w.id, title: w.title, year: w.publication_year, cites: w.cited_by_count || 0,
          authors: (w.authorships || []).slice(0, 6).map(function (a) { return (a.author && a.author.display_name) || ''; }).filter(Boolean).join(', '),
          venue: (loc.source && loc.source.display_name) || '', url: loc.landing_page_url || (w.doi || w.id),
          oa: !!(w.open_access && w.open_access.is_oa), abstract: deInvert(w.abstract_inverted_index), via: 'OpenAlex' };
      });
    });
  }
  // Crossref has no subject filter, so its hits must also read like finance.
  var FINANCE = /\b(financ|econom|econometr|market|asset|invest|portfolio|stock|equit|bond|yield|currenc|exchange rate|commodit|futures|option|hedg|volatilit|return|risk premi|monetary|inflation|bank|trading|trader|liquidity|credit|price|pricing|fund)/i;
  function fromCrossref(ts) {
    return getJson('https://api.crossref.org/works?rows=' + PER + '&filter=has-abstract:true,type:journal-article,type:posted-content' +
      '&select=DOI,title,abstract,author,issued,container-title,is-referenced-by-count&query.bibliographic=' +
      encodeURIComponent(ts.join(' '))).then(function (j) {
      return ((j.message && j.message.items) || []).map(function (w) {
        return { uid: uidOf(w.DOI), title: (w.title || [])[0], year: (((w.issued || {})['date-parts'] || [[]])[0] || [])[0],
          authors: (w.author || []).slice(0, 6).map(function (a) { return [a.given, a.family].filter(Boolean).join(' '); }).filter(Boolean).join(', '),
          venue: (w['container-title'] || [])[0] || (/^10\.2139\//.test(w.DOI) ? 'SSRN' : ''), cites: w['is-referenced-by-count'] || 0,
          url: 'https://doi.org/' + w.DOI, abstract: w.abstract, via: 'Crossref' };
      }).filter(function (h) { return FINANCE.test(h.title + ' ' + plain(h.abstract) + ' ' + h.venue); });
    });
  }
  function fromS2(ts) {
    return getJson('https://api.semanticscholar.org/graph/v1/paper/search?limit=' + PER + '&fieldsOfStudy=Economics,Business' +
      '&fields=title,year,venue,abstract,externalIds,citationCount,authors,url,isOpenAccess&query=' + encodeURIComponent(ts.join(' ')), true).then(s2Hits);
  }
  function s2Hits(j) {
      return (j.data || []).map(function (w) {
        var x = w.externalIds || {}, uid = uidOf(x.DOI, x.ArXiv);
        return { uid: uid || 's2:' + w.paperId, title: w.title, year: w.year, venue: w.venue || '', cites: w.citationCount || 0,
          authors: (w.authors || []).slice(0, 6).map(function (a) { return a.name; }).join(', '),
          url: /^doi:/.test(uid) ? 'https://doi.org/' + uid.slice(4) : /^arxiv:/.test(uid) ? 'https://arxiv.org/abs/' + uid.slice(6) : w.url,
          oa: !!w.isOpenAccess, abstract: w.abstract, via: 'Semantic Scholar' };
      });
  }
  function fromServer(ts, only) {
    return fetch('/api/ask', { method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ mode: 'outside', q: ts.join(' '), only: [only] }) }).then(function (r) {
      if (!r.ok) throw new Error('status ' + r.status);
      return r.json();
    }).then(function (j) {
      if (!(j.hits || []).length && (j.failed || []).length) throw new Error(j.failed[0]);
      if (only === 's2') return s2Hits(j.s2 || {});
      return (j.hits || []).map(function (h) { h.via = only === 'arxiv' ? 'arXiv' : 'OpenAlex'; return h; });
    });
  }

  // search('question', {known: fn(uid) -> bool, titles: {titleKey: 1}})
  //   -> {hits: [...best first, none already held], failed: ['arXiv', ...], terms}
  function search(q, opt) {
    opt = opt || {};
    var ts = terms(q);
    if (!ts.length) return Promise.resolve({ hits: [], failed: [], terms: ts });
    var jobs = [
      ['OpenAlex', function () { return fromOpenAlex(ts).catch(function () { return fromServer(ts, 'openalex'); }); }],
      ['OpenAlex (recent)', function () { return fromOpenAlex(ts, true); }],
      ['Crossref', function () { return fromCrossref(ts); }],
      ['Semantic Scholar', function () { return fromS2(ts).catch(function () { return fromServer(ts, 's2'); }); }],
      ['arXiv', function () { return fromServer(ts, 'arxiv'); }]
    ];
    return Promise.all(jobs.map(function (j) {
      return Promise.resolve().then(j[1]).then(function (h) { return { name: j[0], hits: h }; }, function () { return { name: j[0], hits: null }; });
    })).then(function (rs) {
      var byUid = {}, byTitle = {}, all = [];
      rs.forEach(function (r) {
        (r.hits || []).forEach(function (h, i) {
          h.title = plain(h.title); h.abstract = plain(h.abstract).slice(0, 1200); h.uid = String(h.uid || '');
          if (!h.title || !h.uid) return;
          var tk = titleKey(h.title), e = byUid[h.uid.toLowerCase()] || (tk.length > 14 && byTitle[tk]);
          if (e) {                                            // the same paper from another source
            e._rrf += 1 / (20 + i);
            if (e.via.indexOf(h.via) < 0) e.via += ', ' + h.via;
            if (!e.abstract) e.abstract = h.abstract;
            if (!e.venue) e.venue = h.venue;
            e.cites = Math.max(e.cites || 0, h.cites || 0); e.oa = e.oa || h.oa;
            if (!addable(e.uid) && addable(h.uid)) { e.uid = h.uid; e.url = h.url; }
            byUid[h.uid.toLowerCase()] = e;
            return;
          }
          h._rrf = 1 / (20 + i);
          byUid[h.uid.toLowerCase()] = h; if (tk.length > 14) byTitle[tk] = h;
          all.push(h);
        });
      });
      // a word counts where a word starts: "asset" in "assets", not "em" in "system"
      var ss = ts.map(function (w) {
        return new RegExp('(^|[^a-z0-9])' + stem(w).replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/-/g, '[- ]'));
      }), need = ss.length >= 3 ? 0.6 : 1, near = [];
      var hits = all.filter(function (h) {
        if (opt.known && opt.known(h.uid)) return false;
        if (opt.titles && opt.titles[titleKey(h.title)]) return false;   // held under another id
        if (/zenodo|figshare/i.test(h.venue)) return false;    // open upload sites: anything goes there
        var t = h.title.toLowerCase(), b = t + ' ' + h.abstract.toLowerCase(), nt = 0, nb = 0;
        ss.forEach(function (re) { if (re.test(t)) nt++; if (re.test(b)) nb++; });
        h._rank = h._rrf * 8 + nb / ss.length + 1.5 * nt / ss.length + Math.min(3, Math.log10(1 + (h.cites || 0))) * 0.12;
        if (nb / ss.length >= need) return true;
        if (nb / ss.length >= 0.5 && nt) near.push(h);
        return false;
      });
      var best = function (a, b) { return b._rank - a._rank; };
      hits.sort(best);
      // a narrow question can leave almost nothing: then the near misses follow
      if (hits.length < 6) hits = hits.concat(near.sort(best).slice(0, 8 - hits.length));
      hits.forEach(function (h) { delete h._rank; delete h._rrf; h.addable = addable(h.uid); });
      var failed = rs.filter(function (r) { return !r.hits; }).map(function (r) { return r.name; });
      return { hits: hits, failed: failed.filter(function (n) { return n !== 'OpenAlex (recent)' || failed.indexOf('OpenAlex') < 0; }), terms: ts };
    });
  }

  // ADDING SEVERAL PAPERS. Each press starts GitHub's ingest workflow, and
  // GitHub keeps only ONE run waiting: a new press cancels the one before it,
  // which used to lose that paper without a word. So every press also carries
  // the other papers this browser added lately. The last run to start then
  // holds them all, and a paper already in the archive is skipped there.
  function withRecent(id, queued, known) {
    var cut = Date.now() - 7 * 864e5, low = String(id).toLowerCase();
    return [id].concat(Object.keys(queued || {}).filter(function (k) {
      return k.toLowerCase() !== low && queued[k] > cut && addable(k) && !(known && known(k));
    }).sort(function (a, b) { return queued[b] - queued[a]; }).slice(0, 24));
  }

  // What someone types or pastes into "Add to archive" -> doi:/arxiv: id, or ''.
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

  // FORCE REFRESH. Drops every cached copy of the pages (the phone's service
  // worker cache and the worker itself) and reloads past the browser cache, so
  // the newest deploy and the newest papers show. Saved papers, chats and
  // settings live in localStorage and are not touched.
  function forceRefresh() {
    var jobs = [];
    if (window.caches && caches.keys) jobs.push(caches.keys().then(function (ks) {
      return Promise.all(ks.map(function (k) { return caches.delete(k); }));
    }));
    if (navigator.serviceWorker && navigator.serviceWorker.getRegistrations) jobs.push(
      navigator.serviceWorker.getRegistrations().then(function (rs) {
        return Promise.all(rs.map(function (r) { return r.unregister(); }));
      }));
    var go = function () {
      var u = new URL(location.href);
      u.searchParams.set('r', Date.now().toString(36));
      location.replace(u.toString());
    };
    Promise.all(jobs).then(go, go);
    setTimeout(go, 4000);     // never leave the button hanging
  }

  window.QDOutside = { search: search, terms: terms, addable: addable, titleKey: titleKey, withRecent: withRecent, normId: normId, forceRefresh: forceRefresh };
}());
