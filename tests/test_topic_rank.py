"""Within-topic scores, and which files may replace a Claude rating.
Run: python tests/test_topic_rank.py"""
import json
import pathlib
import sqlite3
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import config                                           # noqa: E402
import rescore                                          # noqa: E402
import scoring                                          # noqa: E402


def row(topic, cat, lv, score=14):
    return {"topic": topic, "relevance_category": cat, "score": score, "relevance_posterior": .1,
            **{k: lv for k in config.SCORE_WEIGHTS}}


M, A = "Macro & Monetary", "Asset Pricing & Factor Models"
rows = [row(M, "core_fit", 1), row(M, "core_fit", 3), row(A, "core_fit", 3), row(A, "core_fit", 3),
        row(M, "adjacent", 3), row(M, "off_topic", 0), row(M, "core_fit", 3, None), row(M, None, 3)]
assert scoring.rank_within_topic(rows) == 6
s = [r["score"] for r in rows]
assert s == [70, 90, 80, 80, 42, 10, None, 14], s
assert rows[1]["relevance_posterior"] == .9
for cat, (lo, hi) in config.SCORE_BANDS.items():
    many = [row(M, cat, i % 4) for i in range(400)]
    scoring.rank_within_topic(many)
    assert all(lo <= r["score"] <= hi for r in many)

con = sqlite3.connect(":memory:")
con.execute("CREATE TABLE items (uid TEXT PRIMARY KEY, title TEXT, meta TEXT)")
BASE = {"rank_score": 12, "relevance_category": "off_topic", "abstract": "keep me", "pdf_url": "x"}
for uid, m in (("c", {**BASE, "scored_by": "claude"}), ("o", {**BASE, "scored_by": "openai"}),
               ("n", {"abstract": "keep me"})):
    con.execute("INSERT INTO items VALUES (?,?,?)", (uid, uid, json.dumps(m)))
lv = {"level": 0, "why": ""}
recs = [{"i": i, "uid": u, "relevance": {"level": 3, "why": ""}, "relevance_category": "core_fit",
         "generality": lv, "contribution": {**lv, "provisional": True}, "novelty_type": "empirical",
         "testability": lv, "antecedent_match": "ambiguous", "isolated_backtest_only": None,
         "no_costs_mentioned": None, "extreme_claimed_sharpe": None, "weak_stat_support": None,
         "sleeves": ["other"], "tags": [], "desk_fit": lv, "topic": M, "summary": "New."}
        for i, u in enumerate(("c", "o", "n"))]
d = pathlib.Path(tempfile.mkdtemp())


def run(name):
    (d / name).write_text(json.dumps(recs))
    rescore.import_scores(con, d / name)
    return {u: json.loads(m) for u, m in con.execute("SELECT uid, meta FROM items")}


before = {u: json.loads(m) for u, m in con.execute("SELECT uid, meta FROM items")}
got = run("rescore-claude-x.json")
assert got["o"] == before["o"] and got["n"] == before["n"]
assert got["c"]["summary"] == "New." and got["c"]["desk_fit"] == 0
assert got["c"]["abstract"] == "keep me" and got["c"]["pdf_url"] == "x" and got["c"]["scored_by"] == "claude"
con.execute("UPDATE items SET meta=? WHERE uid='c'", (json.dumps(before["c"]),))
assert run("rescore-x.json")["c"] == before["c"]        # an ordinary rescore still spares Claude's
assert run("q-x.json")["c"] == before["c"]

# A cleared title-only score is not brought back by a file from that day or
# before (the daily backstop re-reads 14 days of files); a newer one applies.
con.execute("UPDATE items SET meta=? WHERE uid='n'",
            (json.dumps({"unscored_title_only": "2026-12-19"}),))
assert "rank_score" not in run("q-2026-12-18-02.json")["n"]
assert "rank_score" not in run("q-2026-12-19-01.json")["n"]
assert "rank_score" not in run("q-undated.json")["n"]
assert run("q-2026-12-21-01.json")["n"]["rank_score"] is not None
print("ok")
