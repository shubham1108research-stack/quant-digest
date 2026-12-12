#!/usr/bin/env python3
"""Re-extract core papers whose PDF downloaded but whose extraction errored.

    python tools/retry_failed_extracts.py

141 core author papers are `status: ok` in the stream-1 manifest -- the file
came down, `bytes` is recorded -- but `fulltext: error`, almost all of them
`RuntimeError: grobid HTTP 500`. GROBID refused the file that day. Nothing is
wrong with the PDFs and nothing needs downloading again.

Two things make the retry worth running rather than pointless:

  * GROBID 500s are frequently transient -- the run that produced these was the
    one where 6 workers died at 0.46 GB free with GROBID holding 3.34 GB.
  * If GROBID still refuses, `text_stage` (pymupdf) now takes over. The
    original run had no fallback, so a GROBID refusal meant no text at all.

MATCHED BY TITLE, because these PDFs are named `<SOURCE>_<Title>.pdf` rather
than by uid, and the manifest records no path. That is normally a bad way to
identify a paper -- it passed 14 wrong papers in this project -- but here the
candidate set is one directory of papers we ourselves downloaded for these
uids, not an open web search, and the source prefix is stripped before
comparing. A miss just means no retry for that paper.
"""
import argparse
import collections
import json
import pathlib
import re
import sys

sys.path.insert(0, "ssrn-pdf-downloader-main/scripts")
sys.path.insert(0, "tools")
import grobid_stage as G                                       # noqa: E402
import text_stage as T                                         # noqa: E402

PREF = re.compile(r"^(NBER|AQR|BIS[_ ]Working[_ ]Papers|BIS|SSRN|arXiv|"
                  r"FED[- ]Notes|FED|ECB|IMF|CEPR|VoxEU|RePEc|nep-[a-z]+|"
                  r"Journal[_ ]of[_ ][A-Za-z]+)[_ ]", re.I)


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def key(p):
    return norm(PREF.sub("", p.stem.replace("_", " ")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="export/stream1/manifest.json")
    ap.add_argument("--pdf-dir", default="export/stream1/pdfs")
    ap.add_argument("--out", default="export/catalog/recovered_passages.parquet")
    ap.add_argument("--state", default="export/_retry_extract_state.json")
    a = ap.parse_args()

    files = {}
    for p in pathlib.Path(a.pdf_dir).glob("*.pdf"):
        files.setdefault(key(p), p)

    todo = {r["uid"].lower() for r in
            json.load(open("export/_core_todo.json", encoding="utf-8"))
            if r["orig_status"] == "ok"}
    rows = [r for r in json.load(open(a.manifest, encoding="utf-8"))
            if r["uid"].lower() in todo]

    sp = pathlib.Path(a.state)
    state = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    out_path = pathlib.Path(a.out)
    use_grobid = G.grobid_alive()
    print("{} papers to retry; grobid {}".format(
        len(rows), "up" if use_grobid else "DOWN (pymupdf only)"), flush=True)

    buf, t = [], collections.Counter()
    for i, r in enumerate(rows, 1):
        uid = r["uid"]
        if uid in state:
            continue
        f = files.get(norm(r.get("title")))
        if not f:
            state[uid] = "pdf_not_found"
            t["pdf_not_found"] += 1
            continue
        got, why = None, ""
        if use_grobid:
            try:
                got, why = G.extract(str(f), uid, r.get("title") or "")
            except Exception as e:                             # noqa: BLE001
                got, why = None, type(e).__name__
        if not got:
            try:
                res = T.extract(str(f), uid, r.get("title") or "")
                got = res[0] if isinstance(res, tuple) else res
                if got:
                    t["via_pymupdf"] += 1
            except Exception as e:                             # noqa: BLE001
                why = "{} / {}".format(why, type(e).__name__)
        if not got:
            state[uid] = "extract_failed"
            t["extract_failed"] += 1
            print("  [{}/{}] FAIL {:34s} {}".format(
                i, len(rows), uid[:34], why[:36]), flush=True)
            continue
        for x in got:
            x["source"] = "stream1_retry"
        buf.extend(got)
        state[uid] = "OK"
        t["OK"] += 1
        if len(buf) > 1500:
            G.append_passages(buf, path=out_path)
            buf.clear()
            sp.write_text(json.dumps(state), encoding="utf-8")
    if buf:
        G.append_passages(buf, path=out_path)
    sp.write_text(json.dumps(state), encoding="utf-8")
    print("\n  recovered {} of {}  ({} needed the pymupdf fallback)"
          .format(t["OK"], len(rows), t["via_pymupdf"]), flush=True)
    print("  pdf not found {}  extract failed {}".format(
        t["pdf_not_found"], t["extract_failed"]), flush=True)


if __name__ == "__main__":
    main()
