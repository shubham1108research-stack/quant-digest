// Answer formatting, shared by the phone app (/m/) and the desktop site.
//
// Background answers arrive as Markdown written by the routine. This turns them
// into HTML for reading on the site, and into a standalone .html file for
// "Download". It is SAFE by construction: every line is HTML-escaped first and
// only then given markup, and links are kept only when they are http(s). So a
// paper title or an outside abstract that contains HTML or script shows as text.
//
// Plain ES5 on purpose: it is loaded as-is by both pages, with no build step.
(function () {
  'use strict';

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  // an escaped URL may only be used as a link if it is http(s)
  function okUrl(u) { return /^https?:\/\/[^\s<>"']+$/i.test(u.replace(/&amp;/g, '&')); }
  function link(href, text) {
    return '<a href="' + href + '" target="_blank" rel="noopener">' + text + '</a>';
  }
  // doi:10.xxx/yyy and arxiv:2503.05966 point somewhere public; other uids do not
  function idUrl(id) {
    var m = /^doi:(10\.\S+)$/i.exec(id);
    if (m) return 'https://doi.org/' + m[1];
    m = /^arxiv:([\w.\/-]+?)(v\d+)?$/i.exec(id);
    if (m) return 'https://arxiv.org/abs/' + m[1];
    return '';
  }

  // Inline markup on ONE already-escaped line. Code spans and links are cut out
  // first and put back at the end, so ** or _ inside them is left alone.
  function inline(s) {
    var keep = [];
    var hold = function (h) { keep.push(h); return '\u0000' + (keep.length - 1) + '\u0000'; };
    s = s.replace(/`([^`]+)`/g, function (_, c) {
      var u = idUrl(c.replace(/&amp;/g, '&').trim());
      return hold(u ? link(esc(u), '<code>' + c + '</code>') : '<code>' + c + '</code>');
    });
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, function (all, t, u) {
      return okUrl(u) ? hold(link(u, t)) : all;
    });
    s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+[^\s<).,;:!?])/g, function (all, pre, u) {
      return pre + hold(link(u, u));
    });
    s = s.replace(/(^|[\s(])((?:doi:10\.[^\s<),;]+[^\s<).,;:])|(?:arxiv:\d{4}\.\d{4,5}(?:v\d+)?))/gi, function (all, pre, id) {
      var u = idUrl(id.replace(/&amp;/g, '&'));
      return u ? pre + hold(link(esc(u), id)) : all;
    });
    s = s.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/(^|[^*\w])\*([^*\s][^*]*)\*(?!\w)/g, '$1<i>$2</i>')
      .replace(/(^|[^\w])_([^_\s][^_]*)_(?!\w)/g, '$1<i>$2</i>')
      .replace(/\[(archive|new)\]/gi, function (_, k) { return '<span class="qa-tag qa-' + k.toLowerCase() + '">' + k.toLowerCase() + '</span>'; });
    return s.replace(/\u0000(\d+)\u0000/g, function (_, i) { return keep[+i]; });
  }

  function cells(line) {
    return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(function (c) { return c.trim(); });
  }

  function toHtml(md) {
    var lines = String(md == null ? '' : md).replace(/\r\n?/g, '\n').split('\n');
    var out = [], para = [], list = null, i = 0;
    var flushPara = function () { if (para.length) { out.push('<p>' + para.join('<br>') + '</p>'); para = []; } };
    var closeList = function () {
      if (!list) return;
      out.push(list.items.map(function (it, k) {
        return (k ? '' : '<' + list.tag + '>') + '<li>' + it.text + (it.sub.length ? '<ul>' + it.sub.map(function (x) { return '<li>' + x + '</li>'; }).join('') + '</ul>' : '') + '</li>';
      }).join('') + '</' + list.tag + '>');
      list = null;
    };
    var flush = function () { flushPara(); closeList(); };
    while (i < lines.length) {
      var raw = lines[i], t = raw.trim(), m;
      if (/^```/.test(t)) {                                   // fenced code / pseudocode
        flush();
        var code = [];
        for (i++; i < lines.length && !/^```/.test(lines[i].trim()); i++) code.push(esc(lines[i]));
        out.push('<pre><code>' + code.join('\n') + '</code></pre>');
        i++; continue;
      }
      if (!t) { flush(); i++; continue; }
      if ((m = /^(#{1,4})\s+(.*)$/.exec(t))) {
        flush();
        var lv = Math.min(4, Math.max(2, m[1].length));      // # is the page title's job: start at h2
        out.push('<h' + lv + '>' + inline(esc(m[2].replace(/\s*#+$/, ''))) + '</h' + lv + '>');
        i++; continue;
      }
      if (/^([-*_])(\s*\1){2,}$/.test(t)) { flush(); out.push('<hr>'); i++; continue; }
      if (/^\|.*\|$/.test(t) && i + 1 < lines.length && /^\|?[\s:|-]+\|?$/.test(lines[i + 1].trim()) && lines[i + 1].indexOf('-') >= 0) {
        flush();
        var head = cells(t), rows = [];
        for (i += 2; i < lines.length && /^\|.*\|$/.test(lines[i].trim()); i++) rows.push(cells(lines[i]));
        out.push('<div class="qa-tw"><table><thead><tr>' + head.map(function (c) { return '<th>' + inline(esc(c)) + '</th>'; }).join('') +
          '</tr></thead><tbody>' + rows.map(function (r) {
            return '<tr>' + r.map(function (c) { return '<td>' + inline(esc(c)) + '</td>'; }).join('') + '</tr>';
          }).join('') + '</tbody></table></div>');
        continue;
      }
      if (/^>\s?/.test(t)) {
        flush();
        var q = [];
        for (; i < lines.length && /^>\s?/.test(lines[i].trim()); i++) q.push(inline(esc(lines[i].trim().replace(/^>\s?/, ''))));
        out.push('<blockquote>' + q.join('<br>') + '</blockquote>');
        continue;
      }
      if ((m = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(raw))) {
        flushPara();
        var tag = /\d/.test(m[2]) ? 'ol' : 'ul', text = inline(esc(m[3]));
        if (m[1].length >= 2 && list && list.items.length) list.items[list.items.length - 1].sub.push(text);
        else {
          if (list && list.tag !== tag) closeList();
          if (!list) list = { tag: tag, items: [] };
          list.items.push({ text: text, sub: [] });
        }
        i++; continue;
      }
      if (list && /^\s{2,}/.test(raw)) {                     // a wrapped list item
        list.items[list.items.length - 1].text += ' ' + inline(esc(t));
        i++; continue;
      }
      closeList();
      para.push(inline(esc(t)));
      i++;
    }
    flush();
    return out.join('\n');
  }

  var MODE_LABEL = { council: 'Council', analyse: 'Analysis', litreview: 'Literature review', build: 'Build note', explain: 'Paper explained', implement: 'Implementation spec' };

  // The CSS for answers inside the site AND for the downloaded file.
  var CSS =
    '.qa{line-height:1.6;overflow-wrap:anywhere}' +
    '.qa h2{font-size:1.25em;margin:1.3em 0 .4em}.qa h3{font-size:1.08em;margin:1.1em 0 .35em}.qa h4{font-size:1em;margin:1em 0 .3em}' +
    '.qa p{margin:.55em 0}.qa ul,.qa ol{margin:.5em 0;padding-left:1.4em}.qa li{margin:.25em 0}' +
    '.qa a{color:inherit;text-decoration:underline;text-decoration-color:rgba(26,95,180,.6);text-underline-offset:2px}' +
    '.qa code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.88em;background:rgba(127,127,127,.14);padding:.08em .3em;border-radius:4px}' +
    '.qa pre{background:rgba(127,127,127,.12);padding:.8em 1em;border-radius:8px;overflow-x:auto;line-height:1.45}.qa pre code{background:none;padding:0}' +
    '.qa blockquote{margin:.7em 0;padding:.2em 0 .2em .9em;border-left:3px solid rgba(127,127,127,.4);opacity:.9}' +
    '.qa hr{border:0;border-top:1px solid rgba(127,127,127,.3);margin:1.4em 0}' +
    '.qa .qa-tw{overflow-x:auto;margin:.7em 0}.qa table{border-collapse:collapse;font-size:.92em}' +
    '.qa th,.qa td{border:1px solid rgba(127,127,127,.3);padding:.35em .6em;text-align:left;vertical-align:top}.qa th{background:rgba(127,127,127,.1)}' +
    '.qa .qa-tag{display:inline-block;font-size:.72em;font-weight:600;text-transform:uppercase;letter-spacing:.04em;padding:.05em .4em;border-radius:4px;vertical-align:.12em}' +
    '.qa .qa-archive{background:rgba(38,162,105,.16);color:#1d7a50}.qa .qa-new{background:rgba(229,165,10,.18);color:#8a5a00}';

  // A complete, self-contained HTML page for one saved answer.
  function page(n) {
    var title = String(n.question || 'Answer');
    var when = String(n.at || '').slice(0, 16).replace('T', ' ');
    var sp = (n.specialists || []).map(function (x) {
      return '<details><summary>' + esc(x.role) + '</summary><div class="qa">' + toHtml(x.answer) + '</div>' +
        (x.rebuttal ? '<h3>Rebuttal</h3><div class="qa">' + toHtml(x.rebuttal) + '</div>' : '') + '</details>';
    }).join('');
    return '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<title>' + esc(title.slice(0, 120)) + '</title><style>' +
      'body{font:16px/1.6 Georgia,"Times New Roman",serif;max-width:46em;margin:0 auto;padding:1.5em 1.1em 4em;color:#1d1d1f;background:#fff}' +
      '.qa a{color:#1a5fb4}@media (prefers-color-scheme:dark){body{color:#e8e6e3;background:#16181b}.qa a{color:#7cb7ff}}' +
      'h1{font-size:1.55em;line-height:1.25;margin:.2em 0 .3em}.meta{color:#777;font:13px/1.4 system-ui,sans-serif;margin-bottom:1.6em}' +
      'details{border-top:1px solid rgba(127,127,127,.3);padding:.6em 0}summary{cursor:pointer;font:600 15px system-ui,sans-serif}' +
      '.sec{font:600 12px system-ui,sans-serif;text-transform:uppercase;letter-spacing:.08em;color:#777;margin:2.2em 0 .4em}' +
      CSS + '</style></head><body>' +
      '<h1>' + esc(title) + '</h1>' +
      '<div class="meta">' + esc([MODE_LABEL[n.mode] || 'Council', when, (n.cited_uids || []).length + ' archive papers cited', 'Quant Digest'].filter(Boolean).join(' · ')) + '</div>' +
      '<div class="qa">' + toHtml(n.verdict) + '</div>' +
      (sp ? '<div class="sec">Council members</div>' + sp : '') +
      '</body></html>\n';
  }

  function fileName(n) {
    var s = String(n.question || 'answer').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60);
    return (s || 'answer') + '.html';
  }

  // Save the answer as an .html file. On a phone with a share sheet that takes
  // files, offer that (Save to Files, Drive, mail); otherwise a plain download.
  function download(n) {
    var html = page(n), name = fileName(n);
    var blob = new Blob([html], { type: 'text/html' });
    try {
      var f = new File([blob], name, { type: 'text/html' });
      if (navigator.canShare && navigator.share && /Android|iPhone|iPad/i.test(navigator.userAgent) && navigator.canShare({ files: [f] })) {
        return navigator.share({ files: [f], title: n.question || 'Answer' }).catch(function () {});
      }
    } catch (e) { /* File() missing on old browsers: fall through */ }
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 4000);
    return Promise.resolve();
  }

  // the site's own pages get the answer styles once
  if (typeof document !== 'undefined' && !document.getElementById('qa-css')) {
    var st = document.createElement('style'); st.id = 'qa-css'; st.textContent = CSS;
    (document.head || document.documentElement).appendChild(st);
  }

  window.QDAnswer = { html: toHtml, page: page, download: download, label: MODE_LABEL };
})();
