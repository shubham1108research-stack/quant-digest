#!/usr/bin/env python3
"""Build the work list: every core author paper we do NOT yet hold.

    python tools/build_core_todo.py

Writes two files, because the two recovery tools take different shapes:

    export/_core_todo.json       classified.json shape (uid/status/note/title)
                                 -> tools/scihub_recover.py
    export/_core_todo_ddg.json   {doi,title} list
                                 -> tools/ddg_recover.py

"Do not hold" is decided by scanning EVERY passages parquet in export/, not
just export/catalog/. Reading only the catalog once produced a core-coverage
figure of 3.3% when the truth was 36.4%, because the four stream-1 parquets
live outside it.

Every missing paper is written with status "unresolved" regardless of what
stream 1 recorded. That is deliberate: `scihub_recover.targets()` selects on
that status, and the ORIGINAL status is not evidence about Sci-Hub. A row
marked `gated` means a publisher's paywall refused a browser; `not_pdf` means a
url served HTML; `no_free_copy` means no OPEN copy was found. None of them
asked whether Sci-Hub holds the DOI, so none of them should exclude a paper
from being asked now. The original status is preserved in `orig_status` for
reporting.
"""
import argparse
import csv
import json
import pathlib

import pyarrow.parquet as pq

csv.field_size_limit(10 ** 8)


def held():
    out = set()
    for p in pathlib.Path("export").rglob("*passages*.parquet"):
        out |= {x.lower() for x in
                pq.read_table(p, columns=["uid"]).column("uid").to_pylist()}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", default="export/core_author_papers.csv")
    ap.add_argument("--manifest", default="export/stream1/manifest.json")
    ap.add_argument("--out", default="export/_core_todo.json")
    ap.add_argument("--out-ddg", default="export/_core_todo_ddg.json")
    a = ap.parse_args()

    have = held()
    core = {}
    for r in csv.DictReader(open(a.core, encoding="utf-8-sig")):
        core.setdefault(r["uid"].lower(), r)

    prior = {}
    mp = pathlib.Path(a.manifest)
    if mp.exists():
        for r in json.load(open(mp, encoding="utf-8")):
            prior[(r.get("uid") or "").lower()] = r.get("status") or ""

    # anything already probed by a sci-hub run is not re-queued
    probed = set()
    for s in ("export/_core_scihub_state.json", "export/_scihub_state.json"):
        p = pathlib.Path(s)
        if p.exists():
            probed |= {("doi:" + k).lower()
                       for k in json.loads(p.read_text(encoding="utf-8"))}

    todo, ddg = [], []
    for uid, r in core.items():
        if uid in have or not uid.startswith("doi:"):
            continue
        doi = uid[4:]
        title = r.get("title") or ""
        orig = prior.get(uid, "never_attempted")
        row = {"uid": uid, "title": title, "status": "unresolved",
               "note": "doi:" + doi.split("/")[0], "orig_status": orig,
               "already_scihub_probed": uid in probed}
        todo.append(row)
        if uid not in probed:
            ddg.append({"doi": doi, "title": title})

    json.dump(todo, open(a.out, "w", encoding="utf-8"), indent=1)
    json.dump(ddg, open(a.out_ddg, "w", encoding="utf-8"), indent=1)

    import collections
    c = collections.Counter(r["orig_status"] for r in todo)
    print("core author papers          : {:,}".format(len(core)))
    print("already held                : {:,}".format(
        sum(1 for u in core if u in have)))
    print("TO RECOVER                  : {:,}".format(len(todo)))
    print()
    print("by what stream 1 recorded:")
    for k, v in c.most_common():
        print("  {:22s} {:,}".format(k, v))
    print()
    print("already probed by a sci-hub run (will skip): {:,}".format(
        sum(1 for r in todo if r["already_scihub_probed"])))
    print("-> {}  ({:,} rows)".format(a.out, len(todo)))
    print("-> {}  ({:,} rows)".format(a.out_ddg, len(ddg)))


if __name__ == "__main__":
    main()
