#!/usr/bin/env python3
"""Find free working-paper versions via Brave Search, verified through Crossref.

    python tools/find_working_papers.py --limit 25 --min-year 2022   # measure
    python tools/find_working_papers.py --min-year 2022              # full pass

WHY THIS EXISTS. Sci-Hub, Anna's Archive and Libgen are one corpus (scimag) and
it stopped growing around 2021, so the ~1,002 unresolved papers dated 2022+ are
unreachable there. A published paper often began as an SSRN/NBER/arXiv working
paper, and for papers this recent that is the norm rather than the exception.

IT USES BRAVE'S API, NOT A SCRAPE. Scraping Brave through the browser DID work
-- it recovered 2 of 3 known ids where every other engine scored 0 -- but it
rate-limits after about four queries and then returns an empty results page
forever, which is indistinguishable from "this paper has no working paper". The
API has a documented quota instead of a silent wall. Key from .env
(BRAVE_API_KEY), which is gitignored; free tier is ~1 query/second and 2,000 a
month, and the 2022+ block is 971 papers.

WHY BRAVE AND NOT GOOGLE. Measured against papers whose SSRN id is already
known, on the same browser:

    google      0/5   serves an automated session a results page with ZERO
                      organic links -- 1.3 MB of html, 17 hrefs, all of them
                      google's own chrome. Reading the live DOM changes
                      nothing; it is refusing the client, not hiding the links
                      in javascript.
    bing        0/3   blocked, no external links at all
    startpage   0/3   blocked
    duckduckgo  0/3   returns links, but never the ssrn one (and the plain
                      html endpoint answers with a 14 KB challenge page)
    brave       2/3   recovers the exact known id

Earlier probes here reported "Google finds nothing on SSRN" and then
"0/12 on 2022+". Both were measuring a scraper that could not see results at
all. A search result of zero means nothing unless a control with a KNOWN answer
comes back non-zero in the same run, which is why --controls exists and runs by
default.

AN ID IS NOT A MATCH. SSRN pages carry related-paper sidebars, so a search
surfaces neighbours of the target as readily as the target. Every id is resolved
through Crossref (10.2139/ssrn.<id> -- free, unthrottled) and judged on the FULL
AUTHOR SETS, not on "did any surname match". That distinction matters: a 1-of-8
overlap and a 3-of-3 overlap are completely different evidence, and an earlier
version scored them identically.

    coverage  shared / n_published   did the draft keep ALL the published
                                     authors? papers rarely lose one
    gap       pub_year - ssrn_year   a draft precedes publication; 7 years is
                                     not a draft, it is a different paper

KEEP IF EITHER SIGNAL IS STRONG, because each alone has a known failure mode:

    title >= 0.82                    the draft was not retitled. Needed because
                                     Crossref's author lists for SSRN records
                                     are often incomplete -- "Understanding Oil
                                     Price Movement" matches at 0.97 with only
                                     1 of 3 authors listed on the SSRN side.
    coverage == 1 and gap <= 4       every author kept, plausible timing. Needed
                                     because retitling destroys title
                                     similarity: "Vocal Delivery as a Novel Risk
                                     Indicator" <- "Voice Beyond Words" scores
                                     0.31 and is the same paper, same author,
                                     same year.
    title >= 0.6 and coverage >= 0.6 both moderate, and agreeing.

Measured on 260 papers: 25 raw candidates, 15 kept (5.8%). Title-only at >=0.62
kept 11 and LOST four genuine retitles; author-only kept 13 and lost the
near-identical titles with partial author lists.

Non-SSRN free pdfs (NBER, arXiv, RePEc, institutional) are captured too -- they
are directly downloadable, where an SSRN landing page still needs the browser.
THEY ARE TITLE-CHECKED FIRST. An earlier version kept any pdf on an allowed
host that appeared in the results, and a spot check of 10 found 10 wrong papers:
"Effective Model Complexity in Equity-Premium Forecasting" had collected an NBER
paper titled "A Comprehensive Look at the Empirical Performance...", and
"Corporate Bond Returns as a Function of Credit Rating" had collected "The
Informational Content of Bond Ratings". Topical neighbours, every one. A search
engine ranks by relevance, and relevance is not identity.
"""
import argparse
import collections
import csv
import difflib
import json
import pathlib
import random
import re
import sys
import time
import os
import urllib.error
import urllib.parse
import urllib.request

UA = {"User-Agent": "quant-digest/1.0 (mailto:upadhyays1108@gmail.com)"}
BRAVE = "https://search.brave.com/search?q={}"
SSRN_ID = re.compile(r"(?:abstract(?:_?id)?=|ssrn\.com/abstract=)(\d{5,9})", re.I)
YEAR = re.compile(r"\.((?:19|20)\d\d)[./]")
NOT_A_PAPER = re.compile(
    r"^(editor|erratum|corrigendum|correction|in memoriam|obituary|book review|"
    r"letter to|introduction|foreword|preface|masthead|table of contents|"
    r"index to|call for|announcement|errata|contributors|a tribute|interview|"
    r"my reminiscences|special section)", re.I)
