"""Re-tag the whole archive against the watched-author roster.

Two repairs, one pass:

1. Older papers by a watched author were never tagged. The tag is set only when
   a paper is collected (sources.watchlist_crossmatch), so anything already in
   the archive before an author joined the roster, or harvested by a route
   that skipped the cross-match, was missing from the Watched tab. This runs
   the same full-first-name rule over every live paper.

2. Namesakes. The OpenAlex pull (sources.watchlist) asks for works by author
   ID, and OpenAlex merges people who share a name: ophthalmology under Andrew
   Y. Chen, lymphoma under Stefan Nagel, structural engineering under Barbara
   Rossi. Those papers are in the archive only because of that pull. A paper
   whose ONLY source is the watchlist pull and that Claude rated off-topic is
   retired (hidden everywhere; the row stays so dedup remembers it) when its
   title also carries no economics vocabulary (_ECON), so an off-topic paper
   that really is the watched author's stays.

Defaults to a dry run that prints counts and the papers it would retire.
--apply writes state.db. Run it in CI after a backup, like every other writer.
"""

import argparse
import json
import pathlib
import re
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import sources  # noqa: E402


def _roster_index():
    watched = {}
    for v in sources._load_roster().values():
        k = sources._name_key(v.get("name", ""))
        if k:
            watched.setdefault(k[1], []).append((k[0], v.get("name", "")))
    return watched


def _match(authors, watched):
    if isinstance(authors, list):
        authors = ", ".join(map(str, authors))
    for a in re.split(r"[;,]", authors or ""):
        k = sources._name_key(a)
        if not k or k[1] not in watched:
            continue
        for first, name in watched[k[1]]:
            if len(k[0]) > 1 and len(first) > 1 and k[0] == first:
                return name
    return None


# Words an economist's paper almost always carries in its title. The namesake
# papers (glaucoma, lymphoma, I-sections, reservoirs) carry none of them, while
# off-topic papers that ARE the watched author's -- Shleifer on reasoning and
# choice, Harvey on disagreement, Timmermann on forecasting -- do. Only a paper
# with none of them is treated as a namesake.
_ECON = re.compile(
    r"econom|financ|market|pric|invest|trad|lend|credit|monetar|inflation|asset|"
    r"bank|capital|forecast|choice|disagree|belief|expectation|risk|return|"
    r"portfolio|wage|labor|tax|policy|carbon|innovation|firm|democra|warming",
    re.I)


def _only_watchlist(source, m):
    srcs = {s.strip().split(":")[0] for s in str(source or "").split(",") if s.strip()}
    srcs |= {str(s).split(":")[0] for s in (m.get("sources") or [])}
    return srcs <= {"watchlist"}


def run(db, apply, log=print):
    watched = _roster_index()
    if not watched:
        log("[retag] empty roster; nothing to do")
        return
    con = sqlite3.connect(db)
    tagged, retired, kept = 0, [], 0
    updates = []
    for uid, title, source, meta in con.execute("SELECT uid, title, source, meta FROM items"):
        try:
            m = json.loads(meta or "{}")
        except ValueError:
            continue
        if m.get("retired"):
            continue
        if m.get("watchlist"):
            if (m.get("relevance_category") == "off_topic" and _only_watchlist(source, m)
                    and not _ECON.search(title or "")):
                m["retired"] = "watchlist-namesake"
                retired.append((m.get("watchlist_author") or "?", title or ""))
                updates.append((json.dumps(m), uid))
            else:
                kept += 1
            continue
        name = _match(m.get("authors"), watched)
        if name:
            m["watchlist"] = True
            m["watchlist_author"] = name
            tagged += 1
            updates.append((json.dumps(m), uid))
    log(f"[retag] already tagged and kept: {kept}")
    log(f"[retag] newly tagged older papers: {tagged}")
    log(f"[retag] namesake papers to retire: {len(retired)}")
    if apply:
        con.executemany("UPDATE items SET meta=? WHERE uid=?", updates)
        con.commit()
        log(f"[retag] wrote {len(updates)} rows")
    con.close()
    return retired


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="state.db")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--list", action="store_true", help="print the papers to retire (local use only: titles)")
    a = ap.parse_args()
    r = run(a.db, a.apply)
    if a.list and r:
        for who, t in sorted(r):
            print(f"  {who} | {t[:100]}")
