// Council notes: finished /council runs (Claude Code subagents, see
// .claude/commands/council.md), written by the connector's save_council tool
// and read back by the site's Council tab through /api/council.
//
// Stored in the SAVED_PAPERS KV namespace -- the one private store this Pages
// project already has, which also holds saved papers and the connector's
// OAuth grants. Never in the repo (it is public) and never in a run artifact.
//
// Append-only by design: save_council adds a note and nothing else. It cannot
// change or delete a note, a paper or a score, so the worst a bad call can do
// is add a junk note, which deleteNote (site only, behind Access) removes.

const IDX = "council:index";
const KEY = (id) => `council:n:${id}`;
import { listPdfs } from "./pdflib.js";

const MAX_INDEX = 1000;         // newest notes listed; older ones stay readable by id
                                // (the strategy scout alone adds four a day)
const MAX_FIELD = 40000;        // one role's answer, or the verdict (an implementation spec runs long)
const MAX_TOTAL = 160000;       // the whole note

const str = (v, n) => String(v == null ? "" : v).slice(0, n);
// What a queued request asks for. council = five subagents (/council); the
// rest are one agent answering from the archive (see council-queue.md).
// cvreview = a senior quant researcher reviews a CV (.claude/commands/cv-review.md);
// cvprep = interview prep from a CV: likely questions and sources (cv-prep.md);
// pdfqa = a question about a PDF in the owner's library (pdflib.js), answered from its text;
// ideas = five implementable strategy ideas (.claude/commands/strategy-scout.md).
export const MODES = ["council", "analyse", "litreview", "build", "explain", "implement", "cvreview", "cvprep", "pdfqa", "ideas"];
export const CV_MODES = ["cvreview", "cvprep"];
const isCv = (m) => CV_MODES.includes(m);
// A CV review and a PDF question show only to the person who sent them.
const isPrivate = (m) => isCv(m) || m === "pdfqa";
const modeOf = (m) => (MODES.includes(String(m || "")) ? String(m) : "council");

export function cleanNote(a) {
  const question = str(a.question, 1000).trim();
  if (!question) throw new Error("question is required");
  const verdict = str(a.verdict, MAX_FIELD).trim();
  if (!verdict) throw new Error("verdict is required");
  const mode = modeOf(a.mode);
  const sp = Array.isArray(a.specialists) ? a.specialists.slice(0, 6) : [];
  const specialists = sp.map((x) => ({
    role: str(x && x.role, 60).trim(),
    answer: str(x && x.answer, MAX_FIELD),
    rebuttal: str(x && x.rebuttal, MAX_FIELD),
  })).filter((x) => x.role && x.answer.trim());
  if (mode === "council" && !specialists.length) throw new Error("specialists must hold at least one {role, answer}");
  const t = str(a.thread_id, 64).trim();
  const thread_id = /^[A-Za-z0-9_-]{1,64}$/.test(t) ? t : "";
  const cited_uids = (Array.isArray(a.cited_uids) ? a.cited_uids : [])
    .map((u) => str(u, 200).trim()).filter(Boolean).slice(0, 150);
  const note = { question, thread_id, mode, specialists, verdict, cited_uids };
  if (mode === "cvreview") {
    // The overall score out of 100, shown beside the review in the list.
    const sc = Math.round(Number(a.score));
    if (isFinite(sc) && sc >= 0 && sc <= 100) note.score = sc;
  }
  if (JSON.stringify(note).length > MAX_TOTAL) {
    throw new Error(`the note is over ${MAX_TOTAL / 1000} KB; shorten the answers`);
  }
  return note;
}

async function readIndex(env) {
  try { return JSON.parse((await env.SAVED_PAPERS.get(IDX)) || "[]"); } catch (e) { return []; }
}

