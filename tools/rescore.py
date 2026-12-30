#!/usr/bin/env python3
"""Score the archive's backlog and add sleeve labels to everything.

Two gaps, one pass:

  1. 3,517 papers are UNSCORED and stranded. main.py only ranks `fresh` items
     -- the output of store.filter_new -- so anything skipped when a run's LLM
     budget expired is never revisited. The log line "next run picks them up"
     was simply false.
  2. Every paper predating the sleeve fields lacks sleeves/desk_fit, including
     the 309 classics and 2,156 NBER papers ingested this week.

Both are fixed by re-running the same rubric, so they are one job. Results are
written with store.update_meta -- store.save is INSERT OR IGNORE and would
silently do nothing.

Papers that gain a summary or a changed topic have their cached embedding
dropped, because tools/embed.py builds its text from title + topic + abstract
and the cache is keyed only by (uid, model, dim) -- it cannot see the text
change underneath it.

  python tools/rescore.py --limit 500      # a batch
  python tools/rescore.py                  # everything outstanding
"""

import argparse
import collections
import datetime as dt
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import llm     # noqa: E402
import scoring  # noqa: E402
from tools import claude_queue  # noqa: E402
import store   # noqa: E402

# Stamped alongside the scores so a re-score is RESUMABLE. Without it --force
# re-does every paper on every run, and since a full pass needs three runs the
# work would never converge -- run 2 would redo run 1, run 3 would redo run 2.
SCORED_CHARS_KEY = "scored_chars"

SCORE_FIELDS = ("relevance", "relevance_category", "relevance_posterior",
                "generality", "contribution", "testability", "novelty_type",
                "novelty_posterior", "antecedent_match", "rank_score",
                "isolated_backtest_only", "no_costs_mentioned",
                "extreme_claimed_sharpe", "weak_stat_support",
                "topic", "summary", "sleeves", "desk_fit",
                # WHO judged it. This is a whitelist, so a field llm.py sets
                # and this does not name is silently dropped -- which is how
                # provenance would have looked implemented and been absent.
                "scored_by")


def log(m):
    print(m, flush=True)


# A RESCORE file (claude_scores/rescore-*.json) is Claude re-judging papers
# that already carry a score from an older scorer. It may replace a NON-Claude
# score -- never a Claude one -- and it decides the paper's fate under the same
# rule tools/prune.py retires by: a paper retired as off-topic or as adjacent
# with no desk fit comes back when Claude rates it core_fit, or adjacent with
# desk_fit above 0, and stays retired otherwise (now with Claude's score). Any
# other retirement (junk title, no text, future date, off_scope_*) is left as it
# is. Ordinary queue files (q-*.json) keep the never-overwrite rule.
#
# A file named rescore-claude-*.json is a blind second look at papers Claude
# itself rated, and may replace a CLAUDE score and nothing else. It is never
# picked up automatically: claude-import.yml only collects q-*.json, so it has
# to be named in a manual run.
RESCORABLE_RETIREMENTS = ("off_topic_indiscriminate_source", "adjacent_no_desk_fit")


def _kept(it) -> bool:
    cat = it.get("relevance_category")
    return cat == "core_fit" or (cat == "adjacent" and (it.get("desk_fit") or 0) > 0)


