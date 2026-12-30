// Server-side search over the deployed archive, for the /mcp connector.
//
// The portal searches in the BROWSER: it downloads vec.bin, bm25.bin and
// archive.json and ranks there. The connector has no browser, so this is the
// same retrieval run inside the Function, reading the same deployed files
// through env.ASSETS (an internal fetch: it never meets Cloudflare Access).
//
// It ports, rather than imports, the portal's code because that code lives in a
// Python string (portal._INDEX) that ships as a page. Kept deliberately to the
// two channels that carry the measured weight -- cosine over title+abstract and
// BM25 over parsed full text, fused by reciprocal rank -- plus a title-keyword
// list. Constants match the portal's (RRF_K, BM25_K1, BM25_B, qTerms).
//
// Everything is loaded once per isolate. A deploy replaces the isolate, so the
// cache can never outlive the files it was read from.

// No embedding call anywhere in this file. Search is lexical (bm25m over
// every paper's title + abstract + summary, bm25 over parsed full text) and
// the CALLER -- Claude, through the connector -- supplies the semantics by
// searching several phrasings. The stored vectors are still used, for free,
// by related_papers.

const RRF_K = 5;
const BM25_K1 = 1.2;
const BM25_B = 0.75;
const RECALL = 200;
const STOP = new Set(("the a an of and or to in on for with is are be as by at from that this what which how does do did why "
  + "when we our their its it also than then these those between across over under more most less least there here into out "
  + "about after before during any some all can could would should may might will shall must have has had been being").split(" "));

export function qTerms(q) {
  return [...new Set(String(q || "").toLowerCase().replace(/[^a-z0-9 ]/g, " ").split(/\s+/)
    .filter((t) => t.length > 2 && !STOP.has(t)))];
}

let _data = null, _loading = null;

async function asset(env, origin, path, kind) {
  const r = await env.ASSETS.fetch(new Request(new URL(path, origin).toString()));
  if (!r.ok) throw new Error(`${path} is not deployed (${r.status})`);
  return kind === "json" ? r.json() : r.arrayBuffer();
}

export function loadArchive(env, origin) {
  if (_data) return Promise.resolve(_data);
  if (_loading) return _loading;
  _loading = (async () => {
    const [vmeta, vbuf, meta] = await Promise.all([
      asset(env, origin, "/vec.json", "json"),
      asset(env, origin, "/vec.bin", "bin"),
      asset(env, origin, "/connector/meta.json", "json").catch(() => {
        throw new Error("connector/meta.json is not deployed: the deploy did not run "
          + "tools/mcp_index.py. Run the Semantic Index workflow.");
      }),
    ]);
    if (meta.build && vmeta.build && meta.build !== vmeta.build) {
      throw new Error(`connector/meta.json (build ${meta.build}) does not match vec.json `
        + `(build ${vmeta.build}); redeploy so both come from one build`);
    }
    const F = {};
    (meta.fields || []).forEach((f, i) => { F[f] = i; });
    const dim = vmeta.dim || 0;
    const vec = new Int8Array(vbuf);
    const n = Math.min(meta.rows.length, vmeta.uids.length, dim ? Math.floor(vec.length / dim) : 0);
    const rowOf = new Map();
    for (let i = 0; i < n; i++) rowOf.set(meta.rows[i][F.uid], i);
    const loadBm = async (stem) => {
      try {
        const [bbuf, bmeta] = await Promise.all([
          asset(env, origin, `/${stem}.bin`, "bin"), asset(env, origin, `/${stem}.json`, "json")]);
        return parseBm25(bbuf, bmeta);
      } catch (e) { return null; }
    };
    const [bm, bmm] = await Promise.all([loadBm("bm25"), loadBm("bm25m")]);
    let ft = new Set();
    try { ft = new Set((await asset(env, origin, "/ft/index.json", "json")).uids || []); }
    catch (e) { /* no full text deployed */ }
    _data = { n, dim, vec, model: vmeta.model, shard: vmeta.shard || 64, build: vmeta.build || "",
      rows: meta.rows, F, rowOf, bm, bmm, ft, sumShard: meta.sum_shard || 512, origin };
    return _data;
  })();
  _loading.catch(() => { _loading = null; });
  return _loading;
}

