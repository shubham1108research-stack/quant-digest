# Four ingestion streams — integrated plan and execution flow

> ## Status: tiers A-E harvested, final ingest running
>
> | | session start | now |
> |---|---|---|
> | articles fetched | 12,787 | **22,855** |
> | PDFs | 0 | **3,376** (3.4 GB) |
> | index rows | 13,039 | 28,159 |
> | `fulltext_passages` | 127,100 | 127,100 (untouched) |
>
> * **Tiers A+B**: CFM 0 -> 365 pages + 248 PDFs, Graham 16 -> 77 + 54,
>   Amundi 11 -> 4,490 passages from 502 articles.
> * **Document recovery**: 2,654 PDFs whose urls never said ".pdf".
> * **Tiers C+D+E**: 85 sources discovered in 18 min (parallel), 5,774 of
>   5,996 fetched (96%), plus 234 PDFs from page links.
> * **Browser pass**: 984 of 1,000 recovered from Alpha Architect and CEPR,
>   which 403 every plain request.
> * **Fund paperwork pruned**: 131 docs / 16,950 passages.
>
> ### Tooling gaps this run exposed
>
> 1. **`--sources` and `--tiers` scope DISCOVERY, not the fetch.** `--fetch`
>    loads the whole index, so a browser pass meant for two blocked sites took
>    2,953 rows instead of 1,000 and spent its time re-testing pages already
>    known to be thin. Added `--only-sources`.
> 2. **`--browser` could not take pending rows.** A site that 403s every plain
>    request had to fail once just to qualify for the retry -- 1,000 rows x 2 s
>    of nothing. Added `--include-pending`.
> 3. **Discovery lost work on a timeout**, writing the index only at the end.
>    Now checkpoints every 5 sources.
> 4. **Two writers, one index.** `--fetch` and `--discover` both rewrite the
>    whole file, so running them together loses one side's work silently. A
>    side index plus `tools/merge_index.py` lets them overlap: C/D/E discovery
>    ran entirely inside the document fetch's 110 minutes.
> 5. **`SKIP_URL` missed compound listing segments** like Quantpedia's
>    `/strategy-tags/`; 277 tag pages had been queued as articles.

### The chunker was never tested until now -- it holds up

`text_stage._chunk` slices 220 words with no overlap and no regard for sentence
boundaries. It looked naive and had carried the whole corpus untested, so it
was benchmarked against LlamaIndex's node parsers on identical GROBID text,
identical documents and identical embeddings -- only the chunking differed.

| chunker | chunks | all 30 r@1 | formula 19 | text 11 |
|---|---|---|---|---|
| **ours, 220 words** | 4,736 | **80%** | **74%** | **91%** |
| li SentenceSplitter | 2,090 | 73% | 74% | 73% |
| li TokenTextSplitter (256 tok) | 6,792 | 70% | 63% | 82% |

TokenTextSplitter is the fair comparison -- 256 tokens against our ~290 -- and
it lost by 10 points overall. (The SentenceSplitter run was misconfigured on our
side: LlamaIndex measures chunk_size in TOKENS, not characters, so asking for
900 produced chunks three times ours. That row measures the mistake, not the
splitter.)

Recall@5 was 100% for all three, so the difference is only which chunk ranks
first. 220 words turns out to be well matched to BGE's 512-token window: large
enough to hold a complete argument, small enough not to dilute it. The overlap
and sentence-boundary logic that was expected to help did not.

**LlamaIndex is not adopted.** Its chunking is measurably worse here, its PDF
readers are pypdf-based and well below GROBID, and its embeddings/vector store/
retrieval duplicate what the repo already has. LlamaParse -- the one component
that might genuinely beat GROBID -- is a paid cloud service and was NOT tested;
no claim is made about it either way.

---

### A PDF does not have to say ".pdf"

The single largest miss of the project, found only because the user insisted
Amundi had PDF links after three of my checks said it did not.

