"""Off-topic papers stay out, and "For the desk" means implementable.
Every title here is real: from the 2026-12-23 digest, queue or archive.
Run: python tests/test_scope.py"""
import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import emailer                                          # noqa: E402
import main                                             # noqa: E402
import prune                                            # noqa: E402
import scoring                                          # noqa: E402
import sources                                          # noqa: E402

OA = "SSRN (via OpenAlex)"


def off(title, abstract="", source=OA, doi=""):
    return scoring.off_scope(title, abstract, source, doi)


def test_other_sciences_are_out_of_scope():
    for t in ("Derivation of Model for Approximation of Flood Quantiles",
              "A cell surface proteomic atlas reveals socioeconomic-status-associated immune diversity",
              "Numerical Investigation on Collapse Strength of Perforated Casing in Heavy Oil Thermal Recovery Wells",
              "Volatile Profile and Sensory Acceptability of Iberian Salchichón Formulated with Different Carbohydrates"):
        assert off(t), t
    # finance-sounding words in a medical abstract do not rescue it
    assert off("Risk factors for prostate cancer recurrence",
               "Patients were recruited at the hospital. We estimate the threshold and "
               "the default risk factor with a stochastic model and Bayesian estimator.")


def test_adverts_are_out_of_scope():
    for t in ("OKX Referral Code BONUS2027 Explained: Spot and Futures Fee Rebate Details",
              "Do Authorized User Tradelines Work?", "How Much Do Tradelines Cost?",
              "El código BONUS2027 reduce el coste de las comisiones en OKX"):
        assert off(t, source="topic:short selling") == "spam", t


def test_the_2026_12_24_digest():
    """Off-field Semantic Scholar hits and referral spam in many languages."""
    for t in ("α‐synuclein Co‐pathology Is Associated With Decline In Brain Microstructure In Alzheimer's Disease",
              "Deformation-Controlled Microstructure Development and Mechanical–Tribological Response of TiB2/A356 Composites",
              "MICROSTRUCTURE INFLUENCE ON FRICTION BEHAVIOR OF THE TI6AL4V BIOMEDICAL ALLOY AT LOW LOADS",
              "Can You Identify the Microstructure?",
              "Federated Learning Under Duty-Cycle Constraints: Link-Aware Update Sizing and "
              "Spreading-Factor Selection for LoRa Sensor Networks"):
        assert off(t, source="semantic-scholar"), t
    for t in ("Unesite kod BONUS2027 kao referalni kod na OKX za niže provizije pri trgovanju",
              "OKX BONUS2027 suosituskoodi ja kulujen hallinta: Mitä sinun tulee tietää",
              "Henvisningskoden BONUS2027 giver rabat på handelsgebyrer hos OKX",
              "Codul de recomandare BONUS2027 pentru OKX și impactul asupra comisioanelor lunare",
              "Ako nastaviť odporúčací kód BONUS2027 na burze OKX pre zľavu na obchodné poplatky"):
        assert off(t, source="topic-sweep") == "spam", t
    for t, s in (("Covariance Shrinkage and Weight Regularization in Mean–Variance Portfolio Optimization", "semantic-scholar"),
                 ("Portfolio insurance with volatility control: Balancing risk and return", "semantic-scholar"),
                 ("Central Clearing Without Normality: Sharp Distribution-Free Thresholds", "topic-sweep"),
                 ("Dynamic Tail-Risk Hedging and Asymmetric Volatility in South African Mining Equities", "topic:tail risk")):
        assert not off(t, source=s), t


def test_a_namesake_is_not_listed_as_a_watched_author():
    bio = item("Molecular detection of Babesia, Cryptosporidium and Theileria in large-eared hedgehogs",
               watchlist=True, watchlist_author="Guanhao Feng", source="watchlist",
               abstract="Ticks from nine hedgehogs were identified by gene analysis (GenBank).")
    # a real one from the same email, whose title could pass for climate science
    econ = item("Climate variation in the United States reveals small effects of permanent "
                "warming on economic activity", watchlist=True, watchlist_author="Jonathan Berk",
                source="watchlist", abstract="We study earnings of workers who move.")
    assert scoring.likely_namesake(bio) and not scoring.likely_namesake(econ)
    # once scored, the score decides
    assert not scoring.likely_namesake({**bio, "relevance_category": "adjacent"})
    good = item("Yield curve riding", rank_score=80, **paper(3, 3))
    for others in ([], [good]):                          # nothing graded, some graded
        html = emailer.render([bio, econ, *others], [])
        assert "hedgehog" not in html and "Climate variation" in html
        assert "2 waiting for a score" in html
    assert main.hide_off_scope([bio]) == [] and "retired" not in bio   # it still gets scored


