---
description: For an unattended routine - answer the requests queued on the site's Ask tab (councils, analyses, lit reviews, build notes, paper explanations, implementation specs) and CV review tab
---

You are running unattended, on a schedule. Nobody is watching, so never stop to ask a question.

1. **Check the connector.** Make sure the Quant Digest tools are available (`next_council_request`, `save_council`, `search_papers`, `get_paper`, `get_passages`, `related_papers`; full names start with `mcp__`). If they are not, stop and print: "quant-digest connector missing: set QD_ROUTINE_KEY and the setup script in this routine's environment (see the PR that added this file)."

2. **Take requests.** Repeat until the queue is empty, you have handled 8 requests, or you have run 3 councils, whichever comes first. (The site starts this routine when a request is queued, and an hourly schedule catches anything left over, so the queue is often a single request.)
   1. Call `next_council_request`. If `request` is null, stop: the queue is empty.
   2. Let MODE = `request.mode` (treat a missing mode as `council`), THREAD_ID = `request.thread_id`, REQUEST_ID = `request.request_id`.
   3. If MODE is `council`: run the council on `request.question` exactly as `.claude/commands/council.md` says, steps 2 to 6, passing `mode: "council"` and REQUEST_ID to `save_council`.
   4. If MODE is `cvreview`: review the CV exactly as `.claude/commands/cv-review.md` says, with CV_TEXT `request.cv_text`, PERSPECTIVE `request.perspective`, TARGET_ROLE `request.target_role`, THREAD_ID and REQUEST_ID. Do not search the archive or outside for it, and never write or print the CV text.
      If MODE is `cvprep`: write the interview prep exactly as `.claude/commands/cv-prep.md` says, with the same inputs. Search topics and methods, never the person, and never write or print the CV text.
   5. If MODE is `ideas`: run the strategy scout exactly as `.claude/commands/strategy-scout.md` says, with FOCUS `request.question` (empty if it is just "Strategy ideas"), passing REQUEST_ID to `save_council`.
      If MODE is `pdfqa`: answer `request.question` about the saved PDF `request.pdf_id` (titled `request.pdf_name`), as the `pdfqa` entry under **Single-answer requests** says. Never write the paper text to a file or print it.
      Otherwise answer it yourself, in this session, as described under **Single-answer requests** below.
   6. If a step fails, still call `save_council` with `request_id`, `mode`, what you have, and a verdict that begins "INCOMPLETE:" and says what failed, so the request does not sit in the queue for ever.

3. **Finish.** Print one line per request handled: its mode, the question, whether it was saved, and the number of papers cited and suggested (for a `cvreview` or `cvprep`, the mode, whether it was saved and the score if any; nothing from the CV). Do not write anything to the repository: it is public.

## Single-answer requests