`pdf_links_in()` required a literal `.pdf` in the url. Amundi publishes every
working paper through a Nuxeo document store:

    /files/nuxeo/dl/a79a511d-a2b3-4fd8-9d8c-c0965f6225a5?inline=
    -> 1.8 MB, application/pdf, %PDF- magic, real filename in Content-Disposition

Nothing in that url says pdf. Every check I ran to "confirm" the firm had none
-- the sitemap, its nested duplicate, the JS-rendered DOM, other Amundi hosts --
searched for the same string, so each confirmation reinforced the same blind
spot. Any DAM-backed CMS (Nuxeo, Drupal media, SharePoint) behaves this way.

Scanning the saved html found **19,737 missed documents, 92% verified as real
PDFs** by content-type and magic bytes. No re-fetching was needed: the links
survived extraction, present in 189 of 190 Amundi files checked.

Two related fixes fell out of it:

* **Same ORGANISATION, not same host.** Winton serves all 14 of its PDFs from
  `cdn.winton.com` while the site is `winton.com`; exact-host matching would
  have rejected every one as third-party. They survived only because that firm
  also lists them in its sitemap. `same_org()` compares registrable domains, so
  a firm's CDN counts and `papers.ssrn.com` linked from a blog still does not.
* **A url is not evidence.** `looks_like_pdf()` trusted a `.pdf` extension.
  Acadian's dead media links return a 280 KB HTML error page from a url ending
  `.pdf`, which would have been written to disk as a PDF and handed to GROBID.
  It now requires `%PDF-` magic or a pdf content-type.

**Scoped to option 3**: official-sector sources are excluded (BIS and ECB alone
were 15,000 of the 19,737, are working papers of exactly the kind stream 1
collects from the citation graph, and belong there); sources cut from the list
stay cut, so Northern Trust and PIMCO are not silently reinstated. That leaves
**3,524 documents**: GMO 1,856, Amundi 724, AQR 395, Acadian 165, and a tail.

---

## OPEN: stream 1 may be scoped to half its papers

`core_author_papers.csv` holds **10,355 rows**; stream 1 processes the **5,051**
flagged `downloadable=1`. The excluded **5,304** are `oa_status=closed` with no
`pdf_url`, though 5,212 carry a DOI.

**That flag is OpenAlex's judgement, not ground truth, and this run already
contradicts it.** Batch 1's web-search rung recovered **65 of 65** papers that
every cheaper route had missed -- 16.5% of the batch. And the excluded titles
include things like "Continuous Auctions and Insider Trading" (Kyle 1985),
where legitimate free copies sit on university and author pages.

The routes that would find them are the ones the pipeline already uses:
working-paper versions on NBER or SSRN, author postings, institutional
repositories. Nothing here involves circumventing a paywall.

**TEST BEFORE DECIDING**: run 100 of the 5,304 through the ordinary pipeline
(~25 min) and measure the hit rate. At 30-40% recovery, widening stream 1 adds
roughly 1,500-2,000 papers and justifies ~8 further batches. At 5%, the
exclusion was right and the question is closed cheaply. Do NOT widen the scope
on the strength of the argument alone -- three timing estimates this session
were wrong because a convenient sample was generalised to the real population.

Deferred by the user until the current 8 batches finish.

---

## Measured findings, tier A+B run (2026-09-01)

### PDF backends — same 25 practitioner PDFs

| backend | sec/pdf | words | vs GROBID | cost |
|---|---|---|---|---|
| **pdftext** | **0.66** | 110,389 | 1.25x | none |
| grobid | ~2.50 | 88,350 | 1.00x | 3 GB JVM + WSL |
| pymupdf | 5.64 | 107,262 | 1.21x | none |
| pymupdf4llm | 16.28 | 102,493 | 1.16x | **OCRs unprompted** |
| marker | 72-81 | 23,775 | 0.27x | ML models (n=1, SpawnError) |

