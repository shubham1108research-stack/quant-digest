#!/usr/bin/env python3
"""Remove fund paperwork already ingested into article_passages.parquet.

    python tools/prune_fund_docs.py --dry-run     # report, change nothing
    python tools/prune_fund_docs.py               # rewrite the parquet

The ingest now rejects these at read time (ingest_articles.read_pdf), but the
first tier A+B run predates that filter and put 16,950 passages of prospectus
and holdings-table text into the catalogue. They cannot simply be left there:
fund paperwork is dense in macro vocabulary, so it retrieves well and reads
like a research answer.

Documents are scored whole, never passage by passage -- see fund_filter.
"""
import argparse
import collections
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]
                       / "ssrn-pdf-downloader-main" / "scripts"))
import fund_filter                                          # noqa: E402

PARQUET = pathlib.Path("export/catalog/article_passages.parquet")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", default=str(PARQUET))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    import pyarrow as pa
    import pyarrow.parquet as pq

    path = pathlib.Path(a.parquet)
    rows = pq.read_table(path).to_pylist()
    byd = collections.defaultdict(list)
    for r in rows:
        if r.get("kind") == "pdf":
            byd[r["uid"]].append(r)

    drop = {u for u, ps in byd.items() if fund_filter.is_fund_document(ps)}
    n_drop = sum(len(byd[u]) for u in drop)
    print(f"  {len(byd):,} pdf documents, {len(drop):,} are fund paperwork")
    print(f"  {n_drop:,} of {len(rows):,} passages would go "
          f"({100*n_drop/max(1,len(rows)):.1f}%)")
    for s, n in collections.Counter(
            byd[u][0].get("source", "") for u in drop).most_common(10):
        print(f"     {n:4d} docs  {s}")

    if a.dry_run:
        print("\n  DRY RUN -- nothing written")
        return 0

    keep = [r for r in rows if r["uid"] not in drop]
    # same write discipline as append_article_passages: state the schema so an
    # all-null column cannot be inferred as pa.null(), and swap the file in
    # atomically so a crash cannot truncate the catalogue
    schema = pq.read_schema(path)
    table = pa.table({c: [r.get(c) for r in keep] for c in schema.names},
                     schema=schema)
    tmp = path.with_suffix(".part")
    pq.write_table(table, tmp, compression="zstd", compression_level=19)
    tmp.replace(path)
    print(f"\n  {len(keep):,} passages kept -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
