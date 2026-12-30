// /mcp -- an MCP server over the archive (Streamable HTTP transport,
// stateless, JSON responses; no server-initiated stream, so GET is 405).
// Read-only over papers and scores. The writes only ADD to the private KV
// store (functions/_lib/council.js): save_council a note, suggest_papers a
// candidate for the owner to review, next_council_request a claim on a queued
// question. my_pdfs / read_my_pdf read the owner's saved PDFs (pdflib.js). None can change a paper, a score or state.db, or add a paper.
//
// Lets the owner's own Claude (claude.ai custom connector, or Claude Code)
// search and read the archive with their plan, so Ask / Council / Build style
// work happens in Claude instead of on a paid API key behind the portal.
//
// AUTH: an OAuth bearer token from functions/oauth/* (see functions/_lib/
// oauth.js for the trust model). This path bypasses Cloudflare Access, so
// nothing here runs for a caller without a valid token.
//
// COST: none. No tool makes a paid call: search is lexical (the caller,
// Claude, supplies the semantics by searching several phrasings), and
// related_papers uses the vectors already stored in vec.bin.
import { checkBearer, jsonResponse, originOf } from "./_lib/oauth.js";
import { abstractOf, loadArchive, passages, queued, record, related, search, summaries } from "./_lib/archive.js";
import { addCandidates, claimNext, recentIdeas, saveCouncil } from "./_lib/council.js";
import { readPdf, searchPdfs } from "./_lib/pdflib.js";

const SUPPORTED = ["2025-06-18", "2025-03-26", "2024-11-05"];

const INSTRUCTIONS = "Quant Digest is a curated archive of ~23,000 quantitative-finance "
  + "and macro papers, each scored for relevance to a systematic macro desk. Use search_papers "
  + "to find candidates, get_paper for the abstract and scores, "
  + "get_passages to quote the parsed full text where has_fulltext is true, and related_papers "
  + "to widen from a paper you trust. Cite papers by title and url. Claims about a method's "
  + "settings or data should come from passages, not from summaries or abstracts. "
  + "search_papers is KEYWORD search (title, abstract, summary and full text), not semantic: "
  + "for any real question run it several times with different phrasings, synonyms and the "
  + "field's own vocabulary (e.g. 'time-series momentum', 'trend following', 'CTA'), then use "
  + "related_papers on the best hits to reach papers that share no words with the query. "
  + "save_council stores a finished /council run (question, each role's answer, the verdict) "
  + "privately so it shows on the site; call it once, at the end of a council. suggest_papers "
  + "proposes papers found OUTSIDE the archive for the owner to review; it never adds them. "
  + "next_council_request hands an unattended routine the next question queued on the site. "
  + "my_pdfs and read_my_pdf reach the PDFs the owner saved on the site (any paper, kept as text): "
  + "when they ask about \"my PDF\" or a paper they uploaded, look there first.";

const RO = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false };

