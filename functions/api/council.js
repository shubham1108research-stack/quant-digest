// The site's side of council notes, the offline queue and outside-paper
// candidates (functions/_lib/council.js). Under /api/, so _middleware.js has
// already verified the Access token.
//   GET    /api/council                  -> saved notes, newest first
//   GET    /api/council?thread=<tab>     -> saved notes for one conversation
//   GET    /api/council?id=<id>          -> one full note
//   GET    /api/council?queue=1          -> the offline queue
//   GET    /api/council?candidates=1     -> papers proposed from outside the archive
//   POST   /api/council {question, thread_id, mode} -> queue a request and start the routine
//   DELETE /api/council?id=<id>          -> delete a note
//   DELETE /api/council?request=<id>     -> drop a queued question
//   DELETE /api/council?candidate=<id>   -> dismiss a candidate (also after it is added)
import { deleteNote, dropCandidate, dropRequest, enqueue, fireRoutine, getNote, listCandidates,
  listNotes, listQueue, maysee } from "../_lib/council.js";

const json = (o, s) => new Response(JSON.stringify(o), { status: s || 200,
  headers: { "content-type": "application/json", "cache-control": "no-store" } });

// A CV review, queued or done, shows only to the person who sent the CV
// (data.email, from the verified Access token).
export async function onRequestGet({ request, env, data }) {
  const u = new URL(request.url);
  const me = (data && data.email) || "";
  if (u.searchParams.get("queue")) return json({ queue: (await listQueue(env)).filter((x) => maysee(x, me)) });
  if (u.searchParams.get("candidates")) return json({ candidates: await listCandidates(env) });
  const id = u.searchParams.get("id");
  if (id) {
    const n = await getNote(env, id);
    return n && maysee(n, me) ? json(n) : json({ error: "no such note" }, 404);
  }
  const thread = String(u.searchParams.get("thread") || "").slice(0, 64);
  return json({ notes: (await listNotes(env, thread)).filter((x) => maysee(x, me)) });
}

export async function onRequestPost({ request, env, data }) {
  let body;
  try { body = await request.json(); } catch (e) { return json({ error: "expected JSON" }, 400); }
  let r;
  // `by` comes from the token, never from the body
  const a = Object.assign({}, body || {}, { by: (data && data.email) || "" });
  try { r = await enqueue(env, a); } catch (e) { return json({ error: e.message }, 400); }
  // fire on press: start the routine now (best effort; the hourly run is the fallback)
  const f = await fireRoutine(env, "a " + (r.mode || "council") + " request was queued");
  return json(Object.assign({}, r, { started: !!f.started, start_note: f.started ? "" : f.reason }));
}

export async function onRequestDelete({ request, env, data }) {
  const u = new URL(request.url);
  const me = (data && data.email) || "";
  const rq = u.searchParams.get("request");
  if (rq) {
    const r = (await listQueue(env)).find((x) => x.id === rq);
    if (r && !maysee(r, me)) return json({ error: "not yours" }, 403);
    await dropRequest(env, rq); return json({ dropped: rq });
  }
  const c = u.searchParams.get("candidate");
  if (c) { await dropCandidate(env, c); return json({ dismissed: c }); }
  const id = u.searchParams.get("id") || "";
  const n = await getNote(env, id);
  if (n && !maysee(n, me)) return json({ error: "not yours" }, 403);
  return (await deleteNote(env, id)) ? json({ deleted: id }) : json({ error: "bad id" }, 400);
}
