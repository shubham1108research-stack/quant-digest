"""Non-papers and non-abstracts found in the December 2026 re-rating.
Run: python tests/test_junk_filters.py"""
import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT)]
import scoring                                          # noqa: E402
import store                                            # noqa: E402


def test_bot_log_titles_are_junk():
    for t in ("LAB #870 HARMFUL: VIDEO SCOUT: The Simplest Scalping Strategy",
              "MODEL ADOPTION #988: REJECT — LEDGER BENCH: Apply filter",
              "**E8 Volume Spiral Resonance in BTC",
              "E8-Volatility Phase Lock: a lattice view",
              "New edge proposed: volume spike fade"):
        assert scoring.is_junk(t), t


def test_real_titles_are_not_junk():
    for t in ("Time Series Momentum", "Which Trend Is Your Friend?",
              "Lab Experiments in Finance", "Model Adoption and Diffusion in Asset Management",
              "Exchange Rate Reconnect", "Board Composition and Risk"):
        assert not scoring.is_junk(t), t


def test_contributor_lists_are_not_abstracts():
    for t in ("1. Clifford Asness 1. is a co-founder of AQR Capital Management in Greenwich, CT.",
              "1. Marcos López de Prado 1. is a senior managing director at Guggenheim Partners",
              "1. Deniz Ozenbas 1. is with Feliciano School of Business at Montclair State",
              "Introduction 1. John C. Bogle <!-- --> 1. To order reprints of this report, please contact"):
        assert store.is_junk_abstract(t), t
    for t in ("1. Introduction Part 1 of this analysis, which is available here, examines filters",
              "1. Introduction This paper is about time-series momentum in futures markets."):
        assert not store.is_junk_abstract(t), t


def test_another_papers_abstract():
    wine = ("Iron plays a key role in wine oxidation. The reduction potential of the "
            "Fe(III)/Fe(II) redox couple in wine controls the rate at which oxygen is "
            "consumed, and was measured here across a panel of red and white wines "
            "with differing pH, phenolic content and sulfur dioxide additions, under "
            "controlled storage temperatures over twelve months.")
    assert store.is_mismatched_abstract(
        wine, "Active Versus Laddered Municipal Bond Portfolio Management")
    assert store.is_junk_abstract(
        wine, "Active Versus Laddered Municipal Bond Portfolio Management")
    assert not store.is_junk_abstract(wine)            # no title: no judgement
    # a short title sharing only a stem, and a finance abstract under a short title
    memory = ("Studies of human memory indicate that features of an event evoke "
              "memories of prior associated contextual states, which in turn become "
              "associated with the current event's features. This mechanism allows "
              "the remote past to influence the present, even as agents gradually "
              "update their beliefs about the world around them.")
    assert not store.is_mismatched_abstract(
        memory, "A Retrieved-Context Theory Of Financial Decisions")
    assert not store.is_mismatched_abstract(
        "The author tests two value strategies on the Domini Social Index and finds "
        "a rebalanced portfolio earns higher returns. " * 3, "Socially Responsible Investing")
    assert not store.is_mismatched_abstract("Short blurb about wine.", "Bond Ladders")


def test_update_meta_rejects_another_papers_abstract():
    con = sqlite3.connect(":memory:")
    con.executescript(store.SCHEMA)
    con.execute("INSERT INTO items (uid, title, meta) VALUES (?,?,?)",
                ("doi:x", "Active Versus Laddered Municipal Bond Portfolio Management",
                 json.dumps({"title": "Active Versus Laddered Municipal Bond Portfolio Management"})))
    wine = ("Iron plays a key role in wine oxidation, and the reduction potential of the "
            "redox couple in wine controls the rate at which oxygen is consumed across "
            "a panel of red and white wines with differing pH and phenolic content, "
            "measured under controlled storage temperatures over twelve months, "
            "with three replicates per wine.")
    assert not store.update_meta(con, "doi:x", {"abstract": wine})


def test_junk_abstracts():
    assert store.is_junk_abstract(
        "//static.cambridge.org/content/id/urn%3Acambridge.org%3Aid%3Aarticle"
        "%3AS0022109026103251/resource/name/firstPage-pdf-S0022109026103251a.jpg")
    assert store.is_junk_abstract("https://example.org/figure.png")
    assert store.is_junk_abstract(
        "You are leaving Man Group’s website and entering a third-party website "
        "that is not controlled, maintained, or monitored by Man Group.")
    assert not store.is_junk_abstract("")
    assert not store.is_junk_abstract(None)
    assert not store.is_junk_abstract(
        "We study time-series momentum across 58 futures; see https://x.org for data.")


def _db():
    con = sqlite3.connect(":memory:")
    con.executescript(store.SCHEMA)
    return con


def test_save_drops_a_junk_abstract_but_keeps_the_paper():
    con = _db()
    store.save(con, [{"uid": "doi:1", "title": "A paper", "sources": ["x"],
                      "abstract": "//static.cambridge.org/a.jpg"}])
    m = json.loads(con.execute("SELECT meta FROM items").fetchone()[0])
    assert m["abstract"] == "" and m["title"] == "A paper"


def test_update_meta_never_writes_junk_but_replaces_it():
    con = _db()
    store.save(con, [{"uid": "doi:1", "title": "A paper", "sources": ["x"]}])
    con.execute("UPDATE items SET meta=? WHERE uid='doi:1'",
                (json.dumps({"abstract": "//static.cambridge.org/a.jpg"}),))
    assert not store.update_meta(con, "doi:1", {"abstract": "https://b.org/c.jpg"})
    assert store.update_meta(con, "doi:1", {"abstract": "We find a real result."})
    m = json.loads(con.execute("SELECT meta FROM items").fetchone()[0])
    assert m["abstract"] == "We find a real result."


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
