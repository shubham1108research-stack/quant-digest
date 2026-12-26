import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import prune  # noqa: E402

FEN = "inbox:publish.ssrn.com"


def test_off_topic_medical_ssrn_goes():
    assert prune._medical_ssrn("Bayesian Survival Modeling of Hospitalized Tuberculosis Patients",
                               {"source": FEN, "relevance_category": "off_topic"})


def test_health_economics_off_topic_goes():
    assert prune._medical_ssrn("Deductible Choice in Swiss Health Insurance",
                               {"source": FEN, "relevance_category": "off_topic"})


def test_finance_paper_mentioning_covid_stays():
    assert not prune._medical_ssrn("Informed Trading during the COVID-19 Pandemic",
                                   {"source": FEN, "relevance_category": "core_fit"})


def test_unscored_goes_only_without_finance_terms():
    assert prune._medical_ssrn("Estimates of time-to-pregnancy", {"source": FEN})
    assert not prune._medical_ssrn("COVID-19 and stock market liquidity", {"source": FEN})


def test_other_sources_untouched():
    assert not prune._medical_ssrn("Cancer screening uptake",
                                   {"source": "journal:Lancet", "relevance_category": "off_topic"})
