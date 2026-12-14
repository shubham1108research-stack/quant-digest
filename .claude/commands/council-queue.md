---
description: For an unattended routine - answer the questions queued on the site's Council tab with /council
---

You are running unattended, on a schedule. Nobody is watching, so never stop to ask a question.

1. **Check the connector.** Make sure the Quant Digest tools are available (`next_council_request`, `save_council`; full names start with `mcp__`). If they are not, stop and print: "quant-digest connector missing: set QD_ROUTINE_KEY and the setup script in this routine's environment (see the PR that added this file)."

2. **Take up to 2 questions.** Repeat at most twice:
   1. Call `next_council_request`. If `request` is null, stop: the queue is empty.
   2. Run the council on `request.question` exactly as `.claude/commands/council.md` says, steps 2 to 6. Use THREAD_ID = `request.thread_id` and REQUEST_ID = `request.request_id`, and pass that `request_id` to `save_council`.
   3. If a step fails, still call `save_council` with `request_id`, with what you have, and a verdict that begins "INCOMPLETE:" and says what failed, so the question does not sit in the queue for ever.

3. **Finish.** Print one line per question handled: the question, whether it was saved, and the number of papers cited and suggested. Do not write anything to the repository: it is public.
