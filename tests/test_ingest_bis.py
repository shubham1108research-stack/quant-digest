"""tools/ingest_bis.py on a throwaway database, with bis.org faked.
Run: python tests/test_ingest_bis.py"""
import json
import pathlib
import sqlite3
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import ingest_bis                                       # noqa: E402
import store                                            # noqa: E402

PAGE = """<html><body><nav>Search Close search About</nav>
<div>Home Research &amp; publications {t}
By Ann Smith &#44; Bob Jones and Carl Wu PDF (30 Pages)</div>
<div>Type Publication Series BIS Working Paper {n} Date Published 04 February 2020
Sources Bank for International Settlements JEL Classification E43 G12</div>
<p>Focus We estimate the term premium in government bond yields across ten
countries and show that it rises when inflation uncertainty rises, using a
dynamic term-structure model on monthly data since 1990.</p>
<p>JEL classification: E43, G12</p><p>The views expressed in this publication</p>
</body></html>"""


def rating(i, url, cat="core_fit", desk=2):
    lv = lambda n: {"level": n, "why": ""}               # noqa: E731
    return {"i": i, "url": url, "bis": {"title": "Slug Title From Crawl"},
            "relevance": lv(2), "relevance_category": cat, "generality": lv(2),
            "contribution": lv(2), "novelty_type": "empirical", "testability": lv(2),
            "antecedent_match": "ambiguous", "isolated_backtest_only": None,
            "no_costs_mentioned": None, "extreme_claimed_sharpe": None,
            "weak_stat_support": None, "sleeves": ["rates_credit"], "tags": [],
            "desk_fit": lv(desk), "topic": "Fixed Income & Credit",
            "summary": "Estimates term premia across ten countries."}


# no network: bis.org is faked
ingest_bis.urllib.robotparser.RobotFileParser.read = lambda self: None
ingest_bis.urllib.robotparser.RobotFileParser.can_fetch = lambda self, a, u: True
TITLES = {839: "A model of the term premium", 900: "Term premia in ten countries",
          901: "Bank supervision in practice", 902: "Term premia in ten countries"}
ingest_bis.fetch = lambda url, robots, delay: (
    PAGE.format(n=ingest_bis.wp_number(url),
                t=TITLES.get(ingest_bis.wp_number(url), "Another paper")), "")


def run(tmp, records, dry=False):
    f = pathlib.Path(tmp) / "bis-test.json"
    f.write_text(json.dumps(records), encoding="utf-8")
    sys.argv = ["ingest_bis.py", str(f), "--delay", "0"] + (["--dry-run"] if dry else [])
    ingest_bis.main()


def test_enrich_slug_row_and_add_new():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store.DB_PATH = str(pathlib.Path(tmp) / "state.db")
        con = store.connect()
        old = "https://www.bis.org/publications/working-paper-839-model-term-premium"
        slug = {"uid": "t:slug839", "title": "Model Term Premium", "url": old,
                "source": "BIS Working Papers", "section": 1, "rank_score": 53,
                "relevance_category": "adjacent", "scored_by": "claude",
                "summary": "scored from title only", "topic": "Other"}
        store.save(con, [dict(slug, sources=["BIS Working Papers"])])
        con.execute("CREATE TABLE embeddings (uid TEXT, model TEXT, dim INTEGER, vec BLOB)")
        con.execute("INSERT INTO embeddings VALUES ('t:slug839', 'm', 1, x'00')")
        con.commit()
        new = "https://www.bis.org/publications/working-paper-900-model-term-premium"
        off = "https://www.bis.org/publications/working-paper-901-bank-supervision"
        twin = "https://www.bis.org/publications/working-paper-902-term-premia"
        recs = [rating(0, old), rating(1, new), rating(2, off, cat="off_topic", desk=0),
                rating(3, twin)]

        run(tmp, recs, dry=True)
        con = sqlite3.connect(store.DB_PATH)
        assert con.execute("SELECT count(*) FROM items").fetchone()[0] == 1
        m = json.loads(con.execute("SELECT meta FROM items").fetchone()[0])
        assert m["title"] == "Model Term Premium" and not m.get("abstract")

        run(tmp, recs)
        con = sqlite3.connect(store.DB_PATH)
        rows = {u: (t, json.loads(mm), fs) for u, t, mm, fs in
                con.execute("SELECT uid, title, meta, first_seen FROM items")}
        # the off-desk one is not added, nor 902, whose title 900 already holds
        assert len(rows) == 2, rows.keys()
        t, m, _ = rows["t:slug839"]
        assert t == m["title"] == "A model of the term premium", t
        assert m["authors"] == "Ann Smith, Bob Jones and Carl Wu", m["authors"]
        assert m["date"] == "2020-02-04"
        assert m["abstract"].startswith("We estimate the term premium"), m["abstract"][:40]
        assert m["relevance_category"] == "core_fit" and m["scored_by"] == "claude"
        assert m["pdf_url"] == "https://www.bis.org/publ/work839.pdf"
        assert "_scored_now" not in m
        (uid, (t2, m2, fs2)), = [(u, v) for u, v in rows.items() if u != "t:slug839"]
        assert m2["url"] == new and m2["source"] == "BIS Working Papers"
        assert fs2 == "2020-02-04" and "_scored_now" not in m2
        assert m2["imported_by"] == "ingest_bis"
        assert not con.execute("SELECT 1 FROM embeddings WHERE uid='t:slug839'").fetchone()

        # a second run changes nothing it already did and adds nothing twice
        run(tmp, recs)
        con = sqlite3.connect(store.DB_PATH)
        assert con.execute("SELECT count(*) FROM items").fetchone()[0] == 2


