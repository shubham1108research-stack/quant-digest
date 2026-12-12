#!/usr/bin/env python3
"""Stream 2 discovery: find systematic-macro PAPERS by searching, in a browser.

    python tools/discover_macro_papers.py --dry-run
    python tools/discover_macro_papers.py            # writes data/macro_papers.csv

Then download them with the ordinary paper pipeline:

    python scripts/run_two_phase.py data/macro_papers.csv --out export/found_papers

WHY A BROWSER, AND WHY GOOGLE. Measured this session: headless is useless for
search. Google answers a headless client with a captcha page; Bing answers with
a SERP built from only the FIRST WORD of the query -- "list of global macro
hedge funds" returned Python list tutorials, "trend following hedge fund
managers" returned Google Trends and Myntra. The window has to be real.

And Google does not put result links in href attributes: the rendered page
carries 179 hrefs, every one of them a google.com link, while the result urls
live in the JS payload. They are therefore read with a plain url regex over the
whole document. Selector-based scraping returns nothing here and looks
identical to being blocked.

WHY DEDUPE AGAINST STREAM 1. Provenance is the only reason these streams are
separate. A paper from the citation graph was chosen because several
independent routes agreed on it; a paper from a search box was chosen because a
ranking algorithm put it on page one. If a search surfaces a paper stream 1
already holds, keeping it here would quietly relabel it as a search find.
"""
import argparse
import asyncio
import collections
import csv
import json
import pathlib
import re
import sys
import urllib.parse

sys.path.insert(0, "ssrn-pdf-downloader-main/scripts")
from browser_fetch import Browser                           # noqa: E402

OUT = pathlib.Path("data/macro_papers.csv")
RAW = pathlib.Path("export/source_discovery/macro_paper_hunt.json")

QUERIES = [
    "systematic macro strategies ssrn working paper",
    "global macro trading strategy ssrn paper",
    "trend following managed futures ssrn working paper",
    "time series momentum ssrn paper",
    "carry trade currencies working paper ssrn",
    "commodity momentum term structure ssrn paper",
    "macro factor investing working paper arxiv",
    "CTA replication trend factors arxiv paper",
    "cross asset risk premia working paper nber",
    "volatility risk premium systematic strategy ssrn",
    "inflation regimes asset allocation working paper",
    "central bank policy asset returns nber working paper",
    "machine learning macro forecasting arxiv finance",
    "portfolio construction risk parity working paper ssrn",
    "drawdown control trend following paper ssrn",
    "systematic global macro hedge fund performance paper",
    "FX carry momentum value working paper",
    "commodity futures risk premia nber paper",
    "regime switching macro allocation ssrn",
    "backtest overfitting systematic strategy paper ssrn",
]

SCHOLARLY = re.compile(
    r"(papers\.ssrn\.com|ssrn\.com/abstract|arxiv\.org/(abs|pdf)|nber\.org/papers|"
    r"repec\.org|ideas\.repec\.org|doi\.org/10\.)", re.I)
URL_RE = re.compile(r"https?://[a-zA-Z0-9._~:/?#@!$&()*+,;=%-]+")

SSRN_ID = re.compile(r"abstract(?:_?id)?=(\d{4,9})", re.I)
ARXIV_ID = re.compile(
    r"arxiv\.org/(?:abs|pdf)/([a-z-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})", re.I)
DOI_RE = re.compile(r"(10\.\d{4,9}/[^\s\"'<>&]+)", re.I)


