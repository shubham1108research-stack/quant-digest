#!/usr/bin/env python3
"""Score a pool shortlist with the archive's own rubric -- WITHOUT state.db.

The macro-sleeve rebalance needs LLM relevance/sleeve judgements on pool
papers BEFORE deciding which of them to ingest. tools/rescore.py can only
score papers already in state.db, so this runs the same llm.rank() rubric
over a gzipped ndjson of {uid, title, abstract, authors, source} and writes
the results to a file. Nothing is read from or written to state.db or R2.

Results are appended per batch, so a run killed at its timeout keeps every
score it paid for; --resume skips uids already in the output file.

  python tools/score_shortlist.py --input data/macro_shortlist.ndjson.gz \
      --out out/shortlist_scores.ndjson [--limit N] [--resume]
"""
import argparse
import collections
import gzip
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import llm     # noqa: E402

FIELDS = ("relevance", "relevance_category", "relevance_posterior",
          "generality", "contribution", "testability", "novelty_type",
          "novelty_posterior", "antecedent_match", "rank_score",
          "isolated_backtest_only", "no_costs_mentioned",
          "extreme_claimed_sharpe", "weak_stat_support",
          "topic", "summary", "sleeves", "desk_fit", "tags", "scored_by")


def log(m):
    print(m, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()

    with gzip.open(a.input, "rt", encoding="utf-8") as f:
        items = [json.loads(line) for line in f if line.strip()]
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if a.resume and out.exists():
        done = {json.loads(line)["uid"] for line in out.open(encoding="utf-8") if line.strip()}
    items = [it for it in items if it["uid"] not in done
             and (it.get("title") or it.get("abstract"))]
    if a.limit:
        items = items[:a.limit]
    log(f"[shortlist] {len(items)} to score ({len(done)} already in {out})")
    if not items:
        return
    if not llm.have_key():
        raise SystemExit("no LLM provider key set")

    # same as rescore.py: a dedicated backfill must not inherit the digest's
    # run-wide deadline or its per-pass caps
    llm.start_run_budget(0)
    config.LLM_RANK_BUDGET_S = 0
    config.LLM_CONSENSUS_BUDGET_S = 0

    written = set()
    sleeves, cats = collections.Counter(), collections.Counter()

    def persist(batch):
        with out.open("a", encoding="utf-8") as fh:
            for it in batch:
                if it["uid"] in written or not it.get("_scored_now"):
                    continue
                written.add(it["uid"])
                rec = {"uid": it["uid"], "pool_sleeve": it.get("pool_sleeve")}
                rec.update({k: it[k] for k in FIELDS if k in it})
                fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                cats[it.get("relevance_category")] += 1
                for s in it.get("sleeves") or []:
                    sleeves[s] += 1
        log(f"[shortlist] {len(written)} scored so far")

    llm.rank(items, log, on_batch=persist)
    persist(items)          # anything scored but not handed to a checkpoint
    log(f"[shortlist] done: {len(written)} of {len(items)} scored")
    log(f"[shortlist] relevance_category: {dict(cats)}")
    log(f"[shortlist] LLM sleeves: {dict(sleeves.most_common())}")


if __name__ == "__main__":
    main()