Work from the archive with the Quant Digest connector. Search several phrasings (search_papers is keyword search: use the field's own vocabulary and synonyms), widen with `related_papers` from the best hits, and read passages (`get_passages`) from the papers you lean on most. Where the archive does not cover something, say so rather than filling in from memory.

**Always search outside the archive as well** (except for `explain`, `implement` and `pdfqa`, which are about one paper):
- the alphaXiv and Scite tools, if this session has them (names contain `alphaXiv` or `Scite`);
- and in every case the free APIs, with WebFetch or curl:
  - OpenAlex: `https://api.openalex.org/works?search=<terms>&filter=primary_topic.field.id:fields/20&per_page=10` (economics, econometrics and finance);
  - arXiv: `https://export.arxiv.org/api/query?search_query=all:<word>+AND+all:<word>&max_results=10` (q-fin, econ and stat preprints);
  - Crossref: `https://api.crossref.org/works?query.bibliographic=<terms>&filter=has-abstract:true,type:journal-article,type:posted-content&rows=10` (journals and SSRN; no subject filter, so drop what is not finance or economics);
  - Semantic Scholar: `https://api.semanticscholar.org/graph/v1/paper/search?query=<terms>&fieldsOfStudy=Economics,Business&fields=title,year,venue,abstract,externalIds&limit=10` (often answers 429: wait five seconds, try once more, then move on).
- and web search (WebSearch, if this session has it), as you would in an ordinary chat: recent working papers, central-bank and practitioner research. Open the page before citing it. Never cite from a search snippet or from memory.
- Search at least two phrasings outside, and look for work from the last three years in particular. Cite the outside papers that matter in the body of the answer, not only in the list at the end.
- If they all fail (no network), say so in one line of the answer and carry on from the archive.

Label every cited paper `[archive]` or `[new]` (it is `[archive]` only if `get_paper` finds it, by uid `doi:<doi in lower case>` or `arxiv:<id>`), and weigh abstract-only `[new]` papers below archive papers with full text.

**How to write the answer.** The site shows it as a formatted page and lets the owner download it as an HTML file, so write clean Markdown:
- `## ` headings for the main parts (no `# ` title: the question is the title);
- short paragraphs and bullet lists; a table (`| a | b |`) where it helps compare papers, methods or numbers;
- every paper as a link: `[Title](url) (year) [archive]` followed by the uid in backticks. Take the url from `get_paper`, or use `https://doi.org/<doi>` or `https://arxiv.org/abs/<id>`. Never invent a url;
- formulas in plain text or `code`, pseudocode in ``` fenced blocks;
- no raw HTML.
- End with a `## Papers` list of every paper cited, each linked and labelled.
- The site puts an Add button beside every paper labelled `[new]`, and finds its id in that link or uid. So label each one exactly `[new]`, on the same line as its link, and follow it with its `doi:` or `arxiv:` uid in backticks whenever it has one.

The task, by MODE:
- `analyse`: answer the question. Lead with the answer, then the evidence paper by paper, then the caveats and where the papers disagree.
- `litreview`: a literature review of the topic. A ranked list of the most relevant papers grouped by theme, one line each on why it matters (each paper linked as above). Then how the themes connect, where the papers disagree, the gaps the archive does not cover, and which [new] papers fill them.
- `build`: a research note, in Markdown, for building what is described: objective; the papers it rests on; data plan; method and architecture; pseudocode; validation plan; traps and failure modes; open questions.
- `explain`: explain the paper named in the request for a systematic macro / CTA desk. Use `get_paper` and `get_passages` on its uid: what it does, data and method, main results with numbers, how robust they are, and whether and how a macro desk could use it. Then the closest related papers in the archive.
- `pdfqa`: the owner asked about a PDF saved in their library. Read its text with `read_my_pdf` (id `request.pdf_id`; pass `next_offset` back until it is null, so you have read it all). Sections start with `## `. Answer the question **from that text**:
  - lead with the direct answer, then the support: short verbatim quotes with the section each comes from;
  - numbers, settings and formulas exactly as the paper gives them; where the text does not say, write "the paper does not say" and, if useful, what you would assume, marked as yours;
  - if the question needs outside context (related work, whether a result holds up), add it after the answer under `## Related`, from the archive first (`search_papers`, `get_paper`), each paper labelled as above, and keep it apart from what the PDF itself says;
  - the conversation may hold earlier questions about the same paper (same THREAD_ID); answer this one, and do not repeat earlier answers;
  - never write the paper text to a file, a log or the repository, and do not quote more of it than the answer needs.
- `implement`: turn the ONE paper named in the request into a specification someone could code from. Read it deeply with `get_paper` and `get_passages` (method, data, results and appendix sections), and do NOT mix in other papers' settings: a lag or a parameter attributed to the wrong paper is the worst error here. If the archive has no full text for it (`has_fulltext` false), say so at the top and mark every setting you could not confirm. Sections:
  1. **What it does**, in three sentences.
  2. **Data**: universe, instruments, sample period, frequency, sources, filters.
  3. **Notation**: a table of every variable and parameter, its meaning, and the value the paper uses.
  4. **Method, step by step, with timing**: what is known at each date, so there is no look-ahead (signal at t, position at t+1, returns over which window).
  5. **Pseudocode** in a fenced block.
  6. **Settings quoted from the paper**: the key numbers and choices with a short verbatim quote and the section each comes from.
  7. **What the paper leaves unspecified**: never empty; say what you would assume for each.
  8. **Traps**: look-ahead, survivorship, costs, rebalancing, data revisions.
  9. **How to check a replication**: the paper's own numbers (Sharpe, returns, t-stats, table) to match.

Then:
- If you found [new] papers worth adding, call `suggest_papers` once with them (id `doi:…` or `arxiv:…`, title, year, venue, url, why, source). This only proposes them; the owner adds them on the site.
- Call `save_council` once with `question` (the request's question, word for word), `thread_id` THREAD_ID, `mode` MODE, `verdict` your full answer (the Markdown described above), `specialists` an empty list, `cited_uids` every archive uid you cited, and `request_id` REQUEST_ID.
- Do not write the answer to any file in this repository.
