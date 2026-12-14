// Routine keys: a long-lived bearer token for the /mcp connector, for an
// UNATTENDED Claude Code routine that cannot do the interactive OAuth sign-in.
// Behind Access (it is under /api/), so only the owner can mint or revoke one.
//
// A key is an ordinary connector grant (same "mcp:at:" record as an OAuth
// access token, so checkBearer accepts it unchanged) with a 90-day life. Only
// its SHA-256 is stored; the key itself is shown once, at creation, and goes
// into the routine environment's settings -- never into the repository.
//   POST   /api/routine-key {label}  -> { key, id, exp }   (shown once)
//   GET    /api/routine-key          -> [{ id, label, created, exp }]
//   DELETE /api/routine-key?id=<id>  -> revoke
import { hashKey, randomToken, SCOPE } from "../_lib/oauth.js";

const LIFE = 90 * 24 * 60 * 60;
const IDX = "routine:keys";
const json = (o, s) => new Response(JSON.stringify(o), { status: s || 200,
  headers: { "content-type": "application/json", "cache-control": "no-store" } });

async function readIdx(env) {
  try { return JSON.parse((await env.SAVED_PAPERS.get(IDX)) || "[]"); } catch (e) { return []; }
}

export async function onRequestGet({ env }) {
  const now = Math.floor(Date.now() / 1000);
  return json((await readIdx(env)).filter((k) => k.exp > now)
    .map(({ id, label, created, exp }) => ({ id, label, created, exp })));
}

export async function onRequestPost({ request, env, data }) {
  let body = {};
  try { body = await request.json(); } catch (e) { /* label is optional */ }
  const label = String(body.label || "council routine").slice(0, 60);
  const idx = await readIdx(env);
  const now = Math.floor(Date.now() / 1000);
  const live = idx.filter((k) => k.exp > now);
  if (live.length >= 5) return json({ error: "5 routine keys already exist; revoke one first" }, 400);
  const key = "qdr_" + randomToken();
  const kvKey = await hashKey("mcp:at:", key);
  const exp = now + LIFE;
  await env.SAVED_PAPERS.put(kvKey, JSON.stringify({ client_id: "routine", routine: true,
    email: (data && data.email) || "", scope: SCOPE, exp }), { expirationTtl: LIFE });
  const id = kvKey.slice(-10);
  live.push({ id, kvKey, label, created: new Date().toISOString(), exp });
  await env.SAVED_PAPERS.put(IDX, JSON.stringify(live));
  return json({ key, id, exp, note: "Shown once. Put it in the routine environment as QD_ROUTINE_KEY." });
}

export async function onRequestDelete({ request, env }) {
  const id = new URL(request.url).searchParams.get("id") || "";
  const idx = await readIdx(env);
  const k = idx.find((x) => x.id === id);
  if (!k) return json({ error: "no such key" }, 404);
  await env.SAVED_PAPERS.delete(k.kvKey);
  await env.SAVED_PAPERS.put(IDX, JSON.stringify(idx.filter((x) => x.id !== id)));
  return json({ revoked: id });
}
