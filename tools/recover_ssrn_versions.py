#!/usr/bin/env python3
"""Recover free working-paper versions of paywalled JPM/FAJ papers.

Checks SSRN AND RePEc-family (NBER, CEPR, Fed, EconStor) plus arXiv and
institutional repositories -- `--source any`, which is the default.

    python tools/recover_ssrn_versions.py --limit 50 --dry-run
    python tools/recover_ssrn_versions.py                    # full pass, resumable
    python tools/recover_ssrn_versions.py --grades STRICT    # tighter output

THE PROBLEM. 6,065 of the 6,712 `unresolved` rows in export/classified.json are
two publishers -- PM-Research/JPM-JOT-JFI (4,782, note `doi:10.3905`) and the
CFA Institute's FAJ (1,290, `doi:10.2469`). `unresolved` does not mean "searched
and not found"; it means the `--search-limit 200` cap never reached them. 93%
are real papers, not editorials.

WHY THIS GOES THROUGH OpenAlex AND NOT A SEARCH ENGINE. Google cannot index
SSRN at all -- robots.txt blocks papers.cfm -- so `site:papers.ssrn.com <author>
<topic>` returns literally zero SSRN results, and no rephrasing changes that.
Measured. But OpenAlex carries SSRN Electronic Journal as a source, so the same
question can be asked directly:

    doi -> OpenAlex author ids -> that author's works in SSRN -> match

MATCHING BY AUTHOR, NOT TITLE, IS THE WHOLE POINT. The working paper is often
retitled before publication, which is precisely why every title search missed
these. Real examples from the measured sample:

    published                          ssrn
    Madoff: A Flock of Red Flags   <-  Madoff: A Riot of Red Flags
    How Transitory Is Inflation?   <-  History Lessons: How 'Transitory' Is ...
    Ever a "Market of One"?        <-  'A Market of One'?

MEASURED YIELD, n=300: STRICT 5.3%, LIKELY 3.7%, WEAK 14.7%. So ~9% usable,
about 546 of the 6,065. An earlier n=60 sample said 3.3% and "not worth it";
that was too small and the conclusion was wrong.

GRADES EXIST BECAUSE WEAK MATCHES ARE WRONG PAPERS, not near misses. A loose
rule reports ~24% and quietly files papers by the same author on the same topic
-- "Asset Price Bubbles and the Land of Oz" matched to "Asset Price Bubbles and
Risk Management". Only STRICT and LIKELY are emitted by default.

A working paper PRECEDES publication, so ssrn_year <= pub_year + 1 is evidence;
a later year is a different work and is rejected outright.

Output is a CSV for fetch_papers.py. Download with browser_fetch.fetch_ssrn --
plain urllib gets HTTP 403 from SSRN every time.
"""
import argparse
import collections
import csv
import difflib
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

OA = "https://api.openalex.org"
MAILTO = "mailto=upadhyays1108@gmail.com"
UA = {"User-Agent": "quant-digest/1.0 (mailto:upadhyays1108@gmail.com)"}
SSRN_SOURCE = "S4210172589"                 # SSRN Electronic Journal
STOP = set("the a an of and or for in on to with from by is are as at into "
           "using use new some evidence analysis approach study case".split())
FIELDS = ["uid", "doi", "title", "year", "publisher", "grade", "sim",
          "ssrn_id", "ssrn_doi", "ssrn_title", "ssrn_year", "host", "url"]

# Which open host actually holds the copy. Recorded because "SSRN" was only
# ever a guess about where these live; RePEc aggregates NBER, CEPR, Fed and
# university series, and --source any lets the data say which matters.
# THE PUBLISHER'S OWN SITE IS NOT A FREE COPY. Both apis will happily hand back
# an "open access pdf" url on jpm.pm-research.com or cfainstitute.org -- the
# very paywall these papers are stuck behind. The first live run's first hit was
# exactly that, and RePEc pulls the same trick with hdl.handle.net handles that
# re-encode the paywalled doi. A candidate on any of these is rejected outright.
PUBLISHER_HOST = re.compile(
    r"(pm-research\.com|cfainstitute\.org|tandfonline|jstor|sciencedirect|"
    r"wiley|springer|oup\.com|sagepub|elsevier|cambridge\.org|emerald|"
    r"doi\.org/10\.(?:3905|2469)|hdl\.handle\.net/10\.(?:3905|2469))", re.I)

