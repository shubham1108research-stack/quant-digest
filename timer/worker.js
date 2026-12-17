// Starts the daily digest on time. GitHub's own schedule is best-effort: on
// 2026-12-17 the 04:30 UTC run started at 11:08. This Cloudflare Worker asks
// GitHub to start the same workflow instead; GitHub's schedule stays as the
// backup, and main.py collects only once per UTC day, so extra starts are safe.
//
// It has no fetch handler: nothing on the internet can press it.
// Setup: timer/README.md
const URL = "https://api.github.com/repos/shubham1108research-stack/quant-digest/actions/workflows/digest.yml/dispatches";
const TRIES = 4;

export async function start(env, wait = (s) => new Promise((r) => setTimeout(r, s * 1000))) {
  if (!env.GH_TOKEN) throw new Error("GH_TOKEN is not set on this Worker");
  let why = "";
  for (let i = 1; i <= TRIES; i++) {
    let r = null;
    try {
      r = await fetch(URL, {
        method: "POST",
        headers: { authorization: "Bearer " + env.GH_TOKEN,
                   accept: "application/vnd.github+json",
                   "content-type": "application/json",
                   "user-agent": "quant-digest-timer" },
        body: JSON.stringify({ ref: "master" }),
      });
    } catch (e) { why = "could not reach GitHub"; }
    if (r && r.ok) { console.log("digest started, try " + i); return i; }
    if (r) why = "github " + r.status;
    // a wrong token or a missing workflow will not fix itself
    if (r && r.status < 500 && r.status !== 429) break;
    if (i < TRIES) await wait(20 * i);
  }
  // thrown, so Cloudflare lists this run as failed
  throw new Error("digest not started: " + why);
}

export default {
  async scheduled(event, env) { await start(env); },
};