def test_score_with_an_abstract_is_kept():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store.DB_PATH = str(pathlib.Path(tmp) / "state.db")
        con = store.connect()
        url = "https://www.bis.org/publ/work777.htm"
        row = {"uid": "t:feed777", "title": "Real title", "url": url,
               "source": "BIS Working Papers", "section": 1, "rank_score": 70,
               "relevance_category": "adjacent", "scored_by": "openai",
               "abstract": "An abstract the feed carried, long enough to count. " * 3,
               "authors": "A. Author", "date": "2015-01-01"}
        store.save(con, [dict(row, sources=["BIS Working Papers"])])
        run(tmp, [rating(0, "https://www.bis.org/publications/working-paper-777-real-title")])
        con = sqlite3.connect(store.DB_PATH)
        assert con.execute("SELECT count(*) FROM items").fetchone()[0] == 1
        t, m = con.execute("SELECT title, meta FROM items").fetchone()
        m = json.loads(m)
        assert t == "Real title" and m["scored_by"] == "openai" and m["rank_score"] == 70
        assert m["pdf_url"] == "https://www.bis.org/publ/work777.pdf"


def test_lower_case_by_belongs_to_the_title():
    p = ingest_bis.parse_page(PAGE.format(n=982, t="Navigating by r*: safe or hazardous?"))
    assert p["title"] == "Navigating by r*: safe or hazardous?", p["title"]
    assert p["authors"] == "Ann Smith, Bob Jones and Carl Wu", p["authors"]
    many = PAGE.replace("By Ann Smith &#44; Bob Jones and Carl Wu", "4 Authors")
    p = ingest_bis.parse_page(many.format(n=760, t="Gross capital flows by banks, corporates"))
    assert p["title"] == "Gross capital flows by banks, corporates" and p["authors"] == ""


def test_title_cut_at_by_is_corrected():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store.DB_PATH = str(pathlib.Path(tmp) / "state.db")
        con = store.connect()
        url = "https://www.bis.org/publications/working-paper-905-navigating"
        TITLES[905] = "Navigating by falling stars"
        row = {"uid": "t:cut905", "title": "Navigating", "url": url,
               "source": "BIS Working Papers", "section": 1, "rank_score": 60,
               "relevance_category": "adjacent", "scored_by": "claude",
               "abstract": "An abstract already stored, long enough to count here. " * 3,
               "authors": "falling stars 4 Authors", "date": "2024-03-14",
               "imported_by": "ingest_bis"}
        store.save(con, [dict(row, sources=["BIS Working Papers"])])
        run(tmp, [rating(0, url)])
        con = sqlite3.connect(store.DB_PATH)
        t, m = con.execute("SELECT title, meta FROM items").fetchone()
        m = json.loads(m)
        assert t == m["title"] == "Navigating by falling stars", t
        assert m["authors"] == "Ann Smith, Bob Jones and Carl Wu", m["authors"]
        assert m["rank_score"] == 60                     # a score with an abstract is kept


def test_parse_page_rejects_other_pages():
    assert ingest_bis.parse_page("<html>BIS media release</html>") == {}
    assert ingest_bis.wp_number("https://www.bis.org/publ/work1063.pdf") == 1063
    assert ingest_bis.wp_number("https://www.bis.org/publications/bulletin-36-x") is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