def import_scores(con, path) -> int:
    """Write scores produced OUTSIDE llm.rank -- by Claude, reading the same
    rubric (llm._SYSTEM) by hand -- through the same parser and the same
    _apply_score as an API run, so the stored fields are identical in shape.

    The file is the JSON array the rubric asks for, each object also carrying
    its "uid". Every record is stamped scored_by="claude" so these stay
    distinguishable from (and filterable against) the OpenAI-scored set.

    Never overwrites: a paper that already has a rank_score is skipped, so an
    import can only fill gaps. No embeddings are invalidated -- re-embedding
    is a paid call, and the existing abstract-based vector stays valid.
    """
    rescore = pathlib.Path(path).name.startswith("rescore-")
    own = pathlib.Path(path).name.startswith("rescore-claude-")
    dm = re.search(r"\d{4}-\d{2}-\d{2}", pathlib.Path(path).name)
    file_day = dm.group(0) if dm else ""
    raw = pathlib.Path(path).read_text(encoding="utf-8")
    arr = claude_queue.with_codes(pathlib.Path(path).name, json.loads(raw))
    uid_of = {int(o["i"]): o["uid"] for o in arr}
    code_of = {o["uid"]: o["read"] for o in arr if "read" in o}
    parsed = llm._parse(raw)
    written = skipped = 0
    why = collections.Counter()
    restored = []
    for i, s in parsed.items():
        uid = uid_of.get(i)
        row = con.execute("SELECT meta FROM items WHERE uid=?", (uid,)).fetchone()
        if not row:
            why["uid not in state.db"] += 1
            continue
        it = json.loads(row[0] or "{}")
        cleared = it.get("unscored_title_only")
        # A file from claude_queue.expand carries a read code per paper; other
        # files have no "read" key and are judged by their summaries alone.
        title_only = scoring.is_title_only(s.get("summary")) or (
            uid in code_of and (not code_of[uid] or code_of[uid]
                                != claude_queue.read_code(uid, it.get("abstract"))))
        if cleared and (not file_day or file_day <= str(cleared)):
            # tools/unscore_title_only.py cleared a title-only score here; a
            # file from that day or before holds the same stale score, and the
            # daily backstop re-reads 14 days of files
            why["title-only score cleared -- left alone"] += 1
            continue
        if title_only and not rescore and it.get("rank_score") is None:
            # Not a rating: the routine never read the paper. On 2026-12-22 all
            # 220 were like this while the archive held their abstracts. The
            # paper stays unscored; claude_queue.release puts it back in the
            # queue, or it waits there until an abstract turns up.
            why["paper not opened -- refused"] += 1
            it["unscored_title_only"] = file_day or dt.date.today().isoformat()
            con.execute("UPDATE items SET meta=? WHERE uid=?",
                        (json.dumps(it, default=str), uid))
            continue
        if own and (it.get("rank_score") is None or it.get("scored_by") != "claude"):
            why["not Claude-scored -- left alone"] += 1
            continue
        if it.get("rank_score") is not None:
            if not rescore:
                why["already scored -- left alone"] += 1
                continue
            if it.get("scored_by") == "claude" and not own:
                why["already Claude-scored -- left alone"] += 1
                continue
            why["replaced a %s score" % (it.get("scored_by") or "non-Claude")] += 1
        s["_scored_by"] = "claude"
        llm._apply_score(it, s)
        patch = {k: it[k] for k in SCORE_FIELDS if k in it}
        restore = rescore and it.get("retired") in RESCORABLE_RETIREMENTS and _kept(it)
        if it.get("tags"):
            patch["tags"] = it["tags"]
        patch[SCORED_CHARS_KEY] = config.ABSTRACT_CHARS
        if not rescore:
            # what tools/scored_email.py mails: first-time scores, by day
            patch["scored_on"] = dt.date.today().isoformat()
        if store.update_meta(con, uid, patch):
            written += 1
            if restore:
                # update_meta ignores empty values, so it cannot clear a flag:
                # drop it explicitly, exactly as prune.py --restore does
                m = json.loads(con.execute("SELECT meta FROM items WHERE uid=?",
                                           (uid,)).fetchone()[0])
                m.pop("retired", None)
                m.pop("retired_on", None)
                con.execute("UPDATE items SET meta=? WHERE uid=?",
                            (json.dumps(m, default=str), uid))
                restored.append(uid)
    con.commit()
    skipped = len(arr) - written
    log(f"[import] {path}: {len(arr)} records, {len(parsed)} parsed, "
        f"{written} written, {skipped} not written {dict(why)}")
    if rescore:
        log(f"[import] restored {len(restored)} retired papers that Claude kept")
        for uid in restored:
            log(f"    restored {uid}")
    return written


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true",
                    help="re-score papers that already have scores (used after "
                         "an input change, e.g. the abstract cap)")
    ap.add_argument("--only-unscored", action="store_true",
                    help="skip papers that only need sleeve labels")
    ap.add_argument("--clear-stamps", action="store_true",
                    help="drop every scored_chars stamp first, so --force sees "
                         "the whole archive as outstanding again")
    ap.add_argument("--newest-first", action="store_true",
                    help="within each group, take the most recently seen "
                         "papers first, so a --limit run reaches the latest "
                         "digest's misses before the older backlog")
    ap.add_argument("--import-scores", nargs="+", default=None, metavar="JSON",
                    help="write rubric scores from these files (Claude-scored), "
                         "no LLM calls; never overwrites an existing score")
    args = ap.parse_args()

    con = store.connect()

    if args.import_scores:
        total = sum(import_scores(con, p) for p in args.import_scores)
        n = sum(1 for (m,) in con.execute("SELECT meta FROM items")
                if m and json.loads(m).get("scored_by") == "claude")
        log(f"[import] wrote {total} this run; {n} claude-scored papers in total")
        return

    if args.clear_stamps:
        # The stamp records "already re-scored at the current abstract cap".
        # It is only trustworthy if it was written by a run that actually
        # scored the paper -- and until the _scored_now fix it was written for
        # every paper a run merely LOOKED at, so a run whose providers died
        # two-thirds through marked the whole archive done. There is no way to
        # tell the honest stamps from the false ones after the fact, so this
        # clears them all and lets one more --force pass rebuild the truth.
        # That pass is now resumable: each run stamps only what it scored, so
        # three short runs finish what one long one cannot.
        cleared = 0
        for uid, meta in con.execute(
                "SELECT uid, meta FROM items").fetchall():
            try:
                d = json.loads(meta or "{}")
            except Exception:                              # noqa: BLE001
                continue
            if SCORED_CHARS_KEY not in d:
                continue
            d.pop(SCORED_CHARS_KEY)
            con.execute("UPDATE items SET meta=? WHERE uid=?",
                        (json.dumps(d, default=str), uid))
            cleared += 1
        con.commit()
        log(f"[rescore] cleared {cleared} scored_chars stamps")
    todo, need_score, need_sleeve = [], 0, 0
    for uid, title, meta, first_seen in con.execute(
            "SELECT uid, title, meta, first_seen FROM items"):
        try:
            d = json.loads(meta)
        except Exception:                                   # noqa: BLE001
            continue
        if scoring.is_junk(title):
            continue
        if d.get("retired"):            # never worth another LLM call
            continue
        unscored = d.get("rank_score") is None
        no_sleeve = not d.get("sleeves")
        # --force re-scores everything. Normally this tool only fills gaps,
        # which is right when the inputs are unchanged -- but the whole archive
        # was scored while llm._prompt truncated abstracts to 500 characters,
        # so every judgement was made on the motivation paragraph, before the
        # paper said what it did. Nothing is "outstanding" by the usual test,
        # and without this the fix could never reach the papers it fixes.
        if not (unscored or no_sleeve) and not args.force:
            continue
        # already re-scored at the current abstract cap: nothing would change,
        # so skip it even under --force
        if (args.force and not unscored and not no_sleeve
                and d.get(SCORED_CHARS_KEY) == config.ABSTRACT_CHARS):
            continue
        if args.only_unscored and not unscored:
            continue
        # the rubric reads title + abstract; without either there is nothing
        # to judge and a call would only invent one
        text = (d.get("abstract") or "").strip() or (d.get("summary") or "").strip()
        if not text and not (title or "").strip():
            continue
        need_score += unscored
        need_sleeve += no_sleeve and not unscored
        item = dict(d)
        item["uid"] = uid
        item["title"] = title or d.get("title", "")
        item["_first_seen"] = first_seen or ""     # sort key only; never written
        item["_had_summary"] = bool((d.get("summary") or "").strip())
        item["_old_topic"] = d.get("topic", "")
        todo.append(item)

    log(f"[rescore] {len(todo)} papers outstanding "
        f"({need_score} unscored, {need_sleeve} scored but no sleeve)"
        + (f"; --force: re-scoring papers that already have scores, "
           f"abstract cap now {config.ABSTRACT_CHARS} chars" if args.force else ""))
    # unscored first: they are missing everything, not just a label
    if args.newest_first:
        # stable sort: newest first, then the unscored-first sort below keeps
        # that order inside each group
        todo.sort(key=lambda it: it["_first_seen"], reverse=True)
    todo.sort(key=lambda it: it.get("rank_score") is not None)
    if args.limit:
        todo = todo[:args.limit]
        log(f"[rescore] limited to {len(todo)}")
    seen = collections.Counter(it["_first_seen"] for it in todo)
    log(f"[rescore] first_seen of the selected papers (newest 10 dates): "
        f"{dict(sorted(seen.items(), reverse=True)[:10])}")
    if not todo:
        return
    if not llm.have_key():
        raise SystemExit("no LLM provider key set")

    # A dedicated backfill must not inherit the digest's time budgets. There
    # are TWO: the run-wide deadline and a per-pass cap (LLM_RANK_BUDGET_S,
    # 35min). Disabling only the first still stopped this run at 240 of 600.
    llm.start_run_budget(0)
    config.LLM_RANK_BUDGET_S = 0
    config.LLM_CONSENSUS_BUDGET_S = 0
    written = invalidated = 0
    sleeves = collections.Counter()
    fits = collections.Counter()

    _persisted = set()

    def persist(batch, _seen=_persisted):
        """Write one completed batch and COMMIT it.

        This runs per batch, not once at the end, because the end may never
        arrive: a backfill of the whole archive takes hours, and a run killed
        at its workflow timeout used to lose every score it had paid for --
        all of it still sitting in memory. Committing per batch turns a
        timeout from a total loss into a partial one, and the next run simply
        picks up the papers still outstanding."""
        nonlocal written, invalidated
        for it in batch:
            if it["uid"] in _seen:
                continue
            if not it.get("_scored_now"):
                continue                               # provider skipped it
            _seen.add(it["uid"])
            patch = {k: it[k] for k in SCORE_FIELDS if k in it}
            if not patch:
                continue
            patch[SCORED_CHARS_KEY] = config.ABSTRACT_CHARS
            if store.update_meta(con, it["uid"], patch):
                written += 1
                for sl in (it.get("sleeves") or []):
                    sleeves[sl] += 1
                fits[it.get("desk_fit", 0)] += 1
            # embedding text is title + topic + abstract; a new summary or a
            # changed topic makes the cached vector stale
            if (not it["_had_summary"] and it.get("summary")) or \
                    (it.get("topic") and it["topic"] != it["_old_topic"]):
                try:
                    con.execute("DELETE FROM embeddings WHERE uid=?", (it["uid"],))
                    invalidated += 1
                except Exception:                      # noqa: BLE001
                    pass
        con.commit()
        if written and written % 200 < len(batch):
            log(f"[rescore] checkpoint: {written} written so far")

    llm.rank(todo, log, on_batch=persist)

    # anything rank() scored but never handed to a checkpoint is caught here;
    # persist() records what it wrote so nothing is counted or written twice
    for it in todo:
        if it["uid"] in _persisted:
            continue
        # `_scored_now` is set by llm._apply_score, so it means "this run
        # produced this score". The old test -- rank_score is not None -- was
        # true for every paper that had EVER been scored, so when the provider
        # chain died two-thirds through, the 2,732 papers it never reached were
        # re-stamped scored_chars=1500 while still carrying their 500-char
        # scores. The resume filter then skipped them forever.
        if not it.get("_scored_now"):
            continue                                   # provider skipped it
        patch = {k: it[k] for k in SCORE_FIELDS if k in it}
        if patch:
            patch[SCORED_CHARS_KEY] = config.ABSTRACT_CHARS
        if not patch:
            continue
        if store.update_meta(con, it["uid"], patch):
            written += 1
            for s in (it.get("sleeves") or []):
                sleeves[s] += 1
            fits[it.get("desk_fit", 0)] += 1
        # embedding text is title + topic + abstract; a new summary or a changed
        # topic makes the cached vector stale
        if (not it["_had_summary"] and it.get("summary")) or \
                (it.get("topic") and it["topic"] != it["_old_topic"]):
            try:
                con.execute("DELETE FROM embeddings WHERE uid=?", (it["uid"],))
                invalidated += 1
            except Exception:                          # noqa: BLE001
                pass
    con.commit()

    log(f"\n[rescore] wrote {written}/{len(todo)}; "
        f"invalidated {invalidated} stale vectors")
    log("[rescore] sleeve distribution:")
    for k, v in sleeves.most_common():
        log(f"    {k:<16} {v}")
    log(f"[rescore] desk_fit: {dict(sorted(fits.items(), reverse=True))}")

    left = sum(1 for (m,) in con.execute("SELECT meta FROM items")
               if not (json.loads(m).get("sleeves") if m else None))
    log(f"[rescore] papers still without a sleeve: {left}")


if __name__ == "__main__":
    main()
