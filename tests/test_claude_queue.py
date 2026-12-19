"""claude_queue.pending holds back papers the routine could only score from
their title: no usable abstract and no DOI or arXiv id to look one up by."""

import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import claude_queue  # noqa: E402

ABSTRACT = ("We study time-series momentum in futures markets across asset classes "
            "and find that past twelve-month returns predict future returns.")


def _db(rows):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE items (uid TEXT, title TEXT, meta TEXT, first_seen TEXT)")
    for uid, title, meta in rows:
        con.execute("INSERT INTO items VALUES (?,?,?,?)",
                    (uid, title, json.dumps(meta), "2026-12-01"))
    return con


def test_title_only_posts_are_held_back():
    con = _db([
        ("t:blog1", "Trend following in 2026", {"source": "Some Blog"}),
        ("t:blog2", "Carry across currencies", {"source": "Some Blog",
                                                "abstract": ABSTRACT}),
        ("doi:10.1/x", "A paper with a DOI", {"doi": "10.1/x"}),
        ("arxiv:2601.00001", "An arXiv paper", {}),
        ("t:blog3", "Scored already", {"rank_score": 50}),
    ])
    got = {r[1] for r in claude_queue.pending(con)}
    assert got == {"t:blog2", "doi:10.1/x", "arxiv:2601.00001"}, got


def test_junk_abstract_does_not_count():
    con = _db([("t:blog4", "Commodities as an inflation hedge",
                {"abstract": "Subscribe to our newsletter"})])
    # a junk abstract is no better than none
    import store
    junk = store.is_junk_abstract("Subscribe to our newsletter",
                                  "Commodities as an inflation hedge")
    assert (len(claude_queue.pending(con)) == 0) == junk


if __name__ == "__main__":
    test_title_only_posts_are_held_back()
    test_junk_abstract_does_not_count()
    print("ok")
