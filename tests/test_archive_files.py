"""The split archive. Run: python tests/test_archive_files.py"""
import json
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import archive_files as a                               # noqa: E402

d = pathlib.Path(tempfile.mkdtemp())
rows = [{"uid": f"u{i}", "title": "é — “q”" * 5, "score": None, "n": i} for i in range(500)]
want = [{k: v for k, v in r.items() if v is not None} for r in rows]
a.PART_BYTES = 9000
first = a.write(d, rows)
assert len(first) > 2 and a.read(d) == want
assert all((d / n).stat().st_size <= 9000 for n in first)
second = a.write(d, rows[:100])                         # old parts are cleared
assert {p.name for p in d.glob("archive-*")} == set(second) and len(a.read(d)) == 100
assert a.write(d, rows[:100]) == second                 # same papers, same names
a.write(d, [])
assert a.read(d) == []
(d / "archive.json").write_text(json.dumps(want))       # the old single file
assert a.read(d) == want
m = a.write(d, rows)
top = json.loads((d / "archive.json").read_text())
(d / "archive.json").write_text(json.dumps({**top, "parts": m[:-1]}))
try:
    a.read(d)
    raise SystemExit("a missing part went unnoticed")
except ValueError:
    pass
print("archive: ok")
