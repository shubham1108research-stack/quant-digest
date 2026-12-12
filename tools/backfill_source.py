#!/usr/bin/env python3
"""Restore the `source` column that append_passages silently drops.

    python tools/backfill_source.py           # after ingestion finishes

grobid_stage.append_passages builds its table from a HARDCODED column list:

    for k in ("uid", "title", "section", "seq", "text", "extractor",
              "has_formula")

so any extra key on a row -- `source`, in this case -- is discarded without a
warning. The ingest tool sets it on every row and it never reached the file.

Nothing needs re-extracting. A paper's source is determined by which directory
its pdf sits in, so the mapping is rebuilt from disk and joined back by uid.
That is lossless, which re-running GROBID over thousands of papers to recover a
one-word label would not be.

Run this AFTER ingestion completes -- a flush mid-run would drop the column
again on the rows written after it.
"""
import argparse
import collections
import pathlib
import sys

sys.path.insert(0, "tools")
import pyarrow as pa                                           # noqa: E402
import pyarrow.parquet as pq                                   # noqa: E402

from ingest_recovered import jobs                              # noqa: E402

COLS = ("uid", "title", "section", "seq", "text", "extractor", "has_formula")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet",
                    default="export/catalog/recovered_passages.parquet")
    ap.add_argument("--manifest", default="export/classified.json")
    ap.add_argument("--ssrn-csv", default="export/ssrn_recovered_strict.csv")
    a = ap.parse_args()

    p = pathlib.Path(a.parquet)
    if not p.exists():
        print("no parquet at {}".format(p))
        return 1

    by_uid = {j["uid"]: j["source"] for j in jobs(a.manifest, a.ssrn_csv)}
    rows = pq.read_table(p).to_pylist()
    hit = 0
    for r in rows:
        s = by_uid.get(r["uid"], "")
        r["source"] = s
        hit += bool(s)

    cols = {k: [r.get(k, "" if k not in ("seq", "has_formula")
                      else (0 if k == "seq" else False)) for r in rows]
            for k in COLS}
    cols["source"] = [r.get("source", "") for r in rows]
    tmp = p.with_suffix(".part")
    pq.write_table(pa.table(cols), tmp, compression="zstd",
                   compression_level=19)
    tmp.replace(p)

    c = collections.Counter(r["source"] for r in rows)
    print("{:,} passages; {:,} matched a source".format(len(rows), hit))
    for k, v in c.most_common():
        print("  {:14s} {:,}".format(k or "(unmapped)", v))
    print("-> {}  ({:.0f} MB)".format(p, p.stat().st_size / 1048576))
    return 0


if __name__ == "__main__":
    sys.exit(main())
