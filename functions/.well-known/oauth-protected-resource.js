// RFC 9728 metadata for /mcp: tells an MCP client where to get a token.
// Must bypass Cloudflare Access (see functions/_lib/oauth.js).
import { jsonResponse, originOf, resourceMetadata } from "../_lib/oauth.js";

export async function onRequestGet({ request }) {
  return jsonResponse(resourceMetadata(originOf(request)));
}
