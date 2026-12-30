// Answer formatting, shared by the phone app (/m/) and the desktop site.
//
// Answers arrive as Markdown. This turns them into HTML for reading on the
// site, and into files to keep: .pdf, .md and a standalone .html page. All of
// them come from the same parser, so the files match the screen.
//
// It is SAFE by construction: every line is HTML-escaped first and only then
// given markup, and links are kept only when they are http(s). So a paper title
// or an outside abstract that contains HTML or script shows as text.
//
// Plain browser JS on purpose: it is loaded as-is by both pages, no build step.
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
  // doi:10.xxx/yyy and arxiv:2503.05966 point somewhere public. For any other
  // uid the page can supply QDAnswer.resolve(uid) -> url, from its own papers.
  function idUrl(id) {
    var m = /^doi:(10\.\S+)$/i.exec(id);
    if (m) return 'https://doi.org/' + m[1];
    m = /^arxiv:([\w.\/-]+?)(v\d+)?$/i.exec(id);
    if (m) return 'https://arxiv.org/abs/' + m[1];
    var u = '';
    try { u = (/^[a-z]+:\S+$/i.test(id) && api.resolve && api.resolve(id)) || ''; } catch (e) { u = ''; }
    return okUrl(esc(u)) ? u : '';
  }

  // A URL or DOI may contain balanced brackets: 10.1016/0304-405X(93)90023-5.
  var MDLINK = /\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\(((?:[^()\s]|\([^()\s]*\))+)(?:\s+(?:&quot;|&#39;)[^)]*)?\)/g;
  var BAREURL = /(^|[\s(])(https?:\/\/(?:[^\s<>()]|\([^\s<>()]*\))+)/g;
  var BAREID = /(^|[\s(])((?:doi:10\.(?:[^\s<>(),;]|\([^\s<>()]*\))+)|(?:arxiv:\d{4}\.\d{4,5}(?:v\d+)?))/gi;
  // trailing punctuation belongs to the sentence, not to the link
  function trimEnd(u) { var m = /^(.*?)((?:[.,;:!?*]|&quot;|&#39;)*)$/.exec(u); return [m[1], m[2]]; }

  // Inline markup on ONE line of raw text. Code, math and links are cut out
  // first and put back at the end, so ** or _ inside them is left alone.
  // o.cite(n) -> href turns [n] into a link to the answer's n-th source.
  function inline(raw, o) {
    var keep = [];
    var hold = function (h) { keep.push(h); return '\u0000' + (keep.length - 1) + '\u0000'; };
    var back = function (t) {
      while (/\u0000\d+\u0000/.test(t)) t = t.replace(/\u0000(\d+)\u0000/g, function (_, i) { return keep[+i]; });
      return t;
    };
    var s = esc(String(raw).replace(/\u0000/g, ''));
    s = s.replace(/(`+)(.+?)\1(?!`)/g, function (_, t, c) {
      c = c.trim();
      var u = idUrl(c.replace(/&amp;/g, '&'));
      return hold(u ? link(esc(u), '<code>' + c + '</code>') : '<code>' + c + '</code>');
    });
    // TeX is left exactly as written, for KaTeX on the desktop page
    s = s.replace(/\$\$.+?\$\$|\\\(.+?\\\)|\\\[.+?\\\]|\$[^\s$](?:[^$]*?[^\s$])?\$(?!\d)/g, function (m) { return hold(m); });
    // any other $ is money: set apart, so KaTeX cannot pair "$5 to $10" up
    s = s.replace(/\$/g, function () { return hold('<span>$</span>'); });
    s = s.replace(/\\([\\`*_{}\[\]()#+.!|~>-])/g, function (_, c) { return hold(c); });
    s = s.replace(MDLINK, function (all, t, u) {
      return okUrl(u) ? hold(link(u, marks(back(t).replace(/<\/?a\b[^>]*>/g, '')))) : all;
    });
    s = s.replace(BAREURL, function (all, pre, u) {
      var x = trimEnd(u);
      return okUrl(x[0]) ? pre + hold(link(x[0], x[0])) + x[1] : all;
    });
    s = s.replace(BAREID, function (all, pre, id) {
      var x = trimEnd(id), u = idUrl(x[0].replace(/&amp;/g, '&'));
      return u ? pre + hold(link(esc(u), x[0])) + x[1] : all;
    });
    if (o && o.cite) s = s.replace(/\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]/g, function (all, ns) {
      return ns.split(',').map(function (n) {
        n = n.trim();
        var h = o.cite(+n);
        return hold((h ? '<a class="cite" href="' + esc(h) + '"' + (/^#/.test(h) ? '' : ' target="_blank" rel="noopener"') + '>[' + n + ']</a>' : '[' + n + ']') +
          (o.isNew && o.isNew(+n) ? ' <span class="qa-tag qa-new">new</span>' : ''));   // a source from outside the archive
      }).join('');
    });
    s = s.replace(/\[(archive|new)\]/gi, function (_, k) {
      k = k.toLowerCase();
      return '<span class="qa-tag qa-' + k + '">' + k + '</span>';
    });
    return back(marks(s));
  }
  function marks(s) {
    return s.replace(/\*\*\*([^*]+)\*\*\*/g, '<b><i>$1</i></b>')
      .replace(/\*\*(?=\S)(.+?)\*\*/g, '<b>$1</b>')
      .replace(/(^|[^\w])__(?=\S)(.+?)__(?!\w)/g, '$1<b>$2</b>')
      .replace(/(^|[^*\w])\*([^*\s](?:[^*]*[^*\s])?)\*(?![*\w])/g, '$1<i>$2</i>')
      .replace(/(^|[^\w])_([^_\s](?:[^_]*[^_\s])?)_(?!\w)/g, '$1<i>$2</i>');
  }

  function cells(line) {
    return line.trim().replace(/\\\|/g, '\u0001').replace(/^\|/, '').replace(/\|$/, '').split('|')
      .map(function (c) { return c.replace(/\u0001/g, '|').trim(); });
  }
  var ITEM = /^(\s*)([-*+•]|\d{1,3}[.)])\s+(.*)$/;
  var FENCE = /^\s*(```+|~~~+)/;
  var SEP = /^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$/;
  function indent(l) { return /^\s*/.exec(l)[0].length; }
  function isHr(t) { return /^([-*_])(\s*\1){2,}$/.test(t); }

  function toHtml(md, o) {
    return blocks(String(md == null ? '' : md).replace(/\r\n?/g, '\n').replace(/\t/g, '    ').split('\n'), o || {}, 0);
  }
  function blocks(lines, o, depth) {
    var out = [], para = [], i = 0, m;
    var il = function (t) { return inline(t, o); };
    var flush = function () { if (para.length) { out.push('<p>' + para.join('<br>') + '</p>'); para = []; } };
    while (i < lines.length) {
      var raw = lines[i], t = raw.trim();
      if (!t) { flush(); i++; continue; }
      if ((m = FENCE.exec(raw))) {                            // fenced code / pseudocode
        flush();
        var code = [], base = indent(raw), mark = m[1].slice(0, 3);
        for (i++; i < lines.length && lines[i].trim().slice(0, 3) !== mark; i++) {
          code.push(esc(lines[i].slice(Math.min(base, indent(lines[i])))));
        }
        out.push('<pre><code>' + code.join('\n') + '</code></pre>');
        i++; continue;
      }
      // display math over several lines
      if (/^(\$\$|\\\[)/.test(t) && !/^(\$\$.+\$\$|\\\[.+\\\])/.test(t)) {
        flush();
        var end = t.slice(0, 2) === '$$' ? '$$' : '\\]', mth = [t];
        for (i++; i < lines.length && lines[i].trim(); i++) {
          mth.push(lines[i].trim());
          if (lines[i].indexOf(end) >= 0) { i++; break; }
        }
        out.push('<p>' + esc(mth.join(' ')) + '</p>');
        continue;
      }
      if ((m = /^(#{1,6})\s+(.*)$/.exec(t))) {
        flush();
        var lv = Math.min(4, Math.max(2, m[1].length));       // # is the page title's job: start at h2
        out.push('<h' + lv + '>' + il(m[2].replace(/\s+#+$/, '')) + '</h' + lv + '>');
        i++; continue;
      }
      if (isHr(t)) { flush(); out.push('<hr>'); i++; continue; }
      if (t.indexOf('|') >= 0 && i + 1 < lines.length && lines[i + 1].indexOf('|') >= 0 && SEP.test(lines[i + 1].trim())) {
        flush();
        var head = cells(t), rows = [];
        for (i += 2; i < lines.length && lines[i].trim() && lines[i].indexOf('|') >= 0; i++) rows.push(cells(lines[i]));
        out.push('<div class="qa-tw"><table><thead><tr>' + head.map(function (c) { return '<th>' + il(c) + '</th>'; }).join('') +
          '</tr></thead><tbody>' + rows.map(function (r) {
            return '<tr>' + head.map(function (_, k) { return '<td>' + il(r[k] || '') + '</td>'; }).join('') + '</tr>';
          }).join('') + '</tbody></table></div>');
        continue;
      }
      if (/^>/.test(t)) {
        flush();
        var q = [];
        for (; i < lines.length && /^\s*>/.test(lines[i]); i++) q.push(lines[i].replace(/^\s*>\s?/, ''));
        out.push('<blockquote>' + (depth < 8 ? blocks(q, o, depth + 1) : esc(q.join(' '))) + '</blockquote>');
        continue;
      }
      if (depth < 8 && (m = ITEM.exec(raw))) {
        flush();
        var at = m[1].length, ol = /\d/.test(m[2]), first = parseInt(m[2], 10), items = [];
        // One list: items of this kind at this indent. Blank lines between
        // items do not end it, so "1.", "2.", "3." keep counting.
        while (i < lines.length && (m = ITEM.exec(lines[i])) && Math.abs(m[1].length - at) < 2 && /\d/.test(m[2]) === ol && !isHr(lines[i].trim())) {
          var body = [m[3]], inner = -1;
          for (i++; i < lines.length; i++) {
            var l = lines[i], lt = l.trim();
            if (!lt) {                                        // the item goes on only if indented text follows
              var k = i + 1;
              while (k < lines.length && !lines[k].trim()) k++;
              if (k < lines.length && indent(lines[k]) >= at + 2) { body.push(''); continue; }
              break;
            }
            if (indent(l) >= at + 2) {
              if (inner < 0) inner = indent(l);
              body.push(l.slice(Math.min(inner, indent(l))));
              continue;
            }
            if (ITEM.test(l) || /^#{1,6}\s/.test(lt) || /^[>|]/.test(lt) || FENCE.test(l) || isHr(lt) || !body[body.length - 1]) break;
            body.push(lt);                                    // a wrapped line
          }
          items.push('<li>' + blocks(body, o, depth + 1).replace(/^<p>([\s\S]*?)<\/p>/, '$1') + '</li>');
          var n = i;
          while (n < lines.length && !lines[n].trim()) n++;
          if (n > i && n < lines.length && ITEM.test(lines[n])) i = n;
        }
        out.push(ol ? '<ol' + (first > 1 ? ' start="' + first + '"' : '') + '>' + items.join('') + '</ol>'
          : '<ul>' + items.join('') + '</ul>');
        continue;
      }
      para.push(il(t));
      i++;
    }
    flush();
    return out.join('\n');
  }

  var MODE_LABEL = { council: 'Council', analyse: 'Analysis', litreview: 'Literature review', build: 'Build note', explain: 'Paper explained', implement: 'Implementation spec', cvreview: 'CV review', cvprep: 'Interview prep', pdfqa: 'PDF question', ideas: 'Strategy ideas' };

  // The CSS for answers inside the site AND for the saved page. The class is
  // qdans, not qa: the desktop Ask tab already uses .qa for a question block.
  var CSS =
    '.qdans{line-height:1.6;overflow-wrap:anywhere}' +
    '.qdans h2{font-size:1.25em;line-height:1.3;margin:1.3em 0 .4em}.qdans h3{font-size:1.08em;margin:1.1em 0 .35em}.qdans h4{font-size:1em;margin:1em 0 .3em}' +
    '.qdans>:first-child{margin-top:0}' +
    '.qdans p{margin:.55em 0}.qdans ul,.qdans ol{margin:.5em 0;padding-left:1.5em}.qdans li{margin:.25em 0}.qdans li>p{margin:.35em 0}.qdans li>ul,.qdans li>ol{margin:.2em 0}' +
    '.qdans a{color:inherit;text-decoration:underline;text-decoration-color:rgba(26,95,180,.6);text-underline-offset:2px}' +
    '.qdans code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.88em;background:rgba(127,127,127,.14);padding:.08em .3em;border-radius:4px}' +
    '.qdans pre{background:rgba(127,127,127,.12);padding:.8em 1em;border-radius:8px;overflow-x:auto;line-height:1.45}.qdans pre code{background:none;padding:0}' +
    '.qdans blockquote{margin:.7em 0;padding:.2em 0 .2em .9em;border-left:3px solid rgba(127,127,127,.4);opacity:.9}' +
    '.qdans hr{border:0;border-top:1px solid rgba(127,127,127,.3);margin:1.4em 0}' +
    '.qdans .qa-tw{overflow-x:auto;margin:.7em 0}.qdans table{border-collapse:collapse;font-size:.92em;overflow-wrap:normal}' +
    '.qdans th,.qdans td{border:1px solid rgba(127,127,127,.3);padding:.35em .6em;text-align:left;vertical-align:top}.qdans th{background:rgba(127,127,127,.1)}' +
    '.qdans .qa-tag{display:inline-block;font-size:.72em;font-weight:600;text-transform:uppercase;letter-spacing:.04em;padding:.05em .4em;border-radius:4px;vertical-align:.12em}' +
    '.qdans .qa-archive{background:rgba(38,162,105,.16);color:#1d7a50}.qdans .qa-new{background:rgba(229,165,10,.18);color:#8a5a00}' +
    // strategy ideas: one card per idea, with the four parts to read first set apart
    '.qdans .qi{border:1px solid rgba(127,127,127,.35);border-top:4px solid #2a7f7a;border-radius:10px;padding:1em 1.1em .7em;margin:1.6em 0}' +
    '.qdans .qi>h2{margin:0 0 .5em}.qdans .qi h3{margin:1.1em 0 .3em}' +
    '.qdans .qi-key{border-left:3px solid #2a7f7a;background:rgba(42,127,122,.08);border-radius:0 8px 8px 0;padding:.6em .9em;margin:.7em 0}' +
    '.qdans .qi-key>h3{margin:0 0 .3em;font-size:.8em;text-transform:uppercase;letter-spacing:.07em;color:#2a7f7a}';

  // ------------------------------------------------- papers from outside
  // Every paper a background answer labels [new], once each, so the page can
  // offer to add it: [{uid, title, url, year}]. Read from the answer itself,
  // so it also works for answers saved before this existed. uid is '' when the
  // paper has no DOI or arXiv id. One that is also labelled [archive] is held.
  function uidFrom(s) {
    var m = /doi:(10\.\d{4,9}\/(?:[^\s<>()`,;|]|\([^\s()`]*\))+)/i.exec(s) ||
      /doi\.org\/(10\.\d{4,9}\/(?:[^\s<>()`,;|?#]|\([^\s()`]*\))+)/i.exec(s);
    if (m) {
      var d = trimEnd(m[1])[0].toLowerCase(), x = /^10\.48550\/arxiv\.(.+)$/.exec(d);
      return x ? 'arxiv:' + x[1].replace(/v\d+$/, '') : 'doi:' + d;
    }
    if ((m = /ssrn\.com\/\S*abstract(?:_id)?=(\d+)/i.exec(s))) return 'doi:10.2139/ssrn.' + m[1];
    if ((m = /nber\.org\/papers\/(w\d+)/i.exec(s))) return 'doi:10.3386/' + m[1].toLowerCase();
    m = /(?:arxiv:|arxiv\.org\/(?:abs|pdf)\/)(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})/i.exec(s);
    return m ? 'arxiv:' + m[1] : '';
  }
  function newPapers(n) {
    var found = [], at = {}, held = {};
    var texts = [n.verdict];
    (n.specialists || []).forEach(function (x) { texts.push(x.answer, x.rebuttal); });
    texts.forEach(function (text) {
      var fence = false, list = false;
      String(text || '').split(/\r?\n/).forEach(function (l) {
        if (FENCE.test(l)) { fence = !fence; return; }
        if (fence) return;
        var h = /^\s*(?:#{1,6}\s+|\*\*)(.*)$/.exec(l);
        if (h) list = /new papers/i.test(h[1]);               // "New papers worth adding"
        var re = /\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\((https?:\/\/(?:[^()\s]|\([^()\s]*\))+)[^)]*\)/g, m, ls = [];
        while ((m = re.exec(l))) ls.push({ title: m[1], url: m[2], from: m.index, to: re.lastIndex });
        ls.forEach(function (k, i) {
          var tail = l.slice(k.to, i + 1 < ls.length ? ls[i + 1].from : l.length);
          // the label follows the link; a line with one link may put it first
          var lab = /\[(new|archive)\]/i.exec(tail) || (ls.length === 1 && /\[(new|archive)\]/i.exec(l.slice(0, k.from)));
          var uid = uidFrom(k.url) || uidFrom(tail), id = (uid || k.url).toLowerCase();
          if (lab && lab[1].toLowerCase() === 'archive') { held[id] = 1; return; }
          if ((!lab && !(list && uid)) || at[id]) return;
          at[id] = 1;
          found.push({ uid: uid, title: k.title.replace(/[*_`]/g, ''), url: k.url, year: (/\b(?:19|20)\d\d\b/.exec(tail) || [''])[0] });
        });
        if (!ls.length && list && !h) {                       // an id with no link: "doi:... - Title, 2021, why"
          var u = uidFrom(l);
          if (u && !at[u.toLowerCase()]) {
            at[u.toLowerCase()] = 1;
            var t = l.replace(/\[(new|archive)\]/gi, ' ').replace(/`?(doi|arxiv):[^\s`]+`?/i, ' ').replace(/^[\s\d.)*+\u2013\u2014:,-]+/, '').replace(/[*_`]/g, '').trim();
            found.push({ uid: u, title: t.slice(0, 160) || u, url: idUrl(u), year: (/\b(?:19|20)\d\d\b/.exec(l.replace(/`?(doi|arxiv):[^\s`]+`?/i, '')) || [''])[0] });
          }
        }
      });
    });
    return found.filter(function (x) { return !held[(x.uid || x.url).toLowerCase()]; });
  }

  // ------------------------------------------------------------- documents
  // One shape for both kinds of answer. A saved background answer: {question,
  // at, mode, verdict, specialists, cited_uids}. A desktop Ask answer:
  // {question, at, mode, verdict, model, sources: [{title, url, authors, date}]}.
  function citeOf(n) {
    var src = n.sources || [];
    return src.length ? { cite: function (k) { var u = src[k - 1] && src[k - 1].url; return u && okUrl(esc(u)) ? u : ''; },
      isNew: function (k) { return !!(src[k - 1] && src[k - 1].isNew); } } : {};
  }
  function metaLine(n) {
    var c = (n.cited_uids || []).length, src = (n.sources || []).length;
    return [MODE_LABEL[n.mode] || (src ? 'Answer' : 'Council'), String(n.at || '').slice(0, 16).replace('T', ' '),
      c ? c + ' archive papers cited' : src ? src + ' sources' : '', n.model ? 'answered by ' + n.model : '', 'Quant Digest'].filter(Boolean).join(' · ');
  }
  function srcTail(x) { return [x.authors, x.date].filter(Boolean).join(', '); }
  function sourcesHtml(n) {
    return (n.sources || []).length ? '<h2>Sources</h2><ol>' + n.sources.map(function (x) {
      var t = esc(x.title || x.url || 'Untitled');
      return '<li>' + (x.url && okUrl(esc(x.url)) ? link(esc(x.url), t) : t) + (x.isNew ? ' <span class="qa-tag qa-new">new</span>' : '') + (srcTail(x) ? ' — ' + esc(srcTail(x)) : '') + '</li>';
    }).join('') + '</ol>' : '';
  }

  // A strategy-scout note, laid out for reading: each "## 1. Name" section is a
  // card, and its Hypothesis, Signal, Data and Anchor papers parts are set apart
  // (.claude/commands/strategy-scout.md writes them). Headings are found in the
  // Markdown, outside code blocks. Older notes are brought
  // to the same parts first (modern). The PDF and .md files use the plain text, same order.
  var KEY = /^(hypothesis|signal|data|anchor papers)\s*$/i;
  function split(lines, mark) {                               // [[heading or '', lines], ...]
    var out = [['', []]], fence = false;
    lines.forEach(function (l) {
      if (FENCE.test(l)) fence = !fence;
      if (!fence && l.indexOf(mark) === 0) out.push([l.slice(mark.length).trim(), []]);
      else out[out.length - 1][1].push(l);
    });
    return out;
  }
  function ideaParts(md) {
    return split(String(md || '').replace(/\r\n?/g, '\n').split('\n'), '## ');
  }
  // Notes written before 2026-12-31 label their parts "- **Edge**: ..." and
  // order them differently. This puts them under today's headings, in today's
  // order, whenever one is shown or saved; the stored note is not touched. No
  // text is dropped: a label merged into a part (In the book -> Risks) stays as
  // a bold lead-in, and a section without the expected labels is left alone.
  var PARTS = ['Hypothesis', 'Signal', 'Data', 'Anchor papers', 'Trade', 'Economics', 'Risks', 'Test plan', 'Verdict'];
  var OLD = { 'edge': 0, 'thesis': 0, 'signal construction': 1, 'signal': 1, 'data': 2, 'universe and data': 2, 'evidence': 3,
    'expression': 4, 'portfolio': 4, 'conditioning and sizing': 4, 'economics': 5, 'costs and capacity': 5, 'in the book': 6,
    'fit with a cta book': 6, 'what the sceptic says': 6, 'risks and failure modes': 6, 'research plan': 7, 'first test': 7,
    'effort': 8, 'confidence': 8, 'effort and confidence': 8 };
  var FIRST = /^(edge|thesis|signal construction|signal|data|universe and data|evidence|expression|economics|research plan|first test)$/;
  var LABEL = /^ ?(?:[-*+]\s+|\d+[.)]\s+)?(?:\*\*([^*]+?)[.:]?\*\*\s*[.:]?|#{3,4}\s+([^:]+?)\s*:?\s*$)\s*(.*)$/;
  function modern(md) {
    return ideaParts(md).map(function (s) {
      var head = s[0] ? '## ' + s[0] + '\n' : '', same = head + s[1].join('\n'), fence = false, cur = null, tail = [], intro = [], got = [];
      if (!/^\d+\.\s/.test(s[0])) return same;
      s[1].forEach(function (l) {
        if (FENCE.test(l)) fence = !fence;
        else if (!fence) {
          if (tail.length || /^#{2,3}\s+rejected/i.test(l)) { tail.push(l.replace(/^#+\s+(?=rejected)/i, '## ')); return; }
          var m = LABEL.exec(l), k = m && String(m[1] || m[2]).trim().toLowerCase();
          if (m && OLD.hasOwnProperty(k)) {
            // the part's own label becomes its heading; any other stays in the text
            var body = FIRST.test(k) ? m[3] : m[1] ? l.replace(/^ ?(?:[-*+]|\d+[.)])\s+/, '') : '**' + m[2] + '**';
            cur = [body, []]; (got[OLD[k]] = got[OLD[k]] || []).push(cur);
            return;
          }
        }
        if (tail.length) tail.push(l); else (cur ? cur[1] : intro).push(l);
      });
      var end = tail.length ? '\n' + tail.join('\n') : '';
      if (!got[0] || !got[1]) return end ? head + s[1].slice(0, s[1].length - tail.length).join('\n') + end : same;
      return head + intro.join('\n').trim() + '\n' + PARTS.map(function (name, i) {
        return !got[i] ? '' : '\n### ' + name + '\n' + got[i].map(function (c) {
          var pad = c[1].filter(function (l) { return l.trim(); }).reduce(function (a, l) { return Math.min(a, indent(l)); }, 99);
          return (c[0] + '\n' + c[1].map(function (l) { return l.slice(pad === 99 ? 0 : Math.min(pad, indent(l))); }).join('\n')).trim();
        }).join('\n\n') + '\n';
      }).join('') + end;
    }).join('\n');
  }
  function textOf(n) { return n.mode === 'ideas' ? modern(n.verdict) : n.verdict; }
  function ideasHtml(md, o, ids) {
    return ideaParts(md).map(function (s) {
      var head = s[0] ? '## ' + s[0] + '\n' : '', num = /^(\d+)\.\s/.exec(s[0]);
      if (!num) return toHtml(head + s[1].join('\n'), o);
      return '<section class="qi"' + (ids ? ' id="idea-' + num[1] + '"' : '') + '>' + toHtml(head, o) +
        split(s[1], '### ').map(function (p) {
          var h = toHtml((p[0] ? '### ' + p[0] + '\n' : '') + p[1].join('\n'), o);
          return KEY.test(p[0]) ? '<div class="qi-key">' + h + '</div>' : h;
        }).join('\n') + '</section>';
    }).join('\n');
  }
  function contents(md) {
    var li = ideaParts(md).map(function (s) {
      var m = /^(\d+)\.\s+(.*)$/.exec(s[0]);
      return m ? '<li value="' + m[1] + '"><a href="#idea-' + m[1] + '">' + inline(m[2], {}).replace(/<\/?a\b[^>]*>/g, '') + '</a></li>' : '';
    }).join('');
    return li ? '<nav><ol>' + li + '</ol></nav>' : '';
  }
  // the main text of a saved answer, as the site shows it
  function noteHtml(n) { return n.mode === 'ideas' ? ideasHtml(textOf(n), citeOf(n)) : toHtml(n.verdict, {}); }

  // A complete, self-contained HTML page for one answer.
  function page(n) {
    var title = String(n.question || 'Answer'), o = citeOf(n);
    var sp = (n.specialists || []).map(function (x) {
      return '<details><summary>' + esc(x.role) + '</summary><div class="qdans">' + toHtml(x.answer, o) + '</div>' +
        (x.rebuttal ? '<h3>Rebuttal</h3><div class="qdans">' + toHtml(x.rebuttal, o) + '</div>' : '') + '</details>';
    }).join('');
    var ideas = n.mode === 'ideas';
    return '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<title>' + esc(title.slice(0, 120)) + '</title><style>' + CSS +
      'body{font:16px/1.6 Georgia,"Times New Roman",serif;max-width:46em;margin:0 auto;padding:1.5em 1.1em 4em;color:#1d1d1f;background:#fff}' +
      '.qdans a{color:#1a5fb4}@media (prefers-color-scheme:dark){body{color:#e8e6e3;background:#16181b}.qdans a{color:#7cb7ff}}' +
      'h1{font-size:1.55em;line-height:1.25;margin:.2em 0 .3em}.meta{color:#777;font:13px/1.4 system-ui,sans-serif;margin-bottom:1.6em}' +
      'details{border-top:1px solid rgba(127,127,127,.3);padding:.6em 0}summary{cursor:pointer;font:600 15px system-ui,sans-serif}' +
      '.sec{font:600 12px system-ui,sans-serif;text-transform:uppercase;letter-spacing:.08em;color:#777;margin:2.2em 0 .4em}' +
      (ideas ? 'body{max-width:60em;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;font-size:15px}nav{font-size:.95em;margin:0 0 1.5em}nav a{color:#2a7f7a}' +
        '@media print{.qdans .qi{break-before:page;border-left:0;border-right:0;border-bottom:0}}' : '') +
      '</style></head><body><h1>' + esc(title) + '</h1><div class="meta">' + esc(metaLine(n)) + '</div>' +
      (ideas ? contents(n.verdict) : '') +
      '<div class="qdans">' + (ideas ? ideasHtml(textOf(n), o, true) : toHtml(n.verdict, o)) + sourcesHtml(n) + '</div>' +
      (sp ? '<div class="sec">Council members</div>' + sp : '') + '</body></html>\n';
  }

  // The answer as a Markdown document: the text as written, with bare paper
  // ids turned into links and a council member's headings kept below theirs.
  function mdBody(t, shift) {
    var fence = false;
    return String(t || '').replace(/\r\n?/g, '\n').split('\n').map(function (l) {
      if (FENCE.test(l)) { fence = !fence; return l; }
      if (fence) return l;
      if (shift) l = l.replace(/^(#{1,6})(?=\s)/, function (h) { return '######'.slice(0, Math.min(6, h.length + shift)); });
      return l.replace(/(\[?)`([a-z]+:[^`\s]+)`(\]\()?/gi, function (all, a, id, z) {
        var u = a && z ? '' : idUrl(id);
        return u ? a + '[`' + id + '`](' + u + ')' + (z || '') : all;
      });
    }).join('\n').trim();
  }
  function markdown(n) {
    var out = ['# ' + String(n.question || 'Answer').replace(/\s+/g, ' '), '_' + metaLine(n) + '_', mdBody(textOf(n), 0)];
    if ((n.sources || []).length) out.push('## Sources', n.sources.map(function (x, i) {
      var t = String(x.title || x.url || 'Untitled').replace(/([\[\]])/g, '\\$1');
      return (i + 1) + '. ' + (x.url ? '[' + t + '](' + x.url + ')' : t) + (x.isNew ? ' [new]' : '') + (srcTail(x) ? ' — ' + srcTail(x) : '');
    }).join('\n'));
    if ((n.specialists || []).length) {
      out.push('## Council members');
      n.specialists.forEach(function (x) {
        out.push('### ' + x.role, mdBody(x.answer, 2));
        if (x.rebuttal) out.push('#### Rebuttal', mdBody(x.rebuttal, 3));
      });
    }
    return out.join('\n\n') + '\n';
  }

  // ------------------------------------------------------------------- PDF
  // Real text with live links, not a picture of the page. The library (pdfmake,
  // MIT) is fetched on the first press only, pinned by version and hash.
  // Roboto has no arrows or maths symbols, so those fall back to DejaVu Sans;
  // code is set in DejaVu Sans Mono.
  var PM = 'https://cdn.jsdelivr.net/npm/pdfmake@0.2.23/build/';
  var DJ = 'https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/';
  var LIBS = [['pdfmake.min.js', 'sha384-8Fgcdr1c4x0qG8ByTWhXwvf1iBa6tQReFeLNBSkvCN9F+/RZuP1ha8RUydfLSGeG'],
    ['vfs_fonts.js', 'sha384-ZiMMZvHUP692kyJimOQHoH2VdTrbcEwHaQfitnsxsR8tY0ntoRbPxIA6p+9yNNbz']];
  var WIDTH = 487;                                            // A4 less the margins, in points
  var pdfLib = null;
  function script(f) {
    return new Promise(function (ok, bad) {
      var el = document.createElement('script');
      el.src = PM + f[0]; el.integrity = f[1]; el.crossOrigin = 'anonymous';
      el.onload = ok;
      el.onerror = function () { el.remove(); bad(new Error('the PDF library did not load (check the connection)')); };
      document.head.appendChild(el);
    });
  }
  function loadPdf() {
    if (!pdfLib) {
      pdfLib = script(LIBS[0]).then(function () { return script(LIBS[1]); }).then(function () { return window.pdfMake; });
      pdfLib.catch(function () { pdfLib = null; });           // let the next press try again
    }
    return pdfLib;
  }
  var ODD = /[^\n\u0020-\u007e\u00a0-\u017f\u038e-\u03a1\u03a3-\u03ce\u0400-\u0486\u0488-\u0513\u1ea0-\u1ef9\u2000-\u200b\u2010-\u2011\u2013-\u2015\u2017-\u201e\u2020-\u2022\u2025-\u2027\u2030\u2032-\u2033\u2039-\u203a\u203c\u2044\u2070\u2074-\u208e\u20a3-\u20a4\u20a6-\u20ac\u20b1\u20b9-\u20ba\u20bc-\u20bd\u20c1\u2105\u2113\u2116\u2122\u2126\u212e\u215b-\u215e\u2202\u2206\u220f\u2211-\u2212\u221a\u221e\u222b\u2248\u2260\u2264-\u2265]+/g;                                  // characters Roboto does not have
  function copy(st) { var r = {}; for (var k in st) r[k] = st[k]; return r; }
  function runs(text, st, used) {
    var out = [], last = 0, m;
    var add = function (t, fallback) {
      if (!t) return;
      var r = copy(st); r.text = t;
      if (fallback) { r.font = 'DejaVu'; used.DejaVu = 1; }
      out.push(r);
    };
    if (st.font) { used[st.font] = 1; add(text); return out; }
    ODD.lastIndex = 0;
    while ((m = ODD.exec(text))) { add(text.slice(last, m.index)); add(m[0], true); last = m.index + m[0].length; }
    add(text.slice(last));
    return out;
  }
  // These walk the SAME html the screen shows, so the PDF cannot drift from it.
  function inlinePdf(node, st, used) {
    var out = [];
    Array.prototype.forEach.call(node.childNodes, function (c) {
      if (c.nodeType === 3) { out = out.concat(runs(c.nodeValue.replace(/\s*\n\s*/g, ' '), st, used)); return; }
      if (c.nodeType !== 1) return;
      var t = c.tagName, s = copy(st), size = st.fontSize || 10.5;
      if (t === 'BR') { out.push({ text: '\n' }); return; }
      if (/qa-tag/.test(c.className)) {
        var isNew = /qa-new/.test(c.className);
        s.bold = true; s.fontSize = size * 0.74; s.color = isNew ? '#8a5a00' : '#1d7a50'; s.background = isNew ? '#fbf0d4' : '#dcf1e7';
        out = out.concat(runs(' ' + c.textContent.toUpperCase() + ' ', s, used));
        return;
      }
      if (t === 'B') s.bold = true;
      if (t === 'I') s.italics = true;
      if (t === 'CODE') { s.font = 'Mono'; s.fontSize = size * 0.86; if (!st.link) s.background = '#f0f0f0'; }
      if (t === 'A') {
        var h = c.getAttribute('href') || '';
        if (/^https?:/i.test(h)) { s.link = h; s.color = '#1a5fb4'; s.decoration = 'underline'; s.decorationColor = '#a9c4e6'; }
      }
      out = out.concat(inlinePdf(c, s, used));
    });
    return out;
  }
  var BLOCK = /^(P|UL|OL|PRE|DIV|BLOCKQUOTE|H2|H3|H4|HR)$/;
  function tablePdf(el, used) {
    var trs = el.querySelectorAll('tr'), nc = trs.length ? trs[0].children.length : 0;
    if (!nc) return null;
    // column widths follow the longest text in each, within limits, and always
    // add up to the page
    var w = [], k;
    for (k = 0; k < nc; k++) w[k] = 5;
    Array.prototype.forEach.call(trs, function (r) {
      for (var j = 0; j < nc; j++) w[j] = Math.max(w[j], Math.min(34, r.children[j] ? r.children[j].textContent.length : 0));
    });
    var sum = w.reduce(function (a, b) { return a + b; }, 0), room = WIDTH - nc * 9 - 1;
    var fs = nc > 6 ? 7.2 : nc > 4 ? 8 : 9;
    var line = { w: function () { return 0.5; }, c: function () { return '#cccccc'; } };
    return { table: { headerRows: 1, widths: w.map(function (x) { return Math.floor(room * x / sum); }),
      body: Array.prototype.map.call(trs, function (r, ri) {
        return Array.prototype.map.call(r.children, function (td) {
          var cell = { text: inlinePdf(td, ri ? { fontSize: fs } : { fontSize: fs, bold: true }, used) };
          if (!cell.text.length) cell.text = ' ';
          if (!ri) cell.fillColor = '#f1f1f1';
          return cell;
        });
      }) },
      layout: { hLineWidth: line.w, vLineWidth: line.w, hLineColor: line.c, vLineColor: line.c }, margin: [0, 3, 0, 10] };
  }
  function blocksPdf(node, used, st) {
    var out = [], loose = document.createElement('p');
    var spill = function () {
      if (loose.textContent.trim()) out.push({ text: inlinePdf(loose, st, used), margin: [0, 0, 0, 3] });
      loose = document.createElement('p');
    };
    Array.prototype.slice.call(node.childNodes).forEach(function (c) {
      var t = c.tagName || '';
      if (!BLOCK.test(t)) { loose.appendChild(c.cloneNode(true)); return; }
      spill();
      if (t === 'P') out.push({ text: inlinePdf(c, st, used), margin: [0, 0, 0, 7] });
      else if (t === 'HR') out.push({ canvas: [{ type: 'line', x1: 0, y1: 0, x2: WIDTH, y2: 0, lineWidth: 0.5, lineColor: '#cccccc' }], margin: [0, 6, 0, 9] });
      else if (/^H/.test(t)) {
        out.push({ text: inlinePdf(c, { bold: true, fontSize: { H2: 14.5, H3: 12, H4: 10.8 }[t] }, used), margin: [0, t === 'H2' ? 12 : 8, 0, 4], headlineLevel: 1 });
      } else if (t === 'UL' || t === 'OL') {
        var l = { margin: [0, 0, 0, 6] };
        l[t.toLowerCase()] = Array.prototype.map.call(c.children, function (li) {
          var b = blocksPdf(li, used, st);
          return b.length === 1 ? b[0] : { stack: b.length ? b : [{ text: ' ' }] };
        });
        if (t === 'OL' && +c.getAttribute('start') > 1) l.start = +c.getAttribute('start');
        out.push(l);
      } else if (t === 'PRE') {
        used.Mono = 1;
        out.push({ table: { widths: ['*'], body: [[{ text: c.textContent || ' ', font: 'Mono', fontSize: 8.2, preserveLeadingSpaces: true, fillColor: '#f3f3f3', margin: [6, 5, 6, 5] }]] },
          layout: 'noBorders', margin: [0, 2, 0, 9] });
      } else if (t === 'BLOCKQUOTE') {
        out.push({ table: { widths: ['*'], body: [[{ stack: blocksPdf(c, used, { color: '#555555' }), margin: [6, 1, 0, 0] }]] },
          layout: { hLineWidth: function () { return 0; }, vLineWidth: function (i) { return i ? 0 : 2; }, vLineColor: function () { return '#c8c8c8'; } }, margin: [0, 0, 0, 8] });
      } else {
        var tb = tablePdf(c, used);
        if (tb) out.push(tb);
      }
    });
    spill();
    return out;
  }
  function pdfDoc(n) {
    var used = {}, o = citeOf(n), title = String(n.question || 'Answer').replace(/\s+/g, ' ');
    // parsed in an inert document: nothing in it can load or run
    var conv = function (h) { return blocksPdf(new DOMParser().parseFromString('<body>' + h + '</body>', 'text/html').body, used, {}); };
    var head = function (t, size, top, color) {
      var s = { bold: true, fontSize: size }; if (color) s.color = color;
      return { text: runs(t, s, used), margin: [0, top, 0, 4], headlineLevel: 1 };
    };
    var body = [{ text: runs(title, { bold: true, fontSize: 19 }, used), margin: [0, 0, 0, 5] },
      { text: runs(metaLine(n), { fontSize: 8.5, color: '#777777' }, used), margin: [0, 0, 0, 12] }]
      .concat(conv(toHtml(textOf(n), o) + sourcesHtml(n)));
    (n.specialists || []).forEach(function (x, i) {
      if (!i) body.push(head('Council members', 16, 18));
      body = body.concat([head(String(x.role), 14, 12, '#0c5c4a')], conv(toHtml(x.answer, o)));
      if (x.rebuttal) body = body.concat([head('Rebuttal', 12, 8)], conv(toHtml(x.rebuttal, o)));
    });
    var fonts = { Roboto: { normal: 'Roboto-Regular.ttf', bold: 'Roboto-Medium.ttf', italics: 'Roboto-Italic.ttf', bolditalics: 'Roboto-MediumItalic.ttf' } };
    var one = function (u) { return { normal: u, bold: u, italics: u, bolditalics: u }; };
    if (used.DejaVu) fonts.DejaVu = one(DJ + 'DejaVuSans.ttf');
    if (used.Mono) fonts.Mono = one(DJ + 'DejaVuSansMono.ttf');
    return { fonts: fonts, def: {
      pageSize: 'A4', pageMargins: [54, 54, 54, 54], info: { title: title, creator: 'Quant Digest' },
      defaultStyle: { font: 'Roboto', fontSize: 10.5, lineHeight: 1.25 }, content: body,
      footer: function (p, c) { return { text: p + ' / ' + c, headlineLevel: 9, alignment: 'center', fontSize: 8, color: '#999999', margin: [0, 18, 0, 0] }; },
      // headings never sit at the foot of a page with nothing under them
      // (the footer, level 9, does not count as something)
      pageBreakBefore: function (cur, after) { return cur.headlineLevel === 1 && after.every(function (x) { return x.headlineLevel; }); } } };
  }
  function pdfBlob(n) {
    return loadPdf().then(function (pm) {
      var d = pdfDoc(n);
      return new Promise(function (ok, bad) {
        // pdfmake reports a font that failed to load only as an unhandled
        // rejection, so a time limit is what keeps the button from hanging
        var t = setTimeout(function () { bad(new Error('it took too long to build (check the connection)')); }, 45000);
        try { pm.createPdf(d.def, null, d.fonts, pm.vfs).getBlob(function (b) { clearTimeout(t); ok(b); }); }
        catch (e) { clearTimeout(t); bad(e); }
      });
    });
  }

  // ----------------------------------------------------------------- saving
  function fileName(n, ext) {
    var s = String(n.question || 'answer').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60);
    if (n.mode === 'ideas' && n.at) s = String(n.at).slice(0, 10) + '-' + s;   // four runs a day: keep them in order
    return (s || 'answer') + '.' + ext;
  }
  function anchor(blob, name) {
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 60000);
  }
  // Save an answer as 'pdf', 'md' or 'html'. On a phone with a share sheet that
  // takes files, offer that (Save to Files, Drive, mail); otherwise, or if the
  // phone refuses the sheet, a plain download. Rejects if the file can't be made.
  function download(n, fmt) {
    fmt = fmt || 'html';
    var name = fileName(n, fmt);
    var made = fmt === 'pdf' ? pdfBlob(n)
      : Promise.resolve(new Blob([fmt === 'md' ? markdown(n) : page(n)], { type: (fmt === 'md' ? 'text/markdown' : 'text/html') + ';charset=utf-8' }));
    return made.then(function (blob) {
      var f = null;
      try { f = new File([blob], name, { type: blob.type.split(';')[0] }); } catch (e) { /* old browser */ }
      if (f && navigator.canShare && navigator.share && /Android|iPhone|iPad/i.test(navigator.userAgent) && navigator.canShare({ files: [f] })) {
        return navigator.share({ files: [f], title: n.question || 'Answer' }).catch(function (e) {
          if (!e || e.name !== 'AbortError') anchor(blob, name);   // closing the sheet is not a failure
        });
      }
      anchor(blob, name);
    });
  }
  // The same, from a button: shows progress on it, and says so if it fails.
  function press(btn, n, fmt, say) {
    var label = btn.textContent;
    btn.disabled = true; btn.textContent = 'Preparing…';
    return download(n, fmt).catch(function (e) {
      say('Could not make the ' + fmt.toUpperCase() + ' file: ' + String((e && e.message) || e).slice(0, 140));
    }).then(function () { btn.disabled = false; btn.textContent = label; });
  }

  // the site's own pages get the answer styles once, before their own CSS
  if (!document.getElementById('qa-css')) {
    var tag = document.createElement('style');
    tag.id = 'qa-css'; tag.textContent = CSS;
    document.head.insertBefore(tag, document.head.firstChild);
  }

  var api = window.QDAnswer = { html: toHtml, note: noteHtml, page: page, markdown: markdown, pdfBlob: pdfBlob, download: download, press: press, newPapers: newPapers, label: MODE_LABEL, resolve: null };
})();
