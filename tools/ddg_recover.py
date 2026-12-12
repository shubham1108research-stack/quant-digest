#!/usr/bin/env python3
"""Recover free copies via DuckDuckGo, verified by reading the PDF itself.

    python tools/ddg_recover.py --limit 40      # measure
    python tools/ddg_recover.py                 # full pass, resumable

WHY DDG. It is free, unmetered and needs no key -- the only search route here
that cannot run dry. Brave worked but its prepaid credit is gone; Google serves
this automated browser ZERO organic links (1.3 MB of html, 17 hrefs, all of it
Google's own chrome, live DOM or not).

DDG WAS WRONGLY WRITTEN OFF EARLIER in this project, scored 0/3 against the
other engines. That test asked it for SSRN abstract ids; DDG was returning 5-17
real external links every time and simply had no ssrn id among them. The engine
was answering -- the question was wrong. Asked for a pdf instead, it finds both
papers the user located by hand:

    Real Interest Rate Shocks and Portfolio Strategy -> an author's wordpress
    Green Bond Pricing: The Search for Greenium      -> UCL Discovery

Neither is on SSRN, in Unpaywall, in OpenAIRE's files, or in Sci-Hub's corpus.
A search engine is the only thing that reaches them, and the filenames
(`ft-interest-lbswebsite.pdf`) defeat any guessing scheme.

IDENTITY IS PROVED BY READING PAGE 1, never by the search result. This is the
hardest-won rule here: a title-similarity check on search results passed 14
wrong papers in a row -- "Factor Investing in Emerging Markets" collecting
"...Emerging Market Credits", and an NBER paper called "Empirical Asset Pricing
via Machine Learning". Downloading the file and looking for the title in its
first page is the only check that cannot be fooled by a topical neighbour.

The publisher's own hosts are excluded outright: a pdf on pm-research.com is the
paywall, not a recovery.
"""
import argparse
import asyncio
import io
import json
import pathlib
import re
import sys
import urllib.parse

import requests

sys.path.insert(0, "ssrn-pdf-downloader-main/scripts")
from browser_fetch import Browser                              # noqa: E402

try:
    from pypdf import PdfReader
except ImportError:                                            # noqa: BLE001
    from PyPDF2 import PdfReader

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"}
PUBLISHER = re.compile(r"(pm-research|cfainstitute|tandfonline|jstor|wiley|"
                       r"springer|sciencedirect|sagepub|elsevier|proquest|"
                       r"researchgate|academia\.edu|scispace|doi\.org|"
                       r"semanticscholar)", re.I)


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


async def capped(coro, s, dv=None):
    try:
        return await asyncio.wait_for(coro, timeout=s)
    except Exception:                                          # noqa: BLE001
        return dv


async def search(b, q, settle):
    """(pdf_urls) or None when the engine served nothing at all.

    None is NOT "no results" -- it means we were refused, and the caller must
    not record a miss for it."""
    u = "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(q)
    if await capped(b.open(u), 45, "T") == "T":
        return None
    await asyncio.sleep(settle)
    hrefs = await capped(b.links("a"), 25, []) or []
    ext = [h for h in hrefs if h.startswith("http")
           and "duckduckgo.com" not in h]
    if not ext:
        return None
    out = []
    for h in ext:
        d = urllib.parse.unquote(h)
        if ".pdf" in d.lower() and not PUBLISHER.search(d) and d not in out:
            out.append(d)
    return out


