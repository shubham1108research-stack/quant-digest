"""SQLite state: dedup across runs + a permanent metadata archive."""

import hashlib
import json
import re
import sqlite3

DB_PATH = "state.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    uid        TEXT PRIMARY KEY,     -- doi:… | arxiv:… | t:<title-hash>
    title      TEXT,
    source     TEXT,                 -- e.g. 'nep-fmk', 'arxiv', 'crossref:JF'
    section    TEXT,                 -- 1..5
    area       TEXT,
    url        TEXT,
    meta       TEXT,                 -- full item as JSON, for the archive
    first_seen TEXT DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,          -- e.g. 'backfill_earliest'
    val   TEXT
);
CREATE TABLE IF NOT EXISTS month_progress (
    month      TEXT PRIMARY KEY,     -- 'YYYY-MM' currently being backfilled
    candidates TEXT,                 -- JSON list of candidate items + partial scores
    done       INTEGER DEFAULT 0     -- 1 once every candidate is scored
);
"""


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


# the version suffix has to be part of the PATTERN, not stripped afterwards:
# "[\d.]+$" simply fails to match 10.48550/arxiv.2606.28891v1, so it fell
# through to a "doi:" uid and silently escaped dedup against the same paper
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.([\d.]+?)(?:v\d+)?$", re.I)
_ARXIV_URL = re.compile(r"arxiv\.org/abs/([\d.]+)", re.I)
_ARXIV_REPEC = re.compile(r"RePEc:arx:papers:([\d.]+)", re.I)


def make_uid(item: dict) -> str:
    doi = (item.get("doi") or "").lower().strip()
    # arXiv's own DataCite DOI (10.48550/arxiv.<id>, e.g. from OpenAlex) is
    # just another name for the same paper an arxiv_id already identifies --
    # route it into the same "arxiv:" namespace instead of "doi:", or it
    # silently escapes dedup against the paper collected directly from arXiv
    m = _ARXIV_DOI.match(doi)
    if m:
        # strip the version suffix HERE too, not only on the arxiv_id path
        # below: a DataCite doi of 10.48550/arxiv.2606.28891v1 was producing
        # "arxiv:2606.28891v1" while the same paper collected straight from
        # arXiv produced "arxiv:2606.28891", so dedup never saw them as one
        return "arxiv:" + re.sub(r"v\d+$", "", m.group(1))
    aid = item.get("arxiv_id") or ""
    if not aid:
        # last resort: some collectors (OpenAlex sweeps, mailing-list
        # mirrors) never set arxiv_id/doi at all, just a bare arxiv.org/abs
        # URL or a RePEc redirect that embeds one -- pull the id out of
        # that rather than falling to a title hash
        url = item.get("url") or ""
        m2 = _ARXIV_URL.search(url) or _ARXIV_REPEC.search(url)
        if m2:
            aid = m2.group(1)
    if aid:
        # strip the version suffix (v1, v2, ...) -- different collection
        # paths (bulk API vs RSS fallback vs a RePEc/NEP mirror link) agree
        # on whether it's present, which would otherwise put the same paper
        # in two different uid namespaces and silently defeat dedup
        return "arxiv:" + re.sub(r"v\d+$", "", aid)
    if doi:
        return "doi:" + doi
    h = hashlib.sha1(norm_title(item.get("title", "")).encode()).hexdigest()[:16]
    return "t:" + h


# Text that a collector stored as an "abstract" but is not one. Found in the
# December 2026 re-rating: Cambridge (JFQA) items whose Crossref abstract is
# only the link to a first-page image, and Man Group posts whose page served
# the "you are leaving our website" notice. A model rating those reads noise,
# and the text is identical across items, so it also pollutes the embeddings.
_JUNK_ABSTRACT = re.compile(
    r"^\s*(?:https?:)?//\S+\s*$"                    # a bare link, nothing else
    r"|you are leaving [^.]{0,60}website and entering a third[- ]party website"
    # The first page of a Portfolio Management Research article (JPM, JOI,
    # JWM, ...) scraped in place of an abstract: the contributor list
    # ("1. Clifford Asness 1. is a co-founder of AQR ...") or the reprint
    # notice. 219 rows in the December 2026 export, nearly all editorials,
    # comments and book reviews.
    r"|(?-i:^\s*1\.\s+[A-Z][\w.'’-]*"           # a capitalised name ...
    r"(?:\s+(?:[A-Z][\w.'’-]*|de|da|del|di|du|la|le|van|von|der)){1,5}"
    r"\s+(?:1\.\s+)?(?:is|was)\s)"              # ... "1. is", "is with", "was"
    r"|to order reprints of this",
    re.I)

# A wrong paper's abstract under the right title. OpenAlex itself stores
# medical and food-science abstracts on about 3% of the Portfolio Management
# Research journals' records ("Active Versus Laddered Municipal Bond Portfolio
# Management" carries one on wine oxidation), and Semantic Scholar and Crossref
# have nothing to check it against. The test: the abstract shares no word with
# the title AND uses no finance vocabulary at all. On the 12,015 abstracts of
# the December 2026 export it caught 131 of the 216 the re-rating flagged as
# wrong, and 26 others -- correction notices, bios and editor's notes, which
# are not abstracts either.
_STOP = frozenset(
    "the of and in on for to with from by at as is are its into using via over "
    "under new model models approach analysis study evidence based between "
    "toward towards".split())
_FINANCE_WORDS = re.compile(
    r"\b(?:returns?|portfolios?|investors?|investing|investments?|assets?|"
    r"markets?|prices?|pricing|stocks?|bonds?|equit(?:y|ies)|interest|yields?|"
    r"volatility|funds?|financ\w*|trading|traders?|options?|credit|inflation|"
    r"econom\w*|monetary|firms?|wealth\w*|money|capital|hedg\w*|derivatives?|"
    r"futures|banks?|banking|securit\w*|valuation|dividends?|earnings|tax\w*|"
    r"estate|trusts?|clients?|advis[eo]rs?|managers?|allocation|benchmarks?|"
    r"index\w*|alpha|beta|sharpe|risk)\b", re.I)


def _stems(s) -> set:
    # the first five letters, so "context" meets "contextual"
    return {w[:5] for w in re.findall(r"[a-z]{4,}", str(s or "").lower())
            if w not in _STOP}


def is_mismatched_abstract(text, title) -> bool:
    """True when the abstract shares nothing with the title and is not about
    finance: another paper's abstract attached to this one."""
    t = _stems(title)
    # a short blurb ("This week's selloff points to ...") is too little text
    # to judge; the misattached abstracts are full-length
    if len(str(text or "")) < 300 or not t:
        return False
    words = re.findall(r"[a-z]{4,}", str(text).lower())
    seen = {w[:4] for w in words} | {w[:5] for w in words}   # "work" ~ "workplace"
    return not (t & seen) and not _FINANCE_WORDS.search(str(text))


