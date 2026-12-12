#!/usr/bin/env python3
"""Recover PDFs that were never fetched because their urls do not say ".pdf".

    python tools/recover_doc_links.py --dry-run
    python tools/recover_doc_links.py            # queue them as pending

WHY THIS EXISTS. pdf_links_in() originally required a ".pdf" extension, so
documents served from a document store were invisible. Amundi publishes every
working paper through Nuxeo as

    /files/nuxeo/dl/<uuid>?inline=

which returns 1.8 MB of application/pdf with the real filename only in the
Content-Disposition header. Searching a page, a sitemap, or even a JS-rendered
DOM for ".pdf" found nothing, so the firm was recorded as publishing no PDFs at
all. Any DAM-backed CMS -- Nuxeo, Drupal media, SharePoint -- behaves this way.

NO RE-FETCHING. The saved html still holds the links: 189 of 190 Amundi files
scanned. So this reads what is already on disk and only queues the candidates;
the ordinary fetch pass downloads them, and looks_like_pdf() decides from the
content-type and magic bytes whether each really is a document. A candidate
that turns out to be html just carries on down the html path.
"""
import argparse
import collections
import csv
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]
                       / "ssrn-pdf-downloader-main" / "scripts"))
import harvest_practitioners as H                           # noqa: E402
import article_stage as A                                   # noqa: E402

INDEX = pathlib.Path("export/practitioner_articles.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default=str(INDEX))
    ap.add_argument("--dirs", nargs="*",
                    default=["docs/practitioner", "docs/html"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--exclude-tiers", default="E",
                    help="tiers to skip. E (official sector) is excluded by "
                         "default: BIS and ECB alone are 15,000 of the 19,737 "
                         "candidates, they are working papers of exactly the "
                         "kind stream 1 already collects from the citation "
                         "graph, and their provenance belongs there rather "
                         "than in the practitioner stream")
    ap.add_argument("--csv", default="data/practitioner_sources.csv")
    a = ap.parse_args()

    skip_tiers = {t.strip().upper() for t in a.exclude_tiers.split(",") if t.strip()}
    skip_sources, listed = set(), set()
    if pathlib.Path(a.csv).exists():
        for row in csv.DictReader(open(a.csv, encoding="utf-8-sig")):
            listed.add(row["source"])
            if (row.get("tier") or "").upper() in skip_tiers:
                skip_sources.add(row["source"])
        print(f"  skipping tiers {','.join(sorted(skip_tiers))}: "
              f"{len(skip_sources)} sources")
    # A source CUT from the list stays cut. Their pages are still on disk from
    # before the list was trimmed, so recovering their documents would quietly
    # reinstate sources that were deliberately dropped as asset management
    # rather than systematic macro -- Northern Trust and PIMCO among them.
    dropped_seen = set()

    idx_path = pathlib.Path(a.index)
    rows = json.loads(idx_path.read_text(encoding="utf-8"))
    # Match on the url INSIDE each file, not on the index's `file` field.
    # relabel.py renames files after fetching, so that field goes stale and a
    # first pass matched only 3,189 of ~16,000 saved pages -- the recently
    # fetched ones. extract.wrap() writes "<!-- source: URL -->" into every
    # file and that survives renaming.
    by_url = {A.norm_url(r["url"]): r for r in rows if r.get("url")}
    known = {r["url"] for r in rows}

    found, per_source, scanned = {}, collections.Counter(), 0
    for d in a.dirs:
        for f in sorted(pathlib.Path(d).glob("*.htm*")):
            meta = A.meta_from_file(f)
            if not meta["url"]:
                continue
            row = by_url.get(A.norm_url(meta["url"]),
                             {"url": meta["url"], "source": "", "domain": "",
                              "n": None})
            scanned += 1
            try:
                html = f.read_text(encoding="utf-8", errors="replace")
            except Exception:                               # noqa: BLE001
                continue
            src = row.get("source") or ""
            if src in skip_sources:
                continue
            if listed and src and src not in listed:
                dropped_seen.add(src)
                continue
            for u in H.pdf_links_in(html, meta["url"]):
                if u in known or u in found:
                    continue
                found[u] = row
                per_source[row.get("source", "")] += 1

    if dropped_seen:
        print(f"  skipped {len(dropped_seen)} sources cut from the list: "
              f"{', '.join(sorted(dropped_seen))}")
    print(f"  scanned {scanned:,} saved pages")
    print(f"  {len(found):,} document links not already in the index")
    for s, n in per_source.most_common(15):
        print(f"     {n:5d}  {s}")

    if a.dry_run:
        print("\n  DRY RUN -- nothing queued")
        return 0
    if not found:
        return 0

    for u, row in found.items():
        rows.append({"uid": H.uid_for(u), "url": u, "title": "", "date": "",
                     "source": row.get("source", ""),
                     "domain": row.get("domain", ""), "n": row.get("n"),
                     "how": "doc-link", "body": None, "status": "pending"})
    tmp = idx_path.with_suffix(".part")
    tmp.write_text(json.dumps(rows, indent=1, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(idx_path)
    print(f"\n  queued {len(found):,} -> {idx_path} ({len(rows):,} rows total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
