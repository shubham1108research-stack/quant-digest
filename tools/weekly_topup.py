#!/usr/bin/env python3
"""Stream 4 -- the weekly top-up. One command, safe to run unattended.

    python tools/weekly_topup.py --dry-run        # what it would do
    python tools/weekly_topup.py                  # run it
    python tools/weekly_topup.py --only practitioners,ingest

Streams 1-3 are one-off builds. This keeps the corpus current afterwards, and
every stage it calls is ALREADY incremental, which is why it can be a thin
orchestrator rather than new machinery:

    harvest_practitioners   skips index rows whose status is `ok`
    ingest_articles         skips documents whose size matches its state
    scihub_recover          skips dois in its state file
    ddg_recover             same, and leaves rate-limited papers RETRYABLE
    ingest_*                skips uids already in the shard state

So a re-run costs the new material only, and an interrupted run resumes.

STAGES, in this order and for these reasons:

  1 practitioners  discover + fetch new articles and PDFs. Network-bound,
                   browsers up, GROBID irrelevant.
  2 recover        Sci-Hub then DDG over whatever the core list still lacks.
                   Also network-bound. Runs after 1 so two browser pools do
                   not fight over the box.
  3 ingest         GROBID over everything stages 1-2 brought in. LAST, alone,
                   because GROBID holds ~3-4.5 GB and a 6-worker ingest beside
                   a browser pool is what produced the silent exit-4 crash at
                   0.46 GB free that the plan records.
  4 consolidate    rebuild export/catalog/papers so one read sees everything.
                   Cheap, local, and the thing that stops the catalog
                   under-reporting by 3,390 papers.

WHAT IT WILL NOT DO. It never widens scope on its own: no new practitioner
sources, no new core authors, no fetching from a route that has not been
measured. Adding a source is a decision, and an unattended weekly job is the
worst possible place to make one.

Budgeted routes are SKIPPED, not attempted: Brave runs on prepaid credit that
ran out mid-run once, and a weekly job that burns a month's quota in one night
is worse than one that does nothing. Pass --with-brave deliberately.
"""
import argparse
import json
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, "tools")

LOG = pathlib.Path("export/_weekly_topup.log.json")


def run(cmd, label, dry, timeout=None):
    """Run one stage. Returns (ok, seconds, tail_of_output)."""
    print("\n=== {} ===".format(label), flush=True)
    print("    {}".format(" ".join(cmd)), flush=True)
    if dry:
        return True, 0.0, "(dry run)"
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout,
                           env={**__import__("os").environ,
                                "PYTHONIOENCODING": "utf-8"})
        out = (p.stdout or "") + (p.stderr or "")
        tail = "\n".join([ln for ln in out.splitlines()
                          if ln.strip() and "fontTools" not in ln
                          and not ln.startswith("Ignoring")][-6:])
        ok = p.returncode == 0
    except subprocess.TimeoutExpired:
        return False, time.time() - t0, "TIMED OUT after {}s".format(timeout)
    except Exception as e:                                     # noqa: BLE001
        return False, time.time() - t0, "{}: {}".format(type(e).__name__, e)
    dt = time.time() - t0
    print("    {} in {:.0f}s".format("ok" if ok else "FAILED", dt), flush=True)
    if tail:
        print("    " + tail.replace("\n", "\n    "), flush=True)
    return ok, dt, tail


def corpus_size():
    """(papers, passages) across every passages dataset -- the headline number."""
    try:
        import pyarrow.parquet as pq
        import safe_parquet as SP
    except Exception:                                          # noqa: BLE001
        return 0, 0
    uids, rows = set(), 0
    for p in pathlib.Path("export").rglob("*passages*.parquet"):
        try:
            t = pq.read_table(p, columns=["uid"])
            uids |= set(t.column("uid").to_pylist())
            rows += t.num_rows
        except Exception:                                      # noqa: BLE001
            pass
    for d in pathlib.Path("export").rglob("*passages*"):
        if d.is_dir():
            t = SP.read(d, columns=["uid"])
            if t is not None:
                uids |= set(t.column("uid").to_pylist())
                rows += t.num_rows
    return len(uids), rows


