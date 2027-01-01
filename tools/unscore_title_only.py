#!/usr/bin/env python3
"""Clear the scores that were judged from a title alone.

A paper with no usable abstract and no DOI or arXiv id gives a scorer nothing
but its title (claude_queue.scorable is False), so its score is mostly noise.
So is a score whose own summary says it came from the title only, whatever the
archive holds (the whole batch of 2026-12-22 was like that).
A scorer does not always say so: on 2026-12-25 it opened 52 of 148 papers and
owned up in 4 summaries. data/unread_scores.json lists the papers it scored
from the 24th on without opening them, taken from the runs' own transcripts.
For the runs from the 27th on, --scores names the score files themselves: a
paper with no read code in them was not opened (claude_queue.with_codes).
Scores imported since the codes went live carry "scored_on", so neither list
touches them.
This removes the score fields from every such paper that is still live, so it
shows as unscored until an abstract is filled in. claude_queue.pending keeps it
out of the scoring queue until then.

Left alone:
  - retired papers (already hidden);
  - classics (source "classic:..."), which are chosen by citations, not score.

Its embedding is dropped too, because embed.py builds the text from the topic
and summary as well as the title; the next Semantic Index run rebuilds it.

Logs counts only: Actions logs on this public repository are public.

    python tools/unscore_title_only.py [--dry-run]
"""

import argparse
import collections
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import scoring                                          # noqa: E402
import store                                            # noqa: E402
from claude_queue import CODES_FROM, scorable, with_codes   # noqa: E402
from rescore import SCORE_FIELDS, SCORED_CHARS_KEY      # noqa: E402

UNREAD = ROOT / "data" / "unread_scores.json"
CLEAR = tuple(SCORE_FIELDS) + ("tags", SCORED_CHARS_KEY)


def unopened(scores_dir) -> set:
    """Papers in the daily score files that carry no read code."""
    return {o["uid"] for p in pathlib.Path(scores_dir).glob("q-*.json")
            if p.name[2:12] >= CODES_FROM
            for o in with_codes(p.name, json.loads(p.read_text(encoding="utf-8")))
            if not o["read"]}


def run(con, dry_run: bool, also=()) -> collections.Counter:
    has_emb = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='embeddings'").fetchone()
    n = collections.Counter()
    today = dt.date.today().isoformat()
    unread = {u for day in json.loads(UNREAD.read_text(encoding="utf-8")).values()
              for u in day} | set(also)
    for uid, title, meta in con.execute(
            "SELECT uid, title, meta FROM items").fetchall():
        try:
            m = json.loads(meta or "{}")
        except ValueError:
            continue
        listed = (uid in unread and m.get("scored_by") == "claude"
                  and not m.get("scored_on"))
        if m.get("rank_score") is None or (
                not listed and scorable(uid, title, m, store)
                and not scoring.is_title_only(m.get("summary"))):
            continue
        if m.get("retired"):
            n["left: retired"] += 1
            continue
        if str(m.get("source") or "").startswith("classic:"):
            n["left: classic"] += 1
            continue
        n["cleared"] += 1
        if listed:
            n["cleared, was scored unread from Dec 24 on"] += 1
        n["cleared, was scored by " + (m.get("scored_by") or "an older model")] += 1
        n["cleared, was " + str(m.get("relevance_category") or "?")] += 1
        ab = (m.get("abstract") or "").strip()
        if not ab or store.is_junk_abstract(ab, title or ""):
            n["cleared, no abstract to reread"] += 1
            n["cleared, no abstract, was " + str(m.get("relevance_category") or "?")] += 1
            if scoring.implementable(m):
                n["cleared, no abstract, counted as desk"] += 1
        if dry_run:
            continue
        for k in CLEAR:
            m.pop(k, None)
        m["unscored_title_only"] = today
        con.execute("UPDATE items SET meta=? WHERE uid=?",
                    (json.dumps(m, default=str), uid))
        if has_emb:
            con.execute("DELETE FROM embeddings WHERE uid=?", (uid,))
    if not dry_run:
        con.commit()
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--scores", help="claude_scores/ from the claude-scores branch")
    a = ap.parse_args()
    con = store.connect()
    n = run(con, a.dry_run, unopened(a.scores) if a.scores else ())
    con.close()
    for k in sorted(n):
        print(f"[unscore]   {k}: {n[k]}", flush=True)
    print("[unscore] dry run: nothing saved" if a.dry_run
          else f"[unscore] saved: {n['cleared']} scores cleared", flush=True)


if __name__ == "__main__":
    main()
