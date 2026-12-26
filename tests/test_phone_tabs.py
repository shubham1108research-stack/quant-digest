"""Every phone tab has its pane, title and view, and CV review is one of them:
it shipped on 2026-12-22 for the desktop site only, so a phone never showed it.
Run: python tests/test_phone_tabs.py"""
import pathlib
import re

M = pathlib.Path(__file__).resolve().parent.parent / "docs" / "m"
html = (M / "index.html").read_text(encoding="utf-8")
js = (M / "app.js").read_text(encoding="utf-8")

tabs = re.findall(r'<a data-tab="(\w+)"', html)
panes = re.findall(r'id="pane-(\w+)" data-tab="(\w+)"', html)
titles = re.search(r"var TITLES = \{(.*?)\};", js).group(1)
views = re.search(r"var VIEWS = \{(.*?)\};", js).group(1)
assert "cv" in tabs and len(tabs) == len(set(tabs))
assert [a for a, b in panes if a == b] == tabs, (panes, tabs)
for t in tabs:
    assert re.search(rf"\b{t}: ", titles) and re.search(rf"\b{t}: ", views), t

# both modes are ones the server accepts, and the CV is never stored on the phone
server = (M.parent.parent / "functions" / "_lib" / "council.js").read_text(encoding="utf-8")
for mode in re.findall(r"'(cv\w+)', '(?:Review|Interview prep)'", js):
    assert f'"{mode}"' in server.split("CV_MODES =")[1].split("]")[0], mode
cv = js[js.index("// ------------------------------------------------------------- CV\n"):
        js.index("// ------------------------------------------------------------- Saved\n")]
assert "store.set" not in cv and "localStorage." not in cv
print("phone tabs: ok")
