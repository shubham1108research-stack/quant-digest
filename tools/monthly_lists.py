#!/usr/bin/env python3
"""The Monthly and NBER lists: show them, or rebuild months from the archive.

Rebuilding uses only papers already in state.db and the scores they already
have. It fetches nothing and calls no model, so it is free.

  python tools/monthly_lists.py show
  python tools/monthly_lists.py rebuild 2026-09 2026-10 2026-11 2026-12

Prints counts only: Actions logs are public.
"""

import argparse
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import monthly      # noqa: E402


def show() -> None:
    for p in (monthly.MONTHLY, monthly.NBER):
        data = monthly._load(p, {})
        keys = sorted(data)[-6:]
        print(f"[lists] {p.name}: {len(data)} months; "
              + ", ".join(f"{k}={len(data[k])}" for k in keys), flush=True)


def stats(con, months) -> None:
    items = monthly._archive_items(con)
    for m in months:
        pool = [it for it in items if monthly._month_of(it) == m]
        scored = sum(it.get("relevance_category") is not None for it in pool)
        rel = sum(it.get("relevance_category") not in (None, "off_topic") for it in pool)
        print(f"[lists] {m}: {len(pool)} archived, {scored} scored, "
              f"{rel} on topic", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("show", "rebuild"))
    ap.add_argument("months", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.action == "show":
        return show()
    bad = [m for m in args.months if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", m)]
    if bad or not args.months:
        sys.exit(f"months must be YYYY-MM; got {bad or 'none'}")
    import store                                       # noqa: PLC0415
    con = store.connect()
    stats(con, args.months)
    lists = monthly._load(monthly.MONTHLY, {})
    nber = monthly._load(monthly.NBER, {})
    monthly.rebuild(con, lists, args.months, print)
    monthly.rebuild_nber(con, nber, args.months, print)
    if args.dry_run:
        print("[lists] dry run: nothing written")
        return None
    monthly._save(monthly.MONTHLY, lists)
    monthly._save(monthly.NBER, nber)
    return show()


if __name__ == "__main__":
    main()
