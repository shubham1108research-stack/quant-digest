#!/usr/bin/env python3
"""Bring the BIS working-paper back catalogue into the archive, rated.

The daily feed (config.PRACTITIONER_FEEDS["BIS Working Papers"]) only carries
the newest papers. Older ones reached the archive, if at all, as pages from the
practitioner crawl: a title rebuilt from the URL slug ("Corporate Investment
And Exchange Rate Financial Channel"), no authors, no date, no abstract, and a
score judged from that title alone.

The input is a file of Claude ratings, one per working paper, in the rubric's
JSON shape, each also carrying the paper's "url" and a "bis" object with its
title, authors and date. It holds no abstract: this repository is public, so
the abstract is read here, on the runner, from the paper's own bis.org page.

For each paper:
  * already archived (same working-paper number in the URL, or the same title):
    fill what the row is missing -- authors, date, abstract, PDF link -- and
    replace a slug title with the real one. The score is replaced only when
    the old one was judged without an abstract or the row has none.
  * not archived: added only if Claude keeps it (core_fit, or adjacent with
    desk fit above 0); first_seen is set to the paper's own date so a decade
    of papers does not show up as new today.

Prints counts, never titles: Actions logs are public.

  python tools/ingest_bis.py FILE --dry-run
  python tools/ingest_bis.py FILE
"""

import argparse
import collections
import datetime as dt
import html
import json
import os
import pathlib
import re
import sys
import time
import urllib.robotparser

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
os.chdir(ROOT)

import requests           # noqa: E402

import config             # noqa: E402
import llm                # noqa: E402
import store              # noqa: E402
from rescore import (RESCORABLE_RETIREMENTS, SCORE_FIELDS,  # noqa: E402
                     SCORED_CHARS_KEY, _kept)

SOURCE = "BIS Working Papers"
SECTION = config.PRACTITIONER_FEEDS[SOURCE][1]
UA = {"User-Agent": "quant-digest research archive (BIS working papers backfill)"}
USD_PER_M_TOKENS = 0.02   # text-embedding-3-small, as tools/import_gap.py

_WP = re.compile(r"bis\.org/(?:publ/work(\d+)[a-z]?\.(?:htm|pdf)"
                 r"|publications/working-paper-(\d+)(?:-|$))", re.I)


def log(m):
    print(m, flush=True)


def wp_number(url):
    m = _WP.search(url or "")
    return int(m.group(1) or m.group(2)) if m else None


def parse_page(raw):
    """{title, authors, date, abstract} from a bis.org working-paper page, or
    {} when the page is not one."""
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"\s+", " ", t).strip()
    m = re.search(r"Type Publication Series BIS Working Paper (?:No\.? ?)?(\d+)", t)
    if not m:
        return {}
    head = t[:m.start()].split("Home Research & publications ")[-1]
    head = re.sub(r"\s*PDF \(\d+ Pages?\)\s*$", "", head).strip()
    # bis.org writes the byline as "By"; a lower-case "by" belongs to the
    # title ("Navigating by r*", "Gross capital flows by banks ...")
    am = re.search(r"^(.*)\s+By\s+(.+)$", head)
    title, authors = (am.group(1), am.group(2)) if am and len(am.group(2)) < 300 else (head, "")
    title = re.sub(r"\s*\d+ Authors?$", "", title).strip()
    authors = re.sub(r"\s+,", ",", re.sub(r"^\d+ Authors?$", "", authors)).strip()
    tail = t[m.end():]
    dm = re.search(r"Date Published (\d{1,2} \w+ \d{4})", tail)
    date = ""
    if dm:
        try:
            date = dt.datetime.strptime(dm.group(1), "%d %B %Y").date().isoformat()
        except ValueError:
            pass
    body = (tail[dm.end():] if dm else tail).strip()
    body = re.sub(r"^.*?JEL Classification(?: [A-Z]\d{1,2},?)+\s*", "", body, count=1)
    body = re.sub(r"^Sources Bank for International Settlements"
                  r"(?: [A-Z][A-Za-z ]{0,40}? (?:office|Department))?\s+", "", body)
    body = re.split(r"JEL classification:|The views expressed in this publication|"
                    r"Keywords?:", body)[0]
    body = re.sub(r"^(Focus|Abstract):?\s+", "", body).strip()
    return {"title": title, "authors": authors, "date": date,
            "abstract": body[:config.ABSTRACT_CHARS]}


