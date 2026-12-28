// Reading a PDF's text on the phone, the same way the desktop site does
// (docs/index.html: loadPdfJs, _pagePassages, parsePdfDoc, _trimPassages), so
// a PDF added here and one added there become the same kind of record.
// pdf.js runs in the browser; the file never leaves the phone.
(function () {
  'use strict';
  var SRC = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@4.4.168/build/pdf.min.mjs';
  var WORKER = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@4.4.168/build/pdf.worker.min.mjs';
  var NL = String.fromCharCode(10);
  var lib = null;
  function load() {
    if (!lib) lib = import(SRC).then(function (m) { m.GlobalWorkerOptions.workerSrc = WORKER; return m; });
    return lib;
  }
  var HEAD_NUM = /^\s*(\d{1,2}(\.\d{1,2}){0,2})[.)]?\s+(\S.{0,70})$/;
  var HEAD_WORDS = /^(abstract|introduction|related work|literature|data|methodology|methods?|model|estimation|results?|empirical|robustness|discussion|conclusions?|appendix|references)\b/i;
  function looksHeading(line) {
    var s = line.trim();
    if (s.length < 3 || s.length > 80) return false;
    if (/[.;:,]$/.test(s)) return false;
    if (HEAD_NUM.test(s) || HEAD_WORDS.test(s)) return true;
    return s.length < 50 && s === s.toUpperCase() && /[A-Z]{3}/.test(s) && s.split(/\s+/).length <= 7;
  }
  function lines(items) {
    var out = [], cur = '', lastY = null;
    items.forEach(function (it) {
      var y = (it.transform && it.transform[5]) || 0;
      if (lastY !== null && Math.abs(y - lastY) > 3) { if (cur.trim()) out.push(cur.trim()); cur = ''; }
      cur += it.str + (it.hasEOL ? ' ' : '');
      lastY = y;
    });
    if (cur.trim()) out.push(cur.trim());
    return out;
  }
  function open(file) {
    return load().then(function (m) {
      return file.arrayBuffer().then(function (buf) { return m.getDocument({ data: buf }).promise; });
    });
  }
  async function passages(doc, onProgress) {
    var out = [], sec = '', para = '';
    var flush = function () {
      var t = para.replace(/\s+/g, ' ').trim();
      if (t.length >= 80) out.push({ s: sec.slice(0, 120), t: t });
      para = '';
    };
    for (var p = 1; p <= doc.numPages; p++) {
      var page = await doc.getPage(p);
      lines((await page.getTextContent()).items).forEach(function (line) {
        if (looksHeading(line)) { flush(); sec = line; return; }
        para += ' ' + line;
        if (para.length > 1400) flush();
      });
      flush();
      if (onProgress) onProgress(p, doc.numPages);
    }
    return out;
  }
  function trim(ps, budget) {
    var rank = function (s) {
      var x = String(s || '').toLowerCase();
      if (/refer|bibliograph/.test(x)) return 4;
      if (/appendix|supplement/.test(x)) return 3;
      if (/result|table|empirical|evidence/.test(x)) return 1;
      if (/method|model|estimat|data|specif/.test(x)) return 0;
      return 2;
    };
    var sorted = ps.map(function (p, i) { return { p: p, i: i, r: rank(p.s) }; })
      .sort(function (a, b) { return a.r - b.r || a.i - b.i; });
    var keep = [], size = 2;
    sorted.forEach(function (it) {
      var cost = JSON.stringify(it.p).length + 1;
      if (size + cost > budget) return;
      size += cost; keep.push(it);
    });
    keep.sort(function (a, b) { return a.i - b.i; });
    return keep.map(function (x) { return x.p; });
  }
  window.QDPdf = {
    // A paper, as the My PDFs library stores it: sections start with "## ".
    paper: async function (file, max, onProgress) {
      var doc = await open(file);
      var ps = await passages(doc, onProgress);
      if (ps.length < 3) throw new Error('almost no text in it, probably a scan without a text layer');
      ps = trim(ps, max);
      var text = '', sec = null;
      ps.forEach(function (p) { if (p.s !== sec) { sec = p.s; if (sec) text += NL + '## ' + sec + NL; } text += p.t + NL + NL; });
      return { text: text.slice(0, max), pages: doc.numPages };
    },
    // A CV: the first eight pages, line by line.
    cv: async function (file) {
      var doc = await open(file), pages = [];
      for (var p = 1; p <= doc.numPages && p <= 8; p++) {
        var page = await doc.getPage(p);
        pages.push(lines((await page.getTextContent()).items).join(NL));
      }
      return pages.join(NL + NL).trim();
    }
  };
})();
