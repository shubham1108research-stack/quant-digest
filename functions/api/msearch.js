// Whole-archive keyword search for the phone site (docs/m/).
//
// The desktop portal searches in the browser over vec.bin + bm25.bin +
// archive.json -- tens of megabytes a phone should not pull. This runs the
// connector's lexical search (functions/_lib/archive.js: BM25 over title +
// abstract + summary and over parsed full text, fused by rank) inside the
// Function instead. No model call, no embedding call: free to run.
//
// Sits under /api/, so _middleware.js has already verified the Access token.
import { loadArchive, search } from "../_lib/archive.js";

export async function onRequestGet({ request, env }) {
  const u = new URL(request.url);
  const q = String(u.searchParams.get("q") || "").trim().slice(0, 200);
  const json = (obj, status) => new Response(JSON.stringify(obj), {
    status: status || 200,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
  if (!q) return json({ error: "q is required" }, 400);
  try {
    const D = await loadArchive(env, `${u.protocol}//${u.host}`);
    const r = await search(env, D, q, {}, 30);
    return json({ query: q, count: r.results.length, results: r.results, note: r.note || "" });
  } catch (e) {
    return json({ error: String((e && e.message) || e) }, 500);
  }
}
