// The connector hands a scorer the read code beside the abstract, one paper or
// twenty at a time. Run: node tests/test_mcp_papers.mjs
import assert from "node:assert";
import fs from "node:fs";

const src = fs.readFileSync(new URL("../functions/mcp.js", import.meta.url), "utf8");
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b));
const body = cut("async function onePaper", "async function callTool")
  + cut("async function callTool", "const rpc =");
const Q = { q1: { uid: "q1", title: "Queued", abstract: "A".repeat(3000), read_code: "abc123" },
  both: { uid: "both", title: "Both", abstract: "Text", read_code: "def456" } };
const D = { rowOf: new Map([["both", 0], ["old", 1]]) };
const callTool = new Function("loadArchive", "queued", "summaries", "abstractOf", "record",
  body + ";return callTool")(async () => D, async (e, d, u) => Q[u] || null, async () => ({}),
  async () => "", (d, i, x) => ({ uid: ["both", "old"][i], title: "Row", ...x }));

assert.equal((await callTool("get_paper", { uid: "q1" })).read_code, "abc123");
const both = await callTool("get_paper", { uid: "both" });
assert.deepEqual([both.read_code, both.abstract], ["def456", "Text"]);
assert.equal((await callTool("get_paper", { uid: "old" })).read_code, undefined);
await assert.rejects(callTool("get_paper", { uid: "nope" }), /no paper/);
const r = await callTool("get_papers", { uids: ["q1", "both", "nope", "q1"] });
assert.deepEqual(r.papers.map((p) => p.read_code), ["abc123", "def456"]);
assert.equal(r.papers[0].abstract.length, 2500);
assert.deepEqual(r.unknown, ["nope"]);
assert(src.includes('name: "get_papers"'));
console.log("mcp papers: ok");