`pdftext` is Marker's text backend. Full Marker adds layout and table models on
top; that is where its 72 s goes, and it is why an earlier "~15 min/paper"
figure for Marker was not a figure for its text path. `pymupdf4llm` calls
RapidOCR on text-native PDFs without being asked — a correctness risk, not just
a speed one, since OCR output is worse than the embedded text it replaces.

GROBID's 20% fewer words are references, author blocks and the arXiv stamp,
which it drops deliberately. That is right for retrieval — a bibliography
matches on author names without containing an argument — so the extra text the
others recover is not a gain.

**Decision: pdftext for stream 3, GROBID kept for streams 1-2** where 91% real
section names earn their cost on academic papers.

### Fund paperwork was polluting the corpus

Following a firm's PDF links takes everything it publishes, and for an ETF
issuer most of that is regulatory. Simplify alone contributed 15,938 of the
first 24,862 PDF passages, essentially none of it research. This matters more
than tidiness: a prospectus is dense in macro vocabulary, so it retrieves well
and reads like a research answer until the source is checked.

Regex and embeddings were both measured on 432 labelled documents. Embeddings
ranked better (doc-AUC 0.973 vs 0.956) but caught fewer at the usable operating
point (82.0% vs 88.7%), because their advantage sits mid-distribution rather
than in the decisive tail. `scripts/fund_filter.py` therefore uses the regex,
scored per DOCUMENT: 86% of fund docs caught, 1.0% of research lost.

### Discovery was sequential

30 sources took 100 minutes of near-pure waiting. Sources are separate hosts and
`polite()` already gates per host, so running them concurrently shortens nothing
for any single host. Measured after: **16 sources in 4.3 min**, identical counts.

### Amundi: a sitemap that lies about itself

`research-center.amundi.com` declares `<sitemapindex>` and then lists 1,125
article urls, only one of which ends `.xml`, each with hostname `http://default/`
— a Drupal base-url never configured. Believing the label meant treating every
article as a child sitemap and recording the source as having no sitemap at all.
Now: trust what the entries are, not what the document calls itself, and rebase
a dotless hostname onto the site actually asked. **10 -> 1,106 urls.**

### The ingest crash

6 workers died silently (exit 4, no traceback despite captured stderr) at the
HTML->PDF boundary, on a box with 0.46 GB free and GROBID holding 3.34 GB.
3 workers survived the identical 727 files. The checkpoint design saved it: 9,191
passages were already committed and the resume read exactly the remaining 727.
Moving stream 3 to pdftext removes this failure class entirely.

---

## Context

Four streams feed one searchable corpus, kept separate because provenance decides how
much a result should be trusted and cannot be recovered once merged. A paper from the
citation graph was chosen because independent routes agreed on it; a blog post was
chosen because someone published it. Queryable together, never separable again.

Stream 3 is where the work is. Two faults in `harvest_practitioners.py` have been
quietly costing most of the practitioner corpus:

**The feed short-circuits the sitemap.** `discover()` line 326 reads `if not got:` —
the sitemap is consulted *only* when the feed returned nothing. Graham Capital's feed
answered with 16 blog posts, so its sitemap (66 research pages) was never opened.
Same everywhere a small feed exists: Amundi 10 of 1,107, Newfound 122 of 3,361,
VoxEU 10 of 53, Bank Underground 10 of 34.

**PDFs are silently destroyed.** There is no binary path in the file — `save()`
(377-383) only does `write_text`. A PDF url is fetched, decoded as text via `r.text`,
scored ~0 characters by `best_content()`, and marked `"thin"`. It is then re-queued
for the browser pass, renders in Chrome's PDF viewer, scrapes ~0 again, and stays
`"thin"` forever — no file, no error, no warning. Graham's 34 research PDFs (The Speed
of Trend, Machine Learning, Tail Risk Hedging, Bounding Beta, the 2013 Systematic
Global Macro white paper) are all in this state.

Also: four sources sit at exactly 390 rows (an old feed cap, since raised but never
re-discovered) and BIS at exactly 4,000 (`from_sitemap(base, cap=4000)`, still live).

