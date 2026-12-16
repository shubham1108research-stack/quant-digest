#!/usr/bin/env python3
"""Import the papers a past window is missing, from the digest's main sources.

For a stretch when the digest did not run. Same sources, duplicate rules and
scope filter as tools/count_gap.py (core sources only). Uses no LLM and no
embedding API: papers land UNSCORED and join the Claude scoring queue, and the
next Semantic Index run embeds them.

  python tools/import_gap.py 2026-08-26 2026-12-12 --dry-run
  python tools/import_gap.py 2026-08-26 2026-12-12

first_seen is set to the paper's own date, as if the digest had run that day.
That keeps thousands of old papers from showing up as new today, and from
pushing each day's new papers down the scoring queue, which is newest first.

Every row carries "imported_by", so one import can be found again.
Prints counts, never titles: Actions logs are public.
"""

import argparse
import collections
import datetime as dt
import hashlib
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
os.chdir(ROOT)

import count_gap          # noqa: E402
import embed              # noqa: E402
import fill_abstracts     # noqa: E402
import monthly            # noqa: E402
import prune              # noqa: E402
import scoring            # noqa: E402
import sources            # noqa: E402
import store              # noqa: E402

USD_PER_M_TOKENS = 0.02   # text-embedding-3-small


def log(m):
    print(m, flush=True)


def collect(con, lo, hi):
    uids, titles = count_gap.held(con)
    pool, batch, failed = [], set(), []
    for name, _, fn in count_gap.core_steps(lo, hi):
        try:
            got = fn()
        except Exception as e:                        # noqa: BLE001
            failed.append(name)
            log(f"[gap] {name} FAILED: {type(e).__name__}")
            continue
        new = 0
        for it in got:
            if not count_gap.usable(it, name, lo, hi):
                continue
            uid, t = store.make_uid(it), store.norm_title(it["title"])
            if uid not in batch:
                if uid in uids or t in titles:
                    continue
                batch.add(uid)
                titles.add(t)
                new += 1
            pool.append(it)          # a repeat uid goes on: filter_new merges it
        log(f"[gap] {name}: {new:,} new")
    return store.filter_new(con, pool), failed


def fingerprint(con, upto=None):
    """{table: (last rowid, sha of every row up to it)}: proof that the import
    only ADDED rows and altered nothing that was there."""
    out = {}
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
        last = upto[t][0] if upto else con.execute(
            f'SELECT coalesce(max(rowid), 0) FROM "{t}"').fetchone()[0]
        h = hashlib.sha256()
        for row in con.execute(f'SELECT rowid, * FROM "{t}" WHERE rowid<=? ORDER BY rowid', (last,)):
            h.update(repr(row).encode("utf-8", "surrogatepass"))
        out[t] = (last, h.hexdigest())
    return out


def enrich(items):
    sources.enrich_abstracts(items, log)              # S2: abstract, cites, h-index
    gap = [it["doi"] for it in items if it.get("doi") and not it.get("abstract")]
    log(f"[gap] {len(gap):,} still without an abstract")
    # the contact address is not needed for these calls
    fill_abstracts.MAILTO, fill_abstracts.UA = None, sources.UA
    found = fill_abstracts.from_openalex(gap)
    found.update(fill_abstracts.from_crossref([d for d in gap if d.lower() not in found]))
    for it in items:
        if not it.get("abstract") and (it.get("doi") or "").lower() in found:
            it["abstract"] = found[it["doi"].lower()]
            it["abstract_source"] = "backfill"
    log(f"[gap] OpenAlex and Crossref filled {len(found):,}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("start")
    ap.add_argument("end")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    lo, hi = (dt.date.fromisoformat(x).isoformat() for x in (a.start, a.end))
    con = store.connect()
    before = con.execute("SELECT count(*) FROM items").fetchone()[0]
    fresh, failed = collect(con, lo, hi)
    if failed and not a.dry_run:
        sys.exit(f"[gap] stopping, nothing saved: {', '.join(failed)} failed. Run it again.")
    sources.watchlist_crossmatch(fresh, log)
    enrich(fresh)
    scoring.annotate_reputation(fresh, log)

    # what the next digest's prune would retire anyway: no abstract, off scope.
    # Saved all the same: the row is how the archive remembers it has seen it.
    horizon = (dt.date.today() + dt.timedelta(days=120)).isoformat()
    today = dt.date.today().isoformat()
    why, chars, live = collections.Counter(), 0, 0
    by = collections.Counter()
    for it in fresh:
        it["imported_by"] = f"gap:{lo}:{hi}"
        r = "" if it.get("watchlist") else prune.reason_for(it["title"], it, horizon)
        if r:
            it["retired"], it["retired_on"] = r, today
            why[r] += 1
            continue
        live += 1
        by[str(it.get("date"))[:7]] += 1
        chars += len(embed._text(it, it["title"]))
    tokens = chars / 4
    log(f"[gap] {len(fresh):,} missing papers; {live:,} go live, "
        f"{sum(why.values()):,} set aside {dict(why)}")
    log("[gap] live by month: " + ", ".join(f"{m}={n}" for m, n in sorted(by.items())))
    log(f"[gap] embedding them: about {tokens/1e6:.2f}M tokens, "
        f"${tokens/1e6*USD_PER_M_TOKENS:.3f}")
    if a.dry_run:
        log("[gap] dry run: nothing saved")
        return
    was = fingerprint(con)
    store.save(con, fresh)
    for it in fresh:
        con.execute("UPDATE items SET first_seen=? WHERE uid=?",
                    (max(lo, str(it.get("date"))[:10]), it["uid"]))
    con.commit()
    after = con.execute("SELECT count(*) FROM items").fetchone()[0]
    assert after - before == len(fresh), (before, after, len(fresh))
    if fingerprint(con, was) != was:
        sys.exit("[gap] STOP: a row that already existed has changed. Nothing will be stored.")
    log(f"[gap] saved: {before:,} -> {after:,} rows; every existing row in "
        f"{len(was)} tables is unchanged")

    months = sorted(by)
    nber = monthly._load(monthly.NBER, {})
    monthly.rebuild_nber(con, nber, months, log)
    monthly._save(monthly.NBER, nber)


if __name__ == "__main__":
    main()
