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

export function cleanNote(a) {
  const question = str(a.question, 1000).trim();
  if (!question) throw new Error("question is required");
  const verdict = str(a.verdict, MAX_FIELD).trim();
  if (!verdict) throw new Error("verdict is required");
  const sp = Array.isArray(a.specialists) ? a.specialists.slice(0, 6) : [];
  const specialists = sp.map((x) => ({
    role: str(x && x.role, 60).trim(),
    answer: str(x && x.answer, MAX_FIELD),
    rebuttal: str(x && x.rebuttal, MAX_FIELD),
  })).filter((x) => x.role && x.answer.trim());
  if (!specialists.length) throw new Error("specialists must hold at least one {role, answer}");
  const t = str(a.thread_id, 64).trim();
  const thread_id = /^[A-Za-z0-9_-]{1,64}$/.test(t) ? t : "";
  const cited_uids = (Array.isArray(a.cited_uids) ? a.cited_uids : [])
    .map((u) => str(u, 200).trim()).filter(Boolean).slice(0, 150);
  const note = { question, thread_id, specialists, verdict, cited_uids };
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
  idx.unshift({ id, at, question: note.question.slice(0, 200), thread_id: note.thread_id });
  await env.SAVED_PAPERS.put(IDX, JSON.stringify(idx.slice(0, MAX_INDEX)));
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
