#!/usr/bin/env python3
"""Rebuild data/practitioner_sources.csv as one tiered list.

    python tools/rebuild_sources.py --dry-run
    python tools/rebuild_sources.py

Takes the 100 rows already in the file plus the 59 firms found by the Google
hunt (export/source_discovery/macro_firms_shortlist.csv), assigns every one to
a tier, and drops the rest. Nothing is left unassigned: the script fails loudly
if any of the 159 is unaccounted for, because a source that silently vanishes
from the list is exactly the failure this whole exercise is fixing.

Tiers
  A  systematic macro / CTA managers        harvest, highest priority
  B  macro research houses                  harvest
  C  practitioner blogs and newsletters     harvest
  D  quant / factor houses                  harvest
  E  official sector                        harvest
  F  directories                            crawl once for discovery, NEVER ingest

Dropped: generic asset managers and trade press. They publish, but not
systematic macro, and they are what made the corpus unmanageable -- State
Street alone listed 8,835 urls and PIMCO 4,947, about 15,000 of the ~20,000
page bulk.
"""
import argparse
import csv
import pathlib
import sys

SRC = pathlib.Path("data/practitioner_sources.csv")
SHORTLIST = pathlib.Path("export/source_discovery/macro_firms_shortlist.csv")

TIER = {
    "A": """grahamcapital.com cfm.com winton.com aspectcapital.com campbell.com
            quantica-capital.com man.com welton.com bridgewater.com
            efficient.com greshamllc.com rjoasis.com quant-insight.com
            returnstacked.com simplify.us unigestion.com""",
    "B": """macrosynergy.com exantedata.com variantperception.com
            themacrocompass.com fathom-consulting.com bcaresearch.com
            capitaleconomics.com macrohive.com turnleafanalytics.com
            go.renmac.com macrotides.com oxfordeconomics.com
            globalmacrodata.com research-center.amundi.com""",
    "C": """qoppac.blogspot.com mrzepczynski.blogspot.com macroanalyst.blogspot.com
            macro-ops.com robotwealth.com quantitativo.com blog.thinknewfound.com
            mebfaber.com twocenturies.com elmwealth.com toptradersunplugged.com
            turtletrader.com sixfigureinvesting.com squeezemetrics.com
            pictureperfectportfolios.com blog.quantinsti.com
            quantmacro.substack.com quantymacro.com
            youngandcalculated.substack.com""",
    "D": """aqr.com gmo.com acadian-asset.com verdadcap.com rafi.com robeco.com
            osam.com alphaarchitect.com finominal.com quantpedia.com""",
    "E": """bis.org libertystreeteconomics.newyorkfed.org ecb.europa.eu
            bankunderground.co.uk federalreserve.gov imf.org cepr.org""",
    "F": """iasg.com hfr.com savvyinvestor.net alpha-maven.com
            withintelligence.com managedfuturesinvesting.com quantocracy.com
            quantseeker.substack.com paperswithbacktest.com
            openassetpricing.com""",
}

# Substacks (rows 46-100) all land in C except these six, which are retail
# equity and stock-picking rather than macro or systematic.
SUBSTACK_DROP = {
    "appeconomyinsights.com",            # How They Make Money
    "maverickequityresearch.com",
    "spearpointequityalpha.substack.com",
    "maxquantstrike.substack.com",       # The Factor Edge
    "factorinvestor.substack.com",
    "setup4alpha.substack.com",
}

# Asset management and trade press. Real publishers, not systematic macro.
DROP = """ssga.com globalmarkets.statestreet.com pimco.com northerntrust.com
          blackrock.com goldmansachs.com am.gs.com schroders.com
          loomissayles.com alliancebernstein.com wisdomtree.com
          aberdeeninvestments.com ifminvestors.com am.vontobel.com
          nordeaassetmanagement.com janushenderson.com franklintempleton.com
          greenwich.com quantilia.com pm-research.com thehedgefundjournal.com
          hedgenordic.com risk.net pionline.com advisorperspectives.com
          eqderivatives.com magellaninvestmentpartners.com
          paragonglobalmarkets.com crossingpoint.co.uk"""

TIER_NAME = {
    "A": "Systematic macro / CTA manager",
    "B": "Macro research house",
    "C": "Practitioner blog / newsletter",
    "D": "Quant / factor house",
    "E": "Official sector",
    "F": "Directory (discovery only, not ingested)",
}


def norm(d):
    d = (d or "").split("/")[0].strip().lower()
    return d[4:] if d.startswith("www.") else d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    want = {}
    for t, blob in TIER.items():
        for d in blob.split():
            want[d] = t
    drop = {d for d in DROP.split()}

    existing = list(csv.DictReader(open(SRC, encoding="utf-8-sig")))
    shortlist = list(csv.DictReader(open(SHORTLIST, encoding="utf-8-sig")))

    rows, dropped, unassigned = [], [], []

    def take(name, domain, category, notes, is_substack=False):
        d = norm(domain)
        if d in want:
            return {"tier": want[d], "source": name, "domain": d,
                    "category": category or TIER_NAME[want[d]], "notes": notes}
        if d in drop:
            dropped.append((name, d, "asset management / trade press"))
            return None
        if is_substack:
            if d in SUBSTACK_DROP:
                dropped.append((name, d, "retail equity newsletter"))
                return None
            return {"tier": "C", "source": name, "domain": d,
                    "category": "Newsletter", "notes": notes}
        unassigned.append((name, d))
        return None

    for i, r in enumerate(existing):
        got = take(r["source"], r["domain"], r.get("category", ""),
                   r.get("notes", ""), is_substack=int(r["n"]) >= 46)
        if got:
            rows.append(got)
    for r in shortlist:
        got = take(r["name"], r["domain"], "", r.get("title", "")[:60])
        if got:
            rows.append(got)

    # dedupe by domain, first tier wins
    seen, final = set(), []
    for r in sorted(rows, key=lambda x: x["tier"]):
        if r["domain"] in seen:
            continue
        seen.add(r["domain"])
        final.append(r)
    for i, r in enumerate(final, 1):
        r["n"] = str(i)

    if unassigned:
        print("UNASSIGNED -- every source must land in a tier or DROP:")
        for n, d in unassigned:
            print(f"    {n[:40]:40s} {d}")
        print("\nrefusing to write a list with unaccounted sources")
        return 1

    import collections
    c = collections.Counter(r["tier"] for r in final)
    for t in "ABCDEF":
        print(f"  {t}  {TIER_NAME[t][:44]:44s} {c[t]:3d}")
    print(f"  {'':3s} {'TOTAL harvested (A-E)':44s} "
          f"{sum(c[t] for t in 'ABCDE'):3d}")
    print(f"  {'':3s} {'discovery only (F)':44s} {c['F']:3d}")
    print(f"  {'':3s} {'dropped':44s} {len(dropped):3d}")

    if a.dry_run:
        print("\ndropped:")
        for n, d, why in dropped:
            print(f"    {n[:38]:38s} {d[:34]:34s} {why}")
        print("\n  DRY RUN -- nothing written")
        return 0

    with open(SRC, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["n", "tier", "source", "domain",
                                           "category", "notes"])
        w.writeheader()
        for r in final:
            w.writerow({k: r.get(k, "") for k in
                        ("n", "tier", "source", "domain", "category", "notes")})
    print(f"\n  wrote {len(final)} sources -> {SRC}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