const TOOLS = [
  {
    name: "search_papers",
    title: "Search the archive",
    description: "Keyword search (BM25 over every paper's title, abstract and summary, and over "
      + "parsed full text, fused by reciprocal rank). Not semantic: search several phrasings "
      + "and synonyms. Returns compact records: uid, title, authors, year, venue, url, score, "
      + "summary, has_fulltext.",
    inputSchema: { type: "object", properties: {
      query: { type: "string", description: "Keywords for what you are looking for. Use the terms a paper would use." },
      limit: { type: "integer", minimum: 1, maximum: 25, default: 10 },
      from_year: { type: "integer", description: "Earliest publication year." },
      to_year: { type: "integer", description: "Latest publication year." },
      topic: { type: "string", description: "Substring of topic, sleeve or relevance category, e.g. 'rates', 'fx', 'trend'." },
      min_score: { type: "number", description: "Only papers whose archive score is at least this." },
      fulltext_only: { type: "boolean", description: "Only papers with parsed full text." },
      include_unverified: { type: "boolean", default: false },
    }, required: ["query"], additionalProperties: false },
    annotations: RO,
  },
  {
    name: "get_paper",
    title: "Get one paper",
    description: "Metadata, scores, summary and abstract for one paper by uid. Also answers for "
      + "papers still in the daily scoring queue (queued: true, abstract but no score yet).",
    inputSchema: { type: "object", properties: { uid: { type: "string" } },
      required: ["uid"], additionalProperties: false },
    annotations: RO,
  },
  {
    name: "get_papers",
    title: "Get several papers",
    description: "The abstracts of up to 20 papers in one call, for reading a scoring queue. "
      + "Returns uid, title, venue, date, abstract and read_code (the code a score line for a "
      + "queued paper must carry) for each, and lists the uids it does not know.",
    inputSchema: { type: "object", properties: {
      uids: { type: "array", items: { type: "string" }, minItems: 1, maxItems: 20 },
    }, required: ["uids"], additionalProperties: false },
    annotations: RO,
  },
  {
    name: "get_passages",
    title: "Read full-text passages",
    description: "Parsed full-text passages (section + text) of one paper, where has_fulltext "
      + "is true. With a query, the passages most relevant to it come first.",
    inputSchema: { type: "object", properties: {
      uid: { type: "string" },
      query: { type: "string", description: "Optional: rank passages by these terms." },
      limit: { type: "integer", minimum: 1, maximum: 40, default: 12 },
    }, required: ["uid"], additionalProperties: false },
    annotations: RO,
  },
  {
    name: "related_papers",
    title: "Related papers",
    description: "Nearest neighbours of a paper in the archive's embedding space.",
    inputSchema: { type: "object", properties: {
      uid: { type: "string" },
      limit: { type: "integer", minimum: 1, maximum: 25, default: 10 },
      from_year: { type: "integer" }, to_year: { type: "integer" },
      min_score: { type: "number" },
    }, required: ["uid"], additionalProperties: false },
    annotations: RO,
  },
  {
    name: "save_council",
    title: "Save a council run",
    description: "Store a finished council (the /council command in Claude Code) privately so "
      + "the site's Council tab shows it. Adds a note; never edits papers or scores. Call once "
      + "at the end, with every role's answer and the moderator's verdict.",
    inputSchema: { type: "object", properties: {
      question: { type: "string", description: "The question the council answered." },
      thread_id: { type: "string", description: "The site tab id, if /council was given [thread:ID]." },
      mode: { type: "string", enum: ["council", "analyse", "litreview", "build", "explain", "implement", "cvreview", "cvprep", "pdfqa", "ideas"],
        description: "From next_council_request; council when omitted. Only council needs specialists." },
      score: { type: "integer", minimum: 0, maximum: 100,
        description: "cvreview only: the overall score out of 100 from the review." },
      specialists: { type: "array", minItems: 0, maxItems: 6, items: { type: "object", properties: {
        role: { type: "string" }, answer: { type: "string" }, rebuttal: { type: "string" },
      }, required: ["role", "answer"], additionalProperties: false } },
      verdict: { type: "string", description: "The moderator's verdict, open questions and next steps." },
      cited_uids: { type: "array", maxItems: 150, items: { type: "string" } },
      request_id: { type: "string", description: "From next_council_request, when answering a queued question." },
    }, required: ["question", "verdict"], additionalProperties: false },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
  },
  {
    name: "suggest_papers",
    title: "Suggest papers to add",
    description: "Propose papers found OUTSIDE the archive (OpenAlex, arXiv, Crossref, Semantic Scholar, the web) for the owner "
      + "to review on the site, where an Add button ingests them. Does not add anything. Check each "
      + "with get_paper first; only propose papers the archive does not have. id must be "
      + "doi:<doi> (lower case) or arxiv:<id>.",
    inputSchema: { type: "object", properties: {
      question: { type: "string", description: "What the papers were found for." },
      papers: { type: "array", minItems: 1, maxItems: 40, items: { type: "object", properties: {
        id: { type: "string" }, title: { type: "string" }, year: { type: "string" },
        venue: { type: "string" }, url: { type: "string" },
        why: { type: "string", description: "One line: why it is worth adding." },
        source: { type: "string", description: "Where it was found: openalex, arxiv, crossref, semanticscholar, alphaxiv, scite, web." },
      }, required: ["id", "title"], additionalProperties: false } },
    }, required: ["papers"], additionalProperties: false },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: "next_council_request",
    title: "Next queued council question",
    description: "For an unattended routine: claims the oldest question queued on the site's Council "
      + "tab and returns {request_id, question, thread_id, mode}, or {request: null} when the queue is "
      + "empty. A cvreview or cvprep request also carries cv_text, perspective (own or candidate) and target_role: "
      + "the CV is private, so never write it to a file, a log or a repository, and never look its "
      + "author up. A pdfqa request carries pdf_id and pdf_name, a PDF in the owner's library: read it with "
      + "read_my_pdf and answer from its text, never writing that text to a file, a log or a repository. Answer it as its mode says (see /council-queue), then pass request_id and mode to save_council.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
  },
  {
    name: "recent_ideas",
    title: "Strategy ideas already proposed",
    description: "For the strategy scout (/strategy-scout): the idea names earlier runs saved "
      + "(mode ideas), newest first, so a new run proposes something different.",
    inputSchema: { type: "object", properties: {
      runs: { type: "integer", minimum: 1, maximum: 200, description: "How many past runs; default 60." },
    }, additionalProperties: false },
    annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: "my_pdfs",
    title: "The owner's saved PDFs",
    description: "List the PDFs the owner saved on the site's Ask tab (My PDFs): papers they chose, kept as "
      + "text, in the archive or not. With query, keyword-search their text and return the matching documents "
      + "with passages around the hits. Read one in full with read_my_pdf. The text is private: never write "
      + "it to a file, a log or a repository.",
    inputSchema: { type: "object", properties: {
      query: { type: "string", description: "Words that must all appear; omit to list every saved PDF." },
    }, additionalProperties: false },
    annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: "read_my_pdf",
    title: "Read a saved PDF",
    description: "The text of one saved PDF (id from my_pdfs or a pdfqa request), in parts: sections start "
      + "with '## '. Pass next_offset back as offset until it is null. Answer from this text and quote it; "
      + "never write it to a file, a log or a repository.",
    inputSchema: { type: "object", properties: {
      id: { type: "string" },
      offset: { type: "integer", minimum: 0 },
      limit: { type: "integer", minimum: 1000, maximum: 80000, description: "Characters per part; default 60000." },
    }, required: ["id"], additionalProperties: false },
    annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
];

const clampInt = (v, lo, hi, d) => {
  const n = parseInt(v, 10);
  return isNaN(n) ? d : Math.max(lo, Math.min(hi, n));
};

function filterOf(a) {
  return {
    from_year: a.from_year ? parseInt(a.from_year, 10) : null,
    to_year: a.to_year ? parseInt(a.to_year, 10) : null,
    topic: a.topic ? String(a.topic).slice(0, 60) : "",
    min_score: a.min_score != null && a.min_score !== "" ? Number(a.min_score) : null,
    fulltext_only: !!a.fulltext_only,
    include_unverified: !!a.include_unverified,
  };
}

// A paper waiting for a score can be in the archive already (unscored) as well
// as in the queue; the queue's copy carries the read code.
async function onePaper(env, D, uid) {
  const q = await queued(env, D, uid);
  const i = D.rowOf.get(uid);
  if (i == null) return q;
  const [sums, abs] = await Promise.all([summaries(env, D, [i]), abstractOf(env, D, i)]);
  return record(D, i, Object.assign({ summary: sums[i], abstract: abs || (q && q.abstract) || "" },
    q && q.read_code ? { read_code: q.read_code } : {}));
}

async function callTool(name, a, env, origin) {
  // the write needs no archive, and must not fail because one is mid-deploy
  if (name === "save_council") return saveCouncil(env, a);
  if (name === "suggest_papers") return addCandidates(env, a);
  if (name === "next_council_request") return claimNext(env);
  if (name === "recent_ideas") return recentIdeas(env, a.runs);
  if (name === "my_pdfs") return searchPdfs(env, a.query, 10);
  if (name === "read_my_pdf") return readPdf(env, a.id, a.offset, a.limit);
  const D = await loadArchive(env, origin);
  if (name === "search_papers") {
    const q = String(a.query || "").trim().slice(0, 500);
    if (!q) throw new Error("query is required");
    const r = await search(env, D, q, filterOf(a), clampInt(a.limit, 1, 25, 10));
    return Object.assign({ query: q, count: r.results.length, results: r.results },
      r.note ? { note: r.note } : {});
  }
  if (name === "get_paper") {
    const p = await onePaper(env, D, String(a.uid || ""));
    if (!p) throw new Error(`no paper with uid ${a.uid}`);
    return p;
  }
  if (name === "get_papers") {
    const uids = [...new Set((Array.isArray(a.uids) ? a.uids : []).map(String))].slice(0, 20);
    if (!uids.length) throw new Error("uids is required");
    const got = await Promise.all(uids.map((u) => onePaper(env, D, u)));
    return {
      papers: got.filter(Boolean).map((p) => ({ uid: p.uid, title: p.title, venue: p.venue,
        date: p.date, read_code: p.read_code || "", abstract: String(p.abstract || "").slice(0, 2500) })),
      unknown: uids.filter((u, k) => !got[k]),
    };
  }
  if (name === "get_passages") {
    const uid = String(a.uid || "");
    if (!D.rowOf.has(uid)) throw new Error(`no paper with uid ${uid}`);
    const r = await passages(env, D, uid, String(a.query || ""), clampInt(a.limit, 1, 40, 12));
    if (!r) return { uid, has_fulltext: false, passages: [],
      note: "no parsed full text for this paper; use get_paper for its abstract" };
    return Object.assign({ uid, has_fulltext: true }, r);
  }
  if (name === "related_papers") {
    const uid = String(a.uid || "");
    const r = await related(env, D, uid, filterOf(a), clampInt(a.limit, 1, 25, 10));
    if (!r) throw new Error(`no paper with uid ${uid}`);
    return { uid, results: r };
  }
  throw new Error(`unknown tool: ${name}`);
}

const rpc = (id, result) => ({ jsonrpc: "2.0", id, result });
const rpcErr = (id, code, message) => ({ jsonrpc: "2.0", id: id == null ? null : id, error: { code, message } });

async function handle(msg, env, origin) {
  if (!msg || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") {
    return rpcErr(msg && msg.id, -32600, "invalid request");
  }
  const isNote = msg.id === undefined;
  const p = msg.params || {};
  switch (msg.method) {
    case "initialize": {
      const v = SUPPORTED.indexOf(p.protocolVersion) >= 0 ? p.protocolVersion : SUPPORTED[0];
      return rpc(msg.id, { protocolVersion: v, capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "quant-digest", title: "Quant Digest archive", version: "1.0.0" },
        instructions: INSTRUCTIONS });
    }
    case "ping": return rpc(msg.id, {});
    case "tools/list": return rpc(msg.id, { tools: TOOLS });
    case "tools/call": {
      const tool = TOOLS.find((t) => t.name === p.name);
      if (!tool) return rpcErr(msg.id, -32602, `unknown tool: ${p.name}`);
      try {
        const out = await callTool(p.name, p.arguments || {}, env, origin);
        return rpc(msg.id, { content: [{ type: "text", text: JSON.stringify(out) }],
          structuredContent: out, isError: false });
      } catch (e) {
        // a tool failure is a RESULT the model can read and act on, not a protocol error
        return rpc(msg.id, { content: [{ type: "text", text: String(e.message || e) }], isError: true });
      }
    }
    default:
      if (isNote) return null;            // notifications/initialized and friends
      return rpcErr(msg.id, -32601, `method not found: ${msg.method}`);
  }
}