---

## The four streams

| Stream | What | Status |
|---|---|---|
| **1** | Papers you supplied — citation graph | Works. ~600 of 5,051 done |
| **2** | Papers found by search | 9 SSRN/arXiv queued, not run |
| **3** | Practitioner sites — HTML **and** PDF | **The work below** |
| **4** | Weekly top-up | Deferred |

**One boundary change.** `data/site_pdfs.csv` (34 Graham + 1 Aspect PDFs) was going to
be a stream-2 input. It moves to stream 3 and the file is retired: those PDFs are the
firm's own publications, found on the firm's own sitemap — identical provenance to the
firm's blog posts. Leaving them in stream 2 would fetch them twice and file them in
two parquets. Stream 2 is now only what a search engine ranked, which is the
distinction that justifies it existing.

---

## Stream 3 — the curated list (107 sources, tiers A–F)

Rebuild `data/practitioner_sources.csv` with a `tier` column. A **cut**, not an
append — the generic asset managers go.

- **A — Systematic macro / CTA managers (16)**: Graham · CFM · Winton · Aspect ·
  Campbell · Quantica · Man/AHL · Welton · Bridgewater · Efficient Capital · Gresham ·
  RJO · Quant Insight · Return Stacked · Simplify · Unigestion
- **B — Macro research houses (13)**: Macrosynergy · Exante Data · Variant Perception ·
  The Macro Compass · Fathom · BCA Research · Capital Economics · Macro Hive ·
  Turnleaf · RenMac · Macro Tides · Oxford Economics · Global Macro Database
- **C — Practitioner blogs & newsletters (61)**: Rob Carver (qoppac) · Rzepczynski ·
  Ramblings of a Systematic Trader · Macro Ops · Robot Wealth · Quantitativo ·
  Newfound · Meb Faber · Two Centuries · Elm Wealth · Top Traders Unplugged ·
  TurtleTrader · **+ 49 Substacks**
- **D — Quant / factor houses (10)**: AQR · GMO · Acadian · Verdad · Research
  Affiliates · Robeco · OSAM · Alpha Architect · Finominal · Quantpedia
- **E — Official sector (7)**: BIS · NY Fed · ECB · Bank of England · FEDS Notes ·
  IMF · VoxEU
- **F — Discovery only, never ingested (6)**: IASG · HFR · Savvy Investor · Alpha
  Maven · With Intelligence · aiSource

**Dropped (24)**: State Street (both), PIMCO, Northern Trust, BlackRock, Goldman Sachs
AM, Schroders, Loomis Sayles, AllianceBernstein, WisdomTree, Aberdeen, IFM, Vontobel,
Nordea, Janus Henderson, Franklin Templeton, Coalition Greenwich, Quantilia;
PM-Research, Hedge Fund Journal, HedgeNordic, Risk.net, P&I, Advisor Perspectives,
EQDerivatives.

Six Substacks dropped as retail equity (How They Make Money, Maverick Equity Research,
SpearPoint Equity Alpha, The Factor Edge, Factor Investor Report, SetupAlpha). Six
more are unjudgeable from their names — The Hermit, Mary Mount Research, Stoic's,
Pareto Trading Pit, Trading Research Hub, Citrini — **decide after their first fetch**,
not by guessing. Each yields ~20 posts, so it is cheap to revisit.

PIMCO (727) and Northern Trust (1,048) are already harvested; dropping them means stop
adding, not delete. PM-Research goes because its journals already arrive via stream 1
(7,757 rows of `core_master`).

The cut is also what solves volume: State Street was 8,835 urls and PIMCO 4,947 —
about 15,000 of the ~20,000-page bulk.

---

## Stream 3 — the code changes

All in `ssrn-pdf-downloader-main/scripts/harvest_practitioners.py` unless noted.

