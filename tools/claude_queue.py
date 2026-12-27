#!/usr/bin/env python3
"""The daily Claude scoring loop: queue out, scores back.

GitHub collects papers but no longer pays an LLM to score them (digest.yml's
scoring is off unless the repo variable DIGEST_LLM_SCORING is "on"). Instead:

  1. digest.yml runs `export` and pushes the queue to the `claude-queue` branch.
  2. A scheduled Claude routine (tools/CLAUDE_ROUTINE.md) reads the queue,
     scores each paper against llm._SYSTEM -- the same rubric the API scorer
     uses -- and pushes `claude_scores/q-*.json` to the `claude-scores` branch.
  3. claude-import.yml validates those files, backs up state.db, imports them
     through tools/rescore.py --import-scores (scored_by="claude", never
     overwriting), and redeploys.

The routine needs NO keys: the queue and the rubric are in the repo, and it
never touches R2, OpenAI or state.db.

WHAT THE QUEUE HOLDS. uid, title, source, authors, date, url and doi --
NOT abstracts. This repository is public, and the abstracts are mostly
publishers' text: committing them is publication, the reason docs/abs/ and
docs/ft/ are gitignored. The routine fetches each abstract itself (the /mcp
connector's get_paper if attached, else OpenAlex/arXiv by DOI or id).

    python tools/claude_queue.py export [--out queue/pending.json] [--limit 400]
    python tools/claude_queue.py release DIR            # free papers stuck behind old files
    python tools/claude_queue.py rubric                 # print the scoring prompt
    python tools/claude_queue.py expand LINES.txt OUT.json   # compact -> rubric JSON
    python tools/claude_queue.py validate FILE.json [...]    # exit 1 on any problem
"""

import argparse
import datetime
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402

# Compact line format used for the first 10,890 Claude scores, keyed by uid:
#   uid read_code|rel|cat|gen|con|nov|test|ant|sleeves|desk|topic|summary
# (read_code came later: see read_code() below; without it the import refuses)
CAT = {"c": "core_fit", "a": "adjacent", "o": "off_topic"}
NOV = {"t": "theory", "m": "method", "e": "empirical", "n": "none"}
ANT = {"k": "matches_known", "a": "ambiguous", "n": "no_antecedent"}
TOP = {"AP": "Asset Pricing & Factor Models", "PC": "Portfolio Construction & Optimization",
       "MEB": "Market Efficiency & Behavioral", "DER": "Derivatives & Option Pricing",
       "VOL": "Volatility Modeling", "FIC": "Fixed Income & Credit",
       "MML": "Market Microstructure & Liquidity", "FPI": "Fund Performance & Institutional",
       "ML": "Machine Learning in Finance", "FE": "Financial Econometrics",
       "MM": "Macro & Monetary", "OTH": "Other"}
LEVEL_AXES = ("relevance", "generality", "contribution", "testability", "desk_fit")
MAX_RECORDS = 2000
ABSTRACT_MAX = 6000        # how much of an abstract get_paper serves


def scorable(uid: str, title: str, m: dict, store) -> bool:
    """True if the routine can read more than the title: a usable stored
    abstract, or a DOI / arXiv id it can look the abstract up by."""
    abstract = (m.get("abstract") or "").strip()
    if abstract and not store.is_junk_abstract(abstract, title or ""):
        return True
    if m.get("unscored_title_only"):
        return False        # looked up once already, and only the title was found
    return bool(str(uid).startswith(("doi:", "arxiv:"))
                or (m.get("doi") or "").strip() or (m.get("arxiv_id") or "").strip())


def read_code(uid: str, abstract: str) -> str:
    """Proof that a scorer opened the paper: it comes back from get_paper beside
    the abstract, goes into the score line, and the importer checks it.

    Asking the routine to say when it scored from a title did not work. On
    2026-12-24 it opened 50 of 150 papers, 149 of which had an abstract waiting;
    61 of the other 100 were marked, and 39 were not. '' when there is nothing
    to read."""
    text = (abstract or "").strip()[:ABSTRACT_MAX]
    return hashlib.sha256(f"{uid}\n{text}".encode()).hexdigest()[:6] if text else ""


# From this day a q- file without read codes is one whose papers were never
# opened: the run of 2026-12-27 scored 98 papers from titles and said so in none.
CODES_FROM = "2026-12-27"


