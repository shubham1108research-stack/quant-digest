#!/usr/bin/env python3
"""Mail the papers whose scores have just come in.

The digest collects papers but does not score them: a Claude routine does, a few
hours later. The email used to go out with the collection, so every paper in it
was unread. It now goes out from claude-import.yml, right after the scores are
imported, and lists only papers scored for the first time since the last email.

    python tools/scored_email.py              # mail newly scored papers, if any
    python tools/scored_email.py --backstop   # the late run: if nothing went out
                                              # today, say how many are waiting
    python tools/scored_email.py --dry-run    # counts only; sends and marks nothing

Prints counts only: Actions logs on this public repository are public.
"""

import argparse
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import emailer                                          # noqa: E402
import store                                            # noqa: E402

RECENT_DAYS = 21       # a bulk re-rating of old papers is not news
MAX_ITEMS = 120
SENT_KEY = "last_scored_email"


def unsent(con, today: dt.date) -> list:
    """Papers first scored since the last email, best first."""
    since = (today - dt.timedelta(days=RECENT_DAYS)).isoformat()
    out = []
    for uid, title, url, section, meta in con.execute(
            "SELECT uid, title, url, section, meta FROM items "
            "WHERE first_seen >= ?", (since,)):
        try:
            m = json.loads(meta or "{}")
        except ValueError:
            continue
        if (not m.get("scored_on") or m.get("emailed_on") or m.get("retired")
                or not isinstance(m.get("rank_score"), int)):
            continue
        m.update(uid=uid, title=title or m.get("title", ""),
                 url=url or m.get("url", ""))
        m["section"] = int(section) if str(section).isdigit() else m.get("section")
        m.setdefault("sources", [m.get("source", "")])
        out.append(m)
    out.sort(key=lambda m: m["rank_score"], reverse=True)
    return out


def mark(con, items, today: dt.date) -> None:
    for m in items:
        store.update_meta(con, m["uid"], {"emailed_on": today.isoformat()})
    store.kv_set(con, SENT_KEY, today.isoformat())      # commits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backstop", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    today = dt.datetime.now(dt.timezone.utc).date()
    con = store.connect()
    items = unsent(con, today)
    from claude_queue import pending
    waiting = len(pending(con))
    print(f"[email] {len(items)} newly scored papers, {waiting} still waiting", flush=True)

    notes = [f"{waiting} papers are waiting for a score."] if waiting else []
    if not items:
        if not a.backstop or not waiting or store.kv_get(con, SENT_KEY) == today.isoformat():
            print("[email] nothing to send")
            return
        notes = [f"No new scores came in today. {waiting} papers are waiting: "
                 "check that the scheduled scoring task ran."]
    if a.dry_run:
        print("[email] dry run: nothing sent or marked")
        return
    emailer.send(emailer.render(items[:MAX_ITEMS], notes))
    mark(con, items, today)
    con.close()
    print("[email] sent")


if __name__ == "__main__":
    main()