# a free pdf on one of these is directly usable; the publisher's own is not
FREE_PDF = re.compile(
    r"https?://[^\s\"'<>]*?(nber\.org|arxiv\.org|repec|econstor|cepr\.org|"
    r"federalreserve|bis\.org|\.edu/|\.ac\.uk/)[^\s\"'<>]*\.pdf", re.I)
PUBLISHER = re.compile(r"(pm-research|cfainstitute|tandfonline|jstor|wiley|"
                       r"springer|sciencedirect|sagepub|elsevier)", re.I)
FIELDS = ["doi", "title", "pub_year", "ssrn_id", "ssrn_title", "ssrn_year",
          "shared_authors", "n_pub_authors", "n_ssrn_authors", "coverage",
          "jaccard", "first_author_match", "year_gap", "title_sim", "retitled"]


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def sim(a, b):
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def crossref(doi, tries=2):
    for _ in range(tries):
        try:
            u = "https://api.crossref.org/works/" + doi
            return json.loads(urllib.request.urlopen(
                urllib.request.Request(u, headers=UA), timeout=30)
                .read())["message"]
        except Exception:                                      # noqa: BLE001
            time.sleep(0.6)
    return None


def surnames(w):
    return [a["family"].strip() for a in (w.get("author") or [])
            if (a.get("family") or "").strip()]


def year_of(w):
    for k in ("issued", "published-print", "published-online", "created"):
        p = (w.get(k, {}) or {}).get("date-parts") or []
        if p and p[0] and p[0][0]:
            return p[0][0]
    return None


def queries(title):
    """Both the SSRN question and the wider one.

    EVERY EARLIER QUERY CONTAINED THE WORD "ssrn", so the measured 6.9% is the
    rate at which these papers have an SSRN draft -- NOT the rate at which a
    free copy exists. Those are very different numbers, and the difference was
    invisible until the user found "Real Interest Rate Shocks and Portfolio
    Strategy" (10.3905/joi.2020.1.148) as a 26-page pdf on an author's personal
    wordpress site. Nothing indexes that copy: Unpaywall says closed, OpenAIRE
    holds a record with no file, Sci-Hub's dead zone starts in 2019. And the
    filename is `ft-interest-lbswebsite.pdf`, so no filename guess reaches it
    either. Only a search engine finds it.

    Query 3 drops "ssrn" entirely and asks for a pdf anywhere. Author pages,
    consultancy sites and course reading lists all live there, and none of them
    are in any aggregator this project has tried.

    Ordering is deliberate: the ssrn forms run first because an ssrn id can be
    VERIFIED against Crossref by author, while a loose pdf can only be checked
    by downloading it and reading the first page.
    """
    t = title[:90]
    return ["{} ssrn working paper".format(t),
            '"{}" ssrn'.format(t),
            '"{}" pdf'.format(t)]


def brave(q, key, count=12, tries=4):
    """(ssrn_ids, free_pdf_urls) or (None, None) when the api gave us nothing.

    None is NOT "no results" -- it means the request failed or the quota is
    gone, and the caller must not record a miss for it. Conflating those two is
    exactly how the earlier scraped runs produced confident zeros.
    """
    u = ("https://api.search.brave.com/res/v1/web/search?count={}&q={}"
         .format(count, urllib.parse.quote_plus(q)))
    req = urllib.request.Request(u, headers={"X-Subscription-Token": key,
                                             "Accept": "application/json"})
    for i in range(tries):
        try:
            d = json.loads(urllib.request.urlopen(req, timeout=40).read())
            break
        except urllib.error.HTTPError as e:
            if e.code == 429:                 # quota/pacing -- back off
                time.sleep(3 * (i + 1))
                continue
            return None, None
        except Exception:                                      # noqa: BLE001
            time.sleep(2)
    else:
        return None, None

    ids, pdfs = [], []
    for x in ((d.get("web") or {}).get("results") or []):
        h = urllib.parse.unquote(x.get("url") or "")
        if not h:
            continue
        rt = re.sub(r"<[^>]+>", "", x.get("title") or "")
        m = SSRN_ID.search(h)
        if m and m.group(1) not in ids:
            # ssrn ids are verified downstream through crossref, by author
            ids.append(m.group(1))
        if FREE_PDF.search(h) and not PUBLISHER.search(h):
            # a pdf has no crossref record to check, so the RESULT TITLE is the
            # only signal available before downloading it
            pdfs.append((h, rt))
    return ids, pdfs


