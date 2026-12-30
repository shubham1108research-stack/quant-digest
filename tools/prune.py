#!/usr/bin/env python3
"""Retire the papers that are in the archive but should never have been.

38% of the archive is dead weight -- 4,265 papers the LLM itself marked
`off_topic`, plus junk titles, records with no text and metadata dated years in
the future. 3,023 of the off-topic ones came in through SSRN, whose Crossref
query used sort=created: that makes Crossref ignore query relevance completely
and return the newest SSRN papers of ANY discipline, so the finance queries were
decoration. That is fixed at the source; this deals with what already arrived.

FLAGGED, NOT DELETED. state.db is the cross-run dedup memory: `filter_new` skips
a uid it has seen, so deleting a row invites the same paper straight back on the
next collection. Retired papers keep their row and gain

    retired: "<why>"        and    retired_on: "<date>"

and every consumer skips them -- the portal export, the embedding index, the
graph, the map, the full-text queue. They stop costing an embedding, a graph
node, a spot on the map and a slot in Ask's retrieval, without losing the
memory that we already looked at them.

Reversible: `--restore` clears the flag on everything, or on one reason.

  python tools/prune.py --dry-run
  python tools/prune.py
  python tools/prune.py --restore off_topic
"""

import argparse
import collections
import datetime
import json
import pathlib
import re
import sys

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent.parent),
                str(pathlib.Path(__file__).resolve().parent)]

import config    # noqa: E402
import retag_watchlist  # noqa: E402
import scoring   # noqa: E402
import store     # noqa: E402


def log(m):
    print(m, flush=True)


OFF_TOPIC_FEEDS = ("inbox:publish.ssrn", "EconStor", "semantic-scholar", "watchlist")


def protected(title, d) -> bool:
    """Chosen by hand, so never retired. A watched author's paper counts as
    chosen unless it is a namesake's: rated off_topic, with no economics word in
    its title. That is retag_watchlist's test (#58), applied daily and to every
    feed, so an off-topic paper that really is Shleifer's or Harvey's stays."""
    namesake = (d.get("relevance_category") == "off_topic"
                and not retag_watchlist._ECON.search(title or ""))
    return bool(d.get("classic") or d.get("added_on_request")
                or (d.get("watchlist") and not namesake))


def check_rules(con) -> collections.Counter:
    """What the pre-scoring filter (scoring.off_scope) would have done to papers
    that were scored anyway. Dropping core_fit papers is the error to look for."""
    n = collections.Counter()
    for title, meta in con.execute("SELECT title, meta FROM items"):
        try:
            d = json.loads(meta)
        except Exception:                                # noqa: BLE001
            continue
        src = str(d.get("source") or "")
        if d.get("rank_score") is None or scoring.is_title_only(d.get("summary")) or not (
                src.startswith(config.OFF_SCOPE_SOURCES)):
            continue
        cat = d.get("relevance_category")
        n[(cat, "all")] += 1
        why = scoring.off_scope(title, d.get("abstract"), src, d.get("doi"))
        if why:
            n[(cat, "dropped")] += 1
            n[(cat, "dropped: " + why)] += 1
    return n


def _medical_ssrn(title, d):
    """An SSRN paper on medicine or health economics (config.MEDICAL_TITLE)."""
    src = (str(d.get("source") or "") + " " + str(d.get("sources") or "")).lower()
    t = title or ""
    if "ssrn" not in src or not re.search(config.MEDICAL_TITLE, t, re.I):
        return False
    rc = d.get("relevance_category")
    if rc == "off_topic":
        return True
    return rc is None and not re.search(config.OFF_SCOPE_FINANCE, t.lower())


