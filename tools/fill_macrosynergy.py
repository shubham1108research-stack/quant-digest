#!/usr/bin/env python3
"""Fill Macrosynergy posts already in the archive that have no text.

Macrosynergy's firewall refuses GitHub's runners, so neither the daily feed
nor tools/fill_post_text.py can read their pages from here. The standfirsts
(each post's own opening summary) are read on a residential machine and arrive
as gzip+base64 JSON in a workflow input, read from the event file so it is
never echoed into the public log (like backfill_macrosynergy.py --from-b64) so a publisher's text never
passes through this public repository.

Each record is {"title", "url", "abstract"}. A record fills a live row that has
no usable abstract and matches it by URL or by title (store.make_uid). A row
that already has text is never overwritten. The embedding is dropped so the
next Semantic Index run rebuilds it; the post then joins the scoring queue.

Logs counts only: Actions logs on this public repository are public.

    MACRO_B64=... python tools/fill_macrosynergy.py [--dry-run]
"""

import argparse
import base64
import collections
import gzip
import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import config                                           # noqa: E402
import store                                            # noqa: E402

MIN_WORDS = 20


def norm_url(u: str) -> str:
    u = re.sub(r"^https?://(www\.)?", "", (u or "").strip().lower())
    return u.split("?")[0].split("#")[0].rstrip("/")


def has_text(m: dict, title: str) -> bool:
    a = (m.get("abstract") or "").strip()
    return bool(a) and not store.is_junk_abstract(a, title or "")


def run(con, recs: list, dry_run: bool) -> collections.Counter:
    n = collections.Counter()
    has_emb = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='embeddings'").fetchone()
    by_url, by_uid = {}, {}
    for uid, title, meta in con.execute("SELECT uid, title, meta FROM items").fetchall():
        try:
            m = json.loads(meta or "{}")
        except ValueError:
            continue
        url = m.get("url") or ""
        if "macrosynergy.com" not in url.lower():
            continue
        by_url[norm_url(url)] = uid
        by_uid[uid] = True
    done = set()
    for r in recs:
        text = re.sub(r"\s+", " ", r.get("abstract") or "").strip()[:config.ABSTRACT_CHARS]
        title = (r.get("title") or "").strip()
        uid = by_url.get(norm_url(r.get("url")))
        if not uid:
            tu = store.make_uid({"title": title})
            uid = tu if tu in by_uid else None
        if not uid:
            n["not in the archive"] += 1
            continue
        if uid in done:
            n["duplicate record"] += 1
            continue
        done.add(uid)
        row_title, meta = con.execute("SELECT title, meta FROM items WHERE uid=?",
                                      (uid,)).fetchone()
        m = json.loads(meta or "{}")
        if m.get("retired"):
            n["in the archive: retired, left alone"] += 1
            continue
        if has_text(m, row_title):
            n["in the archive: already has text"] += 1
            continue
        if len(text.split()) < MIN_WORDS or store.is_junk_abstract(text, row_title or title):
            n["in the archive: summary not usable"] += 1
            continue
        n["filled"] += 1
        if dry_run:
            continue
        m["abstract"] = text
        m["abstract_from"] = "macrosynergy-page"
        con.execute("UPDATE items SET meta=? WHERE uid=?", (json.dumps(m, default=str), uid))
        if has_emb:
            con.execute("DELETE FROM embeddings WHERE uid=?", (uid,))
    if not dry_run:
        con.commit()
    left = 0
    for uid in by_uid:
        if uid in done:
            continue
        t, meta = con.execute("SELECT title, meta FROM items WHERE uid=?", (uid,)).fetchone()
        m = json.loads(meta or "{}")
        if not m.get("retired") and not has_text(m, t):
            left += 1
    n["archive posts without text that this batch does not cover"] = left
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--env", default="MACRO_B64")
    ap.add_argument("--from-event", action="store_true",
                    help="read the batch from the workflow_dispatch input "
                         "'payload' in $GITHUB_EVENT_PATH")
    a = ap.parse_args()
    if a.from_event:
        ev = json.loads(pathlib.Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        blob = (ev.get("inputs") or {}).get("payload") or ""
    else:
        blob = os.environ.get(a.env) or ""
    recs = json.loads(gzip.decompress(base64.b64decode(blob))) if blob else []
    print(f"[macro-fill] {len(recs)} records in this batch", flush=True)
    con = store.connect()
    n = run(con, recs, a.dry_run)
    con.close()
    for k in sorted(n):
        print(f"[macro-fill]   {k}: {n[k]}", flush=True)
    print("[macro-fill] dry run: nothing saved" if a.dry_run
          else f"[macro-fill] saved: {n['filled']} posts given text", flush=True)


if __name__ == "__main__":
    main()
