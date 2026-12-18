#!/usr/bin/env python3
"""Take abstracts that are not this paper's abstract off archived rows.

Two kinds, both found in the December 2026 re-rating:

  * what store.is_junk_abstract recognises -- a bare link, a site notice, a
    contributor list or reprint notice, or another paper's abstract (no word
    shared with the title and no finance vocabulary);
  * the uids in tools/wrong_abstracts.txt -- papers Sonnet, reading title and
    abstract side by side, said carry someone else's abstract. Most are Journal
    of Portfolio Management family records whose OpenAlex entry holds a medical
    abstract, so fill_abstracts would fetch the same text straight back.

The text is not thrown away: it moves to `abstract_removed`, which keeps the
change reversible (--restore) and tells fill_abstracts not to refetch it.

  python tools/clean_abstracts.py --dry-run
  python tools/clean_abstracts.py
  python tools/clean_abstracts.py --restore
"""

import argparse
import collections
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import store     # noqa: E402

LIST = ROOT / "tools" / "wrong_abstracts.txt"


def log(m):
    print(m, flush=True)


def listed() -> set:
    if not LIST.exists():
        return set()
    return {ln.strip() for ln in LIST.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")}


def reason(uid, title, abstract, flagged) -> str:
    if store.is_junk_abstract(abstract):
        return "not_an_abstract"
    if store.is_mismatched_abstract(abstract, title or ""):
        return "other_papers_abstract"
    if uid in flagged:
        return "flagged_in_rerating"
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--restore", action="store_true",
                    help="put every removed abstract back")
    a = ap.parse_args()

    con = store.connect()
    flagged = listed()
    why = collections.Counter()
    changes = []
    for uid, title, meta in con.execute("SELECT uid, title, meta FROM items"):
        try:
            m = json.loads(meta) if meta else {}
        except Exception:                               # noqa: BLE001
            continue
        if a.restore:
            if m.get("abstract_removed"):
                m["abstract"] = m.pop("abstract_removed")
                m.pop("abstract_removed_why", None)
                changes.append((uid, m))
                why["restored"] += 1
            continue
        ab = (m.get("abstract") or "").strip()
        if not ab:
            continue
        r = reason(uid, title, ab, flagged)
        if not r:
            continue
        why[r] += 1
        m["abstract_removed"] = m["abstract"]
        m["abstract_removed_why"] = r
        m["abstract"] = ""
        changes.append((uid, m))

    log(f"[clean] {len(changes):,} rows {dict(why)}"
        f"{' (dry run, nothing written)' if a.dry_run else ''}")
    log(f"[clean] {len(flagged):,} uids listed in {LIST.name}")
    if a.dry_run:
        return 0
    for uid, m in changes:
        con.execute("UPDATE items SET meta=? WHERE uid=?",
                    (json.dumps(m, default=str), uid))
    con.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