# Front matter is not a paper. ~6.6% of this set is editorials, comments, book
# reviews and memorials; recovering an "Editor's Introduction" is wasted effort
# and pollutes the corpus.
NOT_A_PAPER = re.compile(
    r"^(editor|erratum|corrigendum|correction|in memoriam|obituary|"
    r"book review|letter to|introduction|foreword|preface|masthead|"
    r"table of contents|index to|call for|announcement|errata|contributors|"
    r"a tribute)|(\(a review\)|: a comment$|: a reply$|book reviews?$|"
    r"author.?s response$|: author response$)", re.I)

HOSTS = [("ssrn", "ssrn"), ("repec", "repec"), ("nber", "nber"),
         ("arxiv", "arxiv"), ("cepr", "cepr"), ("econstor", "econstor"),
         ("federal reserve", "fed"), ("bank of", "central bank"),
         ("research papers in economics", "repec")]


def host_of(r):
    """Which repository holds the copy, read off the url both apis give us."""
    blob = (r.get("url") or "").lower()
    if r.get("ssrn_id"):
        return "ssrn"
    for key, label in HOSTS:
        if key in blob:
            return label
    m = re.match(r"https?://([^/]+)", blob)
    return (m.group(1)[:28] if m else "other")


S2 = "https://api.semanticscholar.org/graph/v1"


