#!/usr/bin/env python3
"""How many papers from a past window is the archive missing? Counts only.

Asks the digest's own sources for a date range and drops what state.db already
holds, by the same uid rule as store.filter_new and also by title. Saves
nothing, scores nothing, calls no model. Every source here is free.

  python tools/count_gap.py 2026-08-26 2026-12-12

Cannot be counted for a past window, because they only show what is current:
NEP, house-research pages (AQR, Man, Research Affiliates) and the mailbox.
Blog feeds are read, but hold only their latest posts.

Prints counts, never titles: Actions logs are public.
"""

import collections
import datetime as dt
import os
import pathlib
import re
import sys
import time
from email.utils import parsedate_to_datetime

import feedparser
import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import config       # noqa: E402
import scoring      # noqa: E402
import sources      # noqa: E402
import store        # noqa: E402

NOTES = []


def note(m):
    NOTES.append(str(m))
    print("  ! " + re.sub(r"https?://\S+", "<url>", str(m))[:200], flush=True)


def windows(lo, hi, days):
    a, end = dt.date.fromisoformat(lo), dt.date.fromisoformat(hi)
    while a <= end:
        b = min(a + dt.timedelta(days=days - 1), end)
        yield a.isoformat(), b.isoformat()
        a = b + dt.timedelta(days=1)


def get(url, params, headers=None, tries=5):
    r = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=headers or sources.UA, timeout=90)
            if r.status_code == 200:
                return r
            if r.status_code not in (429, 500, 502, 503, 504):
                break
        except requests.RequestException:
            r = None
        time.sleep(6 * (i + 1))
    raise RuntimeError(f"HTTP {r.status_code if r is not None else 'error'}")


def crossref(path, filt, source, rows=1000, **extra):
    out, offset = [], 0
    while True:
        msg = get(f"https://api.crossref.org/{path}",
                  {"filter": filt, "rows": rows, "offset": offset, **extra}).json()["message"]
        got = msg["items"]
        out += [i for i in (sources._crossref_item(w, source) for w in got) if i]
        offset += len(got)
        time.sleep(0.5)
        if "query.bibliographic" in extra or not got or offset >= msg["total-results"]:
            return out


def journals(lo, hi, table):
    out = []
    for label, issn in table.items():
        try:
            got = crossref(f"journals/{issn}/works",
                           f"from-created-date:{lo},until-created-date:{hi}",
                           f"journal:{label}")
            for it in got:
                it["tier"] = "T1" if label in config.JOURNALS_T1 else "T2"
            out += got
        except Exception as e:                        # noqa: BLE001
            note(f"journal {label}: {e}")
    return out


def ssrn(lo, hi):
    out = []
    for a, b in windows(lo, hi, config.LOOKBACK_DAYS):
        for q in config.SSRN_QUERIES:
            try:
                out += crossref("works", f"prefix:{config.SSRN_CROSSREF_PREFIX},"
                                f"from-created-date:{a},until-created-date:{b}",
                                "SSRN (via Crossref)", rows=config.SSRN_ROWS,
                                sort="relevance", **{"query.bibliographic": q})
            except Exception as e:                    # noqa: BLE001
                note(f"ssrn query: {e}")
    return out


def arxiv(lo, hi):
    """OAI-PMH, which arXiv provides for bulk listing and does not throttle the
    way it does the search API.

    arXivRaw, for its version history: the date that matters is v1's. The plain
    "arXiv" format's <created> moves when a paper is revised, so a March paper
    revised in November was counted, and would have been filed, as November's."""
    out, token, n = [], None, 0
    while True:
        p = ({"verb": "ListRecords", "resumptionToken": token} if token else
             {"verb": "ListRecords", "metadataPrefix": "arXivRaw", "set": "q-fin",
              "from": lo})
        x = get("https://oaipmh.arxiv.org/oai", p).text
        for rec in re.findall(r"<record>.*?</record>", x, re.S):
            f = lambda t: (re.search(rf"<{t}>(.*?)</{t}>", rec, re.S) or ["", ""])[1]
            v1 = re.search(r'<version version="v1">\s*<date>(.*?)</date>', rec, re.S)
            if not v1:
                continue
            day = parsedate_to_datetime(v1[1].strip()).date().isoformat()
            if not lo <= day <= hi:
                continue
            if not set(f("categories").split()) & set(config.ARXIV_CATS):
                continue
            aid = f("id")
            who = re.split(r",\s*|\s+and\s+", re.sub(r"\([^()]*\)", "", f("authors")))
            out.append({"title": sources._clean(f("title")), "arxiv_id": aid,
                        "authors": sources._clean(", ".join(w for w in who[:4] if w)),
                        "url": f"http://arxiv.org/abs/{aid}", "date": day,
                        "source": "arxiv", "section": 2,
                        "abstract": sources._clean(f("abstract"))})
        n += 1
        m = re.search(r"<resumptionToken[^>]*>([^<]+)</resumptionToken>", x)
        if not m or n > 60:
            return out
        token = m[1]
        time.sleep(4)


