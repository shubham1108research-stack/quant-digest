"""unscore_title_only clears only live, non-classic, title-only scores."""

import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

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


if __name__ == "__main__":
    test_dry_run_changes_nothing()
    test_real_run_clears_only_the_post()
    print("ok")
