#!/usr/bin/env python3
"""Insert the selected pool papers into the archive so the product can see them.

WHAT THIS CLOSES. tools/core_select.py chooses 12,537 papers out of the
230,901-paper pool (see its docstring for why those). Until they are rows in
state.db they do not exist as far as the digest is concerned: not searchable,
not LLM-scored, absent from the portal, from Monthly and from Ask. The pool
has been a set of files in export/ since August.

RUN THIS IN CI, NOT LOCALLY -- the one thing to get right.

    The authoritative state.db lives in R2. A developer checkout holds
    whatever `dbsync.py pull` last fetched, which on this machine is
    2026-08-25. Ingesting into that stale copy and pushing would discard
    every item the digest has collected since. So the real run is
    pull -> ingest -> push inside one job, where the credentials are:

        python tools/dbsync.py pull
        python tools/core_ingest.py
        python tools/dbsync.py push

    --db exists so the insert can be rehearsed against a COPY, which is how
    this tool was validated. It is not a way to do the real ingest locally.

WHY INSERTING IS SAFE TO REPEAT. store.save uses INSERT OR IGNORE and
store.filter_new drops uids the archive already holds, so a second run adds
nothing and changes no existing row. An interrupted run is resumed by
re-running it. Nothing here UPDATEs, so no LLM score can be overwritten.

THE UID NAMESPACE, WHICH IS WHERE THIS WOULD GO WRONG QUIETLY. The archive
derives a uid from the item via store.make_uid rather than trusting one it
is handed, and for 15 of the 12,537 it disagrees with the pool. 11 are an
arXiv DataCite DOI (10.48550/arxiv.X) belonging in the "arxiv:" namespace,
or the same paper collected straight from arXiv would never dedup against
it; 4 are t:<title-hash> rows that carry a DOI all along.

    BUT A REMAP MUST NOT OUTVOTE AN EXISTING ROW. filter_new dedups on the
    DERIVED uid, so a paper the archive already holds under its POOL uid
    becomes invisible to it the moment the uid changes -- and is inserted a
    second time. All 4 of the title-hash papers are already held under
    exactly that hash, so all 4 remaps are CANCELLED and the papers dropped:
    a paper already in the archive is not new whatever we would rather call
    it. See the check beside filter_new.

The surviving map is written to export/core_ingest_uidmap.json because the
full-text passages are keyed by POOL uid, and tools/core_passages.py must
file those papers' text under the uid an archive row actually has.

SECTION "1", DELIBERATELY. main.py:164 excludes section "4" from the research
path, so "4" would ingest 12,537 papers that never get scored. Section 1 is
where tools/ingest_classics.py puts classic:cited -- canonical papers reached
through the citation graph, which is what these are.

THE PAYLOAD, AND WHY IT EXISTS. CI gets export/ files as GitHub artifacts,
never from git -- export/ is ignored. core_selected.csv is 4.9 MB and ships
fine; core_master.ndjson, which holds the abstracts and author lists, is
639 MB and does not. So the join is done ONCE on a machine that has both,
and its result -- just the 12,537 records, just the fields _build reads --
is written as a self-contained payload of roughly 30 MB that CI can carry:

    python tools/core_ingest.py --write-payload       # here, where export/ lives
    python tools/core_ingest.py --payload <file>      # in CI, no ndjson needed

    python tools/core_ingest.py --dry-run
    python tools/core_ingest.py --db copy.db            # rehearsal only
    python tools/core_ingest.py                        # in CI, between pull and push
"""

import argparse
import collections
import csv
import io
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import store                                                   # noqa: E402
from progress import Progress                                  # noqa: E402

OUT = pathlib.Path("export")
SELECTED = OUT / "core_selected.csv"
NDJSON = OUT / "core_master.ndjson"
UIDMAP = OUT / "core_ingest_uidmap.json"
PAYLOAD = OUT / "core_ingest_payload.ndjson"

