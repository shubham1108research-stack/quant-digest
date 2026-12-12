#!/usr/bin/env python3
"""Fetch the core papers that already carry an open-access pdf_url.

    python tools/fetch_core_oa.py --limit 25     # measure
    python tools/fetch_core_oa.py                # full pass, resumable

343 of the 1,546 missing core author papers have a `pdf_url` in
`core_author_papers.csv`, and 326 are `oa_status` green/gold/hybrid -- OpenAlex
says a free copy exists at a known address. No searching, no title matching, no
identity problem: either the url returns that paper's pdf or it does not.

Why they are still missing despite having a url: stream 1 either never attempted
them (it was scoped to `downloadable=1`) or recorded `not_pdf` / `gated` --
statuses that describe what a publisher's website did on one day, not whether
the url works now.

VERIFIED TWICE, because a url is not evidence:

  * MAGIC BYTES. A dead media link returning a 280 KB HTML error page from a url
    ending `.pdf` is routine -- Acadian's do exactly that. Content-type lies in
    both directions, so only `%PDF-` counts.
  * TITLE IN PAGE 1. A pdf_url can point at a publisher's landing-page export,
    a cover sheet, or an entirely different article. Reading the first page and
    looking for the title is the check that caught 14 wrong papers when a
    title-similarity score on search results did not.

A paper whose url yields the wrong pdf is recorded `wrong_paper`, NOT a miss --
the distinction matters if anyone later wonders whether to retry it.
"""
import argparse
import collections
import csv
import io
import json
import pathlib
import re
import sys
import time

import requests

try:
    from pypdf import PdfReader
except ImportError:                                            # noqa: BLE001
    from PyPDF2 import PdfReader

sys.path.insert(0, "tools")

csv.field_size_limit(10 ** 8)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"}
WIN_BAD = re.compile(r'[<>:"|?*\x00-\x1f]')


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def safe_name(doi):
    return WIN_BAD.sub("-", doi.replace("/", "_"))[:180]


def held():
    """Every uid with passages anywhere, catalog or isolated run."""
    import pyarrow.parquet as pq
    import safe_parquet as SP
    out = set()
    for p in pathlib.Path("export").rglob("*passages*.parquet"):
        try:
            out |= {x.lower() for x in
                    pq.read_table(p, columns=["uid"]).column("uid").to_pylist()}
        except Exception:                                      # noqa: BLE001
            pass
    for d in pathlib.Path("export").rglob("*passages*"):
        if d.is_dir():
            t = SP.read(d, columns=["uid"])
            if t is not None:
                out |= {x.lower() for x in t.column("uid").to_pylist()}
    return out


def check(data, title):
    """(ok, why). Magic bytes first, then the title in page 1."""
    if data[:4] != b"%PDF":
        return False, "not_pdf"
    if not title:
        return True, "no_title_to_check"
    try:
        txt = " ".join((PdfReader(io.BytesIO(data)).pages[0]
                        .extract_text() or "").split())
    except Exception:                                          # noqa: BLE001
        return False, "unparseable"
    key = " ".join(norm(title).split()[:6])
    if not key:
        return True, "no_title_to_check"
    if key in norm(txt):
        return True, "title_matched"
    # a scan has no text at all -- that is not evidence of the wrong paper
    return (True, "no_text_layer") if len(txt) < 120 else (False, "wrong_paper")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", default="export/core_author_papers.csv")
    ap.add_argument("--out-dir", default="export/core_direct")
    ap.add_argument("--state", default="export/_core_direct_state.json")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=0.8)
    ap.add_argument("--checkpoint-every", type=int, default=25)
    a = ap.parse_args()

    have = held()
    rows, seen = [], set()
    for r in csv.DictReader(open(a.core, encoding="utf-8-sig")):
        uid = r["uid"].lower()
        if uid in seen or uid in have or not r.get("pdf_url"):
            continue
        seen.add(uid)
        rows.append({"uid": r["uid"], "doi": r["uid"][4:] if
                     r["uid"].startswith("doi:") else r["uid"],
                     "title": r.get("title") or "", "url": r["pdf_url"],
                     "oa": r.get("oa_status") or ""})

    out_dir = pathlib.Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sp = pathlib.Path(a.state)
    state = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    names_p = out_dir / "_names.json"
    names = (json.loads(names_p.read_text(encoding="utf-8"))
             if names_p.exists() else {})

    todo = [r for r in rows if r["uid"] not in state]
    if a.limit:
        todo = todo[:a.limit]
    print("{:,} missing core papers carry a pdf_url; {:,} probed; {:,} to do"
          .format(len(rows), len(state), len(todo)), flush=True)

    t = collections.Counter()
    got = sum(1 for v in state.values() if v == "OK")
    s = requests.Session()
    for i, r in enumerate(todo, 1):
        dest = out_dir / (safe_name(r["doi"]) + ".pdf")
        if dest.exists():
            state[r["uid"]] = "OK"
            continue
        try:
            resp = s.get(r["url"], headers=UA, timeout=75)
        except Exception as e:                                 # noqa: BLE001
            state[r["uid"]] = "conn_" + type(e).__name__
            t["conn"] += 1
            continue
        if resp.status_code != 200:
            state[r["uid"]] = "http_{}".format(resp.status_code)
            t["http"] += 1
        else:
            ok, why = check(resp.content, r["title"])
            if ok:
                dest.write_bytes(resp.content)
                names[dest.stem] = r["doi"]
                state[r["uid"]] = "OK"
                got += 1
                t[why] += 1
                print("  [{}/{}] OK   {:30s} {:5.1f} MB  {}".format(
                    i, len(todo), r["doi"][:30],
                    len(resp.content) / 1048576, why), flush=True)
            else:
                state[r["uid"]] = why
                t[why] += 1
        if i % a.checkpoint_every == 0:
            sp.write_text(json.dumps(state), encoding="utf-8")
            names_p.write_text(json.dumps(names), encoding="utf-8")
            print("  [{}/{}] kept={} ({:.1%})".format(
                i, len(todo), got, got / i), flush=True)
        time.sleep(a.delay)

    sp.write_text(json.dumps(state), encoding="utf-8")
    names_p.write_text(json.dumps(names), encoding="utf-8")
    n = len(todo) or 1
    print("\n  {} pdfs in {}  ({:.1%} of {} attempted)"
          .format(got, out_dir, got / n, len(todo)), flush=True)
    print("  outcomes:", dict(t.most_common()), flush=True)


if __name__ == "__main__":
    main()
