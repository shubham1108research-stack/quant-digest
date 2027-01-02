"""Small display faults on the desktop page, seen at phone width.
Run: python -m pytest tests/test_page_display.py"""
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILES = ["portal.py", "docs/index.html"]


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", FILES)
def test_narrow_ask_box_rule_comes_after_the_base_rule(name):
    # equal specificity: whichever .askbox rule is later wins, so the stacked
    # layout has to follow the row layout or the question box is squeezed
    css = _read(name)
    base = css.index(".askbox{display:flex;")
    narrow = css.index(".askbox{flex-direction:column;align-items:stretch;}")
    assert narrow > base


@pytest.mark.parametrize("name", FILES)
def test_unlabelled_tabs_are_not_drawn(name):
    # the paper-map and PDF tabs have no label until a paper opens them
    page = _read(name)
    assert '<button id="t-pmap" hidden></button>' in page
    assert re.search(r"\.subtabs button:empty\s*\{display:none;\}", page)


@pytest.mark.parametrize("name", FILES)
def test_data_from_today_is_called_today_all_day(name):
    expr = re.search(r"const days=(.+?);\n", _read(name)).group(1)
    js = ("const MAXSEEN='2026-12-30';const R=[];"
          "for(const t of ['2026-12-30T00:01Z','2026-12-30T14:40Z','2026-12-30T23:59Z',"
          "'2026-12-31T00:01Z','2026-12-31T23:59Z']){Date.now=()=>+new Date(t);"
          f"R.push({expr});}}console.log(R.join())")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "0,0,0,1,1"


@pytest.mark.parametrize("name", FILES)
def test_sleeve_filters_can_be_hidden(name):
    # .tagbar sets display:flex, which beats the browser's own [hidden] rule, so
    # the buttons stayed on tabs they do not filter (Ask, NBER, Monthly, CV)
    assert re.search(r"^\.tagbar\[hidden\]\s*\{display:none;\}", _read(name), re.M)
