"""Monthly top-20 picks + progressive backward backfill.

Runs after the present digest each pipeline run:
  1. refresh_present() -- recompute the top-20 for every month touched by this
     run's fresh items (from the archive; reuses their stored scores, no new LLM).
  2. promote_seminal() -- push any present paper the LLM rates highly innovative
     into Classics' "modern" (emerging-seminal) list.
  3. backfill_step() -- fetch + score ONE earlier month (walking back to
     config.BACKFILL_FLOOR), resumable across runs via store.month_progress when
     the per-run LLM batch budget is hit.

Writes docs/monthly.json ({"YYYY-MM": [entry, ...]}) and updates the "modern"
key of docs/classics.json.
"""

import datetime as dt
import json
import pathlib
import re

import backfill
import config
import llm
import scoring
import store

DOCS = pathlib.Path("docs")
MONTHLY = DOCS / "monthly.json"
CLASSICS = DOCS / "classics.json"
NBER = DOCS / "nber.json"


def update_nber_current(log) -> None:
    """Keep the CURRENT month of docs/nber.json fresh each run (the portal's
    NBER tab). The full 2010-> history is a one-off tools/backfill_nber.py; this
    just refreshes the current month so new NBER finance papers appear daily."""
    import calendar

    import sources
    data = _load(NBER, {})
    if not isinstance(data, dict):
        data = {}
    ym = _this_month()
    y, m = map(int, ym.split("-"))
    start, end = f"{ym}-01", f"{ym}-{calendar.monthrange(y, m)[1]:02d}"
    try:
        items = sources.nber(log, start=start, end=end)
    except Exception as e:                             # noqa: BLE001
        log(f"[nber] current-month refresh failed: {type(e).__name__}: {e}")
        return
    by_wp = {}
    for it in items:
        by_wp[it.get("nber_wp") or it["url"]] = {
            # uid, so the portal can offer the same buttons here as anywhere
            # else. Without it nberEntry had no way to reach ITEM_BY_UID, and
            # "near" and "implement" simply did not render on NBER cards --
            # not disabled, absent, which reads as the feature not existing.
            "uid": store.make_uid(it),
            "title": it["title"], "authors": it["authors"], "url": it["url"],
            "date": it["date"], "abstract": (it.get("abstract") or "")[:400],
            "wp": it.get("nber_wp", "")}
    if by_wp:
        data[ym] = sorted(by_wp.values(), key=lambda x: x["wp"], reverse=True)
        _save(NBER, data)
        log(f"[nber] {ym}: {len(data[ym])} papers (current-month refresh)")


def _load(p: pathlib.Path, default):
    """Read a JSON archive, distinguishing ABSENT from UNREADABLE.

    Every caller here mutates what this returns and then writes it back
    unconditionally, so returning `default` on a read error does not degrade
    the run -- it DESTROYS the archive. A truncated write from a killed run, a
    permission error or one bad byte silently replaced the whole of
    monthly.json / classics.json / nber.json with just this run's output, and
    the log looked normal.

    backfill.py guards this exact hazard on this exact classics.json and says
    so in a comment; the lesson was never carried across to the other writer.
    A missing file is a legitimate first run. An unreadable one is not, and it
    raises rather than quietly becoming {}.
    """
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:                             # noqa: BLE001
        raise SystemExit(
            f"[monthly] {p} exists but could not be read "
            f"({type(e).__name__}: {str(e)[:120]}). REFUSING to continue: "
            f"every caller writes this file back, so proceeding would "
            f"overwrite the archive with only this run's output. Restore it "
            f"from git or R2, or delete it deliberately to start fresh.")


def _save(p: pathlib.Path, obj) -> None:
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(obj, default=str), encoding="utf-8")


def _valid(m: str) -> bool:
    return bool(m) and len(m) == 7 and m[4] == "-"


def _month_of(it: dict) -> str:
    return str(it.get("date") or it.get("seen") or "")[:7]


def _this_month() -> str:
    return dt.date.today().strftime("%Y-%m")


def _prev_month(m: str) -> str:
    y, mo = map(int, m.split("-"))
    mo -= 1
    if mo == 0:
        y, mo = y - 1, 12
    return f"{y:04d}-{mo:02d}"


def _archive_items(con) -> list[dict]:
    out = []
    for (meta,) in con.execute("SELECT meta FROM items"):
        try:
            m = json.loads(meta)
        except Exception:                              # noqa: BLE001
            continue
        # tools/prune.py took it out of everything the reader sees
        if not m.get("retired"):
            out.append(m)
    return out


def rebuild(con, monthly, months, log) -> None:
    """Fill `months` from papers already archived, on the scores they already
    have. No fetching and no LLM, so it is free and can be re-run at will."""
    items = _archive_items(con)
    for m in months:
        pool = [it for it in items if _month_of(it) == m]
        entries = scoring.composite_entries(pool, config.MONTHLY_TOP_N)
        # never shrink a list: months the backfill scored in full live only in
        # monthly.json, and the archive may hold fewer of their papers
        if entries and len(entries) >= len(monthly.get(m) or []):
            monthly[m] = entries
        log(f"[monthly] {m}: {len(entries)} picks from {len(pool)} archived "
            f"papers; list has {len(monthly.get(m) or [])}")


