// RFC 8414 metadata for the /mcp connector's authorization server.
// Must bypass Cloudflare Access (see functions/_lib/oauth.js).
import { authServerMetadata, jsonResponse, originOf } from "../_lib/oauth.js";

export async function onRequestGet({ request }) {
  return jsonResponse(authServerMetadata(originOf(request)));
}
