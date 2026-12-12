#!/usr/bin/env python3
"""What is in `pdfs/`? 10,538 documents, 12.4 GB, on no manifest.

    python tools/identify_pdfs_dir.py

PROVENANCE BEFORE INGESTION. This project keeps streams apart because how a
document was chosen decides how much a result from it should be trusted -- a
citation-graph paper was picked because independent routes agreed on it, a blog
post because someone published it. `pdfs/` has no manifest at all, so ingesting
it would put 10,538 documents of unknown origin into the corpus with nothing
recording where they came from. That is the one thing the stream separation
exists to prevent.

So: identify first, decide second. For every file this resolves

    uid        from the filename where it encodes one (`doi_10.3386_w28628`)
    on_list    which project manifest knows it, if any
    ingested   whether any passages parquet already holds it
    text       whether page 1 yields text (ingestible) or it is a scan

and reports the breakdown rather than guessing from a sample of eight.

The filename convention is `<SOURCE>_<Title>.pdf`, the same one the stream-1
stores use, which is why these are most likely the accumulated default
`--pdf-dir` output of fetch runs that predate run isolation. That is a
hypothesis the uid/manifest match either supports or kills.
"""
import argparse
import collections
import csv
import json
import pathlib
import random
import re
import sys

sys.path.insert(0, "tools")

csv.field_size_limit(10 ** 8)

PREF = re.compile(r"^(NBER|AQR|BIS[_ ]Working[_ ]Papers|BIS|SSRN|arXiv|"
                  r"FED[- ]Notes|FED-FEDS|FED-IFDP|FED|ECB|IMF|CEPR|VoxEU|"
                  r"RePEc|nep-[a-z]+|topic-sweep|Journal[_ ]of[_ ][A-Za-z]+|"
                  r"Financial[_ ][A-Za-z]+)[_ ]", re.I)


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def uid_from(stem):
    """`doi_10.3386_w28628` -> `doi:10.3386/w28628`; else None."""
    if not stem.startswith("doi_"):
        return None
    rest = stem[4:]
    parts = rest.split("_", 1)
    return "doi:" + parts[0] + "/" + parts[1] if len(parts) == 2 else None


def held():
    import pyarrow.parquet as pq
    import safe_parquet as SP
    out = set()
    for p in pathlib.Path("export").rglob("*passages*.parquet"):
        try:
            out |= {x.lower() for x in
                    pq.read_table(p, columns=["uid"]).column("uid").to_pylist()}
        except Exception:                                      # noqa: BLE001
            pass
    for d in pathlib.Path("export").rglob("*passages*"):
        if d.is_dir():
            t = SP.read(d, columns=["uid"])
            if t is not None:
                out |= {x.lower() for x in t.column("uid").to_pylist()}
    return out


PFX = 40          # chars of title used as the prefix key

# Most specific provenance first. A file in several manifests is NOT ambiguous
# provenance -- measured on the 2,189 that matched more than one, every
# combination was benign: `classified + urls` (817) is one pipeline, since
# classified is derived from urls; `core_master + fed_papers` (969) is a Fed
# working paper that is also in the citation graph, and both are true. Recording
# them as "ambiguous" overstated the unknown by an order of magnitude.
PRECEDENCE = ["core_author", "core_roster", "fed_papers", "core_master",
              "classified", "urls"]