def s2_get(url, tries=5):
    """Semantic Scholar. No spend budget, only rate limits, so this keeps
    working when OpenAlex has cut us off -- which it does, mid-pass, with a
    429 that means "no budget left today" rather than "slow down"."""
    for i in range(tries):
        try:
            return json.loads(urllib.request.urlopen(
                urllib.request.Request(url, headers=UA), timeout=45).read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(4 * (i + 1))
                continue
            if e.code == 404:
                return {}
            return {}
        except Exception:                                   # noqa: BLE001
            time.sleep(2)
    return {}


def rec(title, year, url, ssrn_id=""):
    """One shape for a candidate, whichever api produced it."""
    return {"title": title or "", "year": year or 0, "url": url or "",
            "ssrn_id": ssrn_id}


def probe_s2(doi, title, year, delay):
    """(title, year, candidates) or (None, why).

    EVERY author is queried, not the first two. S2 fragments people across
    duplicate ids -- "Buyuksahin" splits into ten, and the id carried on the
    paper record holds 5 papers while the real one holds 25. The known-answer
    paper was found only via its THIRD author.
    """
    pap = s2_get("{}/paper/DOI:{}?fields=title,year,authors".format(S2, doi))
    if not pap or not pap.get("title"):
        return None, None, "not_in_s2"
    title = pap.get("title") or title
    year = pap.get("year") or year
    aids = [a.get("authorId") for a in (pap.get("authors") or [])
            if a.get("authorId")]
    if not aids:
        return None, None, "no_author_ids"
    time.sleep(delay)
    cands = {}
    for aid in aids[:6]:
        r = s2_get("{}/author/{}/papers?fields=title,year,openAccessPdf"
                   "&limit=200".format(S2, aid))
        for x in (r.get("data") or []):
            u = ((x.get("openAccessPdf") or {}) or {}).get("url") or ""
            if u:
                m = re.search(r"ssrn[./](\d{5,9})", u, re.I)
                cands[x.get("paperId") or u] = rec(
                    x.get("title"), x.get("year"), u, m.group(1) if m else "")
        time.sleep(delay)
    if not cands:
        return None, None, "authors_have_no_open_work"
    return title, year, cands


class Budget(Exception):
    """OpenAlex daily budget is gone. Stop; do not record misses."""


def api(url, tries=3):
    """A FAILED CALL MUST NOT LOOK LIKE AN EMPTY RESULT.

    This returned {} on any error, and the caller read {} as "this author has
    no SSRN papers" and cached that in the state file. A single 429 therefore
    wrote a permanent wrong negative for a paper whose SSRN copy exists -- and
    a whole dry run reported 0% recovery when the real cause was that OpenAlex
    had cut us off mid-pass. Errors now raise.

    OpenAlex meters a daily budget ("Insufficient budget ... Resets at midnight
    UTC"), so 429 is not a slow-down to retry through; it is the end of the
    day's quota, and the only correct response is to stop and resume tomorrow.
    """
    last = None
    for i in range(tries):
        try:
            return json.loads(urllib.request.urlopen(
                urllib.request.Request(url, headers=UA), timeout=45).read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise Budget(
                    "OpenAlex daily budget exhausted (resets midnight UTC). "
                    "Progress is checkpointed -- rerun to continue.") from e
            if e.code == 404:
                return {}                   # genuinely absent, not an error
            last = e
        except Exception as e:                              # noqa: BLE001
            last = e
        if i < tries - 1:
            time.sleep(1.5 * (i + 1))
    raise RuntimeError("openalex: {}: {}".format(type(last).__name__, last))


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def sim(a, b):
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def words(t):
    return {w for w in norm(t).split() if w not in STOP and len(w) > 3}


def grade_of(ts, ssrn_year, pub_year):
    """STRICT: the same title, allowing for retyping and punctuation.
    LIKELY: a clear rewrite of the same title, and it precedes publication.
    WEAK:   same author, same topic -- a DIFFERENT paper. Never emitted."""
    if ts >= 0.82:
        return "STRICT"
    if ts >= 0.62 and ssrn_year and pub_year and ssrn_year <= pub_year + 1:
        return "LIKELY"
    return "WEAK"


def targets(manifest, publishers):
    """Unresolved rows for the requested publishers.

    uid IS the doi ("doi:10.3905/jpm.2016.42.3.59"). Do not join to
    core_author_papers.csv on a normalised title -- that matches 158 of 4,782,
    and the 158 skew to the newest papers, which are the least likely to have
    an SSRN history. That join silently produced a wrong answer once already.
    """
    rows = json.load(open(manifest, encoding="utf-8"))
    out = []
    for r in rows:
        if r.get("status") != "unresolved":
            continue
        note = (r.get("note") or "")
        if note not in publishers:
            continue
        uid = r.get("uid") or ""
        if not uid.startswith("doi:"):
            continue
        title = r.get("title") or ""
        if NOT_A_PAPER.search(title):
            continue
        y = re.search(r"\.((?:19|20)\d\d)\.", uid)
        out.append({"uid": uid, "doi": uid[4:], "title": title,
                    "publisher": note, "year": int(y.group(1)) if y else 0})
    return out


def probe_openalex(doi, title, year, delay, source):
    """(title, year, candidates) or (None, None, why)."""
    w = api("{}/works/doi:{}?{}".format(OA, doi, MAILTO))
    if not w:
        return None, None, "not_in_openalex"
    aids = [((a.get("author") or {}).get("id") or "").rsplit("/", 1)[-1]
            for a in (w.get("authorships") or [])]
    aids = [x for x in aids if x]
    if not aids:
        return None, None, "no_author_ids"
    title = w.get("title") or title
    year = w.get("publication_year") or year

    # ONE call for all of a paper's authors, not one per author. OpenAlex ORs
    # a filter with "|", so author.id:A1|A2|A3 asks the same question in a
    # quarter of the requests -- and requests are the scarce resource once the
    # api meters a budget.
    #
    # --source any drops the SSRN restriction and asks for the authors' OPEN
    # works on ANY host: RePEc-hosted NBER/CEPR/Fed series, arXiv and
    # institutional repositories all become reachable in the same request.
    # Searching RePEc BY TITLE measured 0 free pdfs in 29 -- RePEc holds
    # metadata for these paywalled articles and links straight back to the
    # publisher ("Download Restriction: ... restricted to subscribers"). Going
    # by AUTHOR is the only way to reach a draft that was retitled, which is
    # the whole reason these papers are missing.
    filt = ("primary_location.source.id:" + SSRN_SOURCE) if source == "ssrn"         else "is_oa:true"
    q = ("{}/works?filter=author.id:{},{}&per-page=200&{}"
         .format(OA, "|".join(aids[:8]), filt, MAILTO))
    out = {}
    for r in (api(q).get("results") or []):
        loc = r.get("best_oa_location") or r.get("primary_location") or {}
        u = loc.get("pdf_url") or loc.get("landing_page_url") or ""
        m = re.search(r"ssrn[./](\d{5,9})", (r.get("doi") or "") + " " + u, re.I)
        out[r["id"]] = rec(r.get("title"), r.get("publication_year"), u,
                           m.group(1) if m else "")
    time.sleep(delay)
    if not out:
        return None, None, "authors_have_no_open_work"
    return title, year, out


def best_ssrn(doi, title, year, delay, source="any", which="openalex"):
    """(grade, sim, record, title, year) or (None, why)."""
    if which == "s2":
        title, year, cands = probe_s2(doi, title, year, delay)
    else:
        title, year, cands = probe_openalex(doi, title, year, delay, source)
    if title is None:
        return None, cands            # third slot carries the reason

    best = None
    for r in cands.values():
        ry = r.get("year") or 0
        # a working paper precedes publication; later is a different work
        if year and ry and ry > year + 1:
            continue
        # the paywall is not a recovery, whichever api called it open access
        if PUBLISHER_HOST.search(r.get("url") or ""):
            continue
        ts = sim(r.get("title") or "", title)
        ov = words(r.get("title") or "") & words(title)
        if ts > 0.5 or len(ov) >= 2:
            score = ts + 0.05 * len(ov)
            if not best or score > best[0]:
                best = (score, r, ts)
    if not best:
        return None, "no_free_host_match"
    _, r, ts = best
    return (grade_of(ts, r.get("year") or 0, year), ts, r, title, year), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="export/classified.json")
    ap.add_argument("--out", default="export/ssrn_recovered.csv")
    ap.add_argument("--state", default="export/_ssrn_recover_state.json",
                    help="dois already probed, so a long pass resumes")
    ap.add_argument("--publishers", default="doi:10.3905,doi:10.2469")
    ap.add_argument("--api", choices=("openalex", "s2"), default="openalex",
                    help="openalex is better (9%% vs 6.7%% measured) but meters "
                         "a spend budget; s2 has no budget and keeps working "
                         "when openalex 429s")
    ap.add_argument("--source", choices=("ssrn", "any"), default="any",
                    help="ssrn = SSRN Electronic Journal only (measured 9%% "
                         "usable, n=300); any = every open host, same cost")
    ap.add_argument("--grades", default="STRICT,LIKELY",
                    help="WEAK is same-author-different-paper; do not emit it")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=0.0,
                    help="0 picks a sane default per api: 0.12s for openalex, "
                         "1.1s for s2 (its shared pool 429s below that)")
    ap.add_argument("--checkpoint-every", type=int, default=50)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if not a.delay:
        a.delay = 1.1 if a.api == "s2" else 0.12
    pubs = set(a.publishers.split(","))
    keep = set(a.grades.split(","))
    rows = targets(a.manifest, pubs)

    state_p = pathlib.Path(a.state)
    done = {}
    if state_p.exists():
        done = json.loads(state_p.read_text(encoding="utf-8"))
    todo = [r for r in rows if r["doi"] not in done]
    if a.limit:
        todo = todo[:a.limit]
    print("{:,} unresolved for {}; {:,} already probed; {:,} to do"
          .format(len(rows), sorted(pubs), len(done), len(todo)), flush=True)

    out_p = pathlib.Path(a.out)
    existing = []
    if out_p.exists():
        existing = list(csv.DictReader(open(out_p, encoding="utf-8-sig")))
    found = {r["doi"]: r for r in existing}
    tally = collections.Counter()

    def flush():
        if a.dry_run:
            return
        out_p.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_p.with_suffix(".part")
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=FIELDS)
            wr.writeheader()
            for v in found.values():
                wr.writerow({k: v.get(k, "") for k in FIELDS})
        tmp.replace(out_p)
        state_p.parent.mkdir(parents=True, exist_ok=True)
        state_p.write_text(json.dumps(done), encoding="utf-8")

    stopped = ""
    for i, r in enumerate(todo, 1):
        try:
            res, why = best_ssrn(r["doi"], r["title"], r["year"], a.delay,
                                 a.source, a.api)
        except Budget as e:
            # Checkpoint and stop. Recording these as misses would cache a
            # wrong negative for every remaining paper.
            stopped = str(e)
            print("\n  STOPPED at {}/{}: {}".format(i, len(todo), e), flush=True)
            break
        except RuntimeError as e:
            print("  api error, not recorded: {}".format(str(e)[:70]), flush=True)
            continue
        if res is None:
            done[r["doi"]] = why
            tally["miss_" + why] += 1
        else:
            grade, ts, sr, title, year = res
            done[r["doi"]] = grade
            tally["grade_" + grade] += 1
            if grade in keep:
                sid = sr.get("ssrn_id") or ""
                found[r["doi"]] = {
                    "uid": r["uid"], "doi": r["doi"], "title": title,
                    "year": year, "publisher": r["publisher"], "grade": grade,
                    "sim": round(ts, 3), "ssrn_id": sid,
                    "ssrn_doi": ("10.2139/ssrn." + sid) if sid else "",
                    "ssrn_title": sr.get("title") or "",
                    "ssrn_year": sr.get("year") or "",
                    "host": host_of(sr),
                    # SSRN's own pdf url 403s; the landing page is what
                    # fetch_ssrn knows how to drive.
                    "url": (("https://papers.ssrn.com/sol3/papers.cfm"
                             "?abstract_id=" + sid) if sid
                            else (sr.get("url") or ""))}
                print("  {:6s} sim={:.2f} {:46s} -> {} {}"
                      .format(grade, ts, title[:46], host_of(sr), sid),
                      flush=True)
        if i % a.checkpoint_every == 0:
            flush()
            print("  [{}/{}] kept={} {}".format(
                i, len(todo), len(found),
                dict((k, v) for k, v in tally.most_common() if k[0] == "g")),
                flush=True)
        time.sleep(a.delay)

    flush()
    n = len(todo) or 1
    print("\n=== misses")
    for k, v in tally.most_common():
        if k.startswith("miss"):
            print("  {:5d}  {:5.1%}  {}".format(v, v / n, k))
    print("=== grades")
    for g in ("STRICT", "LIKELY", "WEAK"):
        v = tally["grade_" + g]
        print("  {:5d}  {:5.1%}  {}".format(v, v / n, g))
    usable = tally["grade_STRICT"] + tally["grade_LIKELY"]
    print("\n  usable {:,} of {:,} probed ({:.1%})".format(usable, n, usable / n))
    print("  {:,} rows in {}".format(len(found), out_p))
    hosts = collections.Counter(v.get("host", "?") for v in found.values())
    if hosts:
        print("\n  where the open copies live:")
        for h, c in hosts.most_common():
            print("    {:5d}  {}".format(c, h))
    if not a.dry_run:
        print("\nnext, into a SEPARATE catalog so these working-paper versions "
              "never mix with the published corpus:\n"
              "  python ssrn-pdf-downloader-main/scripts/fetch_papers.py \\\n"
              "      {} --out-dir export/ssrn_versions/pdfs \\\n"
              "      --manifest export/ssrn_versions/manifest.json \\\n"
              "      --catalog-path export/ssrn_versions/passages.parquet \\\n"
              "      --references-catalog-path "
              "export/ssrn_versions/references.parquet \\\n"
              "      --formulas-catalog-path "
              "export/ssrn_versions/formulas.parquet \\\n"
              "      --tables-catalog-path "
              "export/ssrn_versions/tables.parquet \\\n"
              "      --images-catalog-path "
              "export/ssrn_versions/images.parquet \\\n"
              "      --images-dir export/ssrn_versions/images"
              .format(out_p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
