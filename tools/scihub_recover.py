#!/usr/bin/env python3
"""Recover paywalled papers from Sci-Hub, by published DOI.

    python tools/scihub_recover.py --limit 20 --sample    # measure the rate
    python tools/scihub_recover.py                        # full pass, resumable

WHY THIS REACHES PAPERS THE SSRN ROUTE COULD NOT. The SSRN route asked "did an
author post a free draft of this?" and the answer was usually no -- 225 title
matches over 5,743 papers, and only 24 of those had a file attached. Sci-Hub
indexes the PUBLISHED article by its own doi, so no author matching is needed
and every unresolved paper is a candidate.

TWO BUGS MADE AN EARLIER VERSION REPORT ZERO, and both looked like "the network
is blocked" rather than "the code is wrong":

  * THE MIRROR LIST WAS STALE. sci-hub.se is dead (NXDOMAIN from Cloudflare's
    1.1.1.1, which does no filtering -- so the domain is gone, not blocked) and
    it was first in the list. sci-hub.ru and sci-hub.st resolve but this host's
    network kills the connection: RST for .ru, an intercepted TLS handshake
    presenting a self-signed cert for .st. Those two ARE blocked here. The
    mirrors below connect with valid certificates and are the ones to use.

  * A DOI URL DOES NOT RETURN A PDF. It returns an HTML viewer page that embeds
    the file. The old code checked `content.startswith(b"%PDF")`, saw HTML,
    treated it as a miss, and fell through every mirror to "all mirrors failed"
    -- the same message a real outage produces. The pdf url has to be read out
    of the iframe/embed src, or the download onclick, and fetched separately.

VERIFICATION IS BY MAGIC BYTES, never the status code or content-type. Sci-Hub
serves an HTML "not in our database" page with status 200, and a captcha page
likewise; both would otherwise be saved as .pdf files that fail to parse later.
"""
import argparse
import json
import pathlib
import random
import re
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}

# Measured working from this host, with valid certificates. sci-hub.wf is
# omitted deliberately: it answers 200 with a "Checking your browser"
# interstitial and never the paper.
MIRRORS = ["sci-hub.al", "sci-hub.ren", "sci-hub.ee", "sci-hub.usualwant.com"]

IFRAME = re.compile(r'(?:<iframe|<embed)[^>]*src\s*=\s*["\']?([^"\'>\s]+)', re.I)
ONCLICK = re.compile(r"location\.href\s*=\s*'([^']+)'")


WIN_BAD = re.compile(r'[<>:"|?*\x00-\x1f]')


def safe_name(doi):
    """A filename Windows will actually accept.

    `doi.replace("/", "_")` is not enough. Real DOIs contain characters Windows
    forbids outright -- this run died on

        10.1002/1099-131x(200012)19:7<537::aid-for769>3.0.co;2-g

    which has ':', '<' and '>'. The write raised OSError 22 and killed a
    4,796-paper pass at number 1,263. Old Wiley/Interscience DOIs use that SICI
    form routinely, so this is not a rare edge.

    The substitution is lossy, so `_names.json` in the output directory maps
    every stem back to its doi; ingestion reads it rather than trying to invert
    the mangling.
    """
    return WIN_BAD.sub("-", doi.replace("/", "_"))[:180]


def pdf_url(html):
    """The file url, from the viewer page. None when the page is not a paper
    page at all (not in database, captcha, interstitial)."""
    m = IFRAME.search(html) or ONCLICK.search(html)
    if not m:
        return None
    u = m.group(1).replace("\\/", "/").split("#")[0]
    if u.startswith("//"):
        u = "https:" + u
    elif u.startswith("/"):
        u = "https://sci-hub.al" + u
    return u if u.startswith("http") else None


def fetch(doi, session, delay, order):
    """(pdf_bytes, mirror) or (None, reason)."""
    reason = "no_mirror_answered"
    for m in order:
        try:
            r = session.get("https://{}/{}".format(m, doi), headers=UA, timeout=30)
        except Exception as e:                                  # noqa: BLE001
            reason = "conn_" + type(e).__name__
            continue
        if r.status_code != 200:
            reason = "http_{}".format(r.status_code)
            continue
        u = pdf_url(r.text)
        if not u:
            # mirrors share one corpus, so this is usually final rather than
            # worth retrying everywhere
            reason = "not_in_scihub"
            continue
        time.sleep(delay)
        try:
            p = session.get(u, headers=dict(UA, Referer="https://{}/".format(m)),
                            timeout=90)
        except Exception as e:                                  # noqa: BLE001
            reason = "pdf_" + type(e).__name__
            continue
        if p.status_code == 200 and p.content[:4] == b"%PDF":
            return p.content, m
        reason = ("pdf_not_pdf" if p.status_code == 200
                  else "pdf_http_{}".format(p.status_code))
    return None, reason