# The only fields _build reads out of the enrichment record. Writing just
# these is what takes the payload from 639 MB to ~30 MB.
PAYLOAD_FIELDS = ("uid", "abstract", "tldr", "authors", "keywords", "pdf_url")

SOURCE = "core_selection"
SECTION = "1"

# Pool columns worth carrying into meta. Deliberately not the whole row:
# held and rank are artefacts of a particular compile, and n_routes/
# seed_indegree say nothing a reader or the scorer can use.
KEEP = ("sleeve", "family", "tag", "found_by", "cites", "cites_per_year",
        "s2_cites", "influential", "fwci", "pctl", "fwd_citers", "pagerank",
        "topic", "subfield", "field", "oa_status", "downloadable",
        "openalex_id", "n_passages", "has_fulltext", "in_roster")


def log(m):
    print(m, flush=True)


def _require(*paths):
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        raise SystemExit(f"[ingest] REFUSING -- missing input(s): "
                         f"{', '.join(missing)}")


def _enrich(uids, src=None):
    """Stream the 639 MB extract for the abstract/authors the CSV lacks.

    src lets CI read the ~30 MB payload instead; the format is the same
    ndjson keyed by uid, so nothing else changes.
    """
    want = set(uids)
    got = {}
    with io.open(src or NDJSON, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:                                 # noqa: BLE001
                continue
            u = r.get("uid")
            if u not in want:
                continue
            got[u] = r
            if len(got) == len(want):
                break
    return got


def _build(row, extra):
    """One archive item. Mirrors ingest_classics.build's shape."""
    year = (row.get("year") or "").strip()
    authors = ", ".join(
        a.get("name", "") for a in (extra.get("authors") or [])
        if isinstance(a, dict) and a.get("name"))
    doi = (row.get("doi") or "").strip()
    it = {
        "title": row["title"],
        "url": (extra.get("pdf_url") or "").strip()
               or (("https://doi.org/" + doi) if doi else ""),
        "source": SOURCE,
        "section": SECTION,
        "authors": authors,
        "date": (year + "-01-01") if year.isdigit() else "",
        "abstract": (extra.get("abstract") or "").strip(),
        "tldr": (extra.get("tldr") or "").strip(),
        "keywords": extra.get("keywords") or [],
        "year": year,
    }
    # make_uid reads these; they decide the namespace. See the docstring.
    if doi:
        it["doi"] = doi
    if row["uid"].startswith("arxiv:"):
        it["arxiv_id"] = row["uid"][6:]
    for k in KEEP:
        v = (row.get(k) or "")
        if v != "":
            it[k] = v
    return it


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true",
                    help="build and report, insert nothing")
    ap.add_argument("--db", default="",
                    help="rehearse against a COPY of state.db (not the real run)")
    ap.add_argument("--limit", type=int, default=0, help="first N rows only")
    ap.add_argument("--write-payload", action="store_true",
                    help="join and write the self-contained payload, then stop")
    ap.add_argument("--payload", default="",
                    help="enrich from a payload instead of core_master.ndjson")
    args = ap.parse_args()

    _require(SELECTED, pathlib.Path(args.payload) if args.payload else NDJSON)
    if args.db:
        store.DB_PATH = args.db
        log(f"[ingest] REHEARSAL against {args.db} -- not the real archive")

    rows = list(csv.DictReader(io.open(SELECTED, encoding="utf-8", newline="")))
    if args.limit:
        rows = rows[:args.limit]
    log(f"[ingest] {len(rows):,} selected papers")

    extra = _enrich((r["uid"] for r in rows), args.payload or None)
    n_abs = sum(1 for r in rows
                if (extra.get(r["uid"], {}).get("abstract") or "").strip())
    log(f"[ingest] enriched {len(extra):,} of {len(rows):,} from "
        f"{pathlib.Path(args.payload).name if args.payload else NDJSON.name} "
        f"· {n_abs:,} have an abstract")
    if len(extra) < len(rows):
        log(f"[ingest] {len(rows)-len(extra):,} selected uid(s) absent from the "
            f"enrichment -- ingested on title and pool columns alone")

    if args.write_payload:
        with io.open(PAYLOAD, "w", encoding="utf-8", newline="\n") as fh:
            for u, r in extra.items():
                fh.write(json.dumps({k: r.get(k) for k in PAYLOAD_FIELDS
                                     if r.get(k) not in (None, "", [])},
                                    ensure_ascii=False) + "\n")
        log(f"[ingest] wrote {PAYLOAD} -- {len(extra):,} records, "
            f"{PAYLOAD.stat().st_size/1e6:.1f} MB. Ship this to CI as an "
            f"artifact beside core_selected.csv.")
        return 0

    built, remap = [], {}
    prog = Progress(len(rows), "ingest-build", every_s=15)
    for r in rows:
        it = _build(r, extra.get(r["uid"], {}))
        derived = store.make_uid(it)
        if derived != r["uid"]:
            remap[r["uid"]] = derived
        built.append(it)
        prog.tick()
    prog.done()
    log(f"[ingest] built {len(built):,} items · {len(remap)} uid(s) remapped "
        f"into the arxiv: namespace")

    con = store.connect()
    before = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]

    # A REMAP MUST NOT OUTVOTE AN EXISTING ROW.
    #
    # filter_new dedups on the uid make_uid DERIVES, so a paper the archive
    # already holds under its POOL uid is invisible to it once the uid
    # changes -- and gets inserted a second time. Measured: 4 of the 15
    # remaps are t:<title-hash> rows that the archive already holds under
    # exactly that hash ("On the coherence of expected shortfall", "Big Bad
    # Banks?", "No Contagion, Only Interdependence", "Trade Credit"). They
    # carry a DOI, so make_uid upgrades them to doi:..., which the archive
    # has never seen -- and the insert would duplicate all four.
    #
    # The archive's existing identity wins. A paper already held is not new
    # whatever we would prefer to call it, so it is dropped here rather than
    # inserted under a second uid, and it is kept OUT of the uid map so
    # core_passages does not file a duplicate copy of its text either.
    keep, held_as_pool = [], {}
    for r, it in zip(rows, built):
        pool = r["uid"]
        if pool in remap and con.execute(
                "SELECT 1 FROM items WHERE uid=?", (pool,)).fetchone():
            held_as_pool[pool] = remap.pop(pool)
            continue
        keep.append(it)
    if held_as_pool:
        log(f"[ingest] {len(held_as_pool)} remap(s) CANCELLED -- the archive "
            f"already holds these under their pool uid, so remapping would "
            f"have inserted a duplicate row:")
        for pool, arch in held_as_pool.items():
            log(f"             {pool} (would have become {arch})")
    built = keep

    # Written before the insert, and on a dry run too, so core_passages can
    # name files for the ARCHIVE uid without waiting on a successful ingest.
    if not args.db:
        UIDMAP.write_text(json.dumps(remap, indent=1), encoding="utf-8")
        log(f"[ingest] wrote {UIDMAP} -- {len(remap)} pool->archive uid(s)")

    fresh = store.filter_new(con, built)
    log(f"[ingest] archive holds {before:,}; {len(fresh):,} of the "
        f"{len(built):,} are new ({len(built)-len(fresh):,} already held)")
    secs = collections.Counter(i["section"] for i in fresh)
    log(f"[ingest] sections to insert: {dict(secs)}")

    if args.dry_run:
        log("[ingest] --dry-run: nothing written")
        for i in fresh[:5]:
            log(f"    {i['uid']:<34} {i['title'][:54]}")
        return 0

    store.save(con, fresh)
    after = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    log(f"[ingest] archive {before:,} -> {after:,} (+{after-before:,})")
    if after - before != len(fresh):
        log(f"[ingest] !! expected +{len(fresh):,} but got +{after-before:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
