"""fill_post_text picks only live, unscored, title-only posts and refuses
legal notices and fragments. The page reading itself needs a browser and is
exercised by the workflow's dry run."""

import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import fill_post_text  # noqa: E402

TEXT = ("We study time-series momentum in futures markets across asset classes "
        "and find that past twelve-month returns predict future returns in most of them.")


def test_candidates():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE items (uid TEXT, title TEXT, meta TEXT)")
    rows = [
        ("t:post", {"url": "https://example.com/a"}),
        ("t:scored", {"url": "https://example.com/b", "rank_score": 50}),
        ("t:retired", {"url": "https://example.com/c", "retired": "x"}),
        ("t:hasabs", {"url": "https://example.com/d", "abstract": TEXT}),
        ("doi:10.1/x", {"url": "https://example.com/e", "doi": "10.1/x"}),
        ("t:nourl", {}),
    ]
    for uid, m in rows:
        con.execute("INSERT INTO items VALUES (?,?,?)", (uid, "Momentum everywhere", json.dumps(m)))
    assert [c[0] for c in fill_post_text.candidates(con)] == ["t:post"]


def test_usable():
    assert fill_post_text.usable(TEXT, "Momentum in futures") == ""
    assert fill_post_text.usable("", "x") == "no text on page"
    assert fill_post_text.usable("A short teaser.", "x") == "too short"
    legal = ("This is a marketing communication and may only be accessed by "
             "professional investors. By accessing this website you agree to the "
             "terms and conditions and the privacy policy set out below in full.")
    assert fill_post_text.usable(legal, "x") == "legal notice instead of text"


def test_pdf_summary():
    page = ("Momentum Everywhere\nA. Author\n\nAbstract\n" + TEXT + "\n" + TEXT +
            "\n\nKeywords: momentum, futures\n\n1 Introduction\nBody text follows here.")
    got = fill_post_text.pdf_summary(page)
    assert got.startswith("We study") and "Keywords" not in got and "Body text" not in got, got
    para = ("Title\n\n" + " ".join([TEXT] * 2) + "\n\nMore.")
    assert fill_post_text.pdf_summary(para).startswith("We study")
    assert fill_post_text.pdf_summary("Short.\n\nAlso short.") == ""


if __name__ == "__main__":
    test_candidates()
    test_usable()
    test_pdf_summary()
    print("ok")