def verify(url, title, timeout=90):
    """The pdf bytes, but only if page 1 actually contains this title."""
    try:
        r = requests.get(url, headers=UA, timeout=timeout)
    except Exception:                                          # noqa: BLE001
        return None
    if r.status_code != 200 or r.content[:4] != b"%PDF":
        return None
    try:
        txt = " ".join((PdfReader(io.BytesIO(r.content)).pages[0]
                        .extract_text() or "").split())
    except Exception:                                          # noqa: BLE001
        return None
    key = " ".join(norm(title).split()[:6])
    return r.content if key and key in norm(txt) else None


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--papers", default="export/_still_lacking.json")
    ap.add_argument("--out-dir", default="export/websearch_versions")
    ap.add_argument("--state", default="export/_ddg_state.json")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--settle", type=float, default=3.5)
    ap.add_argument("--pace", type=float, default=2.5)
    ap.add_argument("--max-blocked", type=int, default=12,
                    help="stop after this many CONSECUTIVE empty results -- "
                         "past that we are rate-limited, not unlucky")
    ap.add_argument("--no-controls", action="store_true")
    a = ap.parse_args()

    rows = json.load(open(a.papers, encoding="utf-8"))
    out_dir = pathlib.Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sp = pathlib.Path(a.state)
    state = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    todo = [r for r in rows if r["doi"] not in state]
    if a.limit:
        todo = todo[:a.limit]
    print("{:,} lacking; {:,} probed; {:,} to do"
          .format(len(rows), len(state), len(todo)), flush=True)

    b = await Browser(headless=False).start()
    got = sum(1 for v in state.values() if v == "OK")
    blocked = 0
    try:
        # CONTROLS: two papers the user found by hand. If these fail the engine
        # is not serving us and a zero below would mean nothing.
        if not a.no_controls:
            ok = 0
            for t, want in (("Real Interest Rate Shocks and Portfolio Strategy",
                             "larrysiegel"),
                            ("Green Bond Pricing: The Search for Greenium",
                             "ucl.ac.uk")):
                pdfs = await search(b, '"{}" pdf'.format(t), a.settle)
                ok += bool(pdfs and any(want in p.lower() for p in pdfs))
                await asyncio.sleep(a.pace)
            print("  controls: {}/2 found a known pdf".format(ok), flush=True)
            if not ok:
                print("  ABORT -- engine not serving results.", flush=True)
                return

        for i, r in enumerate(todo, 1):
            doi, title = r["doi"], r["title"]
            dest = out_dir / (doi.replace("/", "_") + ".pdf")
            if dest.exists():
                state[doi] = "OK"
                continue
            pdfs = await search(b, '"{}" pdf'.format(title[:90]), a.settle)
            if pdfs is None:
                # DDG throttles after roughly 800 queries and then serves an
                # empty page to everything. A flat 30s retry just spins: the
                # run sat on 65 consecutive empties, advancing nothing, because
                # an empty result is deliberately NOT recorded as a miss.
                # Back off geometrically, then stop and leave the rest
                # retryable rather than burn hours pretending to work.
                blocked += 1
                wait = min(30 * (2 ** (blocked - 1)), 600)
                print("  [{}/{}] SERVED NOTHING ({} in a row) -- waiting {}s"
                      .format(i, len(todo), blocked, wait), flush=True)
                if blocked >= a.max_blocked:
                    print("  RATE LIMITED -- stopping. {} papers remain "
                          "unprobed and are still retryable."
                          .format(len(todo) - i + 1), flush=True)
                    break
                await asyncio.sleep(wait)
                continue
            blocked = 0
            if not pdfs:
                state[doi] = "no_pdf_found"
            else:
                saved = False
                for u in pdfs[:4]:
                    data = verify(u, title)
                    if data:
                        dest.write_bytes(data)
                        state[doi] = "OK"
                        got += 1
                        saved = True
                        print("  [{}/{}] OK   {:28s} {:5.1f} MB  {}".format(
                            i, len(todo), doi, len(data) / 1048576, u[:50]),
                            flush=True)
                        break
                if not saved:
                    # found pdfs, but none of them were THIS paper
                    state[doi] = "pdfs_were_other_papers"
            if i % 20 == 0:
                sp.write_text(json.dumps(state), encoding="utf-8")
                print("  [{}/{}] kept={} ({:.1%})".format(
                    i, len(todo), got, got / i), flush=True)
            await asyncio.sleep(a.pace)
    finally:
        await b.stop()
        sp.write_text(json.dumps(state), encoding="utf-8")
    n = len(todo) or 1
    print("\n  {} pdfs in {}  ({:.1%} of {} attempted)"
          .format(got, out_dir, got / n, len(todo)), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
