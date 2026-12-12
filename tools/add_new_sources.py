#!/usr/bin/env python3
"""Append the newly discovered newsletters to data/practitioner_sources.csv.

    python tools/add_new_sources.py --dry-run     # print the rows, write nothing
    python tools/add_new_sources.py               # append them

Reads export/source_discovery/deep_crawl.json (58 sites found by the headless
browser hunt) and adds the ones worth harvesting as new numbered rows.

THREE THINGS THIS GETS RIGHT, each of which is a trap in the existing file:

1. `domain` must be a BARE HOST. harvest_practitioners.discover() does
   `row["domain"].split("/")[0]` and then `f"https://{dom}"`, so any path in
   the column is silently truncated to the host. Rows 16 (man.com/insights)
   and 37 (cepr.org/voxeu) already carry paths and are already broken by it --
   VoxEU yielded 10 articles. Nothing added here has a path.

2. The publication NAME comes from the feed itself, not from the domain.
   Splitting "blindsquirrelmacro.com" into words without a dictionary produces
   "Blindsquirrelmacro"; the feed says what the publication actually calls
   itself. One request per source, and it is the same feed the harvester will
   read anyway.

3. Duplicates are dropped, because a duplicate source is not a harmless extra
   row -- it is the same articles fetched again under a second domain, and the
   article de-dup downstream keys on url, so two domains serving identical
   posts both survive it.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
import urllib.request

SRC = pathlib.Path("data/practitioner_sources.csv")
CRAWL = pathlib.Path("export/source_discovery/deep_crawl.json")

UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                     "AppleWebKit/537.36 (KHTML, like Gecko) "
                     "Chrome/120.0 Safari/537.36")}

# Same publication reachable at a second domain, or a marketing site sitting
# beside the research one. Checked by hand against the crawl output:
#   quantseeker.com          -- row 43 already harvests quantseeker.substack.com
#   quantgalore.com          -- no feed; quant-galore.com is the publication
#   alphanume.com            -- product site ("partner program"); the research
#                               lives at alphanume-research.com
DROP = {"quantseeker.com", "quantgalore.com", "alphanume.com"}

MACRO = re.compile(r"(macro|fx|credit|cycle|flows?|global|econom|rates?)", re.I)


def feed_title(url, timeout=15):
    """The publication's own name, from its feed's channel <title>."""
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(200_000).decode("utf-8", "replace")
    except Exception:                                       # noqa: BLE001
        return ""
    # the channel title is the first <title>; an <item> title comes later
    m = re.search(r"<title>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</title>",
                  raw, re.I | re.S)
    if not m:
        return ""
    t = re.sub(r"<[^>]+>", " ", m.group(1))
    t = re.sub(r"\s+", " ", t).strip()
    # Substack titles are often "Name | Substack" or "Name - Author"
    t = re.split(r"\s+\|\s+", t)[0].strip()
    return t[:80]


def name_from_domain(dom):
    """Last-resort name when the feed will not answer."""
    stem = re.sub(r"\.(substack\.com|com|net|world|info|io)$", "", dom)
    stem = re.sub(r"^(www|research)\.", "", stem)
    return re.sub(r"[-.]+", " ", stem).title()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(SRC))
    ap.add_argument("--crawl", default=str(CRAWL))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    crawl = json.loads(pathlib.Path(a.crawl).read_text(encoding="utf-8"))
    existing = list(csv.DictReader(open(a.csv, encoding="utf-8-sig")))
    have = {r["domain"].split("/")[0].lower() for r in existing}
    next_n = max(int(r["n"]) for r in existing) + 1

    rows, skipped = [], []
    for rec in crawl:
        dom = rec["domain"].split("/")[0].lower()
        if dom in DROP:
            skipped.append((dom, "duplicate of an existing publication"))
            continue
        if dom in have:
            skipped.append((dom, "already in the csv"))
            continue
        if not rec.get("rss"):
            skipped.append((dom, "no feed"))
            continue
        have.add(dom)
        title = feed_title(rec["rss"]) or name_from_domain(dom)
        rows.append({"n": str(next_n), "source": title, "domain": dom,
                     "category": ("Macro newsletter" if MACRO.search(dom)
                                  else "Quant newsletter"),
                     "status": "not wired",
                     "notes": f"RSS {rec['rss']}"})
        print(f"  {next_n:>4}  {title[:42]:42s}  {dom}", flush=True)
        next_n += 1

    print(f"\n  {len(rows)} to add, {len(skipped)} skipped")
    for d, why in skipped:
        print(f"    skip {d:38s} {why}")

    if a.dry_run:
        print("\n  DRY RUN -- nothing written")
        return 0
    if not rows:
        return 0

    # append, never rewrite: the file is hand-maintained and its existing rows
    # carry notes that took real work to learn
    with open(a.csv, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["n", "source", "domain",
                                           "category", "status", "notes"])
        w.writerows(rows)
    print(f"\n  appended rows {rows[0]['n']}-{rows[-1]['n']} to {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
