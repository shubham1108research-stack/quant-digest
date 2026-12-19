"""fill_macrosynergy fills only live Macrosynergy rows that have no text,
matching by URL or title, and never overwrites."""

import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import fill_macrosynergy as fm  # noqa: E402
import store                    # noqa: E402

TEXT = ("Covered interest parity is an arbitrage condition that equalizes costs of direct "
        "USD funding and of synthetic USD funding through FX swaps, and deviations are common.")
OLD = ("An older summary that is already stored for this post and must never be replaced "
       "by the batch, because the import only fills gaps in the archive.")


def _db():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE items (uid TEXT, title TEXT, meta TEXT)")
    con.execute("CREATE TABLE embeddings (uid TEXT)")
    tuid = store.make_uid({"title": "Understanding dollar cross-currency basis"})
    rows = [
        ("t:byurl", "Some post", {"url": "https://macrosynergy.com/research/some-post/"}),
        (tuid, "Understanding dollar cross-currency basis",
         {"url": "https://macrosynergy.com/research/understanding-dollar-basis-x/"}),
        ("t:hastext", "Has text", {"url": "https://macrosynergy.com/research/has-text/",
                                   "abstract": OLD}),
        ("t:retired", "Retired", {"url": "https://macrosynergy.com/research/retired/",
                                  "retired": "x"}),
        ("t:other", "Some post", {"url": "https://example.com/some-post/"}),
    ]
    for uid, t, m in rows:
        con.execute("INSERT INTO items VALUES (?,?,?)", (uid, t, json.dumps(m)))
        con.execute("INSERT INTO embeddings VALUES (?)", (uid,))
    return con, tuid


RECS = [
    {"title": "Some post", "url": "http://www.macrosynergy.com/research/some-post", "abstract": TEXT},
    {"title": "Understanding dollar cross-currency basis", "url": "https://macrosynergy.com/zzz",
     "abstract": TEXT},
    {"title": "Has text", "url": "https://macrosynergy.com/research/has-text/", "abstract": TEXT},
    {"title": "Retired", "url": "https://macrosynergy.com/research/retired/", "abstract": TEXT},
    {"title": "Not held", "url": "https://macrosynergy.com/research/new/", "abstract": TEXT},
]


def meta(con, uid):
    return json.loads(con.execute("SELECT meta FROM items WHERE uid=?", (uid,)).fetchone()[0])


def test_dry_run():
    con, tuid = _db()
    n = fm.run(con, RECS, dry_run=True)
    assert n["filled"] == 2 and n["not in the archive"] == 1, n
    assert n["in the archive: already has text"] == 1 and n["in the archive: retired, left alone"] == 1
    assert "abstract" not in meta(con, "t:byurl")


def test_real_run():
    con, tuid = _db()
    fm.run(con, RECS, dry_run=False)
    assert meta(con, "t:byurl")["abstract"] == TEXT
    assert meta(con, tuid)["abstract"] == TEXT
    assert meta(con, "t:hastext")["abstract"] == OLD
    assert "abstract" not in meta(con, "t:other") and "abstract" not in meta(con, "t:retired")
    emb = {r[0] for r in con.execute("SELECT uid FROM embeddings")}
    assert "t:byurl" not in emb and "t:hastext" in emb
    assert fm.run(con, RECS, dry_run=False)["filled"] == 0


if __name__ == "__main__":
    test_dry_run()
    test_real_run()
    print("ok")