def fetch(url, robots, delay):
    if not robots.can_fetch(UA["User-Agent"], url):
        return None, "disallowed by robots.txt"
    for k in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=30)
            time.sleep(delay)
            if r.status_code == 200:
                return r.text, ""
            if r.status_code == 404:
                return None, "404"
        except requests.RequestException as e:
            err = type(e).__name__
        time.sleep(5 * (k + 1))
    return None, "unreachable"


def is_slug(meta):
    """A row from the practitioner crawl: title rebuilt from the URL."""
    return not meta.get("authors") and not meta.get("date") and not meta.get("abstract")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delay", type=float, default=1.0,
                    help="seconds between bis.org requests")
    a = ap.parse_args()

    raw = pathlib.Path(a.file).read_text(encoding="utf-8")
    arr = json.loads(raw)
    parsed = llm._parse(raw)
    log(f"[bis] {len(arr)} records, {len(parsed)} parsed")

    con = store.connect()
    by_wp = collections.defaultdict(list)
    for uid, url, meta in con.execute(
            "SELECT uid, url, meta FROM items WHERE url LIKE '%bis.org%'"):
        n = wp_number(url)
        if n is not None:
            m = json.loads(meta or "{}")
            # the richest row first: one with an abstract, then one with a date
            by_wp[n].append((not m.get("abstract"), not m.get("date"), uid))
    for n in by_wp:
        by_wp[n].sort()
    before = con.execute("SELECT count(*) FROM items").fetchone()[0]
    has_emb = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='embeddings'").fetchone()

    robots = urllib.robotparser.RobotFileParser("https://www.bis.org/robots.txt")
    robots.read()

    why = collections.Counter()
    tokens = 0
    added = []
    for o in arr:
        s = parsed.get(int(o["i"]))
        url = o.get("url") or ""
        n = wp_number(url)
        if s is None or n is None:
            why["unparsed record or not a working-paper URL"] += 1
            continue
        page, err = fetch(url, robots, a.delay)
        got = parse_page(page) if page else {}
        if page and not got:
            err = "page is not a working paper"
        if err:
            why[f"page: {err}"] += 1
        info = {k: v for k, v in (o.get("bis") or {}).items() if v}
        info.update({k: v for k, v in got.items() if v})
        title = info.get("title") or ""
        if not title:
            why["no title"] += 1
            continue
        abstract = info.get("abstract") or ""
        if abstract and store.is_junk_abstract(abstract, title):
            abstract = ""
        why["with an abstract" if abstract else "without an abstract"] += 1

        uid = by_wp[n][0][2] if by_wp.get(n) else None
        if uid is None:
            # the same paper reached from elsewhere -- but never another BIS
            # working paper that happens to share the title
            tu = store.make_uid({"title": title})
            row = con.execute("SELECT url FROM items WHERE uid=?", (tu,)).fetchone()
            if row and wp_number(row[0]) in (None, n):
                uid = tu
            elif row:
                # its uid is taken (uids hash the title), so it cannot be added
                why["new: not added (same title as another working paper)"] += 1
                continue
        s = dict(s, _scored_by="claude")

        if uid:                                         # enrich the archived row
            if len(by_wp.get(n, [])) > 1:
                why["working paper archived more than once"] += 1
            it = json.loads(con.execute("SELECT meta FROM items WHERE uid=?",
                                        (uid,)).fetchone()[0] or "{}")
            slug = is_slug(it)
            title_only = not (it.get("abstract") or "").strip()
            patch = {k: v for k, v in (("authors", info.get("authors")),
                                       ("date", info.get("date")),
                                       ("abstract", abstract),
                                       ("pdf_url", f"https://www.bis.org/publ/work{n}.pdf"))
                     if v and not it.get(k)}
            if slug:
                patch["title"] = title
            # a row this tool added under a title cut short at a lower-case
            # "by" (fixed in parse_page): take the page's title and byline
            row_title = con.execute("SELECT title FROM items WHERE uid=?", (uid,)).fetchone()[0]
            fix = (not slug and it.get("imported_by") == "ingest_bis"
                   and got.get("title") and got["title"] != row_title)
            if fix:
                patch["title"] = title = got["title"]
                why["archived: wrong title corrected"] += 1
            rescore = it.get("rank_score") is None or title_only
            if rescore:
                llm._apply_score(it, s)
                patch.update({k: it[k] for k in SCORE_FIELDS if k in it})
                if it.get("tags"):
                    patch["tags"] = it["tags"]
                patch[SCORED_CHARS_KEY] = config.ABSTRACT_CHARS
            why["archived: " + ("slug title replaced" if slug else "kept its title")] += 1
            why["archived: score " + ("replaced" if rescore else "kept")] += 1
            if a.dry_run or not patch:
                continue
            if fix:
                # update_meta ignores empty values, so set the byline outright
                it2 = json.loads(con.execute("SELECT meta FROM items WHERE uid=?",
                                             (uid,)).fetchone()[0] or "{}")
                it2["authors"] = got.get("authors") or ""
                con.execute("UPDATE items SET meta=? WHERE uid=?",
                            (json.dumps(it2, default=str), uid))
            store.update_meta(con, uid, patch)
            m = json.loads(con.execute("SELECT meta FROM items WHERE uid=?",
                                       (uid,)).fetchone()[0])
            back = (rescore and m.get("retired") in RESCORABLE_RETIREMENTS and _kept(m)) \
                or (m.get("retired") == "no_text" and abstract)
            if back:
                m.pop("retired", None)
                m.pop("retired_on", None)
                why["archived: brought back from retirement"] += 1
            con.execute("UPDATE items SET meta=? WHERE uid=?", (json.dumps(m, default=str), uid))
            if slug or fix:
                con.execute("UPDATE items SET title=? WHERE uid=?", (title, uid))
            if has_emb and ("title" in patch or "abstract" in patch or rescore):
                # embed.py builds its text from title + topic + abstract
                con.execute("DELETE FROM embeddings WHERE uid=?", (uid,))
                tokens += len(f"{title} {m.get('topic', '')} {abstract}") / 4
            continue

        it = {"title": title, "authors": info.get("authors") or "",
              "abstract": abstract, "url": url, "date": info.get("date") or "",
              "source": SOURCE, "section": SECTION,
              "pdf_url": f"https://www.bis.org/publ/work{n}.pdf",
              "imported_by": "ingest_bis"}
        llm._apply_score(it, s)
        it.pop("_scored_now", None)                     # a marker for rescore runs
        it[SCORED_CHARS_KEY] = config.ABSTRACT_CHARS
        if not _kept(it):
            why["new: not added (Claude rates it off the desk)"] += 1
            continue
        it["uid"] = store.make_uid(it)
        if any(x["uid"] == it["uid"] for x in added):
            why["new: not added (same title as another working paper)"] += 1
            continue
        it["sources"] = [SOURCE]
        why["new: added"] += 1
        tokens += len(f"{title} {it.get('topic', '')} {abstract}") / 4
        added.append(it)

    for k, v in sorted(why.items()):
        log(f"[bis]   {k}: {v}")
    log(f"[bis] embedding the new and changed rows: about {tokens/1e6:.2f}M tokens, "
        f"${tokens/1e6*USD_PER_M_TOKENS:.3f}")
    if a.dry_run:
        log("[bis] dry run: nothing saved")
        return
    store.save(con, added)
    for it in added:
        if it["date"]:
            con.execute("UPDATE items SET first_seen=? WHERE uid=?",
                        (it["date"][:10], it["uid"]))
    con.commit()
    after = con.execute("SELECT count(*) FROM items").fetchone()[0]
    log(f"[bis] saved: {before:,} -> {after:,} rows ({len(added)} added)")


if __name__ == "__main__":
    main()
