---
description: Run the research council - four independent subagents argue a question from the archive, then a moderator rules
argument-hint: "[thread:TAB_ID] <question>"
---

Run the research council on this question:

$ARGUMENTS

If the arguments start with `[thread:SOMETHING]`, that is the site conversation id: remove it from the question and keep it as THREAD_ID. Otherwise THREAD_ID is empty. REQUEST_ID is empty unless /council-queue gave you one.

Follow these steps exactly. You orchestrate; you do not answer the question yourself.

1. **Check the connector.** Make sure the Quant Digest tools are available (`search_papers` and `save_council`; full names start with `mcp__`). If they are not, stop and tell the user: "Sign in to the quant-digest connector first: run /mcp, choose quant-digest, Authenticate, and log in with your usual Cloudflare Access sign-in. Then rerun /council." Do not run the council without it.

2. **Round 1: independent answers, in parallel.** In ONE message, launch four Agent calls together, with `subagent_type` set to `lead-researcher`, `economist`, `statistician` and `trader`. Give each ONLY the question, word for word, and this line: "Answer from the archive as your role. You have not seen any other member's view." Nothing else: no hints, no other member's output, no view of your own.

3. **Round 2: rebuttals, in parallel.** When all four have answered, launch the same four subagents again, together in ONE message. Give each: the question, ITS OWN round-1 answer, and the other three members' round-1 answers, each labelled with its role. Ask for a rebuttal of at most 250 words: where the others are wrong or missing evidence, with citations, and whether its own position changes.

4. **Verdict.** Launch the `moderator` subagent once, with the question and all eight texts (four answers and four rebuttals, labelled by role and round).

5. **Suggest new papers.** Collect the "New papers worth adding" from the moderator (and any members' suggestions it endorsed). If there are any, call `suggest_papers` once with the question and those papers (id `doi:…` or `arxiv:…`, title, year, venue, url, why, source). This only proposes them; the owner adds them on the site.

6. **Save.** Call `save_council` once with:
   - `question`: the question, without the thread tag;
   - `thread_id`: THREAD_ID, if any;
   - `specialists`: four entries `{role, answer, rebuttal}` using the role names Lead Researcher, Economist, Statistician and Trader;
   - `verdict`: the moderator's full output;
   - `cited_uids`: every paper uid cited anywhere in the council;
   - `request_id`: REQUEST_ID, if this council answers a queued question (see /council-queue).
   
   Do not write the council to any file in this repository. The repository is public.

7. **Report.** Show the moderator's verdict in full. Then show each member's position in one or two lines, whether `save_council` succeeded, how many papers were cited (archive and new), and how many were suggested for adding.
