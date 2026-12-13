// The consent step for the /mcp connector.
//
// Under /api/ ON PURPOSE: functions/api/_middleware.js has already checked the
// hostname and verified the Cloudflare Access JWT before this runs, so only
// someone who can log in to the portal can approve a connector. context.data
// .email is the VERIFIED identity, never a header.
//
// GET shows what is being approved. POST (same-origin form, carrying the
// Access cookie and a one-time nonce) issues the code and redirects to Claude.
import { CODE_TTL, getJson, hashKey, kv, putJson, randomToken, SCOPE } from "../../_lib/oauth.js";

const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const PARAMS = ["response_type", "client_id", "redirect_uri", "code_challenge",
  "code_challenge_method", "state", "scope", "resource"];

function page(title, body, status) {
  return new Response(`<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(title)}</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:34rem;margin:4rem auto;padding:0 1rem;color:#222}
h1{font-size:1.3rem}code{background:#f3f3f3;padding:0 .25rem}button{font:inherit;padding:.5rem 1.2rem;margin-right:.6rem;cursor:pointer}
.muted{color:#666;font-size:.9rem}</style></head><body>${body}</body></html>`,
  { status: status || 200, headers: {
    "content-type": "text/html; charset=utf-8", "cache-control": "no-store",
    "x-frame-options": "DENY", "content-security-policy": "frame-ancestors 'none'",
    "referrer-policy": "no-referrer" } });
}

async function validate(env, q) {
  if (q.response_type !== "code") return "response_type must be code";
  if (q.code_challenge_method !== "S256" || !/^[A-Za-z0-9_-]{43}$/.test(q.code_challenge || "")) {
    return "a PKCE S256 code_challenge is required";
  }
  const client = q.client_id ? await getJson(env, "mcp:client:" + q.client_id) : null;
  if (!client) return "unknown client_id; add the connector again so it re-registers";
  if ((client.redirect_uris || []).indexOf(q.redirect_uri) < 0) {
    return "redirect_uri is not registered for this client";
  }
  return { client };
}

export async function onRequestGet({ request, env, data }) {
  const u = new URL(request.url), q = {};
  PARAMS.forEach((k) => { q[k] = u.searchParams.get(k) || ""; });
  const v = await validate(env, q);
  if (typeof v === "string") return page("Cannot connect", `<h1>Cannot connect</h1><p>${esc(v)}</p>`, 400);
  if (!data.email) {
    return page("Cannot connect", "<h1>Cannot connect</h1><p>No verified Cloudflare Access "
      + "identity on this request. Set ACCESS_TEAM_DOMAIN on the Pages project.</p>", 403);
  }
  const nonce = randomToken();
  await putJson(env, await hashKey("mcp:nonce:", nonce), { email: data.email, q }, CODE_TTL);
  const hidden = `<input type="hidden" name="nonce" value="${esc(nonce)}">`;
  const host = (() => { try { return new URL(q.redirect_uri).host; } catch (e) { return q.redirect_uri; } })();
  return page("Connect to Quant Digest", `<h1>Connect ${esc(v.client.client_name)}?</h1>
<p>It will be able to <b>search and read</b> the Quant Digest archive: paper metadata,
scores, summaries, abstracts and parsed full-text passages. It cannot change anything.</p>
<p class="muted">Signed in as ${esc(data.email)}. The code goes to <code>${esc(host)}</code>.
Access lasts until you remove the connector (tokens refresh for up to 30 days of inactivity).</p>
<form method="post">${hidden}<button name="decision" value="allow">Allow</button>
<button name="decision" value="deny">Deny</button></form>`);
}

export async function onRequestPost({ request, env, data }) {
  let f;
  try { f = await request.formData(); } catch (e) { return page("Bad request", "<h1>Bad request</h1>", 400); }
  const nonce = String(f.get("nonce") || "");
  const nkey = await hashKey("mcp:nonce:", nonce);
  const saved = nonce ? await getJson(env, nkey) : null;
  if (!saved || !data.email || saved.email !== data.email) {
    return page("Expired", "<h1>This approval expired</h1><p>Start the connection again from Claude.</p>", 400);
  }
  await kv(env).delete(nkey);
  const q = saved.q;
  const v = await validate(env, q);
  if (typeof v === "string") return page("Cannot connect", `<h1>Cannot connect</h1><p>${esc(v)}</p>`, 400);
  const back = new URL(q.redirect_uri);
  if (q.state) back.searchParams.set("state", q.state);
  if (String(f.get("decision")) !== "allow") {
    back.searchParams.set("error", "access_denied");
    return Response.redirect(back.toString(), 302);
  }
  const code = randomToken();
  await putJson(env, await hashKey("mcp:code:", code), {
    client_id: q.client_id, redirect_uri: q.redirect_uri,
    code_challenge: q.code_challenge, email: data.email, scope: SCOPE,
  }, CODE_TTL);
  back.searchParams.set("code", code);
  return Response.redirect(back.toString(), 302);
}
