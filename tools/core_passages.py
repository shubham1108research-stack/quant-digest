#!/usr/bin/env python3
"""Write the selected papers' full text into docs/ft/ -- LOCAL ONLY.

WHAT THIS IS FOR. tools/core_ingest.py puts 12,537 papers into the archive,
but 4,706 of them reach it with no abstract at all and every one of them
reaches it with no passages. Ask's full-depth answers, the full-text markers
and BM25 all read docs/ft/, so until the text is there the ingested papers
are titles with metadata. 10,998 of the 12,537 already have extracted body
text sitting in parquet under export/; this moves it into the format the
product reads.

LOCAL ONLY, AND THAT IS THE POINT. docs/ft/ is pulled from R2 at deploy time
and its passages are shipped to the browser and posted to the Ask API, so
anything written here is PUBLISHED. 91.5% of the recovered corpus came from
Sci-Hub (core_scihub 113,668 + scihub 85,066 of 217,165 passages), and
publishing paywalled full text from a public site is not something this repo
is going to do.

So every file this tool writes is recorded in docs/ft/.localonly, and
dbsync._ft_tar EXCLUDES those members from the tarball it uploads. The
exclusion is a list the writer maintains and the pusher reads -- not an
omission, not a .gitignore rule, not a convention someone has to remember.
The effect:

    on this machine   Ask answers at full depth over all of it
    on the public site   only the 2,382 GROBID-parsed papers, as today

EXISTING FILES ARE NEVER OVERWRITTEN. docs/ft/ already holds 2,382 papers
parsed by the official fulltext.py path, and those ARE pushable. Rewriting
one as a local-only file would quietly move a paper from the published set
to the local set, shrinking the pushed corpus -- exactly what ftpush's
SHRINK_OK guard exists to catch. Any uid that already has a file is skipped.

THE UID REMAP MATTERS HERE. Passages are keyed by POOL uid; the archive
accepted a different uid for 15 papers (an arXiv DataCite DOI belongs in the
arxiv: namespace, and 4 title-hash uids had a real DOI all along). Files are
named for the ARCHIVE uid via export/core_ingest_uidmap.json, or their text
would sit under a uid no archive row has and nothing would ever read it.

ONE STORE AT A TIME, because the body-text corpus is 1.3M passages and
holding it would cost several GB. Pass 1 counts passages per uid per store
and picks the richest store for each paper -- the same paper is often in
both a run directory and the catalog, and merging them would duplicate text.
Pass 2 then reads one store at a time and writes only the papers that store
won.

    python tools/core_passages.py --dry-run
    python tools/core_passages.py
"""

import argparse
import collections
import glob
import io
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import pyarrow.parquet as pq                                   # noqa: E402

from progress import Progress                                  # noqa: E402

OUT = pathlib.Path("export")
FT = pathlib.Path("docs/ft")
SELECTED = OUT / "core_selected.csv"
UIDMAP = OUT / "core_ingest_uidmap.json"
LOCALONLY = FT / ".localonly"
INDEX = FT / "index.json"


def log(m):
    print(m, flush=True)


