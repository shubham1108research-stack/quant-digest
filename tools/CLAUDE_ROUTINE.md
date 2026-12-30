# Daily Claude scoring routine

Papers are scored by a scheduled Claude routine on the owner's plan, not by a
paid API inside GitHub Actions. The loop:

| Step | Where | Needs |
|---|---|---|
| Collect papers, publish the queue | `digest.yml` (GitHub, daily, before ~07:00 UTC) | nothing new |
| Score the queue | Claude routine (this document), daily 07:30 UTC | push access to this repo |
| Validate, import, email, redeploy | `claude-import.yml` (GitHub, on push) | existing R2, Cloudflare and Gmail secrets |

The email goes out with the scores, not with the collection, so every paper in
it has been read. If no scores arrive all day, the late import run mails a short
note saying how many papers are waiting.

API scoring in the digest is **off** unless the repo variable
`DIGEST_LLM_SCORING` is `on`.

## Rules the routine must keep

- It reads `queue/pending.json` on branch **`claude-queue`**, and writes only to
  branch **`claude-scores`**, only under `claude_scores/`.
- It never needs or asks for R2, OpenAI, Cloudflare or any other key, and never
  touches `state.db`, `master` or any other branch.
- It never commits abstracts or full text (the repo is public). Only its own
  scores and one-line summaries are committed, as for the first 10,890.

## Setting it up

1. Merge the PR that adds this file, so `tools/claude_queue.py` and
   `claude-import.yml` exist on `master`.
2. Wait for one digest run, or dispatch **Research Digest** by hand, so the
   `claude-queue` branch exists.
3. Create the routine at claude.ai/code. Point it at this repository, run it
   daily at 07:30 UTC, and paste the prompt below. Optionally attach the Quant
   Digest connector (`/mcp`, from the connector PR) so it can read abstracts.
4. The routine's GitHub access must be allowed to **push** to this repository.
   If it cannot push, it says so in its run log.

## Routine prompt

```
You are scoring new papers for the Quant Digest archive in this repository.

1. Set up:
   git fetch origin claude-queue claude-scores master
   Read queue/pending.json from origin/claude-queue (git show origin/claude-queue:queue/pending.json).
   Check out claude-scores: if origin/claude-scores exists, branch from it; otherwise create
   it from origin/master. Its own tools/ is an old copy, so never run that one. Get master's:
   git worktree add --detach /tmp/qd-master origin/master
   Stay on claude-scores for everything else, and run the tools as written below.

2. Drop every queue item whose uid already appears in any claude_scores/*.json on this branch
   (grep the uids). Take at most 400 of the rest, in queue order (newest first).
   If you cannot finish them all, still do steps 6 and 7 for the batches you did finish.
   If none are left, stop and report "nothing to score".

3. Print the rubric with `python /tmp/qd-master/tools/claude_queue.py rubric` and follow it
   exactly. It is the same prompt the API scorer used, and the 10,890 earlier Claude scores followed it too.

4. Open every paper before you score it. The archive already holds nearly every abstract, and
   the shell has no network, so use the quant-digest connector:
   a. get_papers(uids) returns the abstracts of 20 papers a call: 150 papers take 8 calls.
      get_paper(uid) does one. Each paper comes with a "read_code"; step 5 needs it.
      Open the obvious adverts and off-topic papers too. They cost nothing extra in a batch.
   b. If a paper comes back with no abstract, leave it out of your file and count it in
      step 7. Never score from the title alone. Leaving a paper out holds nothing up: the
      others are imported and mailed, and it comes back in a later queue.
   c. The connector can be late: on 2026-12-26 it was refused when the session started and
      worked half a minute later. If its tools are missing or a call fails, wait 60 seconds
      (sleep 60), look the tools up again and retry, up to 10 times. If it still fails, push
      the batches you did read, and stop. Say so in step 7. Nothing is lost: unread papers
      stay in the queue for the next run. Never fall back to scoring from titles.
   d. Open every paper even when most look off-topic, or to finish sooner. A score with no
      read_code is refused, so scoring an unread paper is wasted work.
   Keep abstracts in memory only. Never write them to a file in the repository.

5. Score in batches of 40. For each batch, write one line per paper in this format, where the
   fields are separated by "|" and the summary comes last:
     uid read_code|rel|cat|gen|con|nov|test|ant|sleeves|desk|topic|summary
     - uid read_code: the uid, one space, and the read_code the connector returned with the
       abstract. The import checks it and refuses a paper whose code is missing or wrong.
       Never guess one.
     - rel, gen, con, test and desk are 0-3. desk is desk_fit: fit to a systematic macro / CTA
       desk.
     - cat: c (core_fit), a (adjacent) or o (off_topic).
     - nov: t (theory), m (method), e (empirical) or n (none).
     - ant: k (matches_known), a (ambiguous) or n (no_antecedent).
     - sleeves: up to 3 comma-separated keys from config.SLEEVES, or "other" alone.
     - topic is one code:
       AP  Asset Pricing & Factor Models     PC  Portfolio Construction & Optimization
       MEB Market Efficiency & Behavioral    DER Derivatives & Option Pricing
       VOL Volatility Modeling               FIC Fixed Income & Credit
       MML Market Microstructure & Liquidity FPI Fund Performance & Institutional
       ML  Machine Learning in Finance       FE  Financial Econometrics
       MM  Macro & Monetary                  OTH Other
     - summary: one sentence of at most 30 words, with no "|" in it.
   Save the lines to a temp file OUTSIDE the repo, then run:
     python /tmp/qd-master/tools/claude_queue.py expand /tmp/b.txt claude_scores/q-<YYYY-MM-DD>-<NN>.json
     python /tmp/qd-master/tools/claude_queue.py validate claude_scores/q-<YYYY-MM-DD>-<NN>.json
   Fix and re-run until validate says OK.

6. Commit only the claude_scores/q-*.json files ("Claude scores <date>: N papers") and run
   git push origin HEAD:claude-scores. Never push to any other branch.

7. Report how many papers you scored, how many you left out for want of an abstract, and the
   file names. If the push was refused, say so plainly: it means this routine lacks push
   access to the repository.
```

## Checking it

- **Actions → Import Claude Scores**: one run per push. It shows `[import] ... N written`, then
  dispatches **Semantic Index**, which redeploys the site.
- A paper rated from its title alone is refused ("paper not opened -- refused") and
  goes back in the queue once the archive has its abstract.
- A file that fails validation is left out and turns the run red. The other files still import.
- To score with the API again, set the repo variable `DIGEST_LLM_SCORING=on`.
