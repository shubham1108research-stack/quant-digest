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
