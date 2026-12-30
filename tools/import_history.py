#!/usr/bin/env python3
"""Import older papers that were found and scored outside the pipeline.

The digest began in July 2026, so 2010 to mid-2026 is thin. The candidates come
from a Crossref search by desk topic, and Claude rated them against the usual
rubric before they were added. This tool brings in the ones the owner approved.

The input (data/history_scores_*.json) holds DOIs, ratings and Claude's own
one-line summaries. It holds NO abstracts: this repository is public. Each
record, abstract included, is fetched here by DOI: Crossref first, then OpenAlex
and Semantic Scholar for the papers Crossref holds no abstract for. A record may
name an "abstract_doi": the published version, or the paper itself when
Crossref's abstract is known to be wrong. The abstract is then read from
OpenAlex or Semantic Scholar only, never from Crossref.

  python tools/import_history.py data/history_scores_X.json --dry-run
  python tools/import_history.py data/history_scores_X.json

It only ADDS rows. A paper already held, by uid or by title, is skipped.
first_seen is the paper's own date, so old papers never show up as new today.
Every row carries "imported_by". Prints counts, never titles: Actions logs are
public.
"""

import argparse
import collections
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
os.chdir(ROOT)

import config        # noqa: E402
import count_gap     # noqa: E402
import fill_abstracts  # noqa: E402
import import_gap    # noqa: E402
import oa            # noqa: E402
import prune         # noqa: E402
import rescore       # noqa: E402
import scoring       # noqa: E402
import sources       # noqa: E402
import store         # noqa: E402

BATCH = 40
MIN_WORDS = 20
ISSN = {i.upper(): (name, tier)
        for tier, d in (("T1", config.JOURNALS_T1), ("T2", config.JOURNALS_T2),
                        ("T2", config.PMR_JOURNALS)) for name, i in d.items()}


def log(m):
    print(m, flush=True)


def fetch(dois):
    """{doi: Crossref work}, one request a second as Crossref asks."""
    out = _fetch(dois)
    # A batch now and then comes back short (5 of 1,203 on 29 Dec 2026, all there
    # the next day), so ask once more for whatever is missing.
    missing = [d for d in dois if d not in out]
    if missing:
        log(f"[hist] asking Crossref again for {len(missing)}")
        out.update(_fetch(missing))
    return out


def _fetch(dois):
    out = {}
    for i in range(0, len(dois), BATCH):
        chunk = dois[i:i + BATCH]
        for attempt in range(5):
            try:
                r = requests.get("https://api.crossref.org/works", timeout=90, headers=sources.UA,
                                 params={"filter": ",".join("doi:" + d for d in chunk),
                                         "rows": len(chunk)})
                r.raise_for_status()
                for w in r.json()["message"]["items"]:
                    out[w["DOI"].lower()] = w
                break
            except (requests.RequestException, ValueError, KeyError) as e:
                log(f"[hist] batch {i // BATCH}: {type(e).__name__}, retrying")
                time.sleep(5 * (attempt + 1))
        else:
            sys.exit("[hist] stopping, nothing saved: Crossref did not answer. Run it again.")
        time.sleep(1.1)
    return out


def _post(chunk):
    """One Semantic Scholar batch, retried: it answers 429 often."""
    h = dict(sources.UA)
    if os.environ.get("S2_API_KEY"):
        h["x-api-key"] = os.environ["S2_API_KEY"]
    for attempt in range(8):
        try:
            r = requests.post("https://api.semanticscholar.org/graph/v1/paper/batch",
                              params={"fields": "abstract"}, headers=h, timeout=60,
                              json={"ids": ["DOI:" + d for d in chunk]})
            if r.ok:
                return r.json()
            if r.status_code in (400, 404):        # none of these DOIs is known there
                return []
        except (requests.RequestException, ValueError) as e:
            log(f"[hist] s2: {type(e).__name__}")
        time.sleep(10 + 5 * attempt)
    log("[hist] s2 gave up on a batch")
    return []


def other_abstracts(want):
    """{doi: abstract} for {doi: [DOIs to ask about, best first]}."""
    asked = list(dict.fromkeys(d for ds in want.values() for d in ds))
    fill_abstracts.MAILTO, fill_abstracts.UA = None, sources.UA   # no contact address
    got = fill_abstracts.from_openalex(asked) if asked else {}
    n = len(got)
    left = list(dict.fromkeys(d for ds in want.values() if not any(x in got for x in ds) for d in ds))
    for i in range(0, len(left), 100):
        chunk = left[i:i + 100]
        for d, x in zip(chunk, _post(chunk)):
            a = ((x or {}).get("abstract") or "").strip()
            if len(a.split()) >= MIN_WORDS:
                got[d] = a
        time.sleep(1.1)
    log(f"[hist] abstracts from elsewhere: {len(want)} wanted, OpenAlex {n}, Semantic Scholar {len(got) - n}")
    return {d: next(sources._clean(got[x]) for x in ds if x in got)
            for d, ds in want.items() if any(x in got for x in ds)}


def paper_date(w):
    """Crossref gives most SSRN papers a year only. The DOI was registered when
    the paper was posted, so its month is used when the two years agree."""
    issued = ((w.get("issued") or {}).get("date-parts") or [[None]])[0]
    if len([x for x in issued if x]) >= 2:
        return sources._cr_date_parts(w["issued"])
    c = ((w.get("created") or {}).get("date-parts") or [[None]])[0]
    y = issued[0] if issued and issued[0] else (c[0] if c else None)
    if not y:
        return ""
    if len(c) == 3 and c[0] == y:
        return "%04d-%02d-%02d" % tuple(c)
    return f"{y:04d}"