def reason_for(title, d, horizon):
    """Why this paper should not be in the working archive, or ''."""
    if scoring.is_junk(title or ""):
        return "junk_title"
    date = str(d.get("date") or "")
    if len(date) >= 4 and date[:4].isdigit() and date > horizon:
        return "future_date"
    if _medical_ssrn(title, d):
        return "medical_ssrn"
    # off_topic is trusted ONLY where the collection itself was broken or
    # indiscriminate. Sampling the flagged set found the classifier calling
    # real finance off_topic -- "A Theory of Housing Demand Shocks" (NBER),
    # "Social Finance: Cultural Evolution, Transmission Bias and Market
    # Dynamics" (NBER), "New Frontiers in Household Finance" (Review of
    # Financial Studies) -- and all three also carry rank_score 0 and
    # desk_fit 0, so no threshold on the scores rescues them either.
    #
    # What IS reliable is the provenance. SSRN's Crossref query ran with
    # sort=created, which makes Crossref ignore query relevance entirely and
    # return the newest SSRN papers of any discipline; the topic sweeps search
    # free text across a whole OpenAlex field. Those two mechanisms produced
    # the quail cages and the activated sludge. A deliberately chosen feed --
    # NBER, a named journal, arXiv, NEP -- gets the benefit of the doubt, and
    # a classifier mistake there is not grounds for deleting the paper.
    src = str(d.get("source") or "")
    indiscriminate = src.startswith(("SSRN", "topic:", "topic-sweep"))
    if indiscriminate and d.get("relevance_category") == "off_topic":
        return "off_topic_indiscriminate_source"
    # The other feeds that select on nothing. SSRN's own mailing covers every
    # SSRN network: the backfill of 2026-12-20 brought 8,984 papers, 4,803 of
    # them rated off_topic -- cancer imaging, wastewater, rail fatigue -- and
    # every one stayed on the site, because this rule only knew the names above.
    # "watchlist" is OpenAlex's pull by author id, where a namesake's veterinary
    # paper arrives as a watched author's. Here desk_fit must be 0 as well, and
    # a verdict given from the title alone does not count.
    if (src.startswith(OFF_TOPIC_FEEDS) and d.get("relevance_category") == "off_topic"
            and not (d.get("desk_fit") or 0)
            and not scoring.is_title_only(d.get("summary"))):
        return "off_topic_open_feed"
    # ADJACENT WITH NO DESK FIT, from the same indiscriminate sources.
    #
    # "adjacent" means finance-shaped but not this desk's subject, and desk_fit
    # 0 is the archive's own verdict that it is of no use here. Either alone is
    # too weak to act on -- plenty of adjacent work is worth keeping, and
    # desk_fit is noisy -- but together, and only from a source that was
    # selecting on nothing, they are reliable. A sample of the set: Indian
    # scheduled bank profitability, offline payment double-spending, retail
    # electricity pass-through, a flexi-cap mutual fund review, socioeconomic
    # pathway methodology. None of that belongs in a systematic macro archive.
    #
    # Its own reason string, so `--restore adjacent_no_desk_fit` undoes exactly
    # this rule and nothing else. That matters more here than for the rule
    # above: this one is a judgement about relevance rather than about a broken
    # collector, and judgements should be cheap to reverse.
    if (indiscriminate and d.get("relevance_category") == "adjacent"
            and not (d.get("desk_fit") or 0)):
        return "adjacent_no_desk_fit"
    # OFF-SCOPE, decided BEFORE scoring and only for unscored papers from the
    # same indiscriminate feeds (scoring.off_scope; patterns and the measured
    # trade-off in config.OFF_SCOPE_*). Keeps medicine, engineering and the like
    # out of the Claude scoring queue. One reason string per rule, so
    # `--restore off_scope_no_finance_terms` undoes exactly one of them.
    if d.get("rank_score") is None:
        why = scoring.off_scope(title, d.get("abstract"), src, d.get("doi"))
        if why:
            return "off_scope_" + why
    # Practitioner posts (section 4) come from chosen sources and often have only
    # a title and a link, which is still worth listing. On 2026-12-17 this rule
    # hid all 837 articles imported from the owner's approved lists.
    # A paper whose title-only score was cleared (unscore_title_only) lost its
    # summary with it, so it has no text only because we removed it. It stays
    # listed, unscored: on the 2026-12-26 archive this rule would have hidden 281
    # of them, "Global Momentum Strategies" and "The Log Contract" included.
    if str(d.get("section")) != "4" and not d.get("unscored_title_only") and not (
            (d.get("abstract") or "").strip() or (d.get("summary") or "").strip()):
        return "no_text"
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", default="",
                    help="retire only papers caught by this one reason, e.g. "
                         "medical_ssrn (the Claude score import runs it)")
    ap.add_argument("--restore", nargs="?", const="*", default=None,
                    help="clear the flag (optionally for one reason only)")
    ap.add_argument("--check-rules", action="store_true",
                    help="count what the pre-scoring filter would have dropped "
                         "among papers already scored; writes nothing")
    args = ap.parse_args()
    con = store.connect()

    if args.check_rules:
        for (cat, what), n in sorted(check_rules(con).items(), key=str):
            log(f"[check] {cat or 'none':<10} {what:<32} {n:>6}")
        old = new = 0
        for (meta,) in con.execute("SELECT meta FROM items"):
            d = json.loads(meta or "{}")
            if not d.get("retired"):
                old += (d.get("desk_fit") or 0) >= 2
                new += scoring.implementable(d)
        log(f"[check] for the desk: {old} live papers at desk_fit 2+, {new} implementable")
        return

    if args.restore:
        n = 0
        for uid, meta in con.execute("SELECT uid, meta FROM items").fetchall():
            d = json.loads(meta)
            r = d.get("retired")
            if not r or (args.restore != "*" and r != args.restore):
                continue
            d.pop("retired", None)
            d.pop("retired_on", None)
            con.execute("UPDATE items SET meta=? WHERE uid=?",
                        (json.dumps(d, default=str), uid))
            n += 1
        con.commit()
        log(f"[prune] restored {n} papers")
        return

    horizon = (datetime.date.today() + datetime.timedelta(days=120)).isoformat()
    today = datetime.date.today().isoformat()
    hits, by_reason, by_source = [], collections.Counter(), collections.Counter()
    kept = 0
    for uid, title, meta in con.execute("SELECT uid, title, meta FROM items"):
        try:
            d = json.loads(meta)
        except Exception:                                # noqa: BLE001
            continue
        if d.get("retired"):
            continue
        why = reason_for(title, d, horizon)
        if args.only and why != args.only:
            why = ""
        if not why:
            kept += 1
            continue
        # never retire something curated by hand, whatever the classifier says
        if protected(title, d):
            kept += 1
            continue
        hits.append((uid, d, why))
        by_reason[why] += 1
        by_source[str(d.get("source", ""))[:26]] += 1

    total = kept + len(hits)
    log(f"[prune] {total:,} papers; retiring {len(hits):,} ({100*len(hits)/max(1,total):.0f}%), "
        f"keeping {kept:,}")
    for r, n in by_reason.most_common():
        log(f"    {r:<14} {n:>6}")
    log("  by source:")
    for srcname, n in by_source.most_common(8):
        log(f"    {srcname:<28} {n:>6}")

    if args.dry_run:
        log("[prune] dry run -- nothing written")
        return

    for uid, d, why in hits:
        d["retired"] = why
        d["retired_on"] = today
        con.execute("UPDATE items SET meta=? WHERE uid=?",
                    (json.dumps(d, default=str), uid))
        # their vectors are dead weight in an index the browser downloads
        con.execute("DELETE FROM embeddings WHERE uid=?", (uid,))
    con.commit()
    log(f"[prune] retired {len(hits):,}; their vectors dropped "
        f"-- rerun tools/embed.py and tools/graph.py")


if __name__ == "__main__":
    main()
