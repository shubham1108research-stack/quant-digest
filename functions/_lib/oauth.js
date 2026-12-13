// OAuth 2.1 for the /mcp connector -- the smallest server claude.ai's custom
// connectors accept: dynamic client registration, authorization code + PKCE
// (S256 only), refresh tokens, public clients only.
//
// WHERE THE TRUST COMES FROM. The consent page is /api/oauth/authorize, which
// is under /api/ and therefore behind BOTH Cloudflare Access and
// functions/api/_middleware.js's verified-JWT gate. Nobody can approve a
// connector without passing the same login as the portal itself. Everything
// else here (register, token, the metadata documents and /mcp) must be
// reachable by Anthropic's servers, which cannot log in to Access, so those
// paths get an Access BYPASS and authenticate by token instead.
//
// NO SECRET. Codes and tokens are 256-bit random strings, stored only as
// SHA-256 hashes in the existing SAVED_PAPERS KV namespace under "mcp:" keys
// (saved.js uses "saved:", so the two cannot collide). Nothing to create,
// nothing to commit; revoking everything is deleting the mcp:at: and mcp:rt:
// keys.
//
// REDIRECT ALLOWLIST. Registration accepts only Claude's own callbacks and
// loopback (Claude Code). So even a connector registered by someone else can
// only ever deliver a code to Claude -- and still needs the owner's Access
// login to get one.

export const SCOPE = "archive.read";
export const ACCESS_TTL = 60 * 60;              // 1 hour
export const REFRESH_TTL = 30 * 24 * 60 * 60;   // 30 days
export const CODE_TTL = 10 * 60;                // KV's minimum TTL is 60s
export const CLIENT_TTL = 365 * 24 * 60 * 60;

const ALLOWED_REDIRECTS = [
  /^https:\/\/claude\.ai\/api\/mcp\/auth_callback$/,
  /^https:\/\/claude\.com\/api\/mcp\/auth_callback$/,
  /^http:\/\/localhost(:\d+)?\/[^\s]*$/,
  /^http:\/\/127\.0\.0\.1(:\d+)?\/[^\s]*$/,
];
export function redirectAllowed(u) {
  return typeof u === "string" && ALLOWED_REDIRECTS.some((re) => re.test(u));
}

export function originOf(request) {
  const u = new URL(request.url);
  return `${u.protocol}//${u.host}`;
}

export function randomToken() {
  const b = new Uint8Array(32);
  crypto.getRandomValues(b);
  return b64url(b);
}

export function b64url(bytes) {
  let s = "";
  bytes.forEach((x) => { s += String.fromCharCode(x); });
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export async function sha256(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return new Uint8Array(d);
}

export async function hashKey(prefix, token) {
  return prefix + b64url(await sha256(token));
}

export function kv(env) {
  if (!env.SAVED_PAPERS) throw new Error("the SAVED_PAPERS KV binding is missing");
  return env.SAVED_PAPERS;
}

export async function getJson(env, key) {
  const v = await kv(env).get(key);
  if (!v) return null;
  try { return JSON.parse(v); } catch (e) { return null; }
}

export function putJson(env, key, value, ttl) {
  return kv(env).put(key, JSON.stringify(value), { expirationTtl: Math.max(60, ttl) });
}

export function jsonResponse(obj, status, extra) {
  return new Response(JSON.stringify(obj), {
    status: status || 200,
    headers: Object.assign({
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "access-control-allow-origin": "*",
    }, extra || {}),
  });
}

export function oauthError(error, description, status) {
  return jsonResponse({ error, error_description: description }, status || 400);
}

export function authServerMetadata(origin) {
  return {
    issuer: origin,
    authorization_endpoint: `${origin}/api/oauth/authorize`,
    token_endpoint: `${origin}/oauth/token`,
    registration_endpoint: `${origin}/oauth/register`,
    response_types_supported: ["code"],
    grant_types_supported: ["authorization_code", "refresh_token"],
    code_challenge_methods_supported: ["S256"],
    token_endpoint_auth_methods_supported: ["none"],
    scopes_supported: [SCOPE],
  };
}

export function resourceMetadata(origin) {
  return {
    resource: `${origin}/mcp`,
    authorization_servers: [origin],
    bearer_methods_supported: ["header"],
    scopes_supported: [SCOPE],
    resource_name: "Quant Digest archive (read-only)",
  };
}

/** Issue an access + refresh pair for a grant. */
export async function issueTokens(env, grant) {
  const at = randomToken(), rt = randomToken();
  const now = Math.floor(Date.now() / 1000);
  await Promise.all([
    putJson(env, await hashKey("mcp:at:", at),
      { client_id: grant.client_id, email: grant.email, scope: SCOPE, exp: now + ACCESS_TTL },
      ACCESS_TTL),
    putJson(env, await hashKey("mcp:rt:", rt),
      { client_id: grant.client_id, email: grant.email, scope: SCOPE }, REFRESH_TTL),
  ]);
  return { access_token: at, token_type: "Bearer", expires_in: ACCESS_TTL,
           refresh_token: rt, scope: SCOPE };
}

/** The grant behind a bearer token, or null. */
export async function checkBearer(env, request) {
  const h = request.headers.get("authorization") || "";
  const m = /^Bearer\s+([A-Za-z0-9_-]{20,})$/.exec(h.trim());
  if (!m) return null;
  const g = await getJson(env, await hashKey("mcp:at:", m[1]));
  if (!g) return null;
  if (g.exp && Math.floor(Date.now() / 1000) >= g.exp) return null;
  return g;
}
