#!/usr/bin/env python3
"""Extract the recovered PDFs into their OWN parquet.

    python tools/ingest_recovered.py --limit 20     # try it on a few
    python tools/ingest_recovered.py                # full pass, resumable

A SEPARATE CATALOG, ON PURPOSE. These papers are a different provenance class
from everything else in the corpus and the difference cannot be recovered once
merged. `fulltext_passages.parquet` holds papers reached through the citation
graph, chosen because independent routes agreed on them. These were reached by
doi through Sci-Hub, or by matching an author's working paper, or by finding a
pdf a search engine happened to surface -- and a third of them are the
PUBLISHER'S typeset version rather than an author manuscript. Keeping them apart
means a query can always ask "how did this text get here".

`source` records which route produced each file, so the split stays visible
inside the catalog too:

    core_direct  fetched straight from the `pdf_url` OpenAlex records on the
                 core list -- only 45 of 343 worked (112 of those urls 403 and
                 87 serve HTML), so that flag is unreliable in both directions
    core_scihub  a core-author paper, by doi -- the 1,304 stream-1 rows left
                 `unresolved` by the search cap, which the JPM/FAJ run never
                 saw because it was filtered to two publishers
    core_websearch  a core-author paper found by DuckDuckGo after Sci-Hub
                 missed it -- 21.8% on those misses, mostly author faculty
                 pages, five times the rate seen on practitioner journals
    scihub       the published article, by doi
    ssrn         an author's working paper, author-verified through Crossref
    arxiv        a preprint the paper's own S2 record pointed to
    authorsite   a pdf on an author's personal site
    websearch    a pdf found by DuckDuckGo and verified by reading page 1

WRITES ARE APPEND-ONLY SHARDS, never a rewrite. `grobid_stage.append_passages`
reads and rewrites the ENTIRE parquet on every flush -- ~350 full rewrites of an
84 MB file over an 8,800-paper run, each one a window in which the whole corpus
is a partial file. One stray `rm` of the `.part` during such a window destroyed
8,697 papers and ~215,000 passages: valid PAR1 magic at both ends, thrift footer
gone, twelve hours of GROBID unrecoverable.

`tools/safe_parquet.py` replaces it. Each flush writes a NEW shard and existing
shards are only ever opened read-only, so the worst any crash can cost is the
25 papers in flight. Every shard is read back before its papers are recorded
done, and a lock file stops a second writer from interleaving. pyarrow reads the
shard directory as one table, so nothing downstream needs a merge step.

GROBID FIRST, pymupdf SECOND. GROBID gives real section structure and formula
detection; text_stage is a plain-text fallback for the files it refuses. Which
one ran is recorded per row by the existing `extractor` column.
"""
import argparse
import json
import pathlib
import re
import sys
import time
import traceback

sys.path.insert(0, "ssrn-pdf-downloader-main/scripts")
import grobid_stage as G                                       # noqa: E402
import text_stage as T                                         # noqa: E402

sys.path.insert(0, "tools")
import safe_parquet as SP                                      # noqa: E402

SOURCES = [("export/core_direct", "core_direct"),
           ("export/core_scihub", "core_scihub"),
           ("export/core_websearch", "core_websearch"),
           ("export/scihub_versions", "scihub"),
           ("export/ssrn_versions", "ssrn"),
           ("export/arxiv_versions", "arxiv"),
           ("export/authorsite_versions", "authorsite"),
           ("export/websearch_versions", "websearch")]


def titles_by_doi(manifest):
    out = {}
    for r in json.load(open(manifest, encoding="utf-8")):
        uid = r.get("uid") or ""
        if uid.startswith("doi:"):
            out[uid[4:]] = r.get("title") or ""
    return out


def ssrn_titles(csv_path):
    """SSRN files are named by abstract id, not doi -- map them back."""
    import csv
    out = {}
    p = pathlib.Path(csv_path)
    if not p.exists():
        return out
    for r in csv.DictReader(open(p, encoding="utf-8-sig")):
        if r.get("ssrn_id"):
            out[r["ssrn_id"]] = (r.get("doi") or "", r.get("title") or "")
    return out