export async function saveCouncil(env, a) {
  const note = cleanNote(a || {});
  const rid0 = str(a && a.request_id, 40);
  if (isCv(note.mode) && rid0) {
    const req = (await readList(env, QUEUE)).find((x) => x.id === rid0);
    if (req && req.by) note.by = req.by;
  }
  const id = Date.now().toString(36) + "-" + crypto.randomUUID().slice(0, 8);
  const at = new Date().toISOString();
  await env.SAVED_PAPERS.put(KEY(id), JSON.stringify(Object.assign({ id, at }, note)));
  // KV has no transactions; two saves in the same second can drop one index
  // entry. The note itself is still stored and readable by id.
  const idx = await readIndex(env);
  const entry = { id, at, question: note.question.slice(0, 200), thread_id: note.thread_id, mode: note.mode };
  if (note.score != null) entry.score = note.score;
  if (note.by) entry.by = note.by;
  // the idea names, so the next scout run can avoid repeating them (recentIdeas)
  if (note.mode === "ideas") {
    entry.titles = (note.verdict.match(/^## .+$/gm) || []).map((h) => h.slice(3).trim().slice(0, 120))
      .filter((h) => !/^(summary|papers|overview|rejected|at a glance)\b/i.test(h)).slice(0, 8);
  }
  idx.unshift(entry);
  await env.SAVED_PAPERS.put(IDX, JSON.stringify(idx.slice(0, MAX_INDEX)));
  const rid = str(a && a.request_id, 40);
  if (rid) await finishRequest(env, rid, id);
  return { saved: true, id, at, note: isCv(note.mode) ? "Saved. It shows on the site's CV review tab."
    : note.mode === "ideas" ? "Saved. It shows on the site's Strategy ideas tab."
    : "Saved. It shows in the site's Council tab" +
    (note.thread_id ? " under that conversation." : ", under Saved councils.") };
}

// A CV review is visible only to the person who sent the CV. Everything else
// on the site is shared by everyone the Access policy lets in.
export const maysee = (x, email) => !x || !isPrivate(x.mode) || !x.by
  || x.by === String(email || "").toLowerCase();

export async function listNotes(env, thread) {
  const idx = await readIndex(env);
  return thread ? idx.filter((x) => x.thread_id === thread) : idx;
}

// What earlier scout runs proposed: [{at, question, titles}], newest first.
export async function recentIdeas(env, n) {
  const k = Math.max(1, Math.min(200, parseInt(n, 10) || 60));
  return { runs: (await readIndex(env)).filter((x) => x.mode === "ideas").slice(0, k)
    .map((x) => ({ at: x.at, question: x.question, titles: x.titles || [] })) };
}

export async function getNote(env, id) {
  if (!/^[a-z0-9]+-[0-9a-f]{8}$/.test(id)) return null;
  const v = await env.SAVED_PAPERS.get(KEY(id));
  return v ? JSON.parse(v) : null;
}

export async function deleteNote(env, id) {
  if (!/^[a-z0-9]+-[0-9a-f]{8}$/.test(id)) return false;
  await env.SAVED_PAPERS.delete(KEY(id));
  const idx = await readIndex(env);
  await env.SAVED_PAPERS.put(IDX, JSON.stringify(idx.filter((x) => x.id !== id)));
  return true;
}

// ---- offline queue ---------------------------------------------------------
// The site files a question; a cloud routine (.claude/commands/council-queue.md)
// claims it through the connector, runs /council and saves the verdict with
// save_council(request_id). Same private KV, never the repo.
const QUEUE = "council:queue";
const MAX_PENDING = 20;
const RECLAIM_MS = 3 * 60 * 60 * 1000;   // a run that died mid-council is retried after 3 h

async function readList(env, key) {
  try { return JSON.parse((await env.SAVED_PAPERS.get(key)) || "[]"); } catch (e) { return []; }
}
const writeList = (env, key, v) => env.SAVED_PAPERS.put(key, JSON.stringify(v));

export async function enqueue(env, a) {
  const mode = modeOf(a.mode);
  const cv = isCv(mode) ? cleanCv(a, mode) : null;
  const doc = mode === "pdfqa" ? await pdfOf(env, a) : null;
  const question = cv ? cv.question : str(a.question, 1000).trim();
  if (!question) throw new Error("question is required");
  const t = str(a.thread_id, 64).trim();
  const q = await readList(env, QUEUE);
  if (q.filter((x) => x.status === "queued" || x.status === "running").length >= MAX_PENDING) {
    throw new Error(`${MAX_PENDING} questions are already waiting; let the routine catch up`);
  }
  const r = { id: "q" + Date.now().toString(36) + crypto.randomUUID().slice(0, 4), at: new Date().toISOString(),
    question, thread_id: /^[A-Za-z0-9_-]{1,64}$/.test(t) ? t : "", mode, status: "queued" };
  if (doc) { r.doc_id = doc.id; r.label = doc.name; r.by = str(a.by, 200).toLowerCase(); }
  if (cv) {
    r.perspective = cv.perspective; r.target_role = cv.target_role;
    // Whose review it is: the verified Cloudflare Access email
    // (api/_middleware.js). Only that person sees the review.
    r.by = str(a.by, 200).toLowerCase();
    // The CV text itself sits under its own key, never in the queue list
    // (which the site lists in full), and expires on its own.
    await env.SAVED_PAPERS.put(CV_KEY(r.id), cv.text, { expirationTtl: CV_TTL_S });
  }
  q.push(r);
  // a request that falls off the end of the list takes its CV with it
  for (const old of q.slice(0, Math.max(0, q.length - 100))) {
    if (isCv(old.mode)) await env.SAVED_PAPERS.delete(CV_KEY(old.id));
  }
  await writeList(env, QUEUE, q.slice(-100));
  return r;
}

// ---- CV review --------------------------------------------------------------
// A CV is personal data. The page extracts its text in the browser (pdf.js, as
// for an uploaded paper) and sends only the text; the file is never uploaded.
// The text is kept in this private KV store only until the routine has written
// the review: finishRequest and dropRequest delete it, and it expires after
// CV_TTL_S in any case. It is never written to the repo (which is public), to
// R2 or to a log; nothing here prints it.
const CV_KEY = (rid) => `cv:doc:${rid}`;
const CV_TTL_S = 14 * 24 * 3600;
const CV_MIN = 200, CV_MAX = 40000;
export const CV_PERSPECTIVES = ["own", "candidate"];

export function cleanCv(a, mode) {
  const text = String(a.cv_text == null ? "" : a.cv_text).replace(/\u0000/g, "").trim();
  if (text.length < CV_MIN) throw new Error("the CV text is too short; paste it or choose a PDF with selectable text");
  if (text.length > CV_MAX) throw new Error(`the CV text is over ${CV_MAX / 1000} K characters; trim it`);
  const perspective = CV_PERSPECTIVES.includes(String(a.perspective)) ? String(a.perspective) : "own";
  const target_role = str(a.target_role, 200).trim()
    || "Macro / systematic quantitative researcher at a hedge fund";
  const label = str(a.label, 80).replace(/\.pdf$/i, "").trim();
  const what = mode === "cvprep" ? "Interview prep" : "CV review";
  const question = (what + (label ? ": " + label : "") + " — " + target_role).slice(0, 300);
  return { text, perspective, target_role, question };
}

// ---- a question about a PDF ---------------------------------------------------
// The PDF is in the owner's library (pdflib.js): the request names it by id,
// and the routine reads its text with read_my_pdf. Nothing is copied here.
async function pdfOf(env, a) {
  const d = (await listPdfs(env, a.by)).find((x) => x.id === String(a.doc_id || ""));
  if (!d) throw new Error("choose a saved PDF first");
  return d;
}

export async function listQueue(env) { return readList(env, QUEUE); }

export async function claimNext(env) {
  const q = await readList(env, QUEUE);
  const now = Date.now();
  for (const r of q) {
    if (!(r.status === "queued"
      || (r.status === "running" && now - Date.parse(r.claimed_at || 0) > RECLAIM_MS))) continue;
    const out = { request_id: r.id, question: r.question, thread_id: r.thread_id, mode: modeOf(r.mode) };
    if (isCv(out.mode)) {
      const text = await env.SAVED_PAPERS.get(CV_KEY(r.id));
      if (!text) {          // expired before a run reached it: nothing to review
        r.status = "expired"; r.done_at = new Date(now).toISOString();
        continue;
      }
      Object.assign(out, { cv_text: text, perspective: r.perspective || "own", target_role: r.target_role || "" });
    }
    if (out.mode === "pdfqa") Object.assign(out, { pdf_id: r.doc_id || "", pdf_name: r.label || "" });
    r.status = "running"; r.claimed_at = new Date(now).toISOString();
    await writeList(env, QUEUE, q);
    return { request: out };
  }
  await writeList(env, QUEUE, q);
  return { request: null, note: "the queue is empty" };
}

async function finishRequest(env, rid, noteId) {
  const q = await readList(env, QUEUE);
  const r = q.find((x) => x.id === rid);
  if (!r) return;
  r.status = "done"; r.note_id = noteId; r.done_at = new Date().toISOString();
  await writeList(env, QUEUE, q);
  if (isCv(r.mode)) await env.SAVED_PAPERS.delete(CV_KEY(rid));
}

// ---- fire on press ----------------------------------------------------------
// Starts the routine through its API trigger (Claude Code cloud scheduled
// tasks: POST .../v1/claude_code/routines/<trig_id>/fire with the task's own
// token). The URL and token are Cloudflare secrets, ROUTINE_FIRE_URL and
// ROUTINE_FIRE_TOKEN: never in the page or the repo. The token can only start
// that one routine. Fires are capped at 30 an hour per routine, and a run
// works through the queue until it is empty, so a press does not start a
// second run while one is starting (FIRE_GAP_MS) or still working (a request
// claimed in the last BUSY_MS). Anything left over goes to the hourly run.
const FIRED = "council:fired_at";
const FIRE_GAP_MS = 3 * 60 * 1000;
const BUSY_MS = 45 * 60 * 1000;
const FIRE_HOST = "api.anthropic.com";

export async function fireRoutine(env, why) {
  const url = String(env.ROUTINE_FIRE_URL || "").trim(), token = String(env.ROUTINE_FIRE_TOKEN || "").trim();
  if (!url || !token) return { fired: false, reason: "not set up" };
  let u;
  try { u = new URL(url); } catch (e) { return { fired: false, reason: "bad ROUTINE_FIRE_URL" }; }
  if (u.protocol !== "https:" || u.hostname !== FIRE_HOST || !/\/fire$/.test(u.pathname)) {
    return { fired: false, reason: "ROUTINE_FIRE_URL must be the routine's https://" + FIRE_HOST + "/.../fire URL" };
  }
  const last = Number((await env.SAVED_PAPERS.get(FIRED)) || 0);
  if (Date.now() - last < FIRE_GAP_MS) return { fired: false, reason: "already started", started: true };
  const q = await readList(env, QUEUE);
  if (q.some((x) => x.status === "running" && Date.now() - Date.parse(x.claimed_at || 0) < BUSY_MS)) {
    return { fired: false, reason: "a run is already working through the queue", started: true };
  }
  await env.SAVED_PAPERS.put(FIRED, String(Date.now()));
  try {
    const r = await fetch(u.toString(), { method: "POST", headers: {
      authorization: "Bearer " + token, "anthropic-version": "2026-10-21", "content-type": "application/json" },
      body: JSON.stringify({ text: "Fired by the site: " + String(why || "a request was queued").slice(0, 200) }),
      signal: AbortSignal.timeout(10000) });
    // never echo the reply: it names the session, and errors could echo headers
    if (r.ok) return { fired: true, started: true };
    if (r.status !== 429) await env.SAVED_PAPERS.delete(FIRED);
    return { fired: false, reason: r.status === 429 ? "routine start limit reached"
      : r.status === 401 || r.status === 403 ? "the trigger token was refused" : "trigger returned " + r.status };
  } catch (e) {
    await env.SAVED_PAPERS.delete(FIRED);
    return { fired: false, reason: "trigger unreachable" };
  }
}

export async function dropRequest(env, rid) {
  const q = await readList(env, QUEUE);
  await writeList(env, QUEUE, q.filter((x) => x.id !== rid));
  if (/^q[a-z0-9-]{1,40}$/i.test(String(rid))) await env.SAVED_PAPERS.delete(CV_KEY(rid));
}

// ---- candidates from outside the archive ----------------------------------
// Agents PROPOSE papers they found outside (alphaXiv, Scite, OpenAlex); only
// the site's Add button ingests one, through the normal ingest workflow.
const CANDS = "council:candidates";
const ID_RE = /^(doi:10\.\d{4,9}\/[\w./:+()<>;-]{1,180}|arxiv:[\w./-]{3,180})$/i;   // the same ids functions/api/ask.js adds

export async function addCandidates(env, a) {
  const ps = Array.isArray(a.papers) ? a.papers.slice(0, 40) : [];
  const list = await readList(env, CANDS);
  const have = new Set(list.map((x) => x.id.toLowerCase()));
  let added = 0; const rejected = [];
  for (const p of ps) {
    const id = str(p && p.id, 200).trim();
    if (!ID_RE.test(id)) { rejected.push(id || "(blank)"); continue; }
    if (have.has(id.toLowerCase())) continue;
    have.add(id.toLowerCase());
    list.unshift({ id, title: str(p.title, 300), year: str(p.year, 4), venue: str(p.venue, 120),
      url: /^https?:\/\//.test(String(p.url || "")) ? str(p.url, 400) : "",
      why: str(p.why, 400), source: str(p.source, 40), question: str(a.question, 200),
      at: new Date().toISOString() });
    added++;
  }
  await writeList(env, CANDS, list.slice(0, 300));
  return { added, rejected, note: rejected.length
    ? "ids must be doi:<doi> or arxiv:<id>; the rejected ones were not stored" : "stored for review on the site" };
}

export async function listCandidates(env) { return readList(env, CANDS); }

export async function dropCandidate(env, id) {
  const list = await readList(env, CANDS);
  await writeList(env, CANDS, list.filter((x) => x.id.toLowerCase() !== String(id).toLowerCase()));
}
