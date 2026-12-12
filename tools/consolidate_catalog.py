#!/usr/bin/env python3
"""One entry point for every paper passage, so the catalog stops under-reporting.

    python tools/consolidate_catalog.py --dry-run
    python tools/consolidate_catalog.py

THE PROBLEM THIS FIXES. `run_two_phase.py` isolates each run by passing all nine
path flags, which is correct -- two writers against one parquet would corrupt
it. But nothing ever merged the results back, so paper passages are scattered
across seven locations and `export/catalog/` holds only some of them:

    export/catalog/fulltext_passages.parquet      2,381 papers
    export/catalog/recovered_passages/            8,697 papers (sharded)
    export/stream1/passages.parquet               2,821 papers   <- outside
    export/run500/passages.parquet                  387 papers   <- outside
    export/author_run2/passages.parquet              73 papers   <- outside
    export/twophase_test/passages.parquet            23 papers   <- outside
    export/found_papers/passages.parquet             14 papers   <- outside

**A query against export/catalog/ alone sees 120 core-author papers instead of
3,510.** That is not hypothetical: it is exactly how this project reported 3.3%
core coverage when the truth was 36.4%, and the error survived several rounds of
reporting because every check read the same wrong place.

WHAT THIS WRITES. `export/catalog/papers/` -- a sharded dataset holding every
paper-side passage, with two provenance columns added:

    run     which parquet it came from (stream1, recovered, fulltext, ...)
    source  the acquisition route, where the origin recorded one
            (core_scihub, scihub, core_websearch, ssrn, arxiv, ...)

PRACTITIONER ARTICLES ARE NOT INCLUDED. `article_passages.parquet` is 28,262
blog posts and firm publications chosen because someone published them; a
citation-graph paper was chosen because independent routes agreed on it. The
plan keeps those apart deliberately and merging them would destroy the
distinction that justifies the separation.

NOTHING IS MOVED OR DELETED. The source parquets stay exactly where they are and
remain the authority; this is an additive read-optimised view. Rebuild it by
deleting the directory and re-running.
"""
import argparse
import collections
import pathlib
import sys

sys.path.insert(0, "tools")
import pyarrow.parquet as pq                                   # noqa: E402

import safe_parquet as SP                                      # noqa: E402

# (path, run label). Order is reporting order only -- uids are deduped by
# FIRST appearance, so put the most trusted extraction first.
SOURCES = [
    ("export/catalog/recovered_passages", "recovered"),
    ("export/stream1/passages.parquet", "stream1"),
    ("export/catalog/fulltext_passages.parquet", "fulltext"),
    ("export/run500/passages.parquet", "run500"),
    ("export/author_run2/passages.parquet", "author_run2"),
    ("export/twophase_test/passages.parquet", "twophase_test"),
    ("export/found_papers/passages.parquet", "found_papers"),
]
KEEP = ("uid", "title", "section", "seq", "text", "extractor", "has_formula",
        "source")


def load(path):
    p = pathlib.Path(path)
    if p.is_dir():
        return SP.read(p)
    if p.exists():
        try:
            return pq.read_table(p)
        except Exception as e:                                 # noqa: BLE001
            print("  SKIP {} -- unreadable ({})".format(p, type(e).__name__))
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="export/catalog/papers")
    ap.add_argument("--batch", type=int, default=60000,
                    help="rows per shard")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    seen, buf, tally = set(), [], collections.Counter()
    out = pathlib.Path(a.out)
    shards = 0

    if not a.dry_run:
        try:
            lk = SP.lock(out)
        except SP.Locked as e:
            print("REFUSING -- {}".format(e))
            return 1

    try:
        for path, run in SOURCES:
            t = load(path)
            if t is None:
                print("  {:46s} absent".format(path))
                continue
            rows = t.to_pylist()
            # Dedupe by PAPER, not by row. A paper re-extracted in a later run
            # has different chunking, so mixing both would double its passages
            # and skew any retrieval over it. First source in SOURCES wins, so
            # that list is ordered most-trusted-extraction first.
            uids = {(r.get("uid") or "").lower() for r in rows}
            own = uids - seen
            seen |= own
            take = [r for r in rows if (r.get("uid") or "").lower() in own]
            for r in take:
                r["run"] = run
                r.setdefault("source", "")
            tally[run] = len(own)
            print("  {:46s} {:>7,} papers, {:>8,} rows kept"
                  .format(path, len(own), len(take)))
            if a.dry_run:
                continue
            buf.extend(take)
            while len(buf) >= a.batch:
                chunk, buf = buf[:a.batch], buf[a.batch:]
                _write(chunk, out)
                shards += 1
        if not a.dry_run and buf:
            _write(buf, out)
            shards += 1
    finally:
        if not a.dry_run:
            SP.unlock(lk)

    print()
    print("  papers by run:", dict(tally))
    print("  DISTINCT PAPERS: {:,}".format(len(seen)))
    if a.dry_run:
        print("\n  dry run -- nothing written")
        return 0
    t = SP.read(out, columns=["uid"])
    print("  wrote {} shards -> {}  ({:,} rows)".format(
        shards, out, t.num_rows if t is not None else 0))
    print("\n  read it with:  pq.read_table('{}')".format(out))
    return 0


def _write(rows, out):
    # safe_parquet keeps its own column list; extend it for `run`
    SP.COLS = KEEP + ("run",)
    path, n = SP.write_shard(rows, out)
    print("      shard {} ({:,} rows)".format(path.name, n), flush=True)


if __name__ == "__main__":
    sys.exit(main())