def canonical(url):
    """(uid, canonical_url) or (None, None).

    A search returns the same paper under many urls -- ssrn abstract pages and
    Download links, arxiv abs and pdf, doi redirects. Reducing each to its
    identifier is what makes dedup possible at all.
    """
    low = url.lower()
    m = SSRN_ID.search(url)
    if m and "ssrn" in low:
        return (f"ssrn:{m.group(1)}",
                f"https://papers.ssrn.com/sol3/papers.cfm?abstract_id={m.group(1)}")
    m = ARXIV_ID.search(url)
    if m:
        return f"arxiv:{m.group(1)}", f"https://arxiv.org/abs/{m.group(1)}"
    if "nber.org/papers/" in low:
        w = re.search(r"papers/(w?\d+)", url, re.I)
        if w:
            return f"nber:{w.group(1)}", f"https://www.nber.org/papers/{w.group(1)}"
    m = DOI_RE.search(urllib.parse.unquote(url))
    if m:
        d = m.group(1).rstrip(".,);")
        return f"doi:{d}", f"https://doi.org/{d}"
    return None, None


def stream1_ids():
    """Identifiers already held by the citation-graph stream."""
    ids = set()
    for f in ("export/core_master.csv", "export/core_author_papers.csv"):
        p = pathlib.Path(f)
        if not p.exists():
            continue
        try:
            for r in csv.DictReader(open(p, encoding="utf-8-sig")):
                u = (r.get("uid") or "").strip().lower()
                if u:
                    ids.add(u)
        except Exception:                                   # noqa: BLE001
            pass
    return ids


async def capped(coro, seconds, default=None):
    """Bound every browser call from outside.

    b.open() takes a timeout it does not honour: an earlier hunt sat at 0% CPU
    for 25 minutes on a page whose network never went idle.
    """
    try:
        return await asyncio.wait_for(coro, timeout=seconds)
    except Exception:                                       # noqa: BLE001
        return default


async def run(dry):
    known = stream1_ids()
    print(f"  {len(known):,} identifiers already in stream 1\n")

    b = await Browser(headless=False).start()
    found, per_query = {}, collections.Counter()
    dropped = 0
    try:
        for i, q in enumerate(QUERIES, 1):
            u = ("https://www.google.com/search?q="
                 + urllib.parse.quote_plus(q) + "&num=30")
            if await capped(b.open(u), 30, "T") == "T":
                print(f"  [{i:2d}] TIMEOUT  {q[:52]}")
                continue
            await asyncio.sleep(4.0)
            html = await capped(b._page.get_content(), 20, "") or ""
            if "unusual traffic" in html.lower() or len(html) < 50_000:
                print(f"  [{i:2d}] RATE LIMITED -- stopping search")
                break
            new = 0
            for m in URL_RE.finditer(html):
                raw = m.group(0)
                if not SCHOLARLY.search(raw):
                    continue
                uid, curl = canonical(raw)
                if not uid or uid in found:
                    continue
                if uid.lower() in known:
                    dropped += 1
                    continue
                found[uid] = curl
                per_query[q] += 1
                new += 1
            print(f"  [{i:2d}] {new:3d} new  <- {q[:56]}", flush=True)
            await asyncio.sleep(3.0)
    finally:
        await b.stop()

    kinds = collections.Counter(k.split(":")[0] for k in found)
    print(f"\n  {dropped} dropped as already in stream 1")
    print(f"  {len(found)} papers for stream 2: {dict(kinds)}")

    RAW.parent.mkdir(parents=True, exist_ok=True)
    RAW.write_text(json.dumps(
        {"queries": QUERIES,
         "papers": [{"uid": k, "url": v} for k, v in found.items()]}, indent=1),
        encoding="utf-8")

    if dry:
        print(f"\n  DRY RUN -- {OUT} not written (raw saved to {RAW})")
        return 0

    OUT.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if OUT.exists():
        for r in csv.DictReader(open(OUT, encoding="utf-8-sig")):
            existing[r["uid"]] = r
    added = 0
    for uid, url in found.items():
        if uid not in existing:
            existing[uid] = {"uid": uid, "url": url, "title": "",
                             "source": "search"}
            added += 1
    with open(OUT, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["uid", "url", "title", "source"])
        w.writeheader()
        w.writerows(existing.values())
    print(f"\n  {added} added, {len(existing)} rows total -> {OUT}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    return asyncio.run(run(ap.parse_args().dry_run))


if __name__ == "__main__":
    sys.exit(main())
