// The site's read side of council notes (functions/_lib/council.js).
// Under /api/, so _middleware.js has already verified the Access token.
//   GET  /api/council               -> the index, newest first
//   GET  /api/council?thread=<tab>  -> the index for one conversation
//   GET  /api/council?id=<id>       -> one full note
//   DELETE /api/council?id=<id>     -> remove a note (the connector cannot)
import { deleteNote, getNote, listNotes } from "../_lib/council.js";

const json = (o, s) => new Response(JSON.stringify(o), { status: s || 200,
  headers: { "content-type": "application/json", "cache-control": "no-store" } });

export async function onRequestGet({ request, env }) {
  const u = new URL(request.url);
  const id = u.searchParams.get("id");
  if (id) {
    const n = await getNote(env, id);
    return n ? json(n) : json({ error: "no such note" }, 404);
  }
  const thread = String(u.searchParams.get("thread") || "").slice(0, 64);
  return json({ notes: await listNotes(env, thread) });
}

export async function onRequestDelete({ request, env }) {
  const id = new URL(request.url).searchParams.get("id") || "";
  return (await deleteNote(env, id)) ? json({ deleted: id }) : json({ error: "bad id" }, 400);
}
