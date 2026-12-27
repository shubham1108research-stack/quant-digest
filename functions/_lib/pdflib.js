// My PDFs: a private library of papers the owner chose, kept as TEXT so any
// question later -- on the Ask tab or from their own Claude over /mcp -- is
// answered from it without uploading the file again.
//
// The page reads each PDF with pdf.js and sends only its text (sections start
// with "## "); the file itself is never uploaded. The text lives in the private
// SAVED_PAPERS KV store until the owner deletes it. It is never written to the
// repo (which is public), to R2 or to a log, and nothing here prints it.
//
//   pdf:lib:idx      -> [{id, name, pages, chars, at, by}], newest first
//   pdf:lib:<id>     -> the text

const IDX = "pdf:lib:idx";
const DOC = (id) => `pdf:lib:${id}`;
// Storage, not this number, is the real ceiling (1 GB of KV holds well over
// 10,000 papers of text). Nothing is ever deleted to make room: a full library
// refuses a new PDF instead.
const MAX_DOCS = 10000;
// A Worker invocation may make about 1,000 KV reads, so a keyword search opens
// only the newest SEARCH_SCAN documents, and says so when there are more.
const SEARCH_SCAN = 900;
export const PDF_MIN = 500, PDF_MAX = 400000;
const ID_RE = /^p[a-z0-9]{6,24}$/;

const str = (v, n) => String(v == null ? "" : v).slice(0, n);

async function readIdx(env) {
  try { return JSON.parse((await env.SAVED_PAPERS.get(IDX)) || "[]"); } catch (e) { return []; }
}
const writeIdx = (env, v) => env.SAVED_PAPERS.put(IDX, JSON.stringify(v));

// Each document shows only to the person who saved it (the verified Access
// email); the MCP side is the owner's own token and passes no email.
const mine = (d, email) => !email || !d.by || d.by === String(email).toLowerCase();

export async function listPdfs(env, email) {
  return (await readIdx(env)).filter((d) => mine(d, email));
}

export async function savePdf(env, a) {
  const text = str(a.text, PDF_MAX + 1).replace(/\u0000/g, "").trim();
  if (text.length < PDF_MIN) throw new Error("almost no text came out of that PDF; it may be a scan without a text layer");
  if (text.length > PDF_MAX) throw new Error(`the text is over ${PDF_MAX / 1000} K characters`);
  const name = str(a.name, 160).replace(/\.pdf$/i, "").trim() || "Untitled PDF";
  const pages = Math.max(0, Math.min(5000, parseInt(a.pages, 10) || 0));
  const by = str(a.by, 200).toLowerCase();
  const idx = await readIdx(env);
  // the same file chosen twice is one document
  const same = idx.find((d) => d.name === name && d.chars === text.length && d.by === by);
  if (same) return same;
  if (idx.length >= MAX_DOCS) throw new Error(`My PDFs is full (${MAX_DOCS} saved); delete some first`);
  const d = { id: "p" + Date.now().toString(36) + crypto.randomUUID().slice(0, 4).replace(/-/g, ""),
    name, pages, chars: text.length, at: new Date().toISOString(), by };
  await env.SAVED_PAPERS.put(DOC(d.id), text);
  idx.unshift(d);
  await writeIdx(env, idx);
  return d;
}

export async function getPdf(env, id, email) {
  if (!ID_RE.test(String(id))) return null;
  const d = (await readIdx(env)).find((x) => x.id === id);
  if (!d || !mine(d, email)) return null;
  const text = await env.SAVED_PAPERS.get(DOC(id));
  return text == null ? null : { meta: d, text };
}

export async function deletePdf(env, id, email) {
  const idx = await readIdx(env);
  const d = idx.find((x) => x.id === id);
  if (!d) return false;
  if (!mine(d, email)) throw new Error("not yours");
  await env.SAVED_PAPERS.delete(DOC(id));
  await writeIdx(env, idx.filter((x) => x.id !== id));
  return true;
}

// ---- for the owner's Claude (/mcp) ------------------------------------------

// Keyword search across the saved texts: every document whose text holds all
// the query's words, with a few passages around the hits.
export async function searchPdfs(env, query, maxDocs) {
  const idx = await readIdx(env);
  const words = String(query || "").toLowerCase().split(/\W+/).filter((w) => w.length > 2).slice(0, 8);
  if (!words.length) return { documents: idx.map(({ by, ...d }) => d) };
  const out = [];
  for (const d of idx.slice(0, SEARCH_SCAN)) {
    if (out.length >= (maxDocs || 10)) break;
    const text = await env.SAVED_PAPERS.get(DOC(d.id));
    if (!text) continue;
    const low = text.toLowerCase();
    if (!words.every((w) => low.includes(w))) continue;
    const snippets = [];
    let from = 0;
    while (snippets.length < 4) {
      const i = low.indexOf(words[0], from);
      if (i < 0) break;
      snippets.push({ at: i, text: text.slice(Math.max(0, i - 300), i + 500) });
      from = i + 800;
    }
    const { by, ...m } = d;
    out.push(Object.assign(m, { snippets }));
  }
  const res = { query, documents: out };
  if (idx.length > SEARCH_SCAN && out.length < (maxDocs || 10)) {
    res.note = `searched the newest ${SEARCH_SCAN} of ${idx.length} saved PDFs; older ones were not searched`;
  }
  return res;
}

export async function readPdf(env, id, offset, limit) {
  const r = await getPdf(env, id, "");
  if (!r) return { error: "no such PDF; call my_pdfs for the ids" };
  const o = Math.max(0, parseInt(offset, 10) || 0);
  const n = Math.max(1000, Math.min(80000, parseInt(limit, 10) || 60000));
  const { by, ...m } = r.meta;
  const part = r.text.slice(o, o + n);
  return Object.assign(m, { offset: o, text: part,
    next_offset: o + part.length < r.text.length ? o + part.length : null });
}