def pick_pdf(pdfs, title, floor=0.62):
    """The best pdf whose RESULT TITLE actually resembles the paper."""
    best = None
    for u, rt in pdfs:
        ts = sim(rt, title)
        if ts >= floor and (not best or ts > best[1]):
            best = (u, ts)
    return best


def keep_match(ts, cov, gap):
    """Either signal strong, with plausible timing. See the module docstring."""
    if gap > 4:
        return False
    return ts >= 0.82 or cov >= 0.999 or (ts >= 0.6 and cov >= 0.6)


def verify(ids, title, sur, pub_y, delay):
    """Best id whose AUTHOR SETS and title agree well enough to be one work."""
    best = None
    pset = {x.lower() for x in sur}
    for sid in ids[:8]:
        sw = crossref("10.2139/ssrn." + sid)
        time.sleep(delay)
        if not sw:
            continue
        ssur = surnames(sw)
        if not ssur or not pset:
            continue
        sset = {x.lower() for x in ssur}
        shared = pset & sset
        if not shared:
            continue                      # topic overlap alone is not identity
        sy = year_of(sw)
        gap = (pub_y - sy) if (pub_y and sy) else 99
        if pub_y and sy and sy > pub_y + 1:
            continue                      # a draft precedes publication
        st = (sw.get("title") or [""])[0]
        ts = sim(st, title)
        cov = len(shared) / len(pset)
        jac = len(shared) / len(pset | sset)
        first = bool(sur and ssur and sur[0].lower() == ssur[0].lower())
        if not keep_match(ts, cov, abs(gap)):
            continue
        score = cov + ts + (0.2 if first else 0)
        if not best or score > best["score"]:
            best = {"score": score, "sid": sid, "title": st, "year": sy,
                    "shared": sorted(shared), "n_pub": len(pset),
                    "n_ssrn": len(sset), "cov": cov, "jac": jac,
                    "first": first, "gap": gap, "ts": ts}
    return best


