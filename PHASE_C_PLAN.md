# Phase C — connect the corpus to the product

> ## Status 2026-12-12 — DECIDED C2 · C0 and C1 DONE
>
> **Decision: C2.** Full text is ingested and its passages stay LOCAL. They
> are excluded from `dbsync.ftpush`, so Ask answers at full depth on this
> machine and at abstract depth on the public site. Nothing paywalled leaves
> the machine. C3 (pushing full text to R2) is not being built.
>
> | phase | state |
> |---|---|
> | C0 hygiene | **done** — `*.zip` + both names in `.gitignore`; 0 zips visible to git |
> | C1 selection | **done** — `tools/core_select.py`, `export/core_selected.csv`, 12,537 rows |
> | C2 ingest `state.db` | **built + validated** — `tools/core_ingest.py`; the real write needs R2 credentials, see the runbook |
> | C3 passages, local only | **done** — 9,511 papers / 346,214 passages written; exclusion verified, 0 leaks |
> | C4 rebuild + deploy | **built + measured** — size guard added, bm25 corpus bug fixed; embed/graph/map need an API key |
>
> ### Two corrections to the figures this plan was first written with
>
> **1. "Full text" must mean BODY TEXT, and did not.** Counting every
> parquet gave 63,596 papers and 85.2% roster coverage. Four tables under
> `export/catalog/` are paper-level METADATA, not prose -- `classified`
> (18,644), `relabel_map` (23,887), `practitioner_articles` (13,039),
> `fed_papers` (4,531) -- and `images`/`tables`/`formulas`/`references` are
> passage-shaped with no prose either. Body text alone gives **42,553
> papers / 1,308,022 passages** and **84.0%** roster coverage, and 84.0% is
> what the September run itself reported. The wrong definition was
> self-consistent and looked right, so `core_select.py` names its stores
> explicitly instead of globbing.
>
> **2. The selection is therefore 12,537, not 14,897.** Still far under the
> 20,000 ceiling: ~11.7 MB `archive.json`, ~17 min embed, ~0.08 TFLOP.
>
> ### Verified on the written file
>
> 12,537 rows · 10,998 `has_fulltext` · 9,635 `in_roster`. Ranked by
> PageRank the head is Black-Scholes, Engle's ARCH, Fama 1965, Hansen's GMM,
> Engle-Granger, White -- the canon, not noise. `trend_cta` holds
> Jegadeesh-Titman, *Two Centuries of Trend Following* and *Crisis Alpha*.
>
> ### OPEN: the sleeve mix is coverage-driven and thin where the desk works
>
> Because the selection follows what was acquired, it inherits the
> acquisition's shape -- and that shape is methods-heavy:
>
>     other 6,760 (54%) · equity_xs 1,420 · cross_asset 912
>     microstructure 884 · rates_credit 865 · macro_regime 798
>     vol_options 512 · fx 156 · commodities 111 · carry 61 · trend_cta 58
>
> For a systematic macro desk that is the wrong way round: `macro_regime`
> 798 and `trend_cta` 58 against 6,760 methods papers. The pool is not the
> constraint -- it holds 665 `trend_cta`, 1,938 `carry`, 3,358 `fx`, 7,764
> `commodities` and 42,383 `macro_regime`. Those papers simply have no full
> text yet, because acquisition followed the author roster.
>
> **This is a decision, not a defect, and it is still open**: ingest the
> 12,537 now and accept a methods-heavy archive, or first acquire text for
> the macro/CTA sleeves so the archive matches the desk. Ingesting now does
> not foreclose the second -- `INSERT OR IGNORE` means a later pass adds.


## Context

Phases A/B acquired the corpus. **Nothing has connected it to the digest.**

| | state |
|---|---|
| papers enriched (`core_master.csv`) | **230,901** |
| papers with extracted full text (all stores) | **63,596** |
| recovered passages | **217,165** across 8,697 papers |
| core author papers with full text | **8,207 of 9,635 (85.2%)** |
| **papers the live product can see** | **12,420 items / 2,382 full-text — unchanged since 2026-08-25** |

