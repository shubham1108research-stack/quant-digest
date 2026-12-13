// Dynamic client registration (RFC 7591) for the /mcp connector.
// Public clients only: no client secret is issued, PKCE does that job.
import { CLIENT_TTL, jsonResponse, oauthError, putJson, randomToken, redirectAllowed } from "../_lib/oauth.js";

export async function onRequestOptions() {
  return new Response(null, { status: 204, headers: {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "POST, OPTIONS",
    "access-control-allow-headers": "content-type" } });
}

export async function onRequestPost({ request, env }) {
  let body;
  try { body = await request.json(); } catch (e) {
    return oauthError("invalid_client_metadata", "body must be JSON");
  }
  const uris = Array.isArray(body.redirect_uris) ? body.redirect_uris : [];
  if (!uris.length || uris.length > 10) {
    return oauthError("invalid_redirect_uri", "redirect_uris must list 1-10 URIs");
  }
  const bad = uris.filter((u) => !redirectAllowed(u));
  if (bad.length) {
    return oauthError("invalid_redirect_uri",
      "only Claude's connector callback or a loopback address may be registered");
  }
  const client = {
    client_id: "qd-" + randomToken().slice(0, 24),
    client_name: String(body.client_name || "MCP client").slice(0, 80),
    redirect_uris: uris,
    created: Math.floor(Date.now() / 1000),
  };
  await putJson(env, "mcp:client:" + client.client_id, client, CLIENT_TTL);
  return jsonResponse(Object.assign({}, client, {
    client_id_issued_at: client.created,
    token_endpoint_auth_method: "none",
    grant_types: ["authorization_code", "refresh_token"],
    response_types: ["code"],
  }), 201);
}