YEAR = re.compile(r"\.((?:19|20)\d\d)[./]")


def targets(manifest, publishers):
    """Unresolved papers, OLDEST FIRST; uid IS the doi ('doi:10.3905/...').

    Order matters over a run this long. Sci-Hub stopped ingesting new articles
    around 2021 (the Delhi High Court case), so the 1,002 papers dated 2022 or
    later are near-certain misses -- and the manifest happens to be in
    newest-first order, which put every one of them at the front. Measured on
    the first 17: zero hits, all 2026. Oldest-first puts the 3,724 papers in
    the productive range first; the 1,339 whose doi carries no year sit between,
    since they have to be tried to be known.
    """
    out = []
    for r in json.load(open(manifest, encoding="utf-8")):
        if r.get("status") != "unresolved":
            continue
        # An EMPTY publisher set means every publisher. The default two-value
        # filter was written for the JPM/FAJ tail and then quietly scoped this
        # tool for the rest of the project: run against the stream-1 manifest
        # it matched 85 of 1,304 unresolved core papers and walked past 1,219
        # Elsevier/Wiley/Cambridge/JSTOR ones, which read as "sci-hub already
        # covered these" when nothing had been asked about them.
        if publishers and (r.get("note") or "") not in publishers:
            continue
        uid = r.get("uid") or ""
        if not uid.startswith("doi:"):
            continue
        doi = uid[4:]
        m = YEAR.search(doi)
        out.append({"doi": doi, "title": r.get("title") or "",
                    "year": int(m.group(1)) if m else 0})
    # undated sort as 2021.5: after the dated papers Sci-Hub is likely to hold,
    # before the 2022+ block it almost certainly does not
    out.sort(key=lambda r: r["year"] or 2021.5)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="export/classified.json")
    ap.add_argument("--out-dir", default="export/scihub_versions")
    ap.add_argument("--state", default="export/_scihub_state.json")
    ap.add_argument("--publishers", default="doi:10.3905,doi:10.2469")
    ap.add_argument("--limit", type=int, default=0,
                    help="stop after N papers -- use it to measure the rate "
                         "before committing to the full pass")
    ap.add_argument("--sample", action="store_true",
                    help="with --limit, draw at random instead of taking the "
                         "first N (which are all one journal and one decade)")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--checkpoint-every", type=int, default=20)
    a = ap.parse_args()

    rows = targets(a.manifest,
                   {x for x in a.publishers.split(",") if x.strip()})
    out_dir = pathlib.Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_p = pathlib.Path(a.state)
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {}

    todo = [r for r in rows if r["doi"] not in state]
    if a.limit:
        todo = (random.Random(7).sample(todo, min(a.limit, len(todo)))
                if a.sample else todo[:a.limit])
    print("{:,} unresolved; {:,} already probed; {:,} to do"
          .format(len(rows), len(state), len(todo)), flush=True)

    # stem -> doi, because safe_name() is lossy and cannot be inverted
    names_p = out_dir / "_names.json"
    names = (json.loads(names_p.read_text(encoding="utf-8"))
             if names_p.exists() else {})
    s = requests.Session()
    got = sum(1 for v in state.values() if v == "OK")
    for i, r in enumerate(todo, 1):
        doi = r["doi"]
        dest = out_dir / (safe_name(doi) + ".pdf")
        if dest.exists():
            state[doi] = "OK"
            continue
        # rotate so the first mirror is not always the same host
        k = i % len(MIRRORS)
        data, why = fetch(doi, s, a.delay, MIRRORS[k:] + MIRRORS[:k])
        if data:
            dest.write_bytes(data)
            names[dest.stem] = doi
            state[doi] = "OK"
            got += 1
            print("  [{}/{}] OK   {:32s} {:5.1f} MB via {}"
                  .format(i, len(todo), doi, len(data) / 1048576, why), flush=True)
        else:
            state[doi] = why
            print("  [{}/{}] --   {:32s} {}".format(i, len(todo), doi, why),
                  flush=True)
        if i % a.checkpoint_every == 0:
            state_p.write_text(json.dumps(state), encoding="utf-8")
            names_p.write_text(json.dumps(names), encoding="utf-8")
            print("  [{}/{}] kept={} ({:.1%} of attempted)"
                  .format(i, len(todo), got, got / i), flush=True)
        time.sleep(a.delay)

    state_p.write_text(json.dumps(state), encoding="utf-8")
    names_p.write_text(json.dumps(names), encoding="utf-8")
    n = len(todo) or 1
    print("\n{} pdfs in {}  ({:.1%} of {} attempted)"
          .format(got, out_dir, got / n, len(todo)), flush=True)


if __name__ == "__main__":
    main()
