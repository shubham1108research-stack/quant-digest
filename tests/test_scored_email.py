"""Scores that were never read are refused, freed for another try, and only
read papers are mailed, once. Run: python tests/test_scored_email.py"""
import datetime as dt
import json
import os
import pathlib
import sqlite3
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import claude_queue                                     # noqa: E402
import emailer                                          # noqa: E402
import rescore                                          # noqa: E402
import scored_email                                     # noqa: E402
import store                                            # noqa: E402

ABSTRACT = "We study time-series momentum in futures markets and find it pays after costs."


def db(**rows):
    con = sqlite3.connect(":memory:")
    con.executescript(store.SCHEMA)
    for uid, m in rows.items():
        store.save(con, [{"uid": uid, "title": f"Momentum {uid}", "source": "SSRN", "section": 3,
                          "sources": ["SSRN"], "url": "https://x.org/" + uid, **m}])
    con.commit()
    return con


def record(i, uid, summary):
    lv = lambda n: {"level": n, "why": ""}               # noqa: E731
    return {"i": i, "uid": uid, "relevance": lv(3), "relevance_category": "core_fit",
            "generality": lv(2), "contribution": {"level": 2, "why": "", "provisional": True},
            "novelty_type": "empirical", "testability": lv(3), "antecedent_match": "ambiguous",
            "isolated_backtest_only": None, "no_costs_mentioned": None,
            "extreme_claimed_sharpe": None, "weak_stat_support": None, "sleeves": ["trend_cta"],
            "tags": [], "desk_fit": lv(3), "topic": "Asset Pricing & Factor Models", "summary": summary}


def meta(con, uid):
    return json.loads(con.execute("SELECT meta FROM items WHERE uid=?", (uid,)).fetchone()[0])


def test_the_whole_loop():
    os.chdir(tempfile.mkdtemp())
    d = pathlib.Path("claude_scores"); d.mkdir()
    con = db(a={"abstract": ABSTRACT}, b={"abstract": ABSTRACT}, c={"doi": "10.1/c"})
    f = d / "q-2026-12-22-00.json"
    f.write_text(json.dumps([record(0, "a", "Momentum pays after costs."),
                             record(1, "b", "Scored from title only: Momentum b."),
                             record(2, "c", "Off-topic, title only: Momentum c.")]))
    assert rescore.import_scores(con, f) == 1
    assert meta(con, "a")["scored_on"] and meta(con, "b").get("rank_score") is None
    # b has an abstract, so it is queued again; c has nothing to read, so it waits
    waiting = {r[1] for r in claude_queue.pending(con)}
    assert waiting == {"b"}
    # ... and its old record no longer hides it from the routine
    assert claude_queue.release(d, waiting, "2026-12-22") == 0      # today's file: left alone
    assert claude_queue.release(d, waiting, "2026-12-24") == 1
    assert {o["uid"] for o in json.loads(f.read_text())} == {"a", "c"}
    assert claude_queue.validate([str(f)]) == 0
    # a proper rating the next day is accepted
    g = d / "q-2099-01-01-00.json"
    g.write_text(json.dumps([{**record(0, "b", "Momentum survives costs."),
                              "read": claude_queue.read_code("b", ABSTRACT)}]))
    assert rescore.import_scores(con, g) == 1

    sent = []
    real = emailer.send, store.connect, sys.argv
    emailer.send = sent.append
    store.connect = lambda *a: Keep(con)
    try:
        sys.argv = ["x"]
        scored_email.main(); scored_email.main()
        assert len(sent) == 1 and "Momentum a" in sent[0] and "Momentum c" not in sent[0]
        assert "For the desk" in sent[0]
        # backstop: silent when the email went out today, a note when it did not
        store.save(con, [{"uid": "e", "title": "Momentum e", "source": "SSRN", "section": 3,
                          "abstract": ABSTRACT, "sources": ["SSRN"], "url": ""}])
        sys.argv = ["x", "--backstop"]
        scored_email.main(); assert len(sent) == 1
        store.kv_set(con, scored_email.SENT_KEY, "2026-01-01")
        scored_email.main(); assert len(sent) == 2 and "No new scores" in sent[1]
    finally:
        emailer.send, store.connect, sys.argv = real


