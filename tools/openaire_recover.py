#!/usr/bin/env python3
"""Recover papers from institutional repositories, via OpenAIRE, by DOI.

    python tools/openaire_recover.py --limit 30     # measure
    python tools/openaire_recover.py                # full pass, resumable

GREEN OPEN ACCESS -- the route nobody here had tried. The user found "Green Bond
Pricing: The Search for Greenium" at UCL Discovery in one click, a copy the
author deposited in their own university's repository. That is legitimate open
access, not a shadow library, and it is invisible to everything this project had
used:

    Unpaywall   reports that exact doi as "closed". It does not hold it.
    Sci-Hub     2020 -- inside the dead zone, which starts at 2018/2019.
    Brave       out of prepaid credit.
    OpenAIRE    returns the pdf.

OpenAIRE aggregates repository deposits across Europe and beyond. It is free,
needs no key and meters nothing, which makes it the only route here that cannot
run dry.

QUERIED BY DOI, NEVER BY TITLE. A title query is what made an earlier pdf route
0-for-14 -- "Factor Investing in Emerging Markets" collected "...Emerging Market
Credits", and an NBER paper called "Empirical Asset Pricing via Machine
Learning". A doi is an identifier: the record either is this paper or it is not,
so there is nothing to verify by similarity and nothing to get wrong.

MEASURED YIELD IS LOW: 2 of 35 sampled, with the control (the UCL paper)
passing, so the zeros are real rather than a broken probe. These are
practitioner journals -- far fewer of their authors deposit in university
repositories than in academic economics. Expect single digits. It is worth
running anyway only because it costs nothing but time.

Every file is verified by MAGIC BYTES, and the publisher's own domains are
excluded: a pdf on pm-research.com is the paywall, not a recovery.
"""
import argparse
import json
import pathlib
import re
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "quant-digest/1.0 (mailto:upadhyays1108@gmail.com)"}
API = "https://api.openaire.eu/search/publications"
PDF = re.compile(r"https?://[^\"\\ <>]+\.pdf", re.I)
PUBLISHER = re.compile(r"(pm-research|cfainstitute|tandfonline|jstor|wiley|"
                       r"springer|sciencedirect|sagepub|elsevier|"
                       r"doi\.org/10\.(?:3905|2469))", re.I)


def candidates(doi, tries=3):
    """Repository pdf urls for this exact doi, or None if the api failed.

    None is not "no pdf" -- the caller must not record a miss for it."""
    u = "{}?doi={}&format=json&size=5".format(API, urllib.parse.quote_plus(doi))
    for i in range(tries):
        try:
            raw = urllib.request.urlopen(
                urllib.request.Request(u, headers=UA), timeout=60).read()
            s = raw.decode("utf-8", "replace")
            out, seen = [], set()
            for x in PDF.findall(s):
                x = x.rstrip(".,);\"'")
                if PUBLISHER.search(x) or x in seen:
                    continue
                seen.add(x)
                out.append(x)
            return out
        except Exception:                                      # noqa: BLE001
            time.sleep(2 * (i + 1))
    return None


def grab(url, timeout=90):
    try:
        r = urllib.request.urlopen(
            urllib.request.Request(url, headers=UA), timeout=timeout)
        b = r.read(60 * 1024 * 1024)
        return b if b[:4] == b"%PDF" else None
    except Exception:                                          # noqa: BLE001
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--papers", default="export/_still_lacking.json")
    ap.add_argument("--out-dir", default="export/repo_versions")
    ap.add_argument("--state", default="export/_openaire_state.json")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--checkpoint-every", type=int, default=25)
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

    got = sum(1 for v in state.values() if v == "OK")
    for i, r in enumerate(todo, 1):
        doi = r["doi"]
        dest = out_dir / (doi.replace("/", "_") + ".pdf")
        if dest.exists():
            state[doi] = "OK"
            continue
        urls = candidates(doi)
        if urls is None:
            print("  [{}/{}] API FAIL -- pausing".format(i, len(todo)),
                  flush=True)
            time.sleep(20)
            continue
        if not urls:
            state[doi] = "no_repo_copy"
        else:
            saved = False
            for u in urls[:3]:
                b = grab(u)
                if b:
                    dest.write_bytes(b)
                    state[doi] = "OK"
                    got += 1
                    saved = True
                    print("  [{}/{}] OK   {:30s} {:5.1f} MB  {}".format(
                        i, len(todo), doi, len(b) / 1048576, u[:52]),
                        flush=True)
                    break
                time.sleep(a.delay)
            if not saved:
                state[doi] = "pdf_unfetchable"
        if i % a.checkpoint_every == 0:
            sp.write_text(json.dumps(state), encoding="utf-8")
            print("  [{}/{}] kept={} ({:.1%})".format(
                i, len(todo), got, got / i), flush=True)
        time.sleep(a.delay)

    sp.write_text(json.dumps(state), encoding="utf-8")
    n = len(todo) or 1
    print("\n  {} pdfs in {}  ({:.1%} of {} attempted)"
          .format(got, out_dir, got / n, len(todo)), flush=True)


if __name__ == "__main__":
    main()