The corpus lives in parquet under `export/`. Nothing serving-side reads it:
`portal.py`, `prepare_deploy.py` and the Ask API all run off `state.db` plus
`docs/ft/`. So the September acquisition work is real and invisible.

## The selection is already decided — by where the acquisition went

A fresh PageRank-quota selection of 10,000 has **14.7% full text**, because
the acquisition targeted `core_author_papers`, not PageRank-top papers. The
two sets barely overlap. Measured alternatives:

| basis | papers | full text |
|---|---|---|
| PageRank-quota 10k | 10,000 | 1,465 (14.7%) |
| `core_author_papers` | 9,635 | 8,207 (85%) |
| **core authors ∪ all papers with full text** | **14,897** | **13,469 (90%)** |

Take the union. It is under the 20,000 architectural ceiling (~14 MB
`archive.json` against Cloudflare's 25 MiB, ~0.11 TFLOP graph sim, ~21 min
embed), it honours the acquisition investment, and the 5,262 papers that
full-text coverage adds beyond the author list are canon: Fama's *Efficient
Capital Markets*, Lintner, Lucas, *Prospect Theory*, Nelson's GARCH,
Merton's corporate debt, Grossman-Stiglitz, Roll's bid-ask.

Sleeve spread is skewed (`other` 7,169 of 14,897) because that is what was
acquired, not a selection error. Quotas can rebalance later; coverage is the
binding constraint now.

---

## DECISION REQUIRED — full text and the public site

`docs/ft/` is pulled from R2 by `prepare_deploy.py` and its passages are
shipped to the browser and posted to the Ask API. **It is published.**

**91.5% of the recovered passages came from Sci-Hub** (`core_scihub` 113,668
+ `scihub` 85,066 of 217,165). Putting those into `docs/ft/` publishes
paywalled full text from a public Cloudflare site.

Three options:

| # | what ships | Ask quality | my position |
|---|---|---|---|
| **C1** | metadata + abstracts only | abstract-level answers | will build |
| **C2** | full text ingested, passages kept LOCAL — excluded from `ftpush`, Ask full-depth works on your machine only | full locally, abstract-level on the site | will build |
| **C3** | full text pushed to R2 and served | full everywhere | **will not build** — that is publishing paywalled work |

C2 is the recommendation: you get full-depth retrieval where you actually
read, the public site stays abstract-level, and nothing paywalled leaves the
machine. It needs an explicit exclusion in `dbsync.ftpush`, not just an
omission, so a later run cannot sweep it up.

---

## Phase C0 — hygiene (~10 min, independent)

- **`docs/html.zip` and `docs/practitioner.zip` are untracked and NOT
  gitignored** — ~750 MB of third-party HTML. The directories are ignored;
  the zips are not. One `git add -A` publishes them, which is exactly how
  2,099 `docs/practitioner/` files reached commit `b665f1d`. Add `*.zip`.
- `data/practitioner_sources.csv` has uncommitted changes — inspect, then
  commit or revert.
- Credential rotation: hand over `gh secret set` commands for
  `OPENALEX_API_KEY` and the older pasted credentials. Values stay out of
  the conversation.

## Phase C1 — build the ingest list

`tools/core_select.py` (new): emit `export/core_selected.csv` =
`core_author_papers` ∪ (master ∩ full-text), with a `has_fulltext` column
and `n_passages` joined from the parquet stores. Expect 14,897 / 13,469.

Must read **every** store, not just `export/catalog/`. The four stream-1
parquets live outside it, and querying the catalog alone reports 120
core-author papers instead of 3,510 — the plan's own warning, and I
reproduced the mistake today reading only `recovered_passages` and getting
49.6% where the truth was 85.2%.

## Phase C2 — ingest into `state.db`

`tools/core_ingest.py` (new). **Through `store.filter_new()` then
`store.save()`** (`store.py:86`, `store.py:194`) — `filter_new` assigns
`uid` and `sources`, and `save` without it raises `KeyError`.
`INSERT OR IGNORE` by design, so a re-run cannot clobber existing scores.