def jobs(manifest, ssrn_csv):
    by_doi = titles_by_doi(manifest)
    by_ssrn = ssrn_titles(ssrn_csv)
    out = []
    for d, src in SOURCES:
        p = pathlib.Path(d)
        if not p.exists():
            continue
        # Written by scihub_recover when a doi contains characters Windows
        # forbids (':', '<', '>' -- old Wiley SICI dois are full of them).
        # The filename cannot be inverted in those cases, so trust the map.
        nm = p / "_names.json"
        names = (json.loads(nm.read_text(encoding="utf-8"))
                 if nm.exists() else {})
        for f in sorted(p.glob("*.pdf")):
            stem = f.stem
            if src == "ssrn":
                doi, title = by_ssrn.get(stem, ("", ""))
                if not doi:
                    continue
            else:
                doi = names.get(stem) or stem.replace("_", "/", 1)
                title = by_doi.get(doi, "")
            out.append({"path": str(f), "doi": doi, "uid": "doi:" + doi,
                        "title": title, "source": src})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="export/classified.json")
    ap.add_argument("--ssrn-csv", default="export/ssrn_recovered_strict.csv")
    ap.add_argument("--out",
                    default="export/catalog/recovered_passages",
                    help="a DIRECTORY of shards, not a file")
    ap.add_argument("--state", default="export/_ingest_state.json")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--batch", type=int, default=25,
                    help="passages are flushed to parquet every N papers; the "
                         "whole file is rewritten each flush, so do not set "
                         "this to 1")
    ap.add_argument("--no-grobid", action="store_true")
    a = ap.parse_args()

    todo_all = jobs(a.manifest, a.ssrn_csv)
    sp = pathlib.Path(a.state)
    state = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    todo = [j for j in todo_all if j["uid"] not in state]
    if a.limit:
        todo = todo[:a.limit]

    try:
        lk = SP.lock(a.out)
    except SP.Locked as e:
        print("  REFUSING TO START -- {}".format(e))
        return
    use_grobid = (not a.no_grobid) and G.grobid_alive()
    print("{:,} pdfs on disk; {:,} already ingested; {:,} to do"
          .format(len(todo_all), len(state), len(todo)), flush=True)
    print("extractor: {}".format("GROBID" if use_grobid else "pymupdf only"),
          flush=True)

    buf, done, failed = [], 0, 0
    out_path = pathlib.Path(a.out)
    pending = []          # uids whose rows are in buf but not yet on disk

    def flush():
        """Shard first, THEN record the papers as done.

        Order matters: if the shard fails to verify, those papers must stay
        pending so the next run redoes them. Recording state first would mark
        them complete against a file that does not exist.
        """
        if not buf:
            return
        try:
            path, n = SP.write_shard(buf, out_path)
            print("      shard {} ({:,} passages)".format(path.name, n),
                  flush=True)
        except Exception as e:                                 # noqa: BLE001
            print("      SHARD FAILED -- {} papers stay pending: {}"
                  .format(len(pending), e), flush=True)
            for u in pending:
                state.pop(u, None)
            buf.clear()
            pending.clear()
            return
        for u in pending:
            state[u] = "OK"
        buf.clear()
        pending.clear()
        sp.write_text(json.dumps(state), encoding="utf-8")

    for i, j in enumerate(todo, 1):
        # BOTH extractors return (passages, error), not a bare list. Assigning
        # the tuple straight to `rows` iterates it as [list, str] and fails on
        # the first row with "list indices must be integers".
        rows, why = None, ""
        if use_grobid:
            try:
                rows, why = G.extract(j["path"], j["uid"], j["title"])
            except Exception as e:                             # noqa: BLE001
                rows, why = None, type(e).__name__
        if not rows:
            try:
                res = T.extract(j["path"], j["uid"], j["title"])
                rows = res[0] if isinstance(res, tuple) else res
            except Exception as e:                             # noqa: BLE001
                rows, why = None, "{} / {}".format(why, type(e).__name__)
        if not rows:
            state[j["uid"]] = "extract_failed"
            failed += 1
            print("  [{}/{}] FAIL {:38s} {}".format(
                i, len(todo), j["doi"][:38], (why or "")[:40]), flush=True)
            continue
        for r in rows:
            r["source"] = j["source"]
        buf.extend(rows)
        pending.append(j["uid"])
        done += 1
        if i % a.batch == 0:
            flush()
            print("  [{}/{}] ok={} failed={}".format(i, len(todo), done, failed),
                  flush=True)
    flush()
    print("\n  {} papers ingested, {} failed -> {}".format(done, failed, out_path),
          flush=True)
    SP.unlock(lk)
    t = SP.read(out_path, columns=["uid"])
    if t is not None:
        n_sh = len(list(out_path.glob("part-*.parquet")))
        print("  dataset now holds {:,} passages across {} shards"
              .format(t.num_rows, n_sh), flush=True)


if __name__ == "__main__":
    main()
