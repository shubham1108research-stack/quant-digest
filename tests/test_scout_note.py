"""The strategy scout's note: the command and the site agree on its headings, and
/m/answer.js lays it out as cards on screen and in the HTML and .md files.

The layout half runs in a headless browser and is skipped where there is none."""

import html
import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PARTS = ["Hypothesis", "Signal", "Data", "Anchor papers", "Trade", "Economics",
         "Risks", "Test plan", "Verdict"]
NOTE = """## At a glance
Theme: grains.

| # | Idea | Confidence |
|---|---|---|
| 1 | Crush | Medium |

## 1. Own deferred crush
### Hypothesis
When processors sell forward, the margin earns 2% a month. <script>alert(1)</script>
### Signal
1. Take the margin.

```
## 9. not a heading
### Data
z = (m - mean) / sd
```
### Data
| Series | Source |
|---|---|
| Soybeans | CME |
### Anchor papers
| Paper | Read |
|---|---|
| [Crush spread](https://doi.org/10.1/x) (2025) [new] `doi:10.1/x` | full text |
### Trade
Long meal and oil, short beans.

## 2. An older-style idea
- **Edge**: dealers must hedge. EDGE-TEXT
  - a nested point
- **Expression**: a DV01-neutral fly.
- **Signal construction**: z-score of the gap.
  ```
  - **Data**: not a label
  z = gap / sd
  ```
- **Conditioning and sizing**: off when wide.
- **Evidence**: [Old paper](https://doi.org/10.1/y) (2020) [archive]
- **Economics:** 2bp a trade.
- **In the book**: helped in 2008.
- **What the sceptic says**: crowded.
- **Research plan**: run a placebo.
- **Data.** CFTC, from 2006.
- **Effort** (10 days) and **Confidence** (Low, one source).

## 3. The first runs' style
**Thesis**: a premium. THESIS-TEXT
**Universe and data**: 24 futures.
**Signal**: rank by carry.
**Portfolio**: equal risk.
**First test**: one backtest.

## 4. Nothing recognisable
Just prose. KEEP-ME

### Rejected
- Something else.
"""


def _browser():
    for p in ("msedge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        if shutil.which(p):
            return shutil.which(p)
    p = pathlib.Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
    return str(p) if p.exists() else None


def _run(tmp_path):
    js = (ROOT / "docs/m/answer.js").read_text(encoding="utf-8")
    note = {"question": "Strategy ideas: grains", "at": "2026-12-30T18:55:59Z", "mode": "ideas", "verdict": NOTE}
    page = tmp_path / "t.html"
    page.write_text(
        '<!DOCTYPE html><meta charset="utf-8"><body><script>' + js + "</script><script>"
        "var n=" + json.dumps(note).replace("<", "\\u003c") + ";var A=window.QDAnswer;"
        "var p=document.createElement('pre');p.id='out';"
        "p.textContent=JSON.stringify({note:A.note(n),page:A.page(n),md:A.markdown(n),"
        "plain:A.note({mode:'council',verdict:n.verdict})});"
        "document.body.appendChild(p);</script>", encoding="utf-8")
    dom = subprocess.run(
        [_browser(), "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={tmp_path / 'prof'}",
         "--dump-dom", page.as_uri()], capture_output=True, timeout=60).stdout.decode("utf-8")
    return json.loads(html.unescape(re.search(r'<pre id="out">(.*)</pre>', dom, re.S).group(1)))


@pytest.mark.skipif(not _browser(), reason="no browser here")
def test_an_ideas_note_becomes_cards(tmp_path):
    out = _run(tmp_path)
    for h in (out["note"], out["page"]):
        assert h.count('<section class="qi"') == 4
        assert h.count('<div class="qi-key">') == 4 + 4 + 3       # the parts to read first, old notes included
        assert "## 9. not a heading" in h                         # a heading inside code stays code
        assert "<script>" not in h
    assert 'href="#idea-1"' in out["page"] and 'id="idea-1"' in out["page"]
    assert "Strategy ideas ·" in out["page"] and "Strategy ideas ·" in out["md"]
    assert "### Hypothesis" in out["md"] and "### Anchor papers" in out["md"]
    # older notes come out under today's headings, in today's order, with no text lost
    old = out["md"].split("## 2. An older-style idea")[1].split("## 3. ")[0]
    assert re.findall(r"^### (.+)$", old, re.M) == PARTS
    for s in ("EDGE-TEXT\n- a nested point", "- **Data**: not a label", "**Conditioning and sizing**: off when wide.",
              "2bp a trade.", "**In the book**: helped in 2008.", "**What the sceptic says**: crowded.",
              "CFTC, from 2006.", "**Effort** (10 days) and **Confidence** (Low, one source)."):
        assert s in old, s
    first = out["md"].split("## 3. The first")[1].split("## 4. ")[0]
    assert re.findall(r"^### (.+)$", first, re.M) == ["Hypothesis", "Signal", "Data", "Trade", "Test plan"]
    assert "**Portfolio**: equal risk." in first and "KEEP-ME" in out["md"]
    assert re.search(r"^## Rejected$", out["md"], re.M)            # not inside the last idea's card
    assert "qi" not in re.findall(r'class="(\w+)"', out["plain"])  # other answers are unchanged


def test_the_command_asks_for_the_headings_the_site_sets_apart():
    cmd = (ROOT / ".claude/commands/strategy-scout.md").read_text(encoding="utf-8")
    assert re.findall(r"^- `### (.+?)`", cmd, re.M) == PARTS
    key = re.search(r"var KEY = /\^\((.+?)\)", (ROOT / "docs/m/answer.js").read_text(encoding="utf-8")).group(1)
    assert key.split("|") == [p.lower() for p in PARTS[:4]]