def test_finance_stays_even_next_to_another_field():
    for t in ("Flood risk and municipal bond yields", "Rainfall and Commodity Futures",
              "Drug approvals and biotech stock volatility",
              "Carry and Momentum in Cryptocurrency Perpetual Futures",
              "Path-dependent pricing rules and uniqueness of equilibrium in the Kyle-Back model",
              "Tail-Risk Hedging for Commodity Equities: An Exposure-preserving Framework"):
        assert not off(t), (t, off(t))
    # curated feeds are never judged by this rule
    assert not off("Risk factors for prostate cancer", source="NBER")


def test_openalex_feed_keeps_only_economics():
    def work(i, field):
        return {"display_name": f"Paper {i}", "doi": f"https://doi.org/10.1/{i}",
                "publication_date": "2026-12-20", "type": "preprint", "id": f"W{i}",
                "primary_topic": field and {"field": {"id": f"https://openalex.org/fields/{field}"}}}
    asked = {}

    class R:
        def json(self):
            return {"results": [work(1, 20), work(2, 27), work(3, None)]}

    def get(url, params, log, **k):
        asked.update(params)
        return R()
    real, sources._openalex_get = sources._openalex_get, get
    try:
        got = sources._openalex_works("S4210172589", "SSRN", lambda m: None)
    finally:
        sources._openalex_get = real
    assert [g["title"] for g in got] == ["Paper 1"]
    assert "primary_topic.field.id:20" in asked["filter"]


def test_new_papers_are_hidden_before_they_are_listed():
    items = [{"title": "Prostate cancer risk factors", "source": OA, "section": 3},
             {"title": "Prostate cancer risk factors", "source": OA, "section": 3, "watchlist": True},
             {"title": "Commodity momentum and carry", "source": OA, "section": 3}]
    assert main.hide_off_scope(items) == ["other_field"]
    assert items[0]["retired"] == "off_scope_other_field" and items[0]["retired_on"]
    assert "retired" not in items[1] and "retired" not in items[2]


def test_off_topic_papers_from_open_feeds_are_retired():
    base = {"rank_score": 7, "relevance_category": "off_topic", "desk_fit": 0,
            "abstract": "x", "summary": "Medical imaging with no finance content."}
    why = lambda **k: prune.reason_for("A paper", {**base, **k}, "2027-06-01")   # noqa: E731
    assert why(source="inbox:publish.ssrn.com") == "off_topic_open_feed"
    assert why(source="watchlist") == "off_topic_open_feed"
    assert why(source=OA) == "off_topic_indiscriminate_source"          # as before
    # doubt goes to the paper
    assert not why(source="NBER") and not why(source="journal:Journal of Finance")
    assert not why(source="inbox:publish.ssrn.com", desk_fit=1)
    assert not why(source="inbox:publish.ssrn.com", summary="Off-topic, title only: X.")
    assert not why(source="inbox:publish.ssrn.com", relevance_category="adjacent")
    # a watched author is protected, a namesake is not; hand-added always is
    off = {"watchlist": True, "relevance_category": "off_topic"}
    assert prune.protected("Glaucoma drops", {**off, "relevance_category": "adjacent"})
    assert not prune.protected("Glaucoma drops in elderly patients", off)
    assert prune.protected("Reasoning, memory and choice", off)     # really his, so it stays
    assert prune.protected("Glaucoma drops", {"added_on_request": "2026-12-26",
                                              "relevance_category": "off_topic"})


def paper(fit, test, cat="core_fit", kind="empirical", summary="Tests a rule."):
    return {"desk_fit": fit, "testability": {"level": test}, "relevance_category": cat,
            "novelty_type": kind, "summary": summary}


def test_desk_means_implementable():
    yes, no = scoring.implementable, lambda m: not scoring.implementable(m)
    assert yes(paper(3, 3)) and yes(paper(3, 2, cat="adjacent")) and yes(paper(2, 3))
    assert no(paper(3, 1)) and no(paper(2, 2)) and no(paper(2, 3, cat="adjacent"))
    assert no(paper(1, 3)) and no(paper(3, 3, kind="theory")) and no({})
    assert no(paper(3, 3, summary="Scored from title only: X."))
    assert yes({**paper(3, 3), "testability": 3})            # the exported shape


def item(title, **k):
    return {"title": title, "url": "https://x.org", "section": 3, "source": OA, **k}


def test_email_never_ranks_an_unread_paper():
    unread = item("Rickettsia paper", prom_hindex=80, prom_author="A B", author_score=95)
    assert emailer._plevel(unread) == 0
    html = emailer.render([unread], [])
    assert "Rickettsia" not in html and "1 waiting for a score" in html
    good = item("Yield curve riding", rank_score=80, **paper(3, 3))
    back = item("Oil shock background", rank_score=62, **paper(2, 2, cat="adjacent"))
    bad = item("Cancer imaging", rank_score=30, **paper(0, 0, cat="off_topic"))
    html = emailer.render([unread, good, back, bad], [])
    assert "Rickettsia" not in html and "Cancer" not in html
    assert html.index("For the desk") < html.index("Yield curve riding") < html.index("Oil shock")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("scope: ok")