def _safe(uid):
    """Byte-for-byte the name fulltext.py:_safe produces."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", uid)[:120]


def _stores():
    """Body-text stores only -- same list as core_select.py, same reasons."""
    paths = sorted(glob.glob(str(OUT / "**" / "passages.parquet"), recursive=True))
    paths += sorted(glob.glob(str(OUT / "catalog" / "papers" / "*.parquet")))
    paths += sorted(glob.glob(str(OUT / "catalog" / "recovered_passages" / "*.parquet")))
    for name in ("fulltext_passages.parquet", "article_passages.parquet"):
        p = OUT / "catalog" / name
        if p.exists():
            paths.append(str(p))
    return paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not SELECTED.exists():
        raise SystemExit(f"[pass] REFUSING -- {SELECTED} missing. "
                         f"Run tools/core_select.py first.")
    stores = _stores()
    if not stores:
        raise SystemExit("[pass] REFUSING -- no body-text store found under "
                         "export/. Nothing would be written and the run would "
                         "look like a success.")

    import csv
    rows = list(csv.DictReader(io.open(SELECTED, encoding="utf-8", newline="")))
    want = {r["uid"]: r for r in rows if r.get("has_fulltext") == "1"}
    remap = (json.loads(UIDMAP.read_text(encoding="utf-8"))
             if UIDMAP.exists() else {})
    log(f"[pass] {len(want):,} selected papers have body text · "
        f"{len(remap)} uid(s) remapped · {len(stores)} stores")
    if not UIDMAP.exists():
        log("[pass] NOTE: no uidmap yet (core_ingest has not run). The 15 "
            "remapped papers will be named for their POOL uid and will not "
            "match their archive row. Run core_ingest first for those.")

    FT.mkdir(parents=True, exist_ok=True)
    on_disk = {f.stem for f in FT.glob("*.json") if f.stem != "index"}
    log(f"[pass] docs/ft already holds {len(on_disk):,} papers -- never overwritten")

    # ---------------------------------------------------- pass 1: who wins
    best = {}                       # uid -> (n_passages, store)
    prog = Progress(len(stores), "pass1-count", every_s=20)
    for p in stores:
        try:
            uids = pq.read_table(p, columns=["uid"])["uid"].to_pylist()
        except Exception as e:                                # noqa: BLE001
            log(f"[pass] !! unreadable, SKIPPED {p} ({type(e).__name__})")
            prog.tick()
            continue
        c = collections.Counter(u for u in uids if u in want)
        for u, n in c.items():
            if n > best.get(u, (0, None))[0]:
                best[u] = (n, p)
        prog.tick()
    prog.done()

    todo = {u: s for u, (n, s) in best.items()
            if _safe(remap.get(u, u)) not in on_disk}
    skipped = len(best) - len(todo)
    log(f"[pass] {len(best):,} papers found in the stores · "
        f"{skipped:,} already in docs/ft (skipped) · {len(todo):,} to write")
    missing = len(want) - len(best)
    if missing:
        log(f"[pass] {missing:,} selected papers marked has_fulltext but not "
            f"found in any store -- worth investigating, not written")

    if args.dry_run:
        tot = sum(best[u][0] for u in todo)
        log(f"[pass] would write {len(todo):,} files, {tot:,} passages, "
            f"~{tot*1200/1e6:.0f} MB")
        log("[pass] --dry-run: nothing written")
        return 0

    # ------------------------------------------- pass 2: write, store by store
    by_store = collections.defaultdict(set)
    for u, s in todo.items():
        by_store[s].add(u)

    written, n_pass = [], 0
    prog = Progress(len(by_store), "pass2-write", every_s=20)
    for s, uids in by_store.items():
        try:
            t = pq.read_table(s, columns=["uid", "title", "section", "seq", "text"])
        except Exception as e:                                # noqa: BLE001
            log(f"[pass] !! unreadable on second read, SKIPPED {s} "
                f"({type(e).__name__})")
            prog.tick()
            continue
        grouped = collections.defaultdict(list)
        for u, ti, sec, sq, tx in zip(t["uid"].to_pylist(),
                                      t["title"].to_pylist(),
                                      t["section"].to_pylist(),
                                      t["seq"].to_pylist(),
                                      t["text"].to_pylist()):
            if u in uids and (tx or "").strip():
                grouped[u].append((sq if sq is not None else 0,
                                   (sec or "").strip(), tx, ti))
        for u, items in grouped.items():
            items.sort(key=lambda x: x[0])
            aid = remap.get(u, u)
            title = (want[u].get("title") or items[0][3] or "").strip()
            doc = {"uid": aid, "title": title, "n": len(items),
                   "p": [{"s": sec, "t": tx} for _, sec, tx, _ in items],
                   # so a reader can tell where this came from and that it
                   # is not part of the published corpus
                   "local": 1, "src": pathlib.Path(s).parent.name}
            name = _safe(aid) + ".json"
            (FT / name).write_text(json.dumps(doc, ensure_ascii=False),
                                   encoding="utf-8")
            written.append(name)
            n_pass += len(items)
        prog.tick()
    prog.done()
    log(f"[pass] wrote {len(written):,} files · {n_pass:,} passages")

    # ------------------------------------------------- the exclusion list
    prev = set()
    if LOCALONLY.exists():
        prev = {ln.strip() for ln in
                LOCALONLY.read_text(encoding="utf-8").splitlines() if ln.strip()}
    allnames = sorted(prev | set(written))
    LOCALONLY.write_text("\n".join(allnames) + "\n", encoding="utf-8")
    log(f"[pass] {LOCALONLY} now lists {len(allnames):,} files that "
        f"dbsync._ft_tar must never upload")

    # index.json covers EVERYTHING on disk, because it is read locally.
    # _ft_tar substitutes a filtered index into the tarball.
    have, pdfs = [], {}
    for f in sorted(FT.glob("*.json")):
        if f.stem == "index":
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except Exception:                                     # noqa: BLE001
            continue
        have.append(j.get("uid") or f.stem)
        if j.get("pdf"):
            pdfs[j.get("uid") or f.stem] = j["pdf"]
    INDEX.write_text(json.dumps({"n": len(have), "uids": have, "pdfs": pdfs}),
                     encoding="utf-8")
    log(f"[pass] rebuilt {INDEX} -- {len(have):,} papers (local view)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
