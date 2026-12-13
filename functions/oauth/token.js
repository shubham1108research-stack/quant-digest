// Token endpoint for the /mcp connector: authorization_code (with PKCE S256)
// and refresh_token. Refresh tokens rotate: each one works once.
import { b64url, getJson, hashKey, issueTokens, kv, oauthError, sha256, jsonResponse } from "../_lib/oauth.js";

export async function onRequestOptions() {
  return new Response(null, { status: 204, headers: {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "POST, OPTIONS",
    "access-control-allow-headers": "content-type, authorization" } });
}

async function form(request) {
  const ct = request.headers.get("content-type") || "";
  if (ct.indexOf("application/json") >= 0) {
    const j = await request.json();
    return (k) => (j[k] == null ? "" : String(j[k]));
  }
  const f = await request.formData();
  return (k) => String(f.get(k) || "");
}

export async function onRequestPost({ request, env }) {
  let p;
  try { p = await form(request); } catch (e) { return oauthError("invalid_request", "unreadable body"); }
  const grant = p("grant_type");

  if (grant === "authorization_code") {
    const code = p("code");
    if (!code) return oauthError("invalid_request", "code is required");
    const key = await hashKey("mcp:code:", code);
    const c = await getJson(env, key);
    if (!c) return oauthError("invalid_grant", "unknown or expired code");
    await kv(env).delete(key);                         // one use
    if (c.client_id !== p("client_id")) return oauthError("invalid_grant", "client mismatch");
    if (c.redirect_uri !== p("redirect_uri")) return oauthError("invalid_grant", "redirect_uri mismatch");
    const verifier = p("code_verifier");
    if (!/^[A-Za-z0-9._~-]{43,128}$/.test(verifier)) {
      return oauthError("invalid_grant", "code_verifier is missing or malformed");
    }
    if (b64url(await sha256(verifier)) !== c.code_challenge) {
      return oauthError("invalid_grant", "PKCE verification failed");
    }
    return jsonResponse(await issueTokens(env, c));
  }

  if (grant === "refresh_token") {
    const rt = p("refresh_token");
    if (!rt) return oauthError("invalid_request", "refresh_token is required");
    const key = await hashKey("mcp:rt:", rt);
    const g = await getJson(env, key);
    if (!g) return oauthError("invalid_grant", "unknown or expired refresh token");
    const cid = p("client_id");
    if (cid && cid !== g.client_id) return oauthError("invalid_grant", "client mismatch");
    await kv(env).delete(key);                         // rotate
    return jsonResponse(await issueTokens(env, g));
  }

  return oauthError("unsupported_grant_type", "use authorization_code or refresh_token");
}