function parseBm25(buf, meta) {
  const dv = new DataView(buf), u8 = new Uint8Array(buf);
  if (String.fromCharCode(u8[0], u8[1], u8[2], u8[3]) !== "QBM1") throw new Error("bm25.bin magic");
  const n = dv.getUint32(4, true), nterms = dv.getUint32(8, true),
    avgdl = dv.getFloat32(12, true), w = u8[16],
    tbLen = dv.getUint32(20, true), nrec = dv.getUint32(24, true);
  let o = 28;
  const termblob = new Uint8Array(buf, o, tbLen); o += tbLen;
  const toff = new Uint32Array(buf.slice(o, o + 4 * (nterms + 1))); o += 4 * (nterms + 1);
  const poff = new Uint32Array(buf.slice(o, o + 4 * (nterms + 1))); o += 4 * (nterms + 1);
  const post = new Uint8Array(buf, o, nrec * (w + 1)); o += nrec * (w + 1);
  const dlen = new Uint16Array(buf.slice(o, o + 2 * n));
  return { n, nterms, avgdl, w, termblob, toff, poff, post, dlen, uids: meta.uids || [] };
}

function bmFind(BM, term) {
  const key = []; for (let i = 0; i < term.length; i++) key.push(term.charCodeAt(i));
  let lo = 0, hi = BM.nterms - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1, a = BM.toff[mid], b = BM.toff[mid + 1];
    let cmp = 0; const len = Math.min(b - a, key.length);
    for (let i = 0; i < len; i++) { const d = BM.termblob[a + i] - key[i]; if (d) { cmp = d; break; } }
    if (!cmp) cmp = (b - a) - key.length;
    if (!cmp) return mid;
    if (cmp < 0) lo = mid + 1; else hi = mid - 1;
  }
  return -1;
}

function bmSearch(BM, terms) {
  if (!BM) return new Map();
  const score = new Map();
  for (const t of terms) {
    const i = bmFind(BM, t);
    if (i < 0) continue;
    const s = BM.poff[i], e = BM.poff[i + 1], df = e - s;
    if (!df) continue;
    const idf = Math.log(1 + (BM.n - df + 0.5) / (df + 0.5));
    for (let r = s; r < e; r++) {
      const off = r * (BM.w + 1);
      const doc = BM.w === 2
        ? (BM.post[off] | (BM.post[off + 1] << 8))
        : (BM.post[off] | (BM.post[off + 1] << 8) | (BM.post[off + 2] << 16) | (BM.post[off + 3] << 24));
      const tf = BM.post[off + BM.w], dl = BM.dlen[doc] || 1;
      const denom = tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / BM.avgdl);
      score.set(doc, (score.get(doc) || 0) + idf * (tf * (BM25_K1 + 1)) / denom);
    }
  }
  const out = new Map();
  [...score.entries()].sort((a, b) => b[1] - a[1]).slice(0, RECALL)
    .forEach(([doc, s]) => out.set(BM.uids[doc], s));
  return out;
}

// ---- filters --------------------------------------------------------------
function yearOf(d) { const y = parseInt(String(d || "").slice(0, 4), 10); return isNaN(y) ? null : y; }

function passes(D, i, f) {
  const r = D.rows[i], F = D.F;
  if (!r[F.title]) return false;
  if (r[F.unverified] && !f.include_unverified) return false;
  const y = yearOf(r[F.date]);
  if (f.from_year && (y == null || y < f.from_year)) return false;
  if (f.to_year && (y == null || y > f.to_year)) return false;
  if (f.min_score != null) {
    const s = Number(r[F.score]);
    if (r[F.score] == null || isNaN(s) || s < f.min_score) return false;
  }
  if (f.topic) {
    const want = String(f.topic).toLowerCase();
    const hay = (String(r[F.topic] || "") + " " + (Array.isArray(r[F.sleeves]) ? r[F.sleeves] : []).join(" ") + " "
      + String(r[F.relevance_category] || "")).toLowerCase();
    if (hay.indexOf(want) < 0) return false;
  }
  if (f.fulltext_only && !D.ft.has(r[F.uid])) return false;
  return true;
}

