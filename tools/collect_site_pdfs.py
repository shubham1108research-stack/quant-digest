#!/usr/bin/env python3
"""Turn the discovery runs' PDF links into a paper list, minus the fund paperwork.

    python tools/collect_site_pdfs.py                 # writes data/site_pdfs.csv
    python tools/collect_site_pdfs.py --show-dropped  # and say what was rejected

Reads export/source_discovery/{browser_hunt,sitemap_hunt}.json -- already on
disk, so this makes no network requests -- and writes a uid,url,title,source
CSV that fetch_papers.py can take directly.

WHY THE FILTER EXISTS. The two runs found 62 PDF links between them and it is
tempting to report that as 62 papers. It is not. Every one of Winton's 14 is
fund literature: five KIIDs, three prospectuses, four monthly or quarterly
reports and a fund flyer. Not one is research. The browser run adds AQR's Form
CRS and its equal-opportunity-employer notice, Campbell's terms of use, GMO's
1095-C tax forms, and -- from third-party scripts on those pages -- an Outbrain
playbook, a Microsoft AI standard and a geeksforgeeks Windows shortcut sheet.

Ingesting those would not merely waste time. A prospectus is dense in exactly
the vocabulary a macro query uses (trend, futures, volatility, correlation) so
it retrieves WELL, and a retrieval hit on a KIID risk table looks like a
research answer until it is read closely. The filter is a correctness measure,
not tidiness.

Real yield is ~35: Graham Capital's research library plus Aspect's Insight
Series.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
import urllib.parse

DISCOVERY = pathlib.Path("export/source_discovery")
OUT = pathlib.Path("data/site_pdfs.csv")

# Fund paperwork, regulatory filings and HR/tax documents. Matched on the url,
# which is where these announce themselves -- the words below are in filenames
# because the firms name them honestly.
NOT_RESEARCH = re.compile(
    r"(prospectus|kiid|kid[-_]|factsheet|fact[-_]sheet|monthly[-_]report|"
    r"quarterly[-_]report|annual[-_]report|[-_]flyer|form[-_]?crs|adv[-_]part|"
    r"terms[-_]of[-_]use|privacy|disclosure|disclaimer|risk[-_]disclosure|"
    r"1095|w[-_]?9|tax[-_]doc|equal[-_]opportunity|employer|shares?[-_]en|"
    r"ucits[-_]?(kiids?|english)|retail[-_]monthly|summary[-_]prospectus)", re.I)

# Third-party PDFs picked up from analytics, ad and consent scripts embedded in
# the firms' own pages -- nothing to do with the firm whose page linked them.
OFF_TOPIC_HOST = re.compile(
    r"(microsoft|geeksforgeeks|outbrain|wpenginepowered|saleswings|google|"
    r"cloudflare|hubspot|salesforce|adobe|sourceforge|autohotkey)", re.I)


def host(u):
    try:
        return urllib.parse.urlparse(u).netloc.lower().replace("www.", "")
    except Exception:                                       # noqa: BLE001
        return ""


def title_from_url(u):
    """A readable title from the filename, as a placeholder only.

    fetch_papers reads the real title from the PDF's own first page via
    identity.pdf_title. This exists so a row is recognisable in the CSV before
    that happens, not as the final answer.
    """
    name = urllib.parse.unquote(u.split("?")[0].rstrip("/").split("/")[-1])
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    name = re.sub(r"[-_]+", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    # trailing date stamps: "... May 26", "... 2023 08", "... Jun-23"
    name = re.sub(r"\s+\d{1,2}[-\s]\d{2,4}$", "", name)
    return name[:200]


def load(name):
    p = DISCOVERY / name
    if not p.exists():
        print(f"  ! {p} missing")
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:                                  # noqa: BLE001
        print(f"  ! {p}: {type(e).__name__}")
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--show-dropped", action="store_true")
    a = ap.parse_args()

    kept, dropped, seen = [], [], set()
    for fn in ("browser_hunt.json", "sitemap_hunt.json"):
        for rec in load(fn):
            for u in rec.get("pdfs", []):
                if u in seen:
                    continue
                seen.add(u)
                h = host(u)
                why = ""
                if OFF_TOPIC_HOST.search(u):
                    why = "third-party script"
                elif NOT_RESEARCH.search(u):
                    why = "fund/regulatory paperwork"
                if why:
                    dropped.append((u, why))
                    continue
                kept.append({"uid": "", "url": u, "title": title_from_url(u),
                             "source": h or rec.get("host", "")})

    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["uid", "url", "title", "source"])
        w.writeheader()
        w.writerows(kept)

    print(f"\n  {len(seen)} pdf links seen")
    print(f"  {len(dropped)} dropped, {len(kept)} kept -> {out}")
    by = {}
    for r in kept:
        by[r["source"]] = by.get(r["source"], 0) + 1
    for h, n in sorted(by.items(), key=lambda x: -x[1]):
        print(f"    {h:32s} {n:3d}")
    if a.show_dropped:
        print("\n  dropped:")
        for u, why in dropped:
            print(f"    [{why}] {u[:110]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