STAGES = {
    "practitioners": [
        (["python", "ssrn-pdf-downloader-main/scripts/harvest_practitioners.py",
          "--discover", "--fetch"], "practitioner discover + fetch", 6 * 3600),
    ],
    "recover": [
        (["python", "tools/build_core_todo.py"], "rebuild the core work list",
         900),
        (["python", "tools/scihub_recover.py",
          "--manifest", "export/_core_todo.json", "--publishers", "",
          "--out-dir", "export/core_scihub",
          "--state", "export/_core_scihub_state.json"],
         "sci-hub over anything the core list still lacks", 4 * 3600),
        (["python", "tools/ddg_recover.py",
          "--papers", "export/_core_ddg.json",
          "--out-dir", "export/core_websearch",
          "--state", "export/_core_ddg_state.json",
          "--pace", "6", "--settle", "4.5"],
         "duckduckgo over the sci-hub misses", 4 * 3600),
    ],
    "ingest": [
        (["python", "ssrn-pdf-downloader-main/scripts/ingest_articles.py",
          "--pdf-dir", "docs/practitioner_pdf"],
         "ingest practitioner html + pdf", 6 * 3600),
        (["python", "tools/ingest_recovered.py"],
         "ingest recovered papers (GROBID)", 6 * 3600),
        (["python", "tools/ingest_pdfs_dir.py"],
         "ingest pdfs/ (GROBID)", 6 * 3600),
    ],
    "consolidate": [
        (["python", "tools/consolidate_catalog.py"],
         "rebuild export/catalog/papers", 1800),
    ],
}
ORDER = ["practitioners", "recover", "ingest", "consolidate"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="",
                    help="comma-separated subset of: " + ",".join(ORDER))
    ap.add_argument("--skip", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--with-brave", action="store_true",
                    help="also run the Brave working-paper search. OFF by "
                         "default: it spends prepaid credit, and a weekly job "
                         "is the wrong place to burn a monthly quota.")
    ap.add_argument("--stop-on-fail", action="store_true",
                    help="default is to carry on -- one dead source should not "
                         "cost the week's ingest")
    a = ap.parse_args()

    want = [s for s in ORDER
            if (not a.only or s in a.only.split(","))
            and s not in a.skip.split(",")]

    if a.with_brave:
        STAGES["recover"].append(
            (["python", "tools/find_working_papers.py", "--min-year", "2019"],
             "brave working-paper search (SPENDS CREDIT)", 4 * 3600))

    p0, r0 = corpus_size()
    print("weekly top-up starting -- corpus holds {:,} docs / {:,} passages"
          .format(p0, r0), flush=True)
    print("stages: {}".format(", ".join(want)), flush=True)

    results = []
    for stage in want:
        for cmd, label, tmo in STAGES[stage]:
            ok, dt, tail = run(cmd, label, a.dry_run, tmo)
            results.append({"stage": stage, "label": label, "ok": ok,
                            "seconds": round(dt), "tail": tail})
            if not ok and a.stop_on_fail:
                print("\nSTOPPING -- {} failed".format(label), flush=True)
                break
        else:
            continue
        break

    p1, r1 = corpus_size()
    print("\n" + "=" * 62)
    print("corpus: {:,} -> {:,} docs   {:,} -> {:,} passages"
          .format(p0, p1, r0, r1))
    print("        +{:,} docs, +{:,} passages this run".format(p1 - p0, r1 - r0))
    bad = [r for r in results if not r["ok"]]
    print("stages: {} ran, {} failed".format(len(results), len(bad)))
    for r in bad:
        print("  FAILED {:46s} {}".format(r["label"][:46],
                                          r["tail"].splitlines()[-1:] or ""))
    if not a.dry_run:
        hist = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else []
        hist.append({"when": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "docs_before": p0, "docs_after": p1,
                     "passages_before": r0, "passages_after": r1,
                     "stages": results})
        LOG.write_text(json.dumps(hist[-26:], indent=1), encoding="utf-8")
        print("\nhistory -> {} (last 26 runs)".format(LOG))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