Two traps:
- `filter_new` re-derives uids via `make_uid()`, which turns an `oa:`/`sig:`
  row into `t:<title-hash>` and splits it from the pool's uid. Verify the
  round trip.
- `section="4"` bypasses LLM scoring. Do not use it.

`meta` carries title, abstract, year, doi, cites, sleeve, family, tag,
found_by, pagerank, fwd_citers, topic, `source="core_selection"`.

Pull the authoritative `state.db` from R2 first — the local copy is stale
(2026-08-25) and `held` computed against it would be wrong.

## Phase C3 — passages, per the C1/C2/C3 decision above

If C2: write `docs/ft/<uid>.json` from the parquet passages, and add an
explicit exclusion to `dbsync.ftpush` so they never reach the bucket.
The chunker is already validated — `text_stage._chunk` at 220 words beat
LlamaIndex's splitters by 10 points on recall@1 against identical GROBID
text, so reuse it rather than re-chunking.

## Phase C4 — rebuild and deploy

`prepare_deploy.py` unmodified: embed → graph sim → graph export → bm25 →
map. At 14,897 each is minutes, not hours. **Assert every artifact is under
25 MiB** — nothing in the repo checks today, and `prepare_deploy.py` prints
sizes without failing on them.

**LLM scoring is the real tail.** `LLM_RUN_BUDGET_TOKENS = 2_000_000` caps a
run at ~3,200 papers, so 14,897 is ~5 runs of `rescore.yml`. Until scored, a
paper is invisible to Monthly, artifacts and every ranked surface — plan for
that gap rather than discovering it.

---

## Deferred, deliberately

- `pdfs/` — 10,538 docs, 12.7 GB, on no list. Provenance before ingest.
- `docs/html` — 564 of 2,963 not in `article_passages`.
- Option 3's 3,524 missed DAM-hosted PDFs (GMO 1,856, Amundi 724, AQR 395).
- Stream 1's 5,304 papers excluded as `oa_status=closed` — the flag is
  OpenAlex's judgement and the web-search rung already contradicted it
  (65 of 65 on one batch). Working-paper and author-page routes only.
- The `b665f1d` history scrub.

## Verification

1. `core_selected.csv` is 14,897 rows; `has_fulltext` sums to 13,469.
2. Spot-check the thin sleeves got real papers — `trend_cta`'s 119 should
   include Moskowitz-Ooi-Pedersen, not filler.
3. After ingest: `COUNT(*) FROM items` rises by ~14,500, and **no existing
   row's `meta` changed**. `INSERT OR IGNORE` must mean what it says.
4. No selected `doi:`/`arxiv:` row lands as `t:<hash>`.
5. If C2: `dbsync.ftpush --dry-run` shows the new passages EXCLUDED.
6. Every deploy artifact under 25 MiB, asserted.
7. Portal shows the new papers; Ask retrieves one by name at full depth
   locally and abstract depth on the site.

---

## C2 — built and validated, waiting on credentials to run for real

`tools/core_ingest.py` is written and rehearsed. It was NOT run against the
real archive, because it must not be: the local `state.db` is from
2026-08-25 and the authoritative copy is in R2, which is not configured on
this machine. Ingesting into the stale copy and pushing would discard every
item the digest has collected since August.

### What the rehearsal proved, against a COPY of state.db

| check | result |
|---|---|
| items | 12,420 -> **23,416 (+10,996)** |
| already held, correctly skipped | 1,541 |
| **pre-existing rows MODIFIED** | **0** |
| **pre-existing rows LOST** | **0** |
| `embeddings`/`fulltext`/`cites`/`paper_refs`/`pdfs`/`kv` | all unchanged |
| section inserted | `1` for all 10,996 (never `4`, which `main.py:164` skips) |

### The uid audit, which is where this would have gone wrong silently

`make_uid` derives the uid rather than trusting the pool's, and disagrees
for **15 of 12,537**. Every disagreement was inspected and every one is an
improvement, not a collision:

* **11** `doi:10.48550/arxiv.X` -> `arxiv:X`. An arXiv DataCite DOI is
  another name for a paper the `arxiv:` namespace already identifies;
  keeping the `doi:` form would stop it deduping against the same paper
  collected straight from arXiv.
* **4** `t:<title-hash>` -> their real DOI. These carried a DOI in the pool
  but a hash uid, so they could never have deduped at all.

No target collided with another and none was already in the archive. The map
is written to `export/core_ingest_uidmap.json`, because the full-text
passages are keyed by POOL uid: C3 must file those 15 under the ARCHIVE uid
or their text lands under a uid no row has.

### The payload, and why CI could not have worked without it

CI receives `export/` files as GitHub artifacts, never from git. The
abstracts and author lists live in `core_master.ndjson`, which is 639 MB and
cannot ship. So the join runs once where both files exist and emits
`export/core_ingest_payload.ndjson` -- **13.1 MB**, only the six fields the
build reads. Verified: ingesting from the payload produces a byte-identical
archive to ingesting from the ndjson (same 23,416 uids, **0 rows differing**
in title or meta).

### Runbook for the real ingest

The files are already on disk, so the shortest safe route is local, with R2
credentials set for the session only. `dbsync.py push` is guarded: it
refuses an unhealthy DB, keeps the previous version as `state.db.prev`, and
verifies the uploaded size, so `dbsync.py rollback` undoes a bad push.

    # R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET
    # set in the shell -- do not commit them
    python tools/dbsync.py pull            # authoritative state.db
    python tools/core_ingest.py --dry-run  # confirm the +N against the REAL db
    python tools/core_ingest.py
    python tools/dbsync.py push

The dry run matters: `+10,996` was measured against a 12,420-row August
archive. Against the current one the already-held count will be higher and
the insert smaller, and that is the number to sanity-check before pushing.

### Two gaps in the ingested rows, stated rather than glossed

* **Only 7,831 of 12,537 carry an abstract** (62%). The rest ingest on
  title plus pool columns, so the LLM scorer sees very little for them until
  C3 writes their passages -- and 10,998 of the 12,537 DO have full text.
  This is the strongest argument for doing C3 promptly rather than later.
* **280 selected uids are absent from `core_master.ndjson`** and so get no
  abstract, authors or keywords at all. They are ingested on the CSV's
  columns. Worth a look at why the extract missed them.

---

## C3 — full text into docs/ft/, and the exclusion that keeps it off the site

`tools/core_passages.py` writes the selected papers' body text into
`docs/ft/<safe-uid>.json` in the exact shape the product already reads --
`{uid, title, n, p:[{s,t}]}` -- ordered by `seq`, with the filename produced
by the same `re.sub(r"[^A-Za-z0-9._-]", "_", uid)[:120]` that
`fulltext.py:_safe` and `portal.py:2221` both use. Two extra keys, `local`
and `src`, record that a file is not part of the published corpus and which
store it came from; `portal.py:2222` reads only `j.p`, so they are inert.

### How the exclusion actually works

Writing into `docs/ft/` would have published the lot: `dbsync._ft_tar` was
`tf.add(FT_DIR, arcname="ft")`, the whole directory. It now:

1. reads `docs/ft/.localonly`, the list the writer maintains, and **skips
   every member it names**;
2. **rebuilds `index.json` inside the tarball** rather than copying the one
   on disk. The local index lists everything so Ask can find it; shipping
   that index would advertise ~9,500 papers whose files are not in the
   tarball, and the site would show full-text markers it then fails to
   fetch.

That is an explicit list checked at push time, not an omission and not a
convention. **Verified with no `.localonly` present the rewrite is
behaviour-identical to the old one**: 2,382 members, 57.7 MB, `_ft_healthy`
true -- matching the "about 58 MB" dbsync's own comment records.

The split it produces:

    this machine     Ask answers at full depth over everything
    public site      the 2,381 GROBID-parsed papers, exactly as today

### Three things it deliberately does not do