**Discovery** — `discover()` ~318-346: delete the `if not got:` guard; always call
`from_sitemap()`; union by url with the feed; `how = "feed+sitemap"`. Keep the existing
`from_listing()` merge.

**`from_sitemap()` 269-304** — three repairs:
- **Read robots.txt `Sitemap:` directives.** Today it only guesses three hardcoded
  `MAPS` paths. Reuse `robots_for(base)` at `tools/sitemap_harvest.py:118`, which
  parses them *through* its retrying `fetch()` — deliberately, because
  `RobotFileParser.read()` turns a transient WAF 403 into a blanket disallow. Returns
  `(RobotFileParser, disallow_lines, declared_sitemaps)`.
- **Handle gzip.** Neither this nor `sitemap_harvest.py` does; `.xml.gz` currently
  decodes to garbage and yields zero urls. Sniff `\x1f\x8b`, `gzip.decompress`.
- **Raise `cap=4000`** to 25,000; the per-source limit does the real bounding.
- Add `polite()` (81-88, one request per host per 2.0s) — `from_sitemap` has none today.

**Bounding**: research-path filter **plus a per-source cap of 500**. Implement the
filter as *word-anywhere-in-path*, never whole-segment — the strict version is exactly
what skipped `/resource-center/research-papers/` and reported Graham as zero. Two
mandatory carve-outs:
- **PDFs bypass the path filter** — Graham's live at `/wp-content/uploads/...`, no
  research word in the path.
- **PDFs bypass `SKIP_URL`** — that regex (55-59) drops any url containing
  `wp-content`, so alone it would delete all 34 Graham PDFs. `.pdf` is not in its
  extension blacklist, so they survive today only by accident. Make it deliberate.

**Fetch PDFs** — detect in `fetch_plain_articles` at 409-418, between `get()` and
`best_content(r.text)`: content-type contains `pdf`, or url ends `.pdf`. `get()`
already buffers the body, so `r.content` is in hand with no second request. Add a
binary sibling to `save()`:

```
save_pdf(art, content, pdf_dir) -> docs/practitioner_pdf/<safe_name(uid)>.pdf
    art["status"] = "ok_pdf";  art["file"] = str(dest)
```

`"ok_pdf"` must be distinct so the `--browser` retry pass (532-536, which selects
`thin|error|http_*`) does not re-queue a PDF that already succeeded. Title from
`identity.pdf_title(path)` (`scripts/identity.py:131`) — a sitemap gives no title.

**Extraction** — extend `ingest_articles.py` with `--pdf-dir docs/practitioner_pdf`.
HTML → `article_stage.article_text()` unchanged. PDF → `grobid_stage.extract_full()`
when GROBID is up, else `text_stage.extract(...)` — the same functions stream 1 uses,
so section structure and `has_formula` come free. Both land in
**`export/catalog/article_passages.parquet`** with a new `kind` column
(`html` | `pdf`); existing rows backfill to `html`, and `append_article_passages`
already tolerates a missing key via `r.get(c)`.

**One command** — new `scripts/run_practitioners.py`, modelled on `run_two_phase.py`,
which is already the correct isolation pattern (it passes all nine path flags; passing
only `--manifest` and `--out-dir` does **not** isolate a run — the four parquet
catalogs keep their `export/catalog/` defaults):

```
python scripts/run_practitioners.py --tiers A,B --limit-per-source 500
```
discover → fetch HTML+PDF (browsers up, GROBID down) → `wsl --shutdown`, GROBID up →
ingest both dirs. Split for the reason `run_two_phase.py` documents: GROBID holds
~4.5 GB and idles during download (measured 5.4 → 3.9 min on 20 papers).

---

## The flow

Run in this order. Each step gates the next.

**0. Back up** `export/practitioner_articles.json` and `data/practitioner_sources.csv`.

**1. Code the stream-3 changes**, then **test on Graham alone** — one source, temp
index, temp out-dir. Expect **16 → ~66 pages and 0 → 34 PDFs**. This single test
proves both fixes. *Gate: if Graham does not produce 34 PDFs, stop and fix.*