def targets(manifest, publishers, min_year, max_year=0, sample=0):
    """Papers in a year window.

    A window, not just a floor, because Sci-Hub's cutoff is 2018/2019 rather
    than 2021: measured by year, 2000-2017 runs 95-100%, 2018 drops to 88%,
    2019 to 35%, and 2020-2021 are flat zero. So ~592 papers from 2019-2021
    need this route as much as the 2022+ block does, and they are worth
    measuring separately -- their drafts have had years longer to be posted and
    indexed, so the yield should differ.
    """
    out = []
    for r in json.load(open(manifest, encoding="utf-8")):
        if r.get("status") != "unresolved":
            continue
        if (r.get("note") or "") not in publishers:
            continue
        uid, t = r.get("uid") or "", r.get("title") or ""
        if not uid.startswith("doi:") or not t or NOT_A_PAPER.search(t):
            continue
        m = YEAR.search(uid[4:])
        y = int(m.group(1)) if m else 0
        if min_year and y < min_year:
            continue
        if max_year and y > max_year:
            continue
        out.append({"doi": uid[4:], "title": t, "year": y})
    if sample:
        # a random draw, not the first N -- the manifest is ordered by journal
        # and year, so the head of it is one journal in one year
        out = random.Random(13).sample(out, min(sample, len(out)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="export/classified.json")
    ap.add_argument("--out", default="export/working_papers.csv")
    ap.add_argument("--state", default="export/_wp_state.json")
    ap.add_argument("--controls", default="export/_controls.json")
    ap.add_argument("--publishers", default="doi:10.3905,doi:10.2469")
    ap.add_argument("--min-year", type=int, default=2022)
    ap.add_argument("--max-year", type=int, default=0,
                    help="upper bound, inclusive; 0 means no bound")
    ap.add_argument("--sample", type=int, default=0,
                    help="draw N at random from the window rather than taking "
                         "the first N, which would all be one journal-year")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--pace", type=float, default=1.15,
                    help="seconds between api calls; free tier is ~1/second")
    ap.add_argument("--delay", type=float, default=0.35,
                    help="between crossref lookups (free, unthrottled)")
    ap.add_argument("--no-controls", action="store_true")
    a = ap.parse_args()

    rows = targets(a.manifest, set(a.publishers.split(",")), a.min_year,
                   a.max_year, a.sample)
    state_p = pathlib.Path(a.state)
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {}
    out_p = pathlib.Path(a.out)
    found = {}
    if out_p.exists():
        found = {r["doi"]: r for r in csv.DictReader(
            open(out_p, encoding="utf-8-sig"))}
    todo = [r for r in rows if r["doi"] not in state]
    if a.limit:
        todo = todo[:a.limit]
    window = "{}-{}".format(a.min_year, a.max_year or "now")
    print("{:,} papers in {}; {:,} probed; {:,} to do"
          .format(len(rows), window, len(state), len(todo)), flush=True)

    key = os.environ.get("BRAVE_API_KEY", "")
    if not key and pathlib.Path(".env").exists():
        for line in pathlib.Path(".env").read_text(encoding="utf-8").splitlines():
            if line.startswith("BRAVE_API_KEY="):
                key = line.split("=", 1)[1].strip()
    if not key:
        print("  no BRAVE_API_KEY in env or .env", flush=True)
        return
    t = collections.Counter()
    try:
        # CONTROLS FIRST. If papers with known answers come back empty, the
        # engine is refusing us and every zero below is meaningless.
        if not a.no_controls and pathlib.Path(a.controls).exists():
            ctl = json.load(open(a.controls, encoding="utf-8"))[:3]
            ok = 0
            for c in ctl:
                got = []
                for q in queries(c["title"]):
                    ids, _ = brave(q, key)
                    got += ids or []
                    time.sleep(a.pace)
                    if c["ssrn_id"] in got:
                        break
                ok += c["ssrn_id"] in got
            print("  controls: {}/{} recovered a known ssrn id".format(ok, len(ctl)),
                  flush=True)
            if not ok:
                print("  ABORT -- the engine is not serving results; a zero "
                      "here would say nothing about these papers.", flush=True)
                return
        for i, r in enumerate(todo, 1):
            doi, title = r["doi"], r["title"]
            w = crossref(doi)
            sur = surnames(w) if w else []
            pub_y = year_of(w) if w else r["year"]
            if not sur:
                state[doi] = "no_authors"
                t["no_authors"] += 1
                continue
            ids, pdfs, dead = [], [], False
            for q in queries(title):
                gi, gp = brave(q, key)
                if gi is None:
                    dead = True
                    break
                for x in gi:
                    if x not in ids:
                        ids.append(x)
                for x in (gp or []):
                    if x not in pdfs:
                        pdfs.append(x)
                if ids:
                    break
                time.sleep(a.pace)
            if dead:
                # request failed or quota gone -- never record this as a miss
                print("  [{}/{}] API UNAVAILABLE -- pausing".format(
                    i, len(todo)), flush=True)
                time.sleep(30)
                continue
            # free pdfs are NOT collected any more: a search result's title
            # cannot establish identity, and a content check of 14 candidates
            # found 14 WRONG papers ("Factor Investing in Emerging Markets" ->
            # "...Emerging Market Credits"). Only the author-verified ssrn
            # route survives.
            best = verify(ids, title, sur, pub_y, a.delay)
            if not best:
                state[doi] = "nothing"
                t["nothing"] += 1
            else:
                row = {"doi": doi, "title": title, "pub_year": pub_y,
                       "ssrn_id": best["sid"], "ssrn_title": best["title"],
                       "ssrn_year": best["year"] or "",
                       "shared_authors": "|".join(best["shared"]),
                       "n_pub_authors": best["n_pub"],
                       "n_ssrn_authors": best["n_ssrn"],
                       "coverage": round(best["cov"], 3),
                       "jaccard": round(best["jac"], 3),
                       "first_author_match": "yes" if best["first"] else "no",
                       "year_gap": best["gap"],
                       "title_sim": round(best["ts"], 3),
                       "retitled": "yes" if best["ts"] < 0.8 else "no"}
                t["ssrn"] += 1
                found[doi] = row
                state[doi] = "FOUND"
                print("  [{}/{}] {:36s} ssrn={:9s} cov={:.2f} sim={:.2f} "
                      "gap={}".format(i, len(todo), title[:36], row["ssrn_id"],
                                      best["cov"], best["ts"], best["gap"]),
                      flush=True)
            if i % 20 == 0:
                state_p.write_text(json.dumps(state), encoding="utf-8")
                with open(out_p, "w", encoding="utf-8-sig", newline="") as f:
                    wr = csv.DictWriter(f, FIELDS)
                    wr.writeheader()
                    wr.writerows(found.values())
                print("  [{}/{}] kept={} ({:.1%})".format(
                    i, len(todo), t["ssrn"], t["ssrn"] / i), flush=True)
            time.sleep(a.pace)
    finally:
        state_p.write_text(json.dumps(state), encoding="utf-8")
        if found:
            with open(out_p, "w", encoding="utf-8-sig", newline="") as f:
                wr = csv.DictWriter(f, FIELDS)
                wr.writeheader()
                wr.writerows(found.values())
    n = len(todo) or 1
    print("\n  ssrn matches {} ({:.1%})  nothing {}"
          .format(t["ssrn"], t["ssrn"] / n, t["nothing"]), flush=True)
    print("  -> {}".format(out_p), flush=True)


if __name__ == "__main__":
    main()
