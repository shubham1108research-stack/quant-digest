#!/usr/bin/env python3
"""Add today's digest to DAILY.md: one row of counts, newest first.

  python tools/daily_status.py DAILY.md

Does nothing if today's digest has not run, or is already recorded. Counts only,
never titles: the repository is public.
"""

import datetime as dt
import json
import pathlib
import re
import sys

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent.parent),
                str(pathlib.Path(__file__).resolve().parent)]

import claude_queue    # noqa: E402
import main            # noqa: E402
import store           # noqa: E402

KEEP = 365
HEAD = """# Daily digest

Written by the Research Digest workflow after each day's run. Dates are UTC.
The papers themselves are in the private site, not in this repository.

| Date | New papers | In the archive | Waiting for a score |
|---|---:|---:|---:|
"""


def record(con, path: pathlib.Path, now: dt.datetime) -> bool:
    today = now.date().isoformat()
    if not main.ran_today(store.kv_get(con, "last_run_ts"), now):
        return False
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    rows = re.findall(r"^\| \d{4}-\d\d-\d\d \|.*$", old, re.M)
    if any(r.startswith(f"| {today} ") for r in rows):
        return False
    live = new = 0
    for meta, seen in con.execute("SELECT meta, first_seen FROM items"):
        new += str(seen)[:10] == today
        live += not json.loads(meta or "{}").get("retired")
    rows.insert(0, f"| {today} | {new:,} | {live:,} | {len(claude_queue.pending(con)):,} |")
    path.write_text(HEAD + "\n".join(rows[:KEEP]) + "\n", encoding="utf-8")
    return True


if __name__ == "__main__":
    done = record(store.connect(), pathlib.Path(sys.argv[1]),
                  dt.datetime.now(dt.timezone.utc))
    print("[daily] recorded" if done else "[daily] nothing to record")
