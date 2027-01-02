"""The quarterly Watchlist Refresh job (.github/workflows/watchlist-refresh.yml).
Run: python -m pytest tests/test_watchlist_refresh.py"""
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_gen_watchlist_loads_when_run_as_a_script():
    # `python tools/gen_watchlist.py` puts tools/ on the path, not the repo
    # root, so the repo's own modules import only after the script adds it
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run(
        [sys.executable, "-c",
         "import runpy; runpy.run_path('gen_watchlist.py', run_name='loaded')"],
        cwd=ROOT / "tools", env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_the_step_that_calls_openalex_has_the_key():
    wf = (ROOT / ".github/workflows/watchlist-refresh.yml").read_text(encoding="utf-8")
    steps = re.split(r"\n(?=      - )", wf)
    step = next(s for s in steps if "run: python tools/gen_watchlist.py" in s)
    assert "OPENALEX_API_KEY: ${{ secrets.OPENALEX_API_KEY }}" in step