def build(w):
    doi = w["DOI"].lower()
    if doi.startswith("10.2139/"):
        source, tier = "SSRN (via Crossref)", ""
    else:
        hit = next((ISSN[i.upper()] for i in w.get("ISSN") or [] if i.upper() in ISSN), None)
        name, tier = hit or (sources._clean((w.get("container-title") or [""])[0]), "T2")
        source = f"journal:{name}"
    it = {"title": sources._clean((w.get("title") or [""])[0]),
          "authors": ", ".join(" ".join(x for x in (a.get("given"), a.get("family")) if x)
                               for a in w.get("author") or []),
          "abstract": sources._clean(w.get("abstract") or ""),
          "url": f"https://doi.org/{doi}", "date": paper_date(w), "source": source,
          "section": 3, "doi": doi}
    if tier:
        it["tier"] = tier
    return it


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scores")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    recs = json.loads(pathlib.Path(a.scores).read_text(encoding="utf-8"))
    dois = [r["uid"][4:] for r in recs]
    assert all(r["uid"].startswith("doi:") for r in recs) and len(set(dois)) == len(dois)

    con = store.connect()
    before = con.execute("SELECT count(*) FROM items").fetchone()[0]
    uids, titles = count_gap.held(con)
    alt = {r["uid"][4:]: r["abstract_doi"].lower() for r in recs if r.get("abstract_doi")}
    works = fetch([d for d in dois if "doi:" + d not in uids])
    built = {d: build(w) for d, w in works.items()}
    want = {d: list(dict.fromkeys([alt.get(d, d), d])) for d, it in built.items()
            if d in alt or len(it["abstract"].split()) < MIN_WORDS}
    if want:
        oa.preflight(log)
        found = other_abstracts(want)
        for d in want:
            built[d]["abstract"] = found.get(d, "")
    skip, items = collections.Counter(), []
    for d in dois:
        if "doi:" + d in uids:
            skip["already held"] += 1
            continue
        if d not in works:
            skip["not at Crossref"] += 1
            continue
        if "doi:" + alt.get(d, d) in uids:
            skip["published version already held"] += 1
            continue
        it = built[d]
        t = store.norm_title(it["title"])
        if not t or t in titles:
            skip["title already held" if t else "no title"] += 1
            continue
        if len(it["abstract"].split()) < MIN_WORDS or store.is_junk_abstract(it["abstract"], it["title"]):
            skip["no usable abstract"] += 1
            continue
        titles.add(t)
        items.append(it)
    fresh = store.filter_new(con, items)
    sources.watchlist_crossmatch(fresh, log)
    scoring.annotate_reputation(fresh, log)
    tag = "history:" + pathlib.Path(a.scores).stem
    for it in fresh:
        it["imported_by"] = tag
    log(f"[hist] {len(recs):,} approved; {len(fresh):,} to add; skipped {dict(skip)}")
    log("[hist] by year: " + ", ".join(
        f"{y}={n}" for y, n in sorted(collections.Counter(it["date"][:4] for it in fresh).items())))
    if a.dry_run:
        log("[hist] dry run: nothing saved")
        return
    held = sum(n for why, n in skip.items() if why.endswith("already held"))
    if len(fresh) < 0.9 * (len(recs) - held):
        sys.exit("[hist] STOP: too many papers could not be read. Nothing will be stored.")

    was = import_gap.fingerprint(con)
    store.save(con, fresh)
    for it in fresh:
        d = it["date"] if len(it["date"]) == 10 else f"{it['date'][:4]}-01-01"
        con.execute("UPDATE items SET first_seen=? WHERE uid=?", (d, it["uid"]))
    con.commit()
    # Only the rows just added. A paper that reached the archive by another route
    # may still be unscored, and rating it here would change an existing row.
    mine = {it["uid"] for it in fresh}
    with tempfile.TemporaryDirectory() as tmp:
        part = pathlib.Path(tmp) / pathlib.Path(a.scores).name
        part.write_text(json.dumps([r for r in recs if r["uid"] in mine]), encoding="utf-8")
        rescore.import_scores(con, part)      # the rubric's own parser and maths

    after = con.execute("SELECT count(*) FROM items").fetchone()[0]
    assert after - before == len(fresh), (before, after, len(fresh))
    if import_gap.fingerprint(con, was) != was:
        sys.exit("[hist] STOP: a row that already existed has changed. Nothing will be stored.")
    horizon = (dt.date.today() + dt.timedelta(days=120)).isoformat()
    unscored, hidden = 0, collections.Counter()
    for it in fresh:
        title, meta = con.execute("SELECT title, meta FROM items WHERE uid=?", (it["uid"],)).fetchone()
        m = json.loads(meta)
        unscored += m.get("rank_score") is None
        why = prune.reason_for(title, m, horizon)
        if why:
            hidden[why] += 1
    log(f"[hist] saved: {before:,} -> {after:,} rows; existing rows unchanged; "
        f"{unscored} unscored; the daily prune would hide {dict(hidden) or 'none'}")
    if unscored:
        sys.exit("[hist] STOP: some papers have no score. Nothing will be stored.")


if __name__ == "__main__":
    main()