def with_codes(name: str, recs: list) -> list:
    """The records of one score file, each daily one with its "read" code.

    The claude-scores branch keeps its own old copy of tools/. A run that uses
    that copy leaves the code on the end of the uid ("doi:10.1/x 3fa9c1"), or
    has none; without this the first case matched no paper at all, and the
    second was taken for a file that needs no codes."""
    day = re.fullmatch(r"q-(\d{4}-\d{2}-\d{2})-.*\.json", name)
    out = []
    for o in recs:
        o = dict(o)
        if "read" not in o:
            m = re.fullmatch(r"(\S+) +([0-9a-f]{6})", str(o.get("uid") or "").strip())
            if m:
                o["uid"], o["read"] = m.groups()
            elif day and day.group(1) >= CODES_FROM:
                o["read"] = ""
        out.append(o)
    return out


def pending(con) -> list:
    """The unscored, unretired papers, newest first, as (first_seen, uid, title,
    meta). The ONE definition of the queue: export() publishes it (without
    abstracts) and tools/mcp_index.py serves it, abstracts included, to the
    OAuth-only connector so the routine's get_paper(uid) can read them.

    A paper with no usable abstract and no DOI or arXiv id is held back: the
    routine could only score it from its title (CLAUDE_ROUTINE.md step 4e),
    and a title-only score is mostly noise. These are nearly all practitioner
    blog posts. They join the queue by themselves once an abstract is filled
    in (fill_abstracts, the Macrosynergy mail, a re-crawl)."""
    import scoring
    import store
    rows = []
    for uid, title, meta, first_seen in con.execute(
            "SELECT uid, title, meta, first_seen FROM items"):
        if not title or scoring.is_junk(title):
            continue
        try:
            m = json.loads(meta or "{}")
        except ValueError:
            m = {}
        if m.get("retired") or m.get("rank_score") is not None:
            continue
        if not scorable(uid, title, m, store):
            continue
        rows.append((str(first_seen or ""), uid, title, m))
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)     # newest first
    return rows


def export(out: pathlib.Path, limit: int) -> int:
    import store
    con = store.connect()
    rows = pending(con)
    con.close()
    items = [{
        "uid": uid, "title": title[:400],
        "source": m.get("source") or "",
        "authors": (m.get("authors") or "")[:200] if isinstance(m.get("authors"), str)
                   else ", ".join(map(str, m.get("authors") or []))[:200],
        "date": str(m.get("date") or "")[:10], "first_seen": fs[:10],
        "url": m.get("url") or "", "doi": m.get("doi") or "",
        "has_abstract": bool((m.get("abstract") or "").strip())
                        and not store.is_junk_abstract(m.get("abstract"),
                                                       title or ""),
    } for fs, uid, title, m in rows[:limit or None]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "outstanding": len(rows), "n": len(items), "items": items,
    }, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"[queue] {len(rows)} unscored papers; wrote {len(items)} to {out}", flush=True)
    return len(items)


def release(scores_dir: pathlib.Path, waiting: set, today: str) -> int:
    """Take papers the archive still lists as unscored out of OLD score files.

    The routine skips any uid it finds in claude_scores/*.json, and the importer
    refuses a score that was given from a title alone. Between them such a paper
    was stuck for good: 156 of the 306 in the queue on 2026-12-23. Dropping its
    old record lets the routine rate it again. Git keeps the old version.

    Files dated today are left alone: their import may still be on its way."""
    freed = set()
    for p in sorted(scores_dir.glob("*.json")):
        day = re.search(r"\d{4}-\d{2}-\d{2}", p.name)
        if not day or day.group(0) >= today:
            continue
        recs = with_codes(p.name, json.loads(p.read_text(encoding="utf-8")))
        keep = [o for o in recs if o.get("uid") not in waiting]
        if len(keep) == len(recs):
            continue
        freed |= {o.get("uid") for o in recs} & waiting
        if keep:
            p.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
        else:
            p.unlink()                      # validate() refuses an empty file
    print(f"[queue] released {len(freed)} papers stuck behind an old score file", flush=True)
    return len(freed)


def expand(lines_path: pathlib.Path, out: pathlib.Path) -> int:
    recs = []
    for n, ln in enumerate(lines_path.read_text(encoding="utf-8").splitlines(), 1):
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split("|", 11)
        if len(parts) != 12:
            sys.exit(f"line {n}: expected 12 '|' fields, got {len(parts)}")
        uid, rel, cat, gen, con, nov, tst, ant, sl, df, top, summ = parts
        uid, _, code = uid.strip().partition(" ")       # "uid read_code"
        lv = lambda x: {"level": int(x), "why": ""}           # noqa: E731
        try:
            recs.append({
                "i": len(recs), "uid": uid, "read": code.strip(),
                "relevance": lv(rel), "relevance_category": CAT[cat],
                "generality": lv(gen),
                "contribution": {"level": int(con), "why": "", "provisional": True},
                "novelty_type": NOV[nov], "testability": lv(tst), "antecedent_match": ANT[ant],
                "isolated_backtest_only": None, "no_costs_mentioned": None,
                "extreme_claimed_sharpe": None, "weak_stat_support": None,
                "sleeves": [s.strip() for s in sl.split(",") if s.strip()], "tags": [],
                "desk_fit": lv(df), "topic": TOP[top], "summary": summ.strip()})
        except (KeyError, ValueError) as e:
            sys.exit(f"line {n}: bad code {e}")
    out.write_text(json.dumps(recs, ensure_ascii=False), encoding="utf-8")
    print(f"[expand] {len(recs)} records -> {out}")
    return len(recs)