def is_junk_abstract(text, title=None) -> bool:
    """True when a stored abstract is a link, a site notice, a contributor
    list -- or, given the title, another paper's abstract."""
    if not text:
        return False
    if _JUNK_ABSTRACT.search(str(text)[:600]):
        return True
    return title is not None and is_mismatched_abstract(text, title)


def connect():
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)         # multiple CREATE TABLE statements
    return con


def filter_new(con, items: list[dict]) -> list[dict]:
    """Drop items already seen (by uid) and intra-batch duplicates."""
    fresh, batch_uids = [], set()
    for it in items:
        uid = make_uid(it)
        if uid in batch_uids:
            # Same paper from a second source. Record the extra source AND fill
            # any blank the incumbent has: collection order puts NEP first, and
            # NEP items hardcode authors="" (sources.py), so an arXiv paper
            # mirrored by NEP was archived authorless -- 68 such rows, which
            # watchlist_crossmatch and author_score then could not credit
            # because they iterate it["authors"]. Two comments in the codebase
            # claim "dedup keeps richer records"; nothing implemented it.
            for f in fresh:
                if f["uid"] == uid:
                    f["sources"] = sorted(set(f.get("sources", [f["source"]])
                                              ) | {it["source"]})
                    # A second, independently-collected source IS the
                    # corroboration the unverified flag was waiting for: the
                    # paper reached us from somewhere that is not the mailed-in
                    # digest, so the link no longer rests on a model's word.
                    if f.get("unverified") and not str(
                            it.get("source", "")).startswith("claude-digest:"):
                        f.pop("unverified", None)
                    for k in ("authors", "abstract", "doi", "arxiv_id", "date",
                              "oa_author_ids", "watchlist", "watchlist_author"):
                        junk = k == "abstract" and is_junk_abstract(
                            f.get(k), f.get("title") or "")
                        if (not f.get(k) or junk) and it.get(k) and not (
                                k == "abstract" and is_junk_abstract(
                                    it[k], f.get("title") or "")):
                            f[k] = it[k]
            continue
        row = con.execute("SELECT 1 FROM items WHERE uid=?", (uid,)).fetchone()
        if row:
            continue
        it["uid"] = uid
        it.setdefault("sources", [it["source"]])
        batch_uids.add(uid)
        fresh.append(it)
    return fresh


