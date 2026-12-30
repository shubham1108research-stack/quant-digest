import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import import_history as h  # noqa: E402


def _w(issued, created=(2015, 3, 9), **k):
    return {"DOI": "10.2139/SSRN.1", "title": ["A &amp; B"], "issued": {"date-parts": [list(issued)]},
            "created": {"date-parts": [list(created)]}, **k}


def test_full_date_is_kept():
    assert h.paper_date(_w((2014, 7, 2))) == "2014-07-02"
    assert h.paper_date(_w((2014, 7))) == "2014-07-01"


def test_year_only_uses_posting_month_only_when_years_agree():
    assert h.paper_date(_w((2015,))) == "2015-03-09"
    assert h.paper_date(_w((2012,))) == "2012"
    assert h.paper_date(_w((None,))) == "2015-03-09"


def test_ssrn_and_journal_sources():
    it = h.build(_w((2015,), abstract="<jats:p>x &lt; 0</jats:p>"))
    assert (it["source"], it["doi"], it["title"], it["abstract"]) == (
        "SSRN (via Crossref)", "10.2139/ssrn.1", "A & B", "x < 0")
    j = _w((2015, 1, 1), ISSN=["1059-8596"])
    j["DOI"] = "10.3905/x"
    it = h.build(j)
    assert it["source"] == "journal:Journal of Fixed Income" and it["tier"] == "T2"


def test_a_held_unscored_paper_is_left_alone(tmp_path, monkeypatch):
    """29 Dec 2026: two approved papers were already held, unscored. Rating them
    changed existing rows, and the only-adds check rightly stopped the import."""
    import json
    import sqlite3
    import store

    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE items (uid TEXT PRIMARY KEY, title TEXT, source TEXT, section TEXT,"
                " area TEXT, url TEXT, meta TEXT, first_seen TEXT DEFAULT (date('now')))")
    held = json.dumps({"title": "Held paper", "date": "2015-01-01"})
    con.execute("INSERT INTO items (uid, title, meta) VALUES ('doi:10.2139/ssrn.1', 'Held paper', ?)", (held,))
    lv = {"level": 2, "why": ""}
    recs = [{"i": n, "uid": f"doi:10.2139/ssrn.{n}", "relevance": lv, "relevance_category": "core_fit",
             "generality": lv, "contribution": {**lv, "provisional": True}, "novelty_type": "empirical",
             "testability": lv, "antecedent_match": "ambiguous", "sleeves": ["carry"], "tags": [],
             "desk_fit": lv, "topic": "Asset Pricing & Factor Models", "summary": "s"} for n in (1, 2)]
    f = tmp_path / "history_scores_t.json"
    f.write_text(json.dumps(recs))
    work = _w((2015,), abstract="carry returns " * 15)
    work.update(DOI="10.2139/ssrn.2", title=["New carry paper"])
    monkeypatch.setattr(h, "fetch", lambda dois: {"10.2139/ssrn.2": work})
    monkeypatch.setattr(store, "connect", lambda: con)
    monkeypatch.setattr(sys, "argv", ["x", str(f)])
    h.main()
    rows = dict(con.execute("SELECT uid, meta FROM items"))
    assert rows["doi:10.2139/ssrn.1"] == held
    assert json.loads(rows["doi:10.2139/ssrn.2"])["scored_by"] == "claude"


def test_abstract_falls_back_and_uses_the_published_version(monkeypatch):
    """OpenAlex is asked about the named DOI first; Semantic Scholar gets only
    what OpenAlex did not have."""
    long = "carry returns " * 15
    monkeypatch.setattr(h.time, "sleep", lambda s: None)
    monkeypatch.setattr(h.fill_abstracts, "from_openalex", lambda d: {"10.1/pub": "openalex " + long})
    asked = []
    monkeypatch.setattr(h, "_post", lambda c: asked.append(c) or [{"abstract": "s2 " + long}, None])
    got = h.other_abstracts({"10.2/a": ["10.1/pub", "10.2/a"], "10.2/b": ["10.2/b"], "10.2/c": ["10.2/c"]})
    assert asked == [["10.2/b", "10.2/c"]]
    assert got["10.2/a"].startswith("openalex") and got["10.2/b"].startswith("s2")
    assert "10.2/c" not in got


def test_named_source_replaces_crossref_and_held_versions_are_skipped(tmp_path, monkeypatch, capsys):
    """abstract_doi marks a Crossref abstract as missing or wrong, so Crossref's
    is never stored; and a paper whose published version is held is not added."""
    import json
    import sqlite3
    import store

    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE items (uid TEXT PRIMARY KEY, title TEXT, source TEXT, section TEXT,"
                " area TEXT, url TEXT, meta TEXT, first_seen TEXT DEFAULT (date('now')))")
    con.execute("INSERT INTO items (uid, title, meta) VALUES ('doi:10.1/held', 'Published title', '{}')")
    lv = {"level": 2, "why": ""}
    base = {"relevance": lv, "relevance_category": "core_fit", "generality": lv,
            "contribution": {**lv, "provisional": True}, "novelty_type": "empirical", "testability": lv,
            "antecedent_match": "ambiguous", "sleeves": ["carry"], "tags": [], "desk_fit": lv,
            "topic": "Asset Pricing & Factor Models", "summary": "s"}
    recs = [{**base, "i": 1, "uid": "doi:10.2139/ssrn.1", "abstract_doi": "10.2139/ssrn.1"},
            {**base, "i": 2, "uid": "doi:10.2139/ssrn.2", "abstract_doi": "10.1/held"}]
    f = tmp_path / "history_scores_t.json"
    f.write_text(json.dumps(recs))
    works = {}
    for n in (1, 2):
        w = _w((2015,), abstract="wrong paper " * 15)
        w.update(DOI=f"10.2139/ssrn.{n}", title=[f"Working title {n}"])
        works[f"10.2139/ssrn.{n}"] = w
    monkeypatch.setattr(h, "fetch", lambda dois: works)
    monkeypatch.setattr(h.oa, "preflight", lambda log: True)
    monkeypatch.setattr(h, "other_abstracts", lambda want: {d: "right paper " * 15 for d in want})
    monkeypatch.setattr(store, "connect", lambda: con)
    monkeypatch.setattr(sys, "argv", ["x", str(f)])
    h.main()
    rows = dict(con.execute("SELECT uid, meta FROM items"))
    assert set(rows) == {"doi:10.1/held", "doi:10.2139/ssrn.1"}
    assert "right paper" in json.loads(rows["doi:10.2139/ssrn.1"])["abstract"]
    assert "wrong paper" not in rows["doi:10.2139/ssrn.1"]
    assert "'published version already held': 1" in capsys.readouterr().out
