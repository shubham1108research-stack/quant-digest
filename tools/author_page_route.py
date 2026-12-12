#!/usr/bin/env python3
"""Recover closed papers from co-authors' own publication pages.

    python tools/author_page_route.py --limit 5 --dry-run
    python tools/author_page_route.py --limit 50

THE PROBLEM THIS SOLVES. A paper can be freely available and still invisible to
every search: JPM-Kyle-Obizhaeva-Kritzman-2016.pdf sat in the open on a
co-author's page while the pipeline recorded it as no_free_copy, because Google
indexes the PAGE but not that PDF. Searching for the paper cannot work, however
the query is phrased.

So search for PEOPLE. A researcher's page is indexed -- their department, CV and
co-authors link to it -- then enumerate every PDF on it and match afterwards.
One page yielded 23 papers; another 91.

WHY THE LEAST-CITED CO-AUTHOR FIRST. Not because obscure people are likelier to
self-archive -- measured, and false: Wei Xiong has 18,150 citations and the
largest page found. It is about SEARCH DISAMBIGUATION. "Albert Kyle
publications" returns Wikipedia, RePEc, SSRN and department directories, and any
personal page is buried; "Anna Obizhaeva New Economic School publications"
returns her actual page because nothing competes for the name. Ordering by
citations ascending reaches the findable page sooner.

MATCHING USES THE PAGE'S OWN LINK TEXT. A first attempt read titles out of each
PDF and missed contagion.pdf on Xiong's page -- a filename with no title, year
or surname in it -- even though the page said, right beside the link, "Albert
Kyle and Wei Xiong (2001), Contagion as a Wealth Effect, Journal of Finance".
The citation next to a link is better evidence than anything inside the file,
and publisher PDFs often carry a typesetting artefact as their metadata title
anyway (see identity.BAD_META_TITLE).
"""
import argparse
import asyncio
import collections
import csv
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]
                       / "ssrn-pdf-downloader-main" / "scripts"))
import harvest_practitioners as H                           # noqa: E402
from browser_fetch import Browser                           # noqa: E402

UA = {"User-Agent": "quant-digest/1.0 (upadhyays1108@gmail.com)"}
OA = "https://api.openalex.org"
MAILTO = "mailto=upadhyays1108@gmail.com"
OUT = pathlib.Path("export/author_page_hits.json")

URL_RE = re.compile(r"https?://[a-zA-Z0-9._~:/?#@!$&()*+,;=%-]+")
# Indexed, highly ranked, and never hosting an author-posted pdf.
AGGREGATOR = re.compile(
    r"(google|gstatic|youtube|schema\.org|w3\.org|googleapis|ggpht|"
    r"googleusercontent|researchgate|scispace|semanticscholar|academia\.edu|"
    r"ssrn\.com|repec|jstor|sciencedirect|springer|wiley|tandfonline|"
    r"amazon|goodreads|linkedin|twitter|x\.com|facebook|wikipedia|"
    r"pm-research|oup\.com|elsevier|emerald|sagepub|cambridge\.org|"
    r"scholar\.google|orcid\.org|dblp|crossref|doi\.org)", re.I)
# A personal page looks like a person, not a department record.
PERSONAL_HINT = re.compile(r"(~|/people/|/faculty/|/homepage|/home/|/pages/|"
                           r"mycpanel|/users/|sites\.google)", re.I)
DIRECTORY_HINT = re.compile(r"(/directory/|/profile[s]?/|/staff/|/bio\b|"
                            r"/person/|/voices-of-influence)", re.I)


def api(url):
    return json.loads(urllib.request.urlopen(
        urllib.request.Request(url, headers=UA), timeout=30).read())


def coauthors_ranked(doi):
    """[(name, institution, cited_by)] ordered LEAST cited first."""
    try:
        w = api(f"{OA}/works/doi:{doi}?{MAILTO}")
    except Exception:                                       # noqa: BLE001
        return []
    out = []
    for a in w.get("authorships", []):
        au = a.get("author") or {}
        aid = (au.get("id") or "").rsplit("/", 1)[-1]
        name = au.get("display_name") or ""
        insts = [i.get("display_name") for i in (a.get("institutions") or [])]
        cited = 10 ** 9                      # unknown ranks last, not first
        if aid:
            try:
                cited = api(f"{OA}/authors/{aid}?{MAILTO}").get(
                    "cited_by_count", cited)
                time.sleep(0.2)
            except Exception:                               # noqa: BLE001
                pass
        if name:
            out.append((name, insts[0] if insts else "", cited))
    return sorted(out, key=lambda x: x[2])


def score_page(url, surname):
    """Higher is more likely to be a personal publication page."""
    u = url.lower()
    if AGGREGATOR.search(u):
        return -100
    s = 0
    if surname[:6].lower() in u:
        s += 3
    if PERSONAL_HINT.search(u):
        s += 3
    if DIRECTORY_HINT.search(u):
        s -= 2                              # a record about them, not by them
    if u.rstrip("/").endswith((".edu", ".ac.uk")) or ".edu/" in u or ".ac." in u:
        s += 1
    if u.endswith(".pdf"):
        s -= 1                              # useful, but the folder is better
    return s


