#!/usr/bin/env python3
"""Choose which pool papers get ingested into the live archive.

WHY A SELECTION AT ALL. core_master.csv holds 230,901 papers. The deploy
chain cannot carry them: archive.json would be 216 MB against Cloudflare's
25 MiB per-file limit, graph.py build_sim would need ~27 TFLOP inside a
120-minute job, and embed.yml would need 321 minutes against its 90-minute
timeout. Measured per-item against the archive's current 12,420 rows, the
ceiling is about 20,000 papers; below it every limit has headroom and no
subsystem needs changing.

HOW THE SELECTION IS CHOSEN -- AND WHY NOT BY RANK. The obvious basis is
PageRank, and it is the wrong one. A quota-balanced PageRank selection of
10,000 carries full text for 1,465 of them (14.7%), because the paper
acquisition work targeted data/core_roster.csv's authors, not the papers
the citation graph ranks highest. The two sets barely overlap, so ranking
by importance would ingest 8,500 papers with nothing but an abstract.

So the selection is the union of:

    A   core_author_papers.csv restricted to the pool   9,635 papers
    B   every pool paper that already has body text    10,998 papers

which is 12,537 papers, 10,998 of them (88%) with full text. B alone adds
back the canon the roster missed -- Fama's "Efficient Capital Markets",
Lintner, Lucas, "Prospect Theory", Nelson's GARCH, Grossman-Stiglitz.

WHAT COUNTS AS FULL TEXT, WHICH IS THE SUBTLE PART. Only BODY-TEXT
passage stores count. Four tables under export/catalog/ are paper-level
METADATA and counting them inflates coverage by ~21,000 papers that have
no text at all:

    classified.parquet         18,644   a label per paper
    relabel_map.parquet        23,887   a uid remap
    practitioner_articles      13,039   an index row per article
    fed_papers.parquet          4,531   an index row per paper

Nor do images/, tables/, formulas/ or references.parquet count: they are
passage-SHAPED but hold no prose. Counting everything parquet gives
"63,596 papers with full text" and 85.2% roster coverage; counting body
text alone gives 42,553 and 84.0%, and 84.0% is the figure the September
ingest run reported. The wrong definition is self-consistent and looks
right, which is why the store list below is explicit rather than a glob.

STORES OUTSIDE export/catalog/ MUST BE READ. The four stream-1 run
directories (stream1, run500, author_run2, twophase_test) are 100% core
author papers and live outside the catalog, so querying the catalog alone
reports 120 roster papers instead of 3,510. That error has been made
twice in this project.

    python tools/core_select.py --dry-run    # counts only, writes nothing
    python tools/core_select.py              # write export/core_selected.csv
"""

import argparse
import collections
import csv
import glob
import io
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import pyarrow.parquet as pq                                   # noqa: E402

OUT = pathlib.Path("export")
MASTER = OUT / "core_master.csv"
AUTHORS = OUT / "core_author_papers.csv"
SELECTED = OUT / "core_selected.csv"

# Ceiling from the deploy chain, not a preference. See the docstring.
CEILING = 20000


def log(m):
    print(m, flush=True)


def _body_text_stores():
    """Every store holding PROSE, named explicitly. See the docstring."""
    paths = []
    paths += sorted(glob.glob(str(OUT / "**" / "passages.parquet"), recursive=True))
    paths += sorted(glob.glob(str(OUT / "catalog" / "papers" / "*.parquet")))
    paths += sorted(glob.glob(str(OUT / "catalog" / "recovered_passages" / "*.parquet")))
    for name in ("fulltext_passages.parquet", "article_passages.parquet"):
        p = OUT / "catalog" / name
        if p.exists():
            paths.append(str(p))
    return paths


def _require(*paths):
    """Refuse loudly rather than emit a plausible-looking wrong file.

    A selection built with no full-text stores found is still 9,635 rows
    of valid CSV with has_fulltext=0 throughout -- it looks like a result
    and is not one. core_master.py:_require and core_topic_cut.py:_load
    refuse for the same reason.
    """
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        raise SystemExit(
            f"[select] REFUSING to select -- missing input(s): "
            f"{', '.join(missing)}.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true",
                    help="report counts and write nothing")
    args = ap.parse_args()

    _require(MASTER, AUTHORS)
    stores = _body_text_stores()
    if not stores:
        raise SystemExit(
            "[select] REFUSING to select -- found NO body-text passage "
            "store under export/. Every paper would be marked has_fulltext=0 "
            "and the file would look like a valid selection with no text in "
            "it. Check that export/catalog/ and the run directories exist.")

    # ------------------------------------------------- full text, per paper
    passages = collections.Counter()
    seen_in = collections.defaultdict(set)
    for p in stores:
        try:
            uids = pq.read_table(p, columns=["uid"])["uid"].to_pylist()
        except Exception as e:                                # noqa: BLE001
            log(f"[select] !! unreadable, SKIPPED: {p} ({type(e).__name__})")
            continue
        passages.update(uids)
        label = pathlib.Path(p).parent.name
        for u in set(uids):
            seen_in[u].add(label)
    log(f"[select] body text: {len(passages):,} papers · "
        f"{sum(passages.values()):,} passages · {len(stores)} stores")

    # ------------------------------------------------------------- the pool
    rows = list(csv.DictReader(io.open(MASTER, encoding="utf-8", newline="")))
    cols = list(rows[0].keys())
    by_uid = {r["uid"]: r for r in rows}
    authors = {r["uid"] for r in
               csv.DictReader(io.open(AUTHORS, encoding="utf-8", newline=""))}

    a = authors & set(by_uid)          # roster papers that are in the pool
    b = set(by_uid) & set(passages)    # pool papers that have body text
    sel = a | b
    log(f"[select] A roster-in-pool {len(a):,} (text {len(a & set(passages)):,}"
        f" = {100*len(a & set(passages))/max(1,len(a)):.1f}%)")
    log(f"[select] B pool-with-text {len(b):,}")
    log(f"[select] A|B selection    {len(sel):,} "
        f"(text {len(sel & set(passages)):,} = "
        f"{100*len(sel & set(passages))/max(1,len(sel)):.0f}%)")

    if len(sel) > CEILING:
        log(f"[select] !! WARNING: {len(sel):,} exceeds the {CEILING:,} "
            f"deploy ceiling. archive.json would be ~{len(sel)*937/1e6:.0f} MB "
            f"against Cloudflare's 25 MiB limit. Narrow the selection.")

    sleeves = collections.Counter(by_uid[u]["sleeve"] for u in sel)
    log("[select] by sleeve:")
    for s, n in sleeves.most_common():
        with_text = sum(1 for u in sel
                        if by_uid[u]["sleeve"] == s and u in passages)
        log(f"           {s:<16} {n:>6,}  text {with_text:>6,} "
            f"({100*with_text/n:>3.0f}%)")

    if args.dry_run:
        log("[select] --dry-run: nothing written")
        return 0

    out_cols = cols + ["in_roster", "has_fulltext", "n_passages", "ft_stores"]
    with io.open(SELECTED, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=out_cols)
        w.writeheader()
        for u in sorted(sel, key=lambda u: -float(by_uid[u].get("pagerank") or 0)):
            r = dict(by_uid[u])
            r["in_roster"] = 1 if u in a else 0
            r["has_fulltext"] = 1 if u in passages else 0
            r["n_passages"] = passages.get(u, 0)
            r["ft_stores"] = "|".join(sorted(seen_in.get(u, ())))
            w.writerow(r)
    log(f"[select] wrote {SELECTED} -- {len(sel):,} rows, "
        f"{SELECTED.stat().st_size/1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