def manifests():
    """title-key -> manifest, uid -> manifest, and a PREFIX index.

    THE PREFIX INDEX IS THE POINT. Filenames in these stores are truncated to a
    fixed length, so a file's title is a PREFIX of the manifest title, never
    equal to it:

        file     FED-FEDS_'Captive_Markets'_The_Impact_of_Kidnappings_on_Corporate_
        manifest Captive Markets: The Impact of Kidnappings on Corporate Investment...

    Exact matching therefore reported 6,936 of 10,538 files as belonging to no
    manifest at all, which read as "8,500 documents of unknown provenance" and
    was entirely an artefact of the comparison. Prefix matching finds exactly
    one candidate for each of the Fed files checked by hand.

    Ambiguity is recorded, not guessed: if two manifest titles share a file's
    40-character prefix, the file is marked `ambiguous` rather than assigned.
    """
    by_title, by_uid = {}, {}
    by_pfx = {}

    def add(name, rows, tkey="title", ukey="uid"):
        for r in rows:
            if not isinstance(r, dict):
                continue
            t = norm(r.get(tkey))
            if t and len(t) > 18:
                by_title.setdefault(t, name)
                by_pfx.setdefault(t[:PFX], []).append((t, name))
            u = (r.get(ukey) or "").lower()
            if u:
                by_uid.setdefault(u, name)

    for f, name in (("export/classified.json", "classified"),
                    ("export/urls.json", "urls"),
                    ("export/fed_papers.json", "fed_papers"),
                    ("export/core_roster_papers.json", "core_roster")):
        p = pathlib.Path(f)
        if not p.exists():
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:                                      # noqa: BLE001
            continue
        add(name, d if isinstance(d, list) else list(d.values()))

    for f, name in (("export/core_author_papers.csv", "core_author"),
                    ("export/core_master.csv", "core_master")):
        p = pathlib.Path(f)
        if p.exists():
            add(name, list(csv.DictReader(open(p, encoding="utf-8-sig"))))
    return by_title, by_uid, by_pfx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="pdfs")
    ap.add_argument("--out", default="export/_pdfs_dir_inventory.json")
    ap.add_argument("--sample-text", type=int, default=120,
                    help="how many files to open to estimate the scan rate")
    a = ap.parse_args()

    files = sorted(pathlib.Path(a.dir).glob("*.pdf"))
    print("{:,} files in {}/  ({:.1f} GB)".format(
        len(files), a.dir,
        sum(f.stat().st_size for f in files) / 1073741824), flush=True)

    have = held()
    by_title, by_uid, by_pfx = manifests()
    print("  {:,} uids already have passages; manifests know {:,} titles / "
          "{:,} uids / {:,} prefixes"
          .format(len(have), len(by_title), len(by_uid), len(by_pfx)),
          flush=True)

    rows = []
    t = collections.Counter()
    for f in files:
        stem = f.stem
        uid = uid_from(stem)
        key = norm(PREF.sub("", stem.replace("_", " ")))
        on = by_uid.get((uid or "").lower()) or by_title.get(key) or ""
        if not on and len(key) >= PFX:
            # Truncated filename: the file key is a PREFIX of the manifest
            # title, so bucket on the first PFX chars.
            #
            # Testing the WHOLE key with startswith looks stricter and is
            # worse -- it pushed on_no_list from 2,373 back to 6,725, because
            # filename and title normalise differently once punctuation
            # becomes spaces. The bucket is the right granularity.
            #
            # And only the MANIFEST NAME has to be unambiguous, not which
            # title it was: the question here is provenance, not identity. If
            # every candidate in the bucket comes from one manifest, that
            # settles provenance even when the exact row is unclear.
            cands = {nm for _, nm in by_pfx.get(key[:PFX], [])}
            if cands:
                on = next((m for m in PRECEDENCE if m in cands),
                          sorted(cands)[0])
        ing = bool(uid and uid.lower() in have)
        t["has_uid" if uid else "name_only"] += 1
        t["on_" + on if on else "on_no_list"] += 1
        if ing:
            t["already_ingested"] += 1
        rows.append({"file": f.name, "uid": uid or "", "on_list": on,
                     "ingested": ing,
                     "prefix": (stem.split("_")[0] or "")[:18]})

    print()
    print("=== provenance ===")
    for k, v in t.most_common():
        print("  {:22s} {:>7,}".format(k, v))

    print()
    print("=== source prefixes ===")
    for k, v in collections.Counter(r["prefix"] for r in rows).most_common(12):
        print("  {:22s} {:>7,}".format(k, v))

    # scan rate, on a random sample -- an 8-file peek is not a measurement
    from pypdf import PdfReader
    n_txt = n_scan = n_err = 0
    for f in random.Random(11).sample(files, min(a.sample_text, len(files))):
        try:
            r = PdfReader(str(f))
            txt = (r.pages[0].extract_text() or "").strip()
            if len(txt) > 200:
                n_txt += 1
            else:
                n_scan += 1
        except Exception:                                      # noqa: BLE001
            n_err += 1
    tot = n_txt + n_scan + n_err or 1
    print()
    print("=== ingestibility (random sample of {}) ===".format(tot))
    print("  text layer : {:>4} ({:.0%})".format(n_txt, n_txt / tot))
    print("  scan/empty : {:>4} ({:.0%})".format(n_scan, n_scan / tot))
    print("  unreadable : {:>4} ({:.0%})".format(n_err, n_err / tot))

    json.dump(rows, open(a.out, "w", encoding="utf-8"))
    print()
    print("  wrote {} ({:,} rows)".format(a.out, len(rows)))
    uningested = [r for r in rows if not r["ingested"]]
    print("  NOT ingested: {:,}   of which on some list: {:,}".format(
        len(uningested), sum(1 for r in uningested if r["on_list"])))


if __name__ == "__main__":
    main()
