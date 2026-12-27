// My PDFs (functions/_lib/pdflib.js). Under /api/, so _middleware.js has
// already verified the Access token; data.email says whose library it is.
//   GET    /api/pdfs                    -> [{id, name, pages, chars, at}]
//   POST   /api/pdfs {name, pages, text} -> save one, returns its entry
//   DELETE /api/pdfs?id=<id>            -> delete one
import { deletePdf, listPdfs, savePdf } from "../_lib/pdflib.js";

const json = (o, s) => new Response(JSON.stringify(o), { status: s || 200,
  headers: { "content-type": "application/json", "cache-control": "no-store" } });
const me = (data) => (data && data.email) || "";
const strip = ({ by, ...d }) => d;

export async function onRequestGet({ env, data }) {
  return json({ pdfs: (await listPdfs(env, me(data))).map(strip) });
}

export async function onRequestPost({ request, env, data }) {
  let body;
  try { body = await request.json(); } catch (e) { return json({ error: "expected JSON" }, 400); }
  try {
    // `by` comes from the token, never from the body
    const d = await savePdf(env, Object.assign({}, body || {}, { by: me(data) }));
    return json(strip(d));
  } catch (e) { return json({ error: e.message }, 400); }
}

export async function onRequestDelete({ request, env, data }) {
  const id = new URL(request.url).searchParams.get("id") || "";
  try {
    return (await deletePdf(env, id, me(data))) ? json({ deleted: id }) : json({ error: "no such PDF" }, 404);
  } catch (e) { return json({ error: e.message }, 403); }
}