// ---- records ---------------------------------------------------------------
export function record(D, i, extra) {
  const r = D.rows[i], F = D.F;
  const out = {
    uid: r[F.uid], title: r[F.title], authors: r[F.authors] || "",
    year: yearOf(r[F.date]), date: r[F.date] || "", venue: r[F.source] || "",
    url: r[F.url] || "", score: r[F.score] == null ? null : r[F.score],
    category: r[F.relevance_category] || "", topic: r[F.topic] || "",
    sleeves: Array.isArray(r[F.sleeves]) ? r[F.sleeves] : [], has_fulltext: D.ft.has(r[F.uid]),
  };
  return Object.assign(out, extra || {});
}

const _sumCache = {};
export async function summaries(env, D, rows) {
  const need = [...new Set(rows.map((i) => Math.floor(i / D.sumShard)))].filter((s) => !(s in _sumCache));
  await Promise.all(need.map((s) => asset(env, D.origin, `/connector/sum/${s}.json`, "json")
    .then((j) => { _sumCache[s] = (j && j.build === D.build && j.rows) || {}; })
    .catch(() => { _sumCache[s] = {}; })));
  const out = {};
  rows.forEach((i) => { out[i] = (_sumCache[Math.floor(i / D.sumShard)] || {})[String(i)] || ""; });
  return out;
}

// The daily scoring queue: papers not yet scored, so not in meta.json, served
// with their abstracts so get_paper can answer for them (tools/mcp_index.py).
// Behind OAuth only: the file sits under /connector/, which Access protects,
// and the Function reads it internally through env.ASSETS.
let _queue = null;
export async function queued(env, D, uid) {
  if (_queue === null) {
    try {
      const j = await asset(env, D.origin, "/connector/queue.json", "json");
      _queue = (j && j.rows) || {};
    } catch (e) { _queue = {}; }
  }
  const q = _queue[uid];
  if (!q) return null;
  return {
    uid, title: q.title || "", authors: q.authors || "", year: yearOf(q.date),
    date: q.date || "", venue: q.source || "", url: q.url || "", doi: q.doi || "",
    score: null, category: "", topic: "", sleeves: [], has_fulltext: false,
    queued: true, first_seen: q.first_seen || "", summary: "", abstract: q.abstract || "",
    read_code: q.read_code || "",
    note: "Not scored yet: this paper is in the daily scoring queue, so it has no score, "
      + "summary or full text, and search_papers does not return it.",
  };
}

export async function abstractOf(env, D, i) {
  try {
    const j = await asset(env, D.origin, `/abs/${Math.floor(i / D.shard)}.json`, "json");
    // a shard built for another manifest holds a DIFFERENT paper's abstract
    if (j && j._build && D.build && j._build !== D.build) return "";
    const rows = (j && j.rows) ? j.rows : j;
    return (rows && rows[String(i)]) || "";
  } catch (e) { return ""; }
}

// ---- search ----------------------------------------------------------------
function cosineTop(D, qv, filter, k, skipRow) {
  const dim = D.dim, all = [];
  for (let i = 0; i < D.n; i++) {
    if (i === skipRow || !passes(D, i, filter)) continue;
    let s = 0;
    const off = i * dim;
    for (let j = 0; j < dim; j++) s += qv[j] * D.vec[off + j];
    all.push([s, i]);
  }
  all.sort((a, b) => b[0] - a[0]);
  return all.slice(0, k);
}