* **Never overwrites an existing file.** `docs/ft/` holds 2,381 papers from
  the official `fulltext.py` path and those ARE pushable. Rewriting one as
  local-only would move a paper from the published set to the local set and
  shrink the pushed corpus -- what ftpush's `SHRINK_OK` guard exists to
  catch. 1,487 of the selected papers already had a file and were skipped.
* **Never merges stores.** A paper often sits in both a run directory and
  the catalog; merging would duplicate its text. Pass 1 counts passages per
  uid per store and picks the richest, pass 2 writes only what each store
  won -- which also bounds memory to one store rather than 1.3M passages.
* **Names files for the ARCHIVE uid**, via `core_ingest_uidmap.json`.
  Passages are keyed by POOL uid and the archive accepted a different uid
  for 15 papers, whose text would otherwise sit under a uid no row has. The
  map is now written on a dry run too, so C3 no longer has to run second.

### C3 ran: 9,511 papers, 346,214 passages

    docs/ft on disk     11,892 papers   (2,381 publishable + 9,511 local)
    tarball ftpush      2,382 members · 2,381 index uids · 57.7 MB · 0 leaks
    _ft_healthy         true -- identical to the pre-change baseline

1,483 of the selected papers already had a GROBID file and were skipped
rather than overwritten. Re-running now writes 0 files, so the step is
idempotent. Spot-checked content: Jegadeesh-Titman came out with 37 ordered
passages under real section headings, *Two Centuries of Trend Following*
with 29.

### A bug this found, worth recording because it would have been silent

The uid remap was wrong for 4 of its 15 papers, and the way it was wrong is
the repo's recurring failure mode -- an operation that looks like it worked.

`filter_new` dedups on the uid `make_uid` DERIVES. Four selected papers are
`t:<title-hash>` rows that carry a DOI, so `make_uid` upgraded them to
`doi:...` -- and **the archive already held all four under exactly that
title hash**: "On the coherence of expected shortfall", "Big Bad Banks?",
"No Contagion, Only Interdependence", "Trade Credit: Theories and
Evidence". Under the new uid the archive had never seen them, so
`filter_new` would have called all four new and inserted a **second row for
each**, with a second copy of their text in `docs/ft/` beside the GROBID
original. Nothing would have errored.

Found by checking that each remapped paper's passage file landed under the
uid an archive row actually has -- not by the insert counts, which looked
right either way.

**The fix: an existing row outvotes a remap.** A paper already in the
archive is not new whatever we would rather call it, so the remap is
cancelled and the paper dropped from the ingest. The map keeps 11 entries,
the insert drops 10,996 -> 10,992, and the 4 duplicate passage files were
removed after confirming the originals held identical passage counts.

### Revised runbook, in order

    # R2 credentials set in the shell for the session only
    python tools/dbsync.py pull               # authoritative state.db
    python tools/core_ingest.py --dry-run     # check +N against the REAL archive
    python tools/core_ingest.py               # writes the uid map too
    python tools/core_passages.py             # re-run: picks up any newly-remapped
    python tools/dbsync.py push               # state.db
    python tools/dbsync.py ftpush             # excludes the 9,511 by design

`core_passages.py` is worth re-running after the real ingest: the uid map is
computed against the live archive, and papers held there but not in the
stale local copy may cancel further remaps.

---

## C4 — the deploy chain at 23,412 items

Rehearsed against a COPY of the archive with the ingest applied, via a new
`QD_DB_PATH` override in `store.py` (unset, behaviour is exactly as before --
previously the only way to test this was to move the real `state.db` aside).

### Measured artefact sizes against Cloudflare's 25 MiB per-file limit

| artefact | size | note |
|---|---|---|
| `archive.json` | **19.5 MiB** | fits, **5.5 MiB of headroom** |
| `bm25.bin` | 12.4 MiB | after the corpus fix below |
| `vec.bin` @ 256 dims | 5.7 MiB | OpenAI, which honours a width request |
| `vec.bin` @ 1024 dims | **22.9 MiB** | Mistral, which does not -- 2 MiB of headroom |
| `vec.json` | 0.6 MiB | |
| `data.json` | 3.9 KiB | windowed on today; see below |