def rebuild_nber(con, data, months, log) -> None:
    """The same for the NBER tab: archived NBER working papers by month. Only
    adds papers, so rows carrying citation counts are kept as they are."""
    have = {m: {x.get("wp") or x.get("url") for x in data.get(m) or []}
            for m in months}
    for it in _archive_items(con):
        m = _month_of(it)
        hit = re.search(r"10\.3386/(w\d+)", str(it.get("doi") or "").lower()) \
            or re.search(r"nber\.org/papers/(w\d+)", str(it.get("url") or "").lower())
        if m not in have or not hit or hit.group(1) in have[m]:
            continue
        wp = hit.group(1)
        have[m].add(wp)
        data.setdefault(m, []).append({
            "uid": store.make_uid(it), "title": it.get("title", ""),
            "authors": it.get("authors", ""),
            "url": f"https://www.nber.org/papers/{wp}", "date": it.get("date", ""),
            "abstract": (it.get("abstract") or "")[:400], "wp": wp})
    for m in months:
        if data.get(m):
            data[m].sort(key=lambda x: x.get("wp") or "", reverse=True)
        log(f"[nber] {m}: {len(data.get(m) or [])} papers")


def refresh_present(con, fresh, monthly, log) -> None:
    """Recompute the CURRENT calendar month's top-20 from the archive's stored
    scores, and the month before it: papers are scored after the digest that
    collects them, so the last days of a month are only scored in the next.
    Every month since the 2026 collection gap is refreshed too, because those
    papers were imported late and are scored a few hundred a day. Months before
    that were filled by the backward backfill (Crossref) and are left alone."""
    months = [_this_month()]
    while months[0] > config.LISTS_FROM_ARCHIVE_SINCE:
        months.insert(0, _prev_month(months[0]))
    rebuild(con, monthly, months, log)


def promote_seminal(fresh, log) -> None:
    entries = scoring.composite_entries(fresh, len(fresh) or 1)
    flagged = [e for e in entries
               if e["contribution"] >= config.SEMINAL_CONTRIB_MIN
               and not e["contribution_provisional"]
               and e["composite"] >= config.SEMINAL_COMPOSITE_MIN]
    if not flagged:
        return
    classics = _load(CLASSICS, {})
    if not isinstance(classics, dict):
        classics = {"overall": classics}
    modern = classics.get("modern", [])
    seen = {(x.get("url") or x.get("title", "")).lower() for x in modern}
    added = 0
    for e in flagged:
        k = (e.get("url") or e.get("title", "")).lower()
        if k in seen:
            continue
        modern.append({
            "title": e["title"], "url": e["url"], "authors": e["authors"],
            "journal": e["journal"], "year": str(e.get("date", ""))[:4],
            "cites": e.get("cites"), "contribution": e["contribution"],
            "composite": e["composite"], "summary": e.get("summary", ""),
            "type": "Modern", "added": _this_month(),
        })
        seen.add(k)
        added += 1
    if added:
        classics["modern"] = modern
        _save(CLASSICS, classics)
        log(f"[seminal] promoted {added} paper(s) to Classics/modern")


def backfill_step(con, monthly, log) -> None:
    if not llm.have_key():
        log("[backfill] no LLM key; skipping")
        return
    floor = config.BACKFILL_FLOOR
    earliest = store.kv_get(con, "backfill_earliest")
    if not (earliest and _valid(earliest)):
        earliest = _this_month()          # start walking back from the current month
    target = _prev_month(earliest)
    if target < floor:
        log(f"[backfill] reached floor {floor}; nothing to do")
        return

    prog = store.get_progress(con, target)
    if prog and prog["candidates"]:
        candidates = prog["candidates"]
        log(f"[backfill] resuming {target}: {len(candidates)} candidates")
    else:
        candidates = backfill.fetch_month(target, log)
        if not candidates:
            store.kv_set(con, "backfill_earliest", target)   # empty month, advance
            log(f"[backfill] {target}: no articles; cursor -> {target}")
            return
        scoring.attach_s2(candidates, log)                   # S2 once, then persist
        store.set_progress(con, target, candidates, False)

    scoring.llm_score(candidates, log, max_batches=config.BACKFILL_LLM_BATCHES)
    try:                                           # ensemble consensus on the shortlist
        llm.consensus(candidates, log, max_batches=config.CONSENSUS_MAX_BATCHES)
    except Exception as e:                         # noqa: BLE001
        log(f"[consensus] backfill failed: {type(e).__name__}: {e}")
    monthly[target] = scoring.composite_entries(candidates, config.MONTHLY_TOP_N)

    # junk records (editorial front matter, etc.) are deliberately NEVER scored
    # (scoring.llm_score skips them to save LLM quota) -- exclude them here too,
    # or the month would never be detected as complete.
    remaining = [c for c in candidates
                 if c.get("relevance") is None and not scoring.is_junk(c.get("title", ""))]
    if remaining:
        store.set_progress(con, target, candidates, False)
        log(f"[backfill] {target} partial: {len(remaining)} unscored; resume next run")
    else:
        # persist every scored candidate to the permanent archive -- not just
        # this month's top-N winners -- so Archive/dedup/a future recompute
        # (e.g. after a scoring-logic change) can see them; previously this
        # only lived in month_progress, which clear_progress below discards
        to_save = store.filter_new(con, candidates)
        store.save(con, to_save)
        store.clear_progress(con, target)
        store.kv_set(con, "backfill_earliest", target)
        log(f"[backfill] {target} complete: {len(monthly[target])} picks "
            f"({len(to_save)} new items archived); cursor -> {target}")


def run(con, fresh, log) -> None:
    monthly = _load(MONTHLY, {})
    if not isinstance(monthly, dict):
        monthly = {}
    for step in (lambda: refresh_present(con, fresh, monthly, log),
                 lambda: promote_seminal(fresh, log),
                 lambda: update_nber_current(log),
                 lambda: backfill_step(con, monthly, log)):
        try:
            step()
        except Exception as e:                         # noqa: BLE001
            log(f"[monthly] step failed: {type(e).__name__}: {e}")
    _save(MONTHLY, monthly)