export async function search(env, D, query, filter, limit) {
  const terms = qTerms(query);
  if (!terms.length) return { results: [], note: "the query has no searchable words" };
  let note = "";
  if (!D.bmm) note = "title/abstract index (bm25m) is not deployed; full text and titles only";
  // three lexical lists over the filtered archive, fused by reciprocal rank
  const lists = [];
  const fromBm = (BM, cap) => {
    const m = new Map();
    let pos = 0;
    bmSearch(BM, terms).forEach((s, uid) => {
      const i = D.rowOf.get(uid);
      if (i == null || !passes(D, i, filter) || pos >= cap) return;
      m.set(i, { pos: pos++, s });
    });
    return m;
  };
  const meta = D.bmm ? fromBm(D.bmm, RECALL) : new Map();
  const full = fromBm(D.bm, RECALL);
  const title = new Map();
  {
    const hits = [];
    for (let i = 0; i < D.n; i++) {
      if (!passes(D, i, filter)) continue;
      const t = " " + String(D.rows[i][D.F.title]).toLowerCase() + " ";
      const k = terms.filter((w) => t.indexOf(w) >= 0).length;
      if (k) hits.push([k, i]);
    }
    hits.sort((x, y) => y[0] - x[0]);
    hits.slice(0, RECALL).forEach(([k, i], pos) => title.set(i, { pos, s: k / terms.length }));
  }
  lists.push([meta, 1.0], [full, 1.0], [title, 0.5]);
  const score = new Map();
  for (const [m, w] of lists) {
    m.forEach((v, i) => score.set(i, (score.get(i) || 0) + w / (RRF_K + v.pos)));
  }
  const order = [...score.entries()].sort((x, y) => y[1] - x[1]);
  // the archive can hold one paper twice (an arXiv id and a title hash)
  const seen = new Set(), picks = [];
  for (const [i] of order) {
    const t = String(D.rows[i][D.F.title]).toLowerCase();
    if (seen.has(t)) continue;
    seen.add(t); picks.push(i);
    if (picks.length >= limit) break;
  }
  const sums = await summaries(env, D, picks);
  const r2 = (x) => Math.round(x * 100) / 100;
  return {
    results: picks.map((i) => record(D, i, {
      summary: sums[i],
      match: {
        abstract: meta.has(i) ? r2(meta.get(i).s) : null,
        fulltext: full.has(i) ? r2(full.get(i).s) : null,
        title: title.has(i) ? r2(title.get(i).s) : null,
      },
    })),
    note,
  };
}

export async function related(env, D, uid, filter, limit) {
  const i = D.rowOf.get(uid);
  if (i == null) return null;
  const qv = D.vec.subarray(i * D.dim, (i + 1) * D.dim);
  const top = cosineTop(D, qv, filter, limit * 3, i);
  const seen = new Set([String(D.rows[i][D.F.title]).toLowerCase()]), picks = [];
  for (const [s, j] of top) {
    const t = String(D.rows[j][D.F.title]).toLowerCase();
    if (seen.has(t)) continue;
    seen.add(t); picks.push([s, j]);
    if (picks.length >= limit) break;
  }
  const sums = await summaries(env, D, picks.map((p) => p[1]));
  return picks.map(([s, j]) => record(D, j, {
    summary: sums[j], similarity: Math.round((s / (127 * 127)) * 1000) / 1000 }));
}

export async function passages(env, D, uid, query, limit) {
  if (!D.ft.has(uid)) return null;
  const path = "/ft/" + uid.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 120) + ".json";
  const j = await asset(env, D.origin, path, "json");
  let ps = (j.p || []).map((p, k) => ({ k, section: p.s || "", text: p.t || "" }))
    .filter((p) => p.text);
  const terms = qTerms(query);
  if (terms.length) {
    // BM25 within the paper: every passage is on-topic, so specific terms decide
    const toks = ps.map((p) => p.text.toLowerCase().replace(/[^a-z0-9 ]/g, " ").split(/\s+/).filter(Boolean));
    const avg = toks.reduce((s, t) => s + t.length, 0) / (toks.length || 1);
    const df = {};
    terms.forEach((t) => { df[t] = toks.reduce((n, tk) => n + (tk.indexOf(t) >= 0 ? 1 : 0), 0); });
    ps.forEach((p, i) => {
      let s = 0;
      terms.forEach((t) => {
        const tf = toks[i].filter((w) => w === t).length;
        if (!tf) return;
        const idf = Math.log(1 + (ps.length - df[t] + 0.5) / (df[t] + 0.5));
        s += idf * (tf * (BM25_K1 + 1)) / (tf + BM25_K1 * (1 - BM25_B + BM25_B * toks[i].length / avg));
      });
      p.relevance = Math.round(s * 100) / 100;
    });
    ps = ps.filter((p) => p.relevance > 0).sort((a, b) => b.relevance - a.relevance);
  }
  return { total: (j.p || []).length, passages: ps.slice(0, limit) };
}