class Keep:
    """The connection, minus close(), so main() can run more than once."""
    def __init__(self, con): self.con = con
    def __getattr__(self, k): return getattr(self.con, k)
    def close(self): pass


def test_a_paper_that_was_not_opened_is_refused():
    """2026-12-24: 50 of 150 papers opened, and 39 unopened ones did not say so."""
    d = pathlib.Path(tempfile.mkdtemp())
    con = db(a={"abstract": ABSTRACT}, b={"abstract": ABSTRACT}, c={"abstract": ABSTRACT}, e={})
    good = claude_queue.read_code("a", ABSTRACT)
    assert good and good != claude_queue.read_code("b", ABSTRACT) and not claude_queue.read_code("e", "")
    line = "{}|3|c|2|2|e|3|a|trend_cta|3|AP|Momentum pays after costs."
    (d / "l.txt").write_text("\n".join(line.format(u) for u in ("a " + good, "b", "c " + good, "e")))
    f = d / "q-2026-12-25-01.json"
    claude_queue.expand(d / "l.txt", f)
    assert claude_queue.validate([str(f)]) == 0         # the good ones must still import
    assert rescore.import_scores(con, f) == 1 and meta(con, "a")["rank_score"]
    # refused papers with an abstract are queued again; nothing holds up "a"
    assert {r[1] for r in claude_queue.pending(con)} == {"b", "c"}
    assert [m["uid"] for m in scored_email.unsent(con, dt.date.today())] == ["a"]


def test_a_run_with_the_branchs_old_tools():
    """claude-scores carries an old tools/, whose expand() knows no codes: it
    leaves the code on the end of the uid, or the run gives none at all."""
    d = pathlib.Path(tempfile.mkdtemp())
    con = db(a={"abstract": ABSTRACT}, b={"abstract": ABSTRACT}, c={"abstract": ABSTRACT})
    f = d / "q-2026-12-28-01.json"
    f.write_text(json.dumps([
        record(0, "a " + claude_queue.read_code("a", ABSTRACT), "Momentum pays after costs."),
        record(1, "b", "Momentum survives costs."),               # as on 2026-12-27
        record(2, "c 000000", "Momentum is dead.")]))
    assert rescore.import_scores(con, f) == 1 and meta(con, "a")["rank_score"]
    assert {r[1] for r in claude_queue.pending(con)} == {"b", "c"}
    assert claude_queue.release(d, {"b", "c"}, "2026-12-30") == 2
    assert [o["uid"] for o in json.loads(f.read_text())] == ["a"]


def test_the_routine_runs_masters_tools():
    text = (ROOT / "tools" / "CLAUDE_ROUTINE.md").read_text(encoding="utf-8")
    prompt = text.split("## Routine prompt")[1].split("## Checking it")[0]
    assert "worktree add --detach /tmp/qd-master origin/master" in prompt
    assert "python tools/" not in prompt and prompt.count("/tmp/qd-master/tools/claude_queue.py") == 3


def test_unread_summaries_are_recognised():
    import scoring
    for t in ("Hedging of index futures; abstract not retrieved, scored from title.",
              "Scored from title only: X.", "Off-topic, title only: X."):
        assert scoring.is_title_only(t), t
    for t in ("Momentum pays after costs.", "Tests whether a firm's title changes returns.", ""):
        assert not scoring.is_title_only(t), t


def test_a_bulk_rating_of_old_papers_is_not_mailed():
    con = db(a={"scored_on": "2026-12-24", "rank_score": 80})
    con.execute("UPDATE items SET first_seen='2026-06-01'")
    assert not scored_email.unsent(con, dt.date(2026, 12, 24))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("scored email: ok")