def clean_url(u):
    u = u.rstrip(").,'\"")
    # google's payload embeds urls inside escaped json; cut the tail off
    for junk in ("&quot;", "\\u0026", '\\"', "%22"):
        if junk in u:
            u = u.split(junk)[0]
    return u


def pdf_links_with_text(html, base):
    """[(url, nearby text)] -- the citation beside a link is the best evidence."""
    out = []
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+\.pdf[^"\']*)["\'][^>]*>(.*?)</a>',
                         html, re.I | re.S):
        url = urllib.parse.urljoin(base, m.group(1))
        anchor = re.sub(r"<[^>]+>", " ", m.group(2))
        # a bare "PDF" anchor tells us nothing; take the surrounding line
        start = max(0, m.start() - 400)
        around = re.sub(r"<[^>]+>", " ", html[start:m.end() + 120])
        around = re.sub(r"&nbsp;?", " ", around)
        txt = " ".join((anchor + " " + around).split())
        out.append((url, txt))
    return out


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


async def capped(coro, s, d=None):
    try:
        return await asyncio.wait_for(coro, timeout=s)
    except Exception:                                       # noqa: BLE001
        return d


async def run(wanted, per_author_pages, dry):
    b = await Browser(headless=False).start()
    hits, visited, page_cache = {}, set(), {}
    try:
        for doi, title, year in wanted:
            print(f"\n=== {title[:64]}")
            for name, inst, cited in coauthors_ranked(doi):
                if norm(title) in hits:
                    break
                print(f"  [{cited:>8,} cites] {name[:30]}")
                q = f"{name} {inst} publications".strip()
                u = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
                if await capped(b.open(u), 30, "T") == "T":
                    continue
                await asyncio.sleep(3.5)
                html = await capped(b._page.get_content(), 20, "") or ""
                sur = name.split()[-1]
                cands = {}
                for m in URL_RE.finditer(html):
                    c = clean_url(m.group(0))
                    sc = score_page(c, sur)
                    if sc > 0:
                        base = c if not c.lower().endswith(".pdf") \
                            else c.rsplit("/", 1)[0] + "/"
                        cands[base] = max(cands.get(base, -99), sc)
                if not cands:
                    print("           no personal-page candidates in results")
                for pg, sc in sorted(cands.items(), key=lambda kv: -kv[1])[:per_author_pages]:
                    if pg in visited:
                        continue
                    visited.add(pg)
                    try:
                        r = H.get(pg, timeout=25)
                        if not r.ok:
                            continue
                        links = pdf_links_with_text(r.text, pg)
                    except Exception:                       # noqa: BLE001
                        continue
                    print(f"        [{sc}] {pg[:62]:64s} {len(links)} pdfs")
                    page_cache[pg] = links
                    for d2, t2, y2 in wanted:
                        k = norm(t2)
                        if k in hits:
                            continue
                        for url, txt in links:
                            nt = norm(txt)
                            if k[:34] and k[:34] in nt:
                                hits[k] = (t2, url, pg)
                                print(f"           FOUND {t2[:44]} -> {url[:56]}")
                                break
                await asyncio.sleep(2.0)
    finally:
        await b.stop()

    print(f"\n{len(hits)} of {len(wanted)} recovered")
    for k, (t, url, pg) in hits.items():
        print(f"  {t[:52]:54s} {url[:74]}")
    if not dry and hits:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(
            [{"title": t, "pdf": u, "page": p} for t, u, p in hits.values()],
            indent=1), encoding="utf-8")
        print(f"\n  wrote {OUT}")
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="export/core_author_papers.csv")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--pages-per-author", type=int, default=2)
    ap.add_argument("--since", type=int, default=2015,
                    help="only papers this recent -- an author page "
                         "exists when someone still maintains it")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    rows = list(csv.DictReader(open(a.input, encoding="utf-8-sig")))
    closed = [r for r in rows
              if (r.get("downloadable") or "").strip() not in ("1", "True", "true")
              and (r.get("doi") or "").strip() and (r.get("title") or "").strip()]
    # RECENT papers, not the most-cited. Sorting by citations selected White
    # 1980, Engle 1982, Tversky-Kahneman 1992 and Hansen 1982 -- canonical
    # econometrics whose authors are dead or emeritus, so there is no active
    # personal page to find and the route cannot work by construction. A page
    # exists when someone is still maintaining it.
    closed = [r for r in closed if (r.get("year") or "").isdigit()
              and int(r["year"]) >= a.since]
    closed.sort(key=lambda r: (-int(r.get("year") or 0),
                               -int(r.get("cites") or 0)))
    wanted = [(r["doi"], r["title"], r.get("year", "")) for r in closed[:a.limit]]
    print(f"{len(closed):,} closed papers from {a.since} on; "
          f"taking {len(wanted)}")
    asyncio.run(run(wanted, a.pages_per_author, a.dry_run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
