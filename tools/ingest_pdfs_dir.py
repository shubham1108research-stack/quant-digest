#!/usr/bin/env python3
"""Ingest `pdfs/` as its own stream, with provenance resolved per file.

    python tools/ingest_pdfs_dir.py --limit 30     # measure
    python tools/ingest_pdfs_dir.py                # full pass, resumable

10,538 documents, 12.4 GB, sitting outside every catalog. Provenance is now
established for all of them (see tools/identify_pdfs_dir.py):

    fed_papers   3,385      core_master    282
    urls         2,214      core_author     69
    classified   2,204      core_roster     11
    search_sweep 2,373

The last group is not unknown origin. Their filename prefixes are SEARCH TERMS
rather than sources -- `anomalies_`, `alternative_data_`, `cited_`,
`semantic-scholar_`, `topic-sweep_` -- so they were discovered by topic sweeps
and Semantic Scholar queries. That is stream 2's provenance class exactly, and
labelling it `search_sweep` keeps the distinction visible instead of pretending
the origin is a mystery.

UIDS ARE RESOLVED THROUGH THE MANIFEST, not invented. 8,323 of these filenames
carry no doi, so a hash would be the easy answer -- and would leave every one of
them unjoinable to the rest of the corpus, which is most of their value. Instead
the truncated filename is matched to its manifest row and that row's uid is
used, so a Fed working paper here lands on the same uid it has in
fed_papers.json. Only genuinely unmatched files fall back to
`pdfs:<sha1-of-filename>`, and that prefix marks them as unjoinable on sight.

WHY A SEPARATE DATASET. `export/catalog/pdfs_passages/` rather than merging into
recovered_passages: a document picked up by a topic sweep was chosen by a search
engine ranking, not by independent routes agreeing on it. Mixing those would
destroy the distinction the stream separation exists to preserve.

Writes go through tools/safe_parquet.py -- append-only shards, each verified
before its papers are recorded done. Never append_passages: it rewrites the
whole file every flush and once destroyed 8,697 papers.
"""
import argparse
import collections
import csv
import hashlib
import json
import pathlib
import re
import sys

sys.path.insert(0, "ssrn-pdf-downloader-main/scripts")
sys.path.insert(0, "tools")
import grobid_stage as G                                       # noqa: E402
import text_stage as T                                         # noqa: E402

import safe_parquet as SP                                      # noqa: E402

csv.field_size_limit(10 ** 8)

PFX = 40
PREF = re.compile(r"^(NBER|AQR|BIS[_ ]Working[_ ]Papers|BIS|SSRN|arXiv|"
                  r"FED[- ]Notes|FED-FEDS|FED-IFDP|FED|ECB|IMF|CEPR|VoxEU|"
                  r"RePEc|nep-[a-z]+|topic-sweep|Journal[_ ]of[_ ][A-Za-z]+|"
                  r"Financial[_ ][A-Za-z]+)[_ ]", re.I)
PRECEDENCE = ["core_author", "core_roster", "fed_papers", "core_master",
              "classified", "urls"]


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def uid_from_name(stem):
    if not stem.startswith("doi_"):
        return None
    parts = stem[4:].split("_", 1)
    return "doi:" + parts[0] + "/" + parts[1] if len(parts) == 2 else None


def build_index():
    """prefix -> [(title, manifest, uid)]  and  uid -> manifest."""
    by_pfx, by_uid = {}, {}

    def add(name, rows):
        for r in rows:
            if not isinstance(r, dict):
                continue
            t = norm(r.get("title"))
            u = (r.get("uid") or "").strip()
            if t and len(t) > 18:
                by_pfx.setdefault(t[:PFX], []).append((t, name, u))
            if u:
                by_uid.setdefault(u.lower(), name)

    for f, n in (("export/classified.json", "classified"),
                 ("export/urls.json", "urls"),
                 ("export/fed_papers.json", "fed_papers"),
                 ("export/core_roster_papers.json", "core_roster")):
        p = pathlib.Path(f)
        if not p.exists():
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:                                      # noqa: BLE001
            continue
        add(n, d if isinstance(d, list) else list(d.values()))
    for f, n in (("export/core_author_papers.csv", "core_author"),
                 ("export/core_master.csv", "core_master")):
        if pathlib.Path(f).exists():
            add(n, list(csv.DictReader(open(f, encoding="utf-8-sig"))))
    return by_pfx, by_uid


def held():
    import pyarrow.parquet as pq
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