def openalex(params, pages=1):
    out = []
    for page in range(1, pages + 1):
        r = sources._openalex_get("https://api.openalex.org/works",
                                  {**params, "per-page": params.get("per-page", 100),
                                   "page": page}, note)
        got = r.json().get("results", [])
        out += [sources._oa_item(w, "openalex", 5) for w in got]
        time.sleep(0.2)
        if len(got) < params.get("per-page", 100):
            break
    return out


def preprints(lo, hi):
    out = []
    for label, sid in config.OPENALEX_PREPRINT_SOURCES.items():
        for a, b in windows(lo, hi, 7):
            try:
                out += openalex({"filter": f"locations.source.id:{sid},"
                                 f"from_publication_date:{a},to_publication_date:{b}",
                                 "sort": "publication_date:desc"})
            except Exception as e:                    # noqa: BLE001
                note(f"openalex {label}: {type(e).__name__}")
    return out


def topics(lo, hi):
    out = []
    fin_a = f"primary_topic.field.id:{config.OPENALEX_FINANCE_FIELD}"
    fin_b = f"primary_topic.subfield.id:{config.OPENALEX_FULLTEXT_SUBFIELD}"
    ids = "|".join(config.OPENALEX_TOPIC_IDS.values())
    for a, b in windows(lo, hi, 7):
        try:
            out += openalex({"filter": f"topics.id:{ids},from_publication_date:{a},"
                             f"to_publication_date:{b},{fin_a}",
                             "sort": "publication_date:desc"})
        except Exception as e:                        # noqa: BLE001
            note(f"topics A: {type(e).__name__}")
    for a, b in windows(lo, hi, config.LOOKBACK_DAYS):
        for t in config.OPENALEX_FULLTEXT_TERMS:
            try:
                out += openalex({"search": t, "filter": f"from_publication_date:{a},"
                                 f"to_publication_date:{b},type:article,{fin_b}",
                                 "per-page": config.OPENALEX_FULLTEXT_LIMIT,
                                 "sort": "publication_date:desc"})
            except Exception as e:                    # noqa: BLE001
                note(f"topics B: {type(e).__name__}")
    return out


def watched(lo, hi):
    out, ids = [], list(sources._load_roster())
    for i in range(0, len(ids), 50):
        try:
            out += openalex({"filter": f"author.id:{'|'.join(ids[i:i+50])},"
                             f"from_publication_date:{lo},to_publication_date:{hi}",
                             "sort": "publication_date:desc"}, pages=10)
        except Exception as e:                        # noqa: BLE001
            note(f"watched authors: {type(e).__name__}")
    for it in out:                                    # same labels as sources.watchlist
        it.update(source="watchlist", section=2, watchlist=True)
    return out


def s2(lo, hi):
    key = os.environ.get("S2_API_KEY")
    out = []
    for a, b in windows(lo, hi, config.LOOKBACK_DAYS):
        for q in config.SEMANTIC_SCHOLAR_QUERIES:
            try:
                r = get("https://api.semanticscholar.org/graph/v1/paper/search",
                        {"query": q, "publicationDateOrYear": f"{a}:{b}", "limit": 40,
                         "fields": "title,externalIds,url,publicationDate"},
                        {**sources.UA, **({"x-api-key": key} if key else {})})
            except Exception as e:                    # noqa: BLE001
                note(f"s2: {e}")
                continue
            for p in r.json().get("data") or []:
                x = p.get("externalIds") or {}
                out.append({"title": p.get("title") or "", "url": p.get("url") or "",
                            "date": p.get("publicationDate") or "", "source": "s2",
                            "doi": x.get("DOI"), "arxiv_id": x.get("ArXiv")})
            time.sleep(1.2)
    return out


