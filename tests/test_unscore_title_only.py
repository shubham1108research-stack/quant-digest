"""unscore_title_only clears only live, non-classic, title-only scores."""

import json
import pathlib
import sqlite3
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import prune  # noqa: E402
import unscore_title_only  # noqa: E402

ABSTRACT = ("We study time-series momentum in futures markets across asset classes "
            "and find that past twelve-month returns predict future returns.")
SCORE = {"rank_score": 55, "relevance": 2, "relevance_category": "adjacent",
         "summary": "From the title.", "topic": "Other", "scored_by": "claude",
         "tags": ["x"], "scored_chars": 0}


def _db():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE items (uid TEXT, title TEXT, meta TEXT)")
    con.execute("CREATE TABLE embeddings (uid TEXT)")
    rows = [
        ("t:post", "A blog post", {"source": "Man Group", "url": "u", **SCORE}),
        ("t:withabs", "Has abstract", {"abstract": ABSTRACT, **SCORE}),
        ("doi:10.1/x", "Has DOI", {"doi": "10.1/x", **SCORE}),
        ("t:retired", "Retired post", {"retired": "off_topic", **SCORE}),
        ("t:classic", "A classic", {"source": "classic:canon", **SCORE}),
        ("t:unscored", "Never scored", {"source": "AQR"}),
    ]
    for uid, title, m in rows:
        con.execute("INSERT INTO items VALUES (?,?,?)", (uid, title, json.dumps(m)))
        con.execute("INSERT INTO embeddings VALUES (?)", (uid,))
    return con


def _meta(con, uid):
    return json.loads(con.execute("SELECT meta FROM items WHERE uid=?", (uid,)).fetchone()[0])


def test_dry_run_changes_nothing():
    con = _db()
    n = unscore_title_only.run(con, dry_run=True)
    assert n["cleared"] == 1 and n["left: retired"] == 1 and n["left: classic"] == 1, n
    assert _meta(con, "t:post")["rank_score"] == 55


def test_real_run_clears_only_the_post():
    con = _db()
    unscore_title_only.run(con, dry_run=False)
    m = _meta(con, "t:post")
    for k in ("rank_score", "relevance", "summary", "topic", "scored_by", "tags", "scored_chars"):
        assert k not in m, k
    assert m["source"] == "Man Group" and m["unscored_title_only"]
    for uid in ("t:withabs", "doi:10.1/x", "t:retired", "t:classic"):
        assert _meta(con, uid)["rank_score"] == 55, uid
    emb = {r[0] for r in con.execute("SELECT uid FROM embeddings")}
    assert "t:post" not in emb and "t:withabs" in emb
    # a rerun finds nothing left to clear
    assert unscore_title_only.run(con, dry_run=False)["cleared"] == 0


def test_scores_listed_as_unread_are_cleared_once():
    days = json.loads(unscore_title_only.UNREAD.read_text(encoding="utf-8"))
    uid = days["2026-12-25"][0]
    said = {**SCORE, "summary": "Off-topic; engineering paper."}      # does not own up
    for extra, cleared in (({}, 1), ({"scored_on": "2026-12-27"}, 0), ({"scored_by": "openai"}, 0)):
        con = _db()
        con.execute("DELETE FROM items")
        con.execute("INSERT INTO items VALUES (?,?,?)",
                    (uid, "A paper", json.dumps({"abstract": ABSTRACT, "doi": "10.1/y", **said, **extra})))
        assert unscore_title_only.run(con, dry_run=False)["cleared"] == cleared, extra
        assert ("rank_score" in _meta(con, uid)) == (not cleared)


def test_daily_files_without_codes_were_not_opened():
    with tempfile.TemporaryDirectory() as t:
        d = pathlib.Path(t)
        for name, recs in (("q-2026-12-26-01.json", [{"uid": "old"}]),          # its own list
                           ("q-2026-12-27-01.json", [{"uid": "a"}, {"uid": "b 3fa9c1"}]),
                           ("q-2026-12-28-01.json", [{"uid": "c", "read": ""}, {"uid": "d", "read": "3fa9c1"}]),
                           ("rescore-claude-2026-12-28.json", [{"uid": "e"}])):
            (d / name).write_text(json.dumps(recs), encoding="utf-8")
        assert unscore_title_only.unopened(d) == {"a", "c"}


def test_a_cleared_paper_is_not_then_hidden_for_having_no_text():
    """Clearing removes the summary; prune runs next and hides papers with no
    text. A journal paper without an abstract must survive both."""
    con = _db()
    con.execute("DELETE FROM items")
    src = "journal:Journal of Portfolio Management"
    title = "Global Momentum Strategies"
    con.execute("INSERT INTO items VALUES (?,?,?)", ("doi:10.1/j", title, json.dumps(
        {"source": src, "doi": "10.1/j", **SCORE, "summary": "Momentum (rated on title only)"})))
    assert unscore_title_only.run(con, dry_run=False)["cleared"] == 1
    m = _meta(con, "doi:10.1/j")
    assert "summary" not in m and "rank_score" not in m
    assert prune.reason_for(title, m, "2027-04-30") == ""
    # a paper that never had any text is still hidden
    assert prune.reason_for(title, {"source": src}, "2027-04-30") == "no_text"
    # and clearing a score does not shield another science from the open feeds
    assert prune.reason_for("Design of a microstrip antenna for heavy metal detection", {
        "source": "SSRN (via OpenAlex)", "unscored_title_only": "2026-12-30"},
        "2027-04-30").startswith("off_scope_")


if __name__ == "__main__":
    test_dry_run_changes_nothing()
    test_real_run_clears_only_the_post()
    test_scores_listed_as_unread_are_cleared_once()
    test_daily_files_without_codes_were_not_opened()
    test_a_cleared_paper_is_not_then_hidden_for_having_no_text()
    print("ok")
