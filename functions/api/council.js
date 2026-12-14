// The site's side of council notes, the offline queue and outside-paper
// candidates (functions/_lib/council.js). Under /api/, so _middleware.js has
// already verified the Access token.
//   GET    /api/council                  -> saved notes, newest first
//   GET    /api/council?thread=<tab>     -> saved notes for one conversation
//   GET    /api/council?id=<id>          -> one full note
//   GET    /api/council?queue=1          -> the offline queue
//   GET    /api/council?candidates=1     -> papers proposed from outside the archive
//   POST   /api/council {question, thread_id} -> queue a question for the routine
//   DELETE /api/council?id=<id>          -> delete a note
//   DELETE /api/council?request=<id>     -> drop a queued question
//   DELETE /api/council?candidate=<id>   -> dismiss a candidate (also after it is added)
import { deleteNote, dropCandidate, dropRequest, enqueue, getNote, listCandidates,
  listNotes, listQueue } from "../_lib/council.js";

const json = (o, s) => new Response(JSON.stringify(o), { status: s || 200,
  headers: { "content-type": "application/json", "cache-control": "no-store" } });

export async function onRequestGet({ request, env }) {
  const u = new URL(request.url);
  if (u.searchParams.get("queue")) return json({ queue: await listQueue(env) });
  if (u.searchParams.get("candidates")) return json({ candidates: await listCandidates(env) });
  const id = u.searchParams.get("id");
  if (id) {
    const n = await getNote(env, id);
    return n ? json(n) : json({ error: "no such note" }, 404);
  }
  const thread = String(u.searchParams.get("thread") || "").slice(0, 64);
  return json({ notes: await listNotes(env, thread) });
}

export async function onRequestPost({ request, env }) {
  let body;
  try { body = await request.json(); } catch (e) { return json({ error: "expected JSON" }, 400); }
  try { return json(await enqueue(env, body || {})); } catch (e) { return json({ error: e.message }, 400); }
}

export async function onRequestDelete({ request, env }) {
  const u = new URL(request.url);
  const rq = u.searchParams.get("request");
  if (rq) { await dropRequest(env, rq); return json({ dropped: rq }); }
  const c = u.searchParams.get("candidate");
  if (c) { await dropCandidate(env, c); return json({ dismissed: c }); }
  const id = u.searchParams.get("id") || "";
  return (await deleteNote(env, id)) ? json({ deleted: id }) : json({ error: "bad id" }, 400);
}