def blogs(lo, hi):
    config.LOOKBACK_DAYS, keep = (dt.date.today() - dt.date.fromisoformat(lo)).days, config.LOOKBACK_DAYS
    try:
        return sources.practitioner(note) + sources.quantocracy()
    finally:
        config.LOOKBACK_DAYS = keep


def held(con):
    """(uids, normalised titles) of everything in the archive."""
    uids, titles = set(), set()
    for uid, title in con.execute("SELECT uid, title FROM items"):
        uids.add(uid)
        titles.add(store.norm_title(title))
    return uids, titles


def usable(it, name, lo, hi):
    """A real, in-scope paper dated inside the window?"""
    # NBER dates are the 1st of the month; the query bounded them
    if not (name == "NBER" or lo <= str(it.get("date"))[:10] <= hi):
        return False
    if it.get("_reject") or not store.norm_title(it.get("title")) or scoring.is_junk(it["title"]):
        return False
    return not scoring.off_scope(it["title"], it.get("abstract", ""),
                                 it.get("source", ""), it.get("doi") or "")


def core_steps(lo, hi):
    """The main sources: what tools/import_gap.py imports."""
    return [
        ("NBER", "core", lambda: sources.nber(note, start=lo, end=hi)),
        ("arXiv q-fin", "core", lambda: arxiv(lo, hi)),
        ("Journals", "core", lambda: journals(lo, hi, {**config.JOURNALS_T1, **config.JOURNALS_T2})),
        ("PM Research journals", "core", lambda: journals(lo, hi, config.PMR_JOURNALS)),
        ("SSRN (finance queries)", "core", lambda: ssrn(lo, hi)),
        ("Watched authors", "core", lambda: watched(lo, hi)),
    ]


def main():
    lo, hi = sys.argv[1], sys.argv[2]
    con = store.connect()
    uids, titles = held(con)
    print(f"archive: {len(uids):,} papers (retired ones count as held)\nwindow: {lo} to {hi}")

    steps = core_steps(lo, hi) + [
        ("Blogs", "blogs", lambda: blogs(lo, hi)),
        ("Semantic Scholar", "broad", lambda: s2(lo, hi)),
        ("OpenAlex repositories", "broad", lambda: preprints(lo, hi)),
        ("OpenAlex topics", "broad", lambda: topics(lo, hi)),
    ]
    seen_u, seen_t = set(), set()
    total, month = collections.Counter(), collections.defaultdict(collections.Counter)
    print(f"{'source':<24}{'found':>8}{'held':>8}{'missing':>9}{'new here':>10}")
    for name, group, fn in steps:
        try:
            got = fn()
        except Exception as e:                        # noqa: BLE001
            note(f"{name} FAILED: {type(e).__name__}: {e}")
            print(f"{name:<24}{'FAILED':>8}")
            continue
        uniq = {}
        for it in got:
            if usable(it, name, lo, hi):
                uniq.setdefault(store.make_uid(it), (store.norm_title(it["title"]),
                                                     str(it.get("date"))[:7]))
        miss = {u: v for u, v in uniq.items() if u not in uids and v[0] not in titles}
        new = 0
        for u, (t, m) in miss.items():
            if u in seen_u or t in seen_t:
                continue
            seen_u.add(u)
            seen_t.add(t)
            new += 1
            total[group] += 1
            month[m][group] += 1
        print(f"{name:<24}{len(uniq):>8,}{len(uniq)-len(miss):>8,}{len(miss):>9,}{new:>10,}", flush=True)
    print("\nMISSING, each paper counted once")
    for g in ("core", "blogs", "broad"):
        print(f"  {g:<8}{total[g]:>7,}")
    print(f"  {'total':<8}{sum(total.values()):>7,}\n\nby month      core  blogs  broad")
    for m in sorted(month):
        print(f"  {m}  {month[m]['core']:>7,}{month[m]['blogs']:>7,}{month[m]['broad']:>7,}")
    print(f"\nsource problems: {len(NOTES)} lines above")


if __name__ == "__main__":
    main()
