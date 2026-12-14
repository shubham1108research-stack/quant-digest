---
description: For an unattended routine - answer the requests queued on the site's Ask tab (councils, analyses, lit reviews, build notes, paper explanations)
---

You are running unattended, on a schedule. Nobody is watching, so never stop to ask a question.

1. **Check the connector.** Make sure the Quant Digest tools are available (`next_council_request`, `save_council`, `search_papers`, `get_paper`, `get_passages`, `related_papers`; full names start with `mcp__`). If they are not, stop and print: "quant-digest connector missing: set QD_ROUTINE_KEY and the setup script in this routine's environment (see the PR that added this file)."

2. **Take requests.** Repeat until the queue is empty, you have handled 8 requests, or you have run 3 councils, whichever comes first. (The site starts this routine when a request is queued, and an hourly schedule catches anything left over, so the queue is often a single request.)
   1. Call `next_council_request`. If `request` is null, stop: the queue is empty.
   2. Let MODE = `request.mode` (treat a missing mode as `council`), THREAD_ID = `request.thread_id`, REQUEST_ID = `request.request_id`.
   3. If MODE is `council`: run the council on `request.question` exactly as `.claude/commands/council.md` says, steps 2 to 6, passing `mode: "council"` and REQUEST_ID to `save_council`.
   4. Otherwise answer it yourself, in this session, as described under **Single-answer requests** below.
   5. If a step fails, still call `save_council` with `request_id`, `mode`, what you have, and a verdict that begins "INCOMPLETE:" and says what failed, so the request does not sit in the queue for ever.

3. **Finish.** Print one line per request handled: its mode, the question, whether it was saved, and the number of papers cited and suggested. Do not write anything to the repository: it is public.

## Single-answer requests

Work from the archive with the Quant Digest connector. Search several phrasings (search_papers is keyword search: use the field's own vocabulary and synonyms), widen with `related_papers` from the best hits, and read passages (`get_passages`) from the papers you lean on most. Cite every paper by title, year and uid. Where the archive does not cover something, say so rather than filling in from memory. If the alphaXiv or Scite tools are available, also search outside the archive; label every cited paper [archive] or [new] (check with `get_paper`), and weigh abstract-only [new] papers below archive papers with full text.

The task, by MODE:
- `analyse`: answer the question. Lead with the answer, then the evidence paper by paper, then the caveats and where the papers disagree.
- `litreview`: a literature review of the topic. A ranked list of the most relevant papers grouped by theme, one line each on why it matters (title, year, uid). Then how the themes connect, where the papers disagree, and the gaps the archive does not cover.
- `build`: a research note, in Markdown, for building what is described: objective; the papers it rests on; data plan; method and architecture; pseudocode; validation plan; traps and failure modes; open questions.
- `explain`: explain the paper named in the request for a systematic macro / CTA desk. Use `get_paper` and `get_passages` on its uid: what it does, data and method, main results with numbers, how robust they are, and whether and how a macro desk could use it. Then the closest related papers in the archive.

Then:
- If you found [new] papers worth adding, call `suggest_papers` once with them (id `doi:…` or `arxiv:…`, title, year, venue, url, why, source). This only proposes them; the owner adds them on the site.
- Call `save_council` once with `question` (the request's question, word for word), `thread_id` THREAD_ID, `mode` MODE, `verdict` your full answer (plain text or Markdown), `specialists` an empty list, `cited_uids` every archive uid you cited, and `request_id` REQUEST_ID.
- Do not write the answer to any file in this repository.