def resolve(stem, by_pfx, by_uid):
    """(uid, title, source) for one filename."""
    uid = uid_from_name(stem)
    if uid and uid.lower() in by_uid:
        return uid, "", by_uid[uid.lower()]
    key = norm(PREF.sub("", stem.replace("_", " ")))
    cands = by_pfx.get(key[:PFX], [])
    if cands:
        src = next((m for m in PRECEDENCE
                    if any(c[1] == m for c in cands)), cands[0][1])
        # prefer a row from the winning manifest that actually carries a uid
        row = next((c for c in cands if c[1] == src and c[2]),
                   next((c for c in cands if c[1] == src), cands[0]))
        return (row[2] or uid or
                "pdfs:" + hashlib.sha1(stem.encode()).hexdigest()[:16],
                row[0], src)
    return (uid or "pdfs:" + hashlib.sha1(stem.encode()).hexdigest()[:16],
            "", "search_sweep")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="pdfs")
    ap.add_argument("--out", default="export/catalog/pdfs_passages")
    ap.add_argument("--state", default="export/_pdfs_ingest_state.json")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--batch", type=int, default=25)
    ap.add_argument("--no-grobid", action="store_true")
    a = ap.parse_args()

    by_pfx, by_uid = build_index()
    have = held()
    files = sorted(pathlib.Path(a.dir).glob("*.pdf"))
    sp = pathlib.Path(a.state)
    state = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}

    jobs, skipped = [], 0
    for f in files:
        uid, title, src = resolve(f.stem, by_pfx, by_uid)
        if f.name in state:
            continue
        if uid.lower() in have:
            state[f.name] = "already_held"
            skipped += 1
            continue
        jobs.append({"path": str(f), "uid": uid, "title": title or f.stem,
                     "source": src})
    if a.limit:
        jobs = jobs[:a.limit]

    print("{:,} files; {:,} already in the corpus; {:,} to ingest"
          .format(len(files), skipped + sum(
              1 for v in state.values() if v == "already_held"), len(jobs)),
          flush=True)
    print("  sources:", dict(collections.Counter(
        j["source"] for j in jobs).most_common()), flush=True)

    try:
        lk = SP.lock(a.out)
    except SP.Locked as e:
        print("  REFUSING -- {}".format(e))
        return
    use_grobid = (not a.no_grobid) and G.grobid_alive()
    print("  extractor: {}".format("GROBID" if use_grobid else "pymupdf"),
          flush=True)

    out = pathlib.Path(a.out)
    buf, pending, t = [], [], collections.Counter()

    def flush():
        if not buf:
            return
        try:
            p, n = SP.write_shard(buf, out)
            print("      shard {} ({:,} passages)".format(p.name, n), flush=True)
        except Exception as e:                                 # noqa: BLE001
            print("      SHARD FAILED, {} stay pending: {}"
                  .format(len(pending), e), flush=True)
            for k in pending:
                state.pop(k, None)
            buf.clear()
            pending.clear()
            return
        for k in pending:
            state[k] = "OK"
        buf.clear()
        pending.clear()
        sp.write_text(json.dumps(state), encoding="utf-8")

    try:
        for i, j in enumerate(jobs, 1):
            rows, why = None, ""
            if use_grobid:
                try:
                    rows, why = G.extract(j["path"], j["uid"], j["title"])
                except Exception as e:                         # noqa: BLE001
                    rows, why = None, type(e).__name__
            if not rows:
                try:
                    res = T.extract(j["path"], j["uid"], j["title"])
                    rows = res[0] if isinstance(res, tuple) else res
                except Exception as e:                         # noqa: BLE001
                    rows, why = None, "{}/{}".format(why, type(e).__name__)
            name = pathlib.Path(j["path"]).name
            if not rows:
                state[name] = "extract_failed"
                t["failed"] += 1
                continue
            for r in rows:
                r["source"] = j["source"]
            buf.extend(rows)
            pending.append(name)
            t["ok"] += 1
            if i % a.batch == 0:
                flush()
                print("  [{}/{}] ok={} failed={}".format(
                    i, len(jobs), t["ok"], t["failed"]), flush=True)
        flush()
    finally:
        SP.unlock(lk)
        sp.write_text(json.dumps(state), encoding="utf-8")

    tb = SP.read(out, columns=["uid"])
    print("\n  {} ingested, {} failed".format(t["ok"], t["failed"]), flush=True)
    if tb is not None:
        print("  {} now holds {:,} passages / {:,} docs across {} shards"
              .format(a.out, tb.num_rows,
                      len(set(tb.column("uid").to_pylist())),
                      len(list(out.glob("part-*.parquet")))), flush=True)


if __name__ == "__main__":
    main()
