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
const MAX_INDEX = 300;          // newest notes listed; older ones stay readable by id
const MAX_FIELD = 24000;        // one role's answer, or the verdict
const MAX_TOTAL = 160000;       // the whole note

const str = (v, n) => String(v == null ? "" : v).slice(0, n);
// What a queued request asks for. council = five subagents (/council); the
// rest are one agent answering from the archive (see council-queue.md).
export const MODES = ["council", "analyse", "litreview", "build", "explain"];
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
  const id = Date.now().toString(36) + "-" + crypto.randomUUID().slice(0, 8);
  const at = new Date().toISOString();
  await env.SAVED_PAPERS.put(KEY(id), JSON.stringify(Object.assign({ id, at }, note)));
  // KV has no transactions; two saves in the same second can drop one index
  // entry. The note itself is still stored and readable by id.
  const idx = await readIndex(env);
  idx.unshift({ id, at, question: note.question.slice(0, 200), thread_id: note.thread_id, mode: note.mode });
  await env.SAVED_PAPERS.put(IDX, JSON.stringify(idx.slice(0, MAX_INDEX)));
  const rid = str(a && a.request_id, 40);
  if (rid) await finishRequest(env, rid, id);
  return { saved: true, id, at, note: "Saved. It shows in the site's Council tab" +
    (note.thread_id ? " under that conversation." : ", under Saved councils.") };
}

export async function listNotes(env, thread) {
  const idx = await readIndex(env);
  return thread ? idx.filter((x) => x.thread_id === thread) : idx;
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
  const question = str(a.question, 1000).trim();
  if (!question) throw new Error("question is required");
  const t = str(a.thread_id, 64).trim();
  const q = await readList(env, QUEUE);
  if (q.filter((x) => x.status === "queued" || x.status === "running").length >= MAX_PENDING) {
    throw new Error(`${MAX_PENDING} questions are already waiting; let the routine catch up`);
  }
  const r = { id: "q" + Date.now().toString(36) + crypto.randomUUID().slice(0, 4), at: new Date().toISOString(),
    question, thread_id: /^[A-Za-z0-9_-]{1,64}$/.test(t) ? t : "", mode: modeOf(a.mode), status: "queued" };
  q.push(r);
  await writeList(env, QUEUE, q.slice(-100));
  return r;
}

export async function listQueue(env) { return readList(env, QUEUE); }

export async function claimNext(env) {
  const q = await readList(env, QUEUE);
  const now = Date.now();
  const r = q.find((x) => x.status === "queued"
    || (x.status === "running" && now - Date.parse(x.claimed_at || 0) > RECLAIM_MS));
  if (!r) return { request: null, note: "the queue is empty" };
  r.status = "running"; r.claimed_at = new Date(now).toISOString();
  await writeList(env, QUEUE, q);
  return { request: { request_id: r.id, question: r.question, thread_id: r.thread_id, mode: modeOf(r.mode) } };
}

async function finishRequest(env, rid, noteId) {
  const q = await readList(env, QUEUE);
  const r = q.find((x) => x.id === rid);
  if (!r) return;
  r.status = "done"; r.note_id = noteId; r.done_at = new Date().toISOString();
  await writeList(env, QUEUE, q);
}

export async function dropRequest(env, rid) {
  const q = await readList(env, QUEUE);
  await writeList(env, QUEUE, q.filter((x) => x.id !== rid));
}

// ---- candidates from outside the archive ----------------------------------
// Agents PROPOSE papers they found outside (alphaXiv, Scite, OpenAlex); only
// the site's Add button ingests one, through the normal ingest workflow.
const CANDS = "council:candidates";
const ID_RE = /^(doi:|arxiv:)[\w./:+-]{3,180}$/i;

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
