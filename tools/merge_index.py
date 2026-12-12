#!/usr/bin/env python3
"""Merge a side index into the main practitioner index.

    python tools/merge_index.py <side.json> --dry-run
    python tools/merge_index.py <side.json>

WHY A SIDE INDEX EXISTS. --discover and --fetch both rewrite the WHOLE index
file -- fetch checkpoints every 200 articles, discovery every 5 sources -- so
running them at the same time means the last writer wins and silently discards
the other's work. Pointing a concurrent discovery at its own file with --index
lets the two overlap safely; this puts the results back together afterwards.

Dedup is by URL, and it matters in one direction: a url already in the main
index keeps its main-index row. The side index was discovered against an empty
file, so everything in it looks "pending" -- merging those over the top would
reset thousands of already-fetched articles and re-download them.
"""
import argparse
import collections
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]
                       / "ssrn-pdf-downloader-main" / "scripts"))
import article_stage as A                                   # noqa: E402
import harvest_practitioners as H                           # noqa: E402

MAIN = pathlib.Path("export/practitioner_articles.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("side")
    ap.add_argument("--main", default=str(MAIN))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    main_path = pathlib.Path(a.main)
    rows = json.loads(main_path.read_text(encoding="utf-8"))
    side = json.loads(pathlib.Path(a.side).read_text(encoding="utf-8"))

    have = {A.norm_url(r["url"]) for r in rows if r.get("url")}
    new, dup, skipped = [], 0, collections.Counter()
    for r in side:
        k = A.norm_url(r.get("url"))
        if not k or k in have:
            dup += 1
            continue
        # Re-apply SKIP_URL at merge time. A side index discovered before the
        # filter was widened still holds listing pages -- Quantpedia's
        # /strategy-tags/ taxonomy, for one -- and there is no reason to spend
        # a fetch on them just because discovery predates the fix.
        if H.SKIP_URL.search(r["url"]):
            skipped[r.get("source", "")] += 1
            continue
        have.add(k)
        new.append(r)

    print(f"  main {len(rows):,} rows | side {len(side):,} rows")
    print(f"  {dup:,} already present (kept the main-index row)")
    if skipped:
        print(f"  {sum(skipped.values()):,} dropped as listing/tag pages: "
              f"{', '.join(f'{k} {v}' for k, v in skipped.most_common(5))}")
    print(f"  {len(new):,} new")
    for s, n in collections.Counter(r.get("source", "") for r in new).most_common(12):
        print(f"     {n:5d}  {s}")

    if a.dry_run:
        print("\n  DRY RUN -- nothing written")
        return 0
    if not new:
        return 0

    rows.extend(new)
    tmp = main_path.with_suffix(".part")
    tmp.write_text(json.dumps(rows, indent=1, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(main_path)
    print(f"\n  merged -> {main_path} ({len(rows):,} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
