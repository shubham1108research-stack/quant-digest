#!/usr/bin/env python3
"""Grade the working-paper matches by how much evidence actually backs them.

    python tools/grade_working_papers.py            # adds a confidence column

WHY A GRADE RATHER THAN A CUTOFF. The matcher keeps a candidate when EITHER the
title or the author set is convincing. That is right, because each signal has a
known failure mode -- Crossref's author lists for SSRN records are often
incomplete, and retitling destroys title similarity -- but it means the surviving
matches rest on very different amounts of evidence, and a single flat list hides
that.

THE SINGLE-AUTHOR TRAP. `coverage` is shared/published authors, so for a
one-author paper coverage == 1.00 means nothing more than "the one surname
matched". Measured on the first 22 matches: 11 were single-author, and 3 of
those were kept on coverage alone with title similarity below 0.6. A surname
plus a loosely similar title is exactly how a corpus fills with the wrong
papers -- it is the same mistake that made an earlier pass report a fictional
40% recovery from RePEc.

    HIGH    title >= 0.82  (the draft was barely retitled)
            OR  every author kept, 2+ authors, gap <= 4
    MEDIUM  one author, coverage 1.0, title >= 0.6
            OR  both signals moderate and agreeing (>= 0.6 each)
    LOW     one author, coverage 1.0, title < 0.6
            -- plausible, but the only evidence is one surname. Read these
               before letting them into the corpus.

Nothing is deleted. LOW rows are kept and labelled so the decision stays with a
person; `--min-confidence` filters when writing a download list.
"""
import argparse
import csv
import pathlib


def grade(r):
    try:
        ts = float(r.get("title_sim") or 0)
        cov = float(r.get("coverage") or 0)
        npub = int(r.get("n_pub_authors") or 0)
        gap = abs(int(r.get("year_gap") or 99))
    except ValueError:
        return "LOW"
    full = cov >= 0.999
    if ts >= 0.82:
        return "HIGH"
    if full and npub >= 2 and gap <= 4:
        return "HIGH"
    if full and npub == 1 and ts >= 0.6:
        return "MEDIUM"
    if ts >= 0.6 and cov >= 0.6:
        return "MEDIUM"
    return "LOW"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="export/working_papers.csv")
    ap.add_argument("--out", default="export/working_papers_graded.csv")
    ap.add_argument("--min-confidence", default="",
                    help="HIGH or MEDIUM -- write only rows at or above it")
    a = ap.parse_args()

    rows = list(csv.DictReader(open(a.csv, encoding="utf-8-sig")))
    if not rows:
        print("no rows in {}".format(a.csv))
        return
    for r in rows:
        r["confidence"] = grade(r)

    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    rows.sort(key=lambda r: (order[r["confidence"]],
                             -float(r.get("title_sim") or 0)))
    keep = rows
    if a.min_confidence:
        cap = order[a.min_confidence.upper()]
        keep = [r for r in rows if order[r["confidence"]] <= cap]

    fields = list(rows[0].keys())
    with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fields)
        w.writeheader()
        w.writerows(keep)

    n = len(rows)
    print("{} matches graded".format(n))
    for g in ("HIGH", "MEDIUM", "LOW"):
        sel = [r for r in rows if r["confidence"] == g]
        single = sum(1 for r in sel if r.get("n_pub_authors") == "1")
        print("  {:6s} {:3d}  ({:4.1%})  single-author: {}"
              .format(g, len(sel), len(sel) / n, single))
    print("\nwrote {} rows -> {}".format(len(keep), a.out))
    low = [r for r in rows if r["confidence"] == "LOW"]
    if low:
        print("\nLOW -- one surname is the only evidence; read before ingesting:")
        for r in low:
            print("  sim={:5s} gap={:3s} | {}".format(
                r.get("title_sim", ""), str(r.get("year_gap", "")),
                (r.get("title") or "")[:56]))
            print("      ssrn: {}".format((r.get("ssrn_title") or "")[:62]))


if __name__ == "__main__":
    main()