function unauthorized(origin) {
  return jsonResponse({ error: "invalid_token", error_description: "a valid bearer token is required" },
    401, { "www-authenticate":
      `Bearer resource_metadata="${origin}/.well-known/oauth-protected-resource"` });
}

export async function onRequest({ request, env }) {
  const origin = originOf(request);
  if (request.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: {
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "POST, OPTIONS",
      "access-control-allow-headers": "content-type, authorization, mcp-protocol-version, mcp-session-id",
      "access-control-expose-headers": "www-authenticate" } });
  }
  // Authenticate first, for every method, so an anonymous probe learns nothing
  // beyond where to get a token.
  const grant = await checkBearer(env, request);
  if (!grant) return unauthorized(origin);
  if (request.method !== "POST") {
    return new Response("This server does not open a stream; POST JSON-RPC instead.",
      { status: 405, headers: { allow: "POST, OPTIONS" } });
  }
  let body;
  try { body = await request.json(); } catch (e) {
    return jsonResponse(rpcErr(null, -32700, "parse error"), 400);
  }
  if (Array.isArray(body)) {
    const outs = (await Promise.all(body.map((m) => handle(m, env, origin)))).filter(Boolean);
    return outs.length ? jsonResponse(outs) : new Response(null, { status: 202 });
  }
  const out = await handle(body, env, origin);
  return out ? jsonResponse(out) : new Response(null, { status: 202 });
}