def kv_get(con, key: str, default=None):
    row = con.execute("SELECT val FROM kv WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def kv_set(con, key: str, val: str) -> None:
    con.execute("INSERT INTO kv (key, val) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET val=excluded.val", (key, str(val)))
    con.commit()


def get_progress(con, month: str) -> dict | None:
    """Return {'candidates': [...], 'done': bool} for an in-progress backfill
    month, or None if that month has no saved progress."""
    row = con.execute(
        "SELECT candidates, done FROM month_progress WHERE month=?", (month,)
    ).fetchone()
    if not row:
        return None
    try:
        cands = json.loads(row[0]) if row[0] else []
    except Exception:                                  # noqa: BLE001
        cands = []
    return {"candidates": cands, "done": bool(row[1])}


def set_progress(con, month: str, candidates: list[dict], done: bool) -> None:
    con.execute(
        "INSERT INTO month_progress (month, candidates, done) VALUES (?,?,?) "
        "ON CONFLICT(month) DO UPDATE SET candidates=excluded.candidates, "
        "done=excluded.done",
        (month, json.dumps(candidates, default=str), 1 if done else 0))
    con.commit()


def clear_progress(con, month: str) -> None:
    con.execute("DELETE FROM month_progress WHERE month=?", (month,))
    con.commit()


def update_meta(con, uid: str, patch: dict) -> bool:
    """Merge fields into an archived row's meta JSON.

    save() is INSERT OR IGNORE by design -- re-collecting a paper must never
    clobber the scores already attached to it -- but that leaves no way to
    ENRICH a row after first sight. Backfilling an abstract onto a row that was
    collected without one needs exactly that, so this is the narrow update path:
    it merges named fields and touches nothing else. Empty values are ignored,
    so a failed lookup can't blank out data that is already there.

    Caller commits, so a bulk backfill is one transaction rather than thousands.
    """
    row = con.execute("SELECT meta FROM items WHERE uid=?", (uid,)).fetchone()
    if not row:
        return False
    try:
        m = json.loads(row[0]) if row[0] else {}
    except Exception:                                  # noqa: BLE001
        m = {}
    # the title lets the abstract check catch another paper's abstract
    title = (patch or {}).get("title") or m.get("title")
    if not title:
        try:
            title = (con.execute("SELECT title FROM items WHERE uid=?",
                                 (uid,)).fetchone() or [""])[0]
        except sqlite3.OperationalError:               # a table without it
            title = ""
    title = title or ""
    clean = {k: v for k, v in (patch or {}).items()
             if v not in (None, "", [], {})
             and not (k == "abstract" and is_junk_abstract(v, title))}
    if not clean:
        return False
    m.update(clean)
    con.execute("UPDATE items SET meta=? WHERE uid=?",
                (json.dumps(m, default=str), uid))
    return True


def save(con, items: list[dict]) -> None:
    for it in items:
        if is_junk_abstract(it.get("abstract"), it.get("title") or ""):
            it["abstract"] = ""          # store nothing rather than noise
        con.execute(
            "INSERT OR IGNORE INTO items "
            "(uid, title, source, section, area, url, meta) "
            "VALUES (?,?,?,?,?,?,?)",
            (it["uid"], it.get("title"), ",".join(it.get("sources", [])),
             str(it.get("section")), it.get("area"), it.get("url"),
             json.dumps(it, default=str)),
        )
    con.commit()