def validate(paths) -> int:
    """Strict: anything llm._parse would silently coerce is an error here, so a
    routine that drifts from the rubric is caught at the door, not averaged in."""
    import llm
    problems = 0
    for p in paths:
        try:
            arr = json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"{p}: unreadable JSON ({e})"); problems += 1; continue
        if not isinstance(arr, list) or not arr or len(arr) > MAX_RECORDS:
            print(f"{p}: must be a non-empty JSON array of at most {MAX_RECORDS}"); problems += 1; continue
        bad, seen_i, seen_u = [], set(), set()
        for k, o in enumerate(arr):
            def err(msg):
                bad.append(f"record {k} ({o.get('uid', '?') if isinstance(o, dict) else '?'}): {msg}")
            if not isinstance(o, dict):
                err("not an object"); continue
            if not isinstance(o.get("i"), int) or o["i"] in seen_i:
                err("'i' must be a unique integer")
            seen_i.add(o.get("i"))
            u = o.get("uid")
            if not isinstance(u, str) or not u or u in seen_u:
                err("'uid' must be a unique non-empty string")
            seen_u.add(u)
            for ax in LEVEL_AXES:
                v = o.get(ax)
                if not isinstance(v, dict) or v.get("level") not in (0, 1, 2, 3):
                    err(f"{ax}.level must be 0-3")
            if o.get("relevance_category") not in config.RELEVANCE_LR:
                err("relevance_category")
            if o.get("novelty_type") not in ("theory", "method", "empirical", "none"):
                err("novelty_type")
            if o.get("antecedent_match") not in config.NOVELTY_LR:
                err("antecedent_match")
            if o.get("topic") not in config.TOPICS:
                err(f"topic {o.get('topic')!r} not in config.TOPICS")
            sl = o.get("sleeves")
            if not isinstance(sl, list) or not sl or any(s not in config.SLEEVES for s in sl):
                err(f"sleeves {sl!r} must be keys of config.SLEEVES")
            s = o.get("summary")
            if not isinstance(s, str) or not s.strip() or len(s) > 400:
                err("summary must be 1-400 characters")
        parsed = llm._parse(json.dumps(arr))
        if len(parsed) != len(arr):
            bad.append(f"llm._parse accepted {len(parsed)} of {len(arr)} records")
        for b in bad[:20]:
            print(f"{p}: {b}")
        unread = sum(1 for o in arr if isinstance(o, dict) and o.get("read") == "")
        if unread:      # the import leaves these out, so not an error here
            print(f"{p}: {unread} of {len(arr)} have no read code and will be refused")
        if bad:
            problems += 1
        else:
            print(f"{p}: OK, {len(arr)} records")
    return problems


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out", default="queue/pending.json")
    e.add_argument("--limit", type=int, default=400)
    r = sub.add_parser("release")
    r.add_argument("dir", help="claude_scores/ in a checkout of the claude-scores branch")
    sub.add_parser("rubric")
    x = sub.add_parser("expand")
    x.add_argument("lines"); x.add_argument("out")
    v = sub.add_parser("validate")
    v.add_argument("files", nargs="+")
    a = ap.parse_args()
    if a.cmd == "export":
        export(pathlib.Path(a.out), a.limit)
    elif a.cmd == "release":
        import store
        con = store.connect()
        waiting = {r[1] for r in pending(con)}
        con.close()
        release(pathlib.Path(a.dir), waiting,
                datetime.datetime.now(datetime.timezone.utc).date().isoformat())
    elif a.cmd == "rubric":
        import llm
        sys.stdout.reconfigure(encoding="utf-8")
        print(llm._SYSTEM)
    elif a.cmd == "expand":
        expand(pathlib.Path(a.lines), pathlib.Path(a.out))
    else:
        sys.exit(1 if validate(a.files) else 0)


if __name__ == "__main__":
    main()
