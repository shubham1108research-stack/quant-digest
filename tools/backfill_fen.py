#!/usr/bin/env python3
"""Ingest every SSRN eJournal mailing in the FEN label, not just the newest 60.

The daily collector (sources.inbox) looks only at mail from the last couple of
weeks and at most 60 messages, so the mailbox's back catalogue was never read.
This walks the whole label once with the same parser and sanity filter, and
leaves the papers unscored for the normal scoring loop to pick up.

The mailbox is opened read-only. --dry-run writes nothing.

    python tools/backfill_fen.py --dry-run
    python tools/backfill_fen.py
"""

import argparse
import collections
import email
import email.utils
import imaplib
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import sources  # noqa: E402
import store    # noqa: E402

FOLDER = "FEN"


def log(m):
    print(m, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not (sources.IMAP_USER and sources.IMAP_PASS):
        log("FEED_IMAP_USER/PASS not set")
        return 1

    M = imaplib.IMAP4_SSL(sources.IMAP_HOST)
    items, n_msgs, n_ssrn, empty = [], 0, 0, 0
    per_journal = collections.Counter()
    try:
        M.login(sources.IMAP_USER, sources.IMAP_PASS)
        typ, _ = M.select(FOLDER, readonly=True)
        if typ != "OK":
            log(f"folder {FOLDER!r} not found")
            return 1
        typ, data = M.search(None, "ALL")
        ids = data[0].split() if data and data[0] else []
        log(f"[fen] {len(ids)} messages in {FOLDER}")
        for i, num in enumerate(ids, 1):
            typ, raw = M.fetch(num, "(RFC822)")
            if typ != "OK" or not raw or not raw[0]:
                continue
            n_msgs += 1
            msg = email.message_from_bytes(raw[0][1])
            sender = msg.get("From") or ""
            dom = (re.search(r"@([\w.-]+)", sender) or [None, "unknown"])[1]
            if "ssrn" not in dom.lower():
                continue
            n_ssrn += 1
            got = sources._parse_ssrn_ejournal(sources._msg_text(msg), dom)
            got = [g for g in got if not sources.is_record_sane(g, "")]
            if not got:
                empty += 1
            # The mail's own date is the best date these records will get; the
            # parser leaves it blank.
            try:
                sent = email.utils.parsedate_to_datetime(msg.get("Date")).date().isoformat()
            except Exception:                          # noqa: BLE001
                sent = ""
            journal = sources._clean(msg.get("Subject") or "")[:60]
            for g in got:
                g["date"] = g.get("date") or sent
                per_journal[journal] += 1
            items += got
            if i % 200 == 0:
                log(f"[fen] {i}/{len(ids)}  papers so far {len(items)}")
    finally:
        try:
            M.logout()
        except Exception:                              # noqa: BLE001
            pass

    con = store.connect()
    fresh = store.filter_new(con, items)
    dates = sorted(x["date"] for x in fresh if x.get("date"))
    withabs = sum(1 for x in fresh if (x.get("abstract") or "").strip())
    log("")
    log(f"[fen] messages read       : {n_msgs} ({n_ssrn} from SSRN, {empty} yielded nothing)")
    log(f"[fen] paper records       : {len(items)}")
    log(f"[fen] new to the archive  : {len(fresh)}")
    if dates:
        log(f"[fen] new papers' dates   : {dates[0]} to {dates[-1]}")
    log(f"[fen] with an abstract    : {withabs}/{len(fresh)}")
    log("[fen] busiest mailings:")
    for k, n in per_journal.most_common(12):
        log(f"    {n:>6}  {k}")

    if args.dry_run:
        log("\n[fen] --dry-run: nothing written")
        for x in fresh[:10]:
            log(f"    {x.get('date', ''):<11} {x['title'][:70]}")
        return 0

    try:
        sources.watchlist_crossmatch(fresh, log)
    except Exception as e:                             # noqa: BLE001
        log(f"[watchlist] cross-match failed: {type(e).__name__}: {e}")
    store.save(con, fresh)
    log(f"\n[fen] inserted {len(fresh)} new rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