**The real ceiling is not the selection size, it is `archive.json`.** At
1.02 KiB per item and 20,024 items exported, the limit lands at about
**25,600 archive items** -- roughly 5,500 more than now. Any further ingest
has to be measured against that, not against the 20,000-paper figure this
plan started with, which was derived from a per-item estimate rather than a
real build.

**The embedding provider now decides whether a deploy fits.** 22.9 MiB on
Mistral against 5.7 MiB on OpenAI, for the same archive. That was a
cost-and-bandwidth question before; at this size it is a correctness one.

### A deploy guard, because there wasn't one

`prepare_deploy.py` printed artefact sizes and deployed regardless. It now
fails on an oversized artefact it builds, and warns on anything else large
under `docs/` -- `practitioner.zip` (126.5 MiB) and three
`practitioner_pdf/` files (33-44 MiB) are in the deploy directory but
gitignored, so a clean CI checkout does not have them and failing CI over a
file that is not there would be nonsense. They would still break a deploy
run from this tree, so they are said out loud.

### The bug C4 found: bm25 was indexing text the site never ships

Building bm25 after C3 gave **46.1 MiB** -- nearly double the limit.

`docs/ft` means two different things depending on where you stand. In CI,
`ftpull` restores only the published tarball: 2,381 papers. On this machine
it also holds C3's 9,511 local-only papers. bm25 globbed the directory, so
locally it indexed all 11,891 -- and would have shipped an index whose
matches point at passages the browser is never served. A hit the reader
cannot open, and nothing on screen to say so.

**Pruning df to fit would have been the wrong fix, and the repo already knew
it.** `DF_MAX_FRAC = 1.0` and `DF_MIN = 1` carry comments recording that
df-max pruning "removed every usable term from two questions" and that df==1
singletons are the highest-IDF, most discriminative terms the channel exists
to match. Measured curve, confirming it:

    df_min=2, frac=1.0     42.3 MiB   -- 240,000 terms dropped to save 3.8 MiB
    df_min=1, frac=0.20    25.5 MiB   -- still over
    df_min=1, frac=0.15    22.5 MiB   -- fits, and is the setting documented as breaking matching

The corpus was the problem, not the vocabulary. `bm25.py build` now excludes
the files named in `docs/ft/.localonly`, exactly as `_ft_tar` does, with
`--include-local` as the escape for a local index that must not be deployed.
Result: **12,980,392 bytes, byte-identical to the index that was there
before** -- so the fix restores the correct deployable corpus with no
regression.

### Separately: the Recent view is empty, and not because of this work

`data.json` is windowed on the REAL current date, and rebuilding it from the
untouched `state.db` gives 3,904 bytes -- the same as from the simulated one.
The archive's newest content is from 2026-08-25, so nothing falls inside the
window. **The digest has collected nothing for about four months.** Recent,
For You and Practitioners are all served from this file. Worth looking at
`digest.yml` independently of the ingest.

### What could not be run here, and why

`embed.py` needs `OPENAI_API_KEY` or `MISTRAL_API_KEY`; `graph.py sim` exits
with "no embeddings cached -- run tools/embed.py first" and `map.py` clusters
those same vectors. So the three are credential-gated, their sizes are
projected analytically above, and `prepare_deploy.py` already orders them
correctly (embed -> graph -> bm25 -> map). Nothing about the ingest changes
that ordering.

### C4 runbook

    python tools/dbsync.py ftpull        # 2,381 published papers, NOT the local set
    python tools/prepare_deploy.py       # embed -> graph -> bm25 -> map, now size-guarded
    # deploy only if prepare_deploy exits 0

Run `ftpull` before `prepare_deploy` on a machine that has C3's local files:
`ftpull` extracts OVER `docs/ft` without clearing it, so the local-only
papers survive the pull -- which is fine, because bm25 and `_ft_tar` both
exclude them by name now.