**2. Rebuild the source list** to the 107 with tiers.

**3. Harvest tiers A + B** (29 sources — the core systematic macro names). Small,
fast, highest value. Ingest. *Gate: spot-check that CFM, Bridgewater and Macro Hive
produced real article text, not nav.*

**4. Harvest tiers C, D, E** (78 sources). The bulk. Ingest.
Then judge the six unjudged Substacks from their actual content and prune.

**5. Crawl tier F once** for discovery only — pull CTA names out of IASG and Savvy
Investor, add anything new to tier A, re-run step 3 for just those. Nothing from F
enters the corpus.

**6. Stream 2** — `run_two_phase.py data/macro_papers.csv --out export/found_papers`.
9 papers, minutes. Isolated parquet.

**7. Stream 1 at scale** — the long pole, ~4,000 papers and ~31 hours. Run last, in
chunks, because it needs GROBID and visible Chrome for hours. Writes
`fulltext_passages.parquet`, untouched by streams 2 and 3.

**8. Stream 4** — weekly top-up. Design after 1–7 are proven; every stage is already
incremental (papers skip on manifest `ok`, articles on index `ok`, `ingest_articles`
skips on size-matched state, and every `append_*` merges by uid).

**Serialise 3 and 7.** They write different parquets so the files do not collide, but
both want GROBID and RAM. Do not overlap them. Never run two writers against one
parquet — `append_*` reads and rewrites the whole file.

**Run everything from the repo root.** Defaults resolve against CWD, not the script
directory; running from `ssrn-pdf-downloader-main/` created a stray `docs/practitioner`
earlier in this session.

---

## Files

| File | Change |
|---|---|
| `data/practitioner_sources.csv` | rebuild with `tier`; 107 sources; drop 24 |
| `scripts/harvest_practitioners.py` | discover union; sitemap robots + gzip + cap + polite; PDF detect + `save_pdf` + `ok_pdf`; path filter with PDF carve-outs |
| `scripts/ingest_articles.py` | `--pdf-dir`; `kind` column; PDF via grobid/text_stage |
| `scripts/run_practitioners.py` | **new** — the one command |
| `tools/sitemap_harvest.py` | reuse `robots_for`; add gzip |
| `data/site_pdfs.csv` | retire — folded into stream 3 |
| `INGESTION_PLAN.md` | **new** — this plan, saved into the repo on approval |

Unchanged: `fetch_papers.py`, `run_two_phase.py`, `grobid_stage.py`, `text_stage.py`,
`article_stage.py`.

---

## Verification

1. **Graham first, isolated** — ~66 urls and 34 PDFs. The gate for everything else.
2. **PDFs are really PDFs** — magic-byte check on `docs/practitioner_pdf/*.pdf`; no
   Graham row left `thin`.
3. **The index survives** — `export/practitioner_articles.json` still holds its 13,039
   rows plus new ones. `discover()` seeds from the existing index and merges, but back
   it up and re-count anyway.
4. **Streams stay separate** — `fulltext_passages.parquet` still reads **127,100** rows
   after streams 2 and 3.
5. **Both kinds queryable** — group `article_passages.parquet` by `kind`; html ≈ 105k
   plus new, pdf > 0; a Graham PDF passage carries real GROBID section names.
6. **Stale caps cleared** — the four sources at exactly 390 and BIS at exactly 4,000
   move off those round numbers.

## Known risks

- **The research-path filter can still hide a section.** That is how Graham was missed
  the first time. The PDF carve-outs cover the known case; if a firm returns
  suspiciously thin, read its sitemap by hand before believing the number.
- **Re-fetch.** `todo` is built from `status == "pending"` and 12,787 rows are already
  `ok`, so nothing existing is re-downloaded — provided the index is never regenerated
  from scratch.
- **Stream 1 is 31 hours** of visible Chrome. It cannot run unattended in CI and should
  be chunked.
