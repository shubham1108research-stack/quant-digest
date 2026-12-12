#!/usr/bin/env python3
"""Stream 1 at scale: the citation-graph papers, in batches, resumable.

    python tools/run_stream1_batches.py --dry-run
    python tools/run_stream1_batches.py --batch-size 500
    python tools/run_stream1_batches.py --batch-size 500 --max-batches 1

WHY BATCHES. 4,453 papers is roughly 30 hours of visible Chrome and GROBID.
One run of that length is a bad unit of work: fetch_papers accumulates every
passage in memory and writes the parquet ONCE at the end, so a crash at hour 29
saves nothing -- the same failure that cost an ingest run earlier, and cost a
discovery run ten minutes of network work. A batch is the checkpoint: each one
downloads, extracts, and COMMITS before the next begins.

Batches share one --out directory on purpose. run_two_phase points every path
at it, and every writer merges by uid, so batch 7 appends to the same manifest
and the same passages.parquet that batch 1 created. Separate directories would
give nine parquets to reconcile later and nine chances to mismatch a column.

Progress is kept in the manifest, not here: a batch is skipped when every uid
in it is already status ok, so an interrupted run resumes where it stopped
without being told which batch it reached.
"""
import argparse
import csv
import json
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parents[1] / "ssrn-pdf-downloader-main"
PY = sys.executable
RUNNER = str(HERE / "scripts" / "run_two_phase.py")
DEFAULT_IN = "export/core_author_papers.csv"
DEFAULT_OUT = "export/stream1"


def load_todo(src, out_dir, closed=False):
    """Rows not already fetched, here or in any earlier run.

    `closed` selects the papers OpenAlex marked oa_status=closed with no
    pdf_url -- the half of core_author_papers.csv the ordinary run skips.
    They are the SAME provenance (the citation graph) and so belong in the
    same stream and the same output; only the upstream OA flag differs.

    Measured on a random 100 of them: 19 recovered, 81 no_free_copy. The
    successes are working-paper versions, author postings and repository
    copies -- the legitimate routes the pipeline already uses. Expect roughly
    one paper in five and budget accordingly.
    """
    rows = list(csv.DictReader(open(src, encoding="utf-8-sig")))
    yes = ("1", "True", "true")
    if closed:
        dl = [r for r in rows
              if (r.get("downloadable") or "").strip() not in yes]
    else:
        dl = [r for r in rows if (r.get("downloadable") or "").strip() in yes]

    done = set()
    for m in pathlib.Path("export").glob("*/manifest.json"):
        try:
            for r in json.loads(m.read_text(encoding="utf-8")):
                if r.get("status") == "ok" and r.get("uid"):
                    done.add(r["uid"])
        except Exception:                                   # noqa: BLE001
            pass
    return [r for r in dl if r.get("uid") not in done], len(dl), len(done)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=DEFAULT_IN)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--batch-size", type=int, default=500)
    ap.add_argument("--max-batches", type=int, default=0,
                    help="stop after N batches (0 = all)")
    ap.add_argument("--browsers", type=int, default=3)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--extract-workers", type=int, default=12)
    ap.add_argument("--closed", action="store_true",
                    help="run the oa_status=closed half instead "
                         "(measured ~19% recovery)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    out = pathlib.Path(a.out)
    todo, n_dl, n_done = load_todo(a.input, out, closed=a.closed)
    n_b = (len(todo) + a.batch_size - 1) // a.batch_size
    print(f"  {n_dl:,} {'closed' if a.closed else 'downloadable'} | "
          f"{n_done:,} already ok | "
          f"{len(todo):,} to do -> {n_b} batches of {a.batch_size}")
    if a.max_batches:
        n_b = min(n_b, a.max_batches)
        print(f"  running {n_b} batch(es) this invocation")
    if a.dry_run:
        print("  DRY RUN -- nothing fetched")
        return 0

    out.mkdir(parents=True, exist_ok=True)
    bdir = out / "batches"
    bdir.mkdir(exist_ok=True)
    t0 = time.time()

    for i in range(n_b):
        chunk = todo[i * a.batch_size:(i + 1) * a.batch_size]
        if not chunk:
            break
        tag = "closed" if a.closed else "batch"
        bfile = bdir / f"{tag}_{i + 1:02d}.csv"
        with open(bfile, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["uid", "url", "title", "doi"])
            w.writeheader()
            for r in chunk:
                w.writerow({"uid": r.get("uid", ""),
                            "url": r.get("pdf_url") or r.get("url", ""),
                            "title": r.get("title", ""),
                            "doi": r.get("doi", "")})

        print(f"\n{'='*64}\n  BATCH {i+1}/{n_b}  ({len(chunk)} papers)  "
              f"elapsed {(time.time()-t0)/3600:.1f} h\n{'='*64}", flush=True)
        rc = subprocess.run(
            [PY, "-u", RUNNER, str(bfile), "--out", str(out),
             "--browsers", str(a.browsers), "--workers", str(a.workers),
             "--extract-workers", str(a.extract_workers)]).returncode

        # Report the committed total after every batch. The parquet is the
        # checkpoint; if this stops here, everything up to now is on disk.
        try:
            import pyarrow.parquet as pq
            pqf = out / "passages.parquet"
            if pqf.exists():
                print(f"  committed: {pq.read_metadata(pqf).num_rows:,} passages",
                      flush=True)
        except Exception:                                   # noqa: BLE001
            pass
        if rc != 0:
            print(f"  batch {i+1} returned {rc} -- stopping. Re-run to resume; "
                  f"finished papers are already committed.")
            return rc

    print(f"\n  done in {(time.time()-t0)/3600:.1f} h")
    return 0


if __name__ == "__main__":
    sys.exit(main())
