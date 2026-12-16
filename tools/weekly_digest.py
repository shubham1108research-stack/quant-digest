#!/usr/bin/env python3
"""The weekly Macro Quant Digest email -> the archive and the Weekly tab.

The digest is written by a separate scheduled Claude routine and arrives by
email; nothing else carries its papers to the site. This reads those emails
(read-only IMAP, matched by subject), and for each edition:

  1. stores the edition -- date, sections, titles, links -- in state.db's kv
     table, which portal.build() turns into docs/weekly.json (gitignored, and
     served only behind Cloudflare Access like the rest of the site);
  2. adds the papers the archive does not yet hold. A DOI or arXiv id goes
     through tools/ingest_one.resolve(), the same resolver as the site's
     "+ Add" button, so metadata and abstract come from OpenAlex / Crossref /
     arXiv, never from the email. Blog posts become practitioner items after
     a link check. Everything then gets the normal daily scoring.

Why trusting the email is acceptable here: an inbox address can receive mail
from anyone, so the message must come from one of the two addresses this
pipeline already holds as secrets (GMAIL_ADDRESS, FEED_IMAP_USER) with a DKIM
pass recorded by Gmail. Even past that, the email only NAMES papers: what is
stored is what the scholarly APIs return for those identifiers.

Logs carry counts only, never titles or addresses: the repo and its Actions
logs are public.

  python tools/weekly_digest.py --dry-run      # count what is missing, write nothing
  python tools/weekly_digest.py                # new editions only
  python tools/weekly_digest.py --all          # re-read every edition (backfill)
"""

import argparse
import email
import email.header
import email.utils
import html
import imaplib
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import store                                              # noqa: E402

KV_KEY = "weekly_digest_editions"
SUBJECT = "Macro Quant Digest"
MAX_ITEMS = 80                 # per edition: a real one has ~35
# Gmail's "All Mail" holds every label and the inbox, but not spam or trash.
FOLDERS = ['"[Gmail]/All Mail"', "INBOX"]


def log(m):
    print(m, flush=True)


# ------------------------------------------------------------------ parsing
_SECTIONS = [
    (re.compile(r"^LEAD\b"), "lead"),
    (re.compile(r"^TIER\s*1\b"), "t1"),
    (re.compile(r"^TIER\s*2\b"), "t2"),
    (re.compile(r"^TIER\s*3\b"), "t3"),
    (re.compile(r"^ALSO[\s-]+NOTED\b"), "also"),
]
# Headings after which the lines are not papers: market levels, positioning,
# manager notes, run diagnostics.
_STOP = re.compile(r"^(MARKET STRIP|MANAGER|POSITIONING|PER-SOURCE|SEED-AUTHOR|RUN NOTES|"
                   r"ROLLING ARCHIVE|MACRO QUANT DIGEST|RESEARCH-ONLY|CORROBORAT|CONTRADICT)")
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_CONF = re.compile(r"\[(Certain|Likely|Guessing)", re.I)
SECTION_LABEL = {"lead": "Lead", "t1": "Tier 1", "t2": "Tier 2", "t3": "Tier 3",
                 "also": "Also noted", "card": "Cards"}


def unwrap(url: str) -> str:
    """Gmail rewrites links as google.com/url?q=<real>&source=gmail&..."""
    u = url.rstrip(".,;")
    p = urllib.parse.urlparse(u)
    if p.netloc.endswith("google.com") and p.path == "/url":
        q = urllib.parse.parse_qs(p.query).get("q")
        if q:
            return q[0]
    return u


def ident_of(url: str) -> str:
    """doi:/arxiv: identifier for a paper link, '' for anything else."""
    u = url.strip()
    m = re.search(r"doi\.org/(10\.\d{4,9}/[^\s?#]+)", u, re.I)
    if m:
        return "doi:" + urllib.parse.unquote(m.group(1)).rstrip(".").lower()
    m = re.search(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?", u, re.I)
    if m:
        return "arxiv:" + m.group(1)
    m = re.search(r"nber\.org/papers/(w\d+)", u, re.I)
    if m:
        return "doi:10.3386/" + m.group(1).lower()
    m = re.search(r"ssrn\.com/.*abstract(?:_id)?=(\d+)", u, re.I)
    if m:
        return "doi:10.2139/ssrn." + m.group(1)
    return ""


def _title_from(text: str) -> str:
    t = re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", text)
    t = re.split(r"\s+[—–]\s+|\s+-\s+|\s+\[", t)[0]
    return t.strip(" —–-:").strip()


def parse_text(body: str) -> list[dict]:
    """Papers from the plain-text body, by section."""
    out, sec, lead_title, lead_conf = [], None, "", ""
    for raw in body.splitlines():
        s = raw.strip()
        if not s:
            continue
        head = next((k for rx, k in _SECTIONS if rx.match(s)), None)
        if head:
            sec = head
            if head == "lead":
                # "LEAD - <title> [Likely]": the link is on the next line
                lead_title = _title_from(re.sub(r"^LEAD\s*[—–:-]?\s*", "", s))
                c = _CONF.search(s)
                lead_conf = c.group(1).title() if c else ""
            continue
        if _STOP.match(s):
            sec = None
            continue
        if sec is None:
            continue
        urls = [unwrap(u) for u in _URL.findall(s)]
        urls = [u for u in urls if "claude.ai" not in u]
        if not urls:
            continue
        url = urls[0]
        before = s[:s.find("http")] if "http" in s else s
        title = _title_from(before)
        if sec == "lead" and lead_title:
            title, lead_title = lead_title, ""
        conf = _CONF.search(s)
        conf = conf.group(1).title() if conf else ""
        if sec == "lead" and not conf:
            conf, lead_conf = lead_conf, ""
        out.append({"section": sec, "title": title[:300], "url": url,
                    "id": ident_of(url), "conf": conf})
    return out


def parse_html(doc: str) -> list[dict]:
    """Fallback for an edition whose text body did not parse: the card links."""
    out = []
    for m in re.finditer(r"<h4[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", doc, re.S | re.I):
        url = unwrap(html.unescape(m.group(1)))
        title = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        if "claude.ai" in url:
            continue
        out.append({"section": "card", "title": title[:300], "url": url,
                    "id": ident_of(url), "conf": ""})
    return out


def _parts(msg):
    text, htmls = "", []
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ct = part.get_content_type()
        if part.is_multipart():
            continue
        try:
            payload = (part.get_payload(decode=True) or b"").decode(
                part.get_content_charset() or "utf-8", "replace")
        except Exception:                                   # noqa: BLE001
            continue
        if ct == "text/plain" and not part.get_filename() and not text:
            text = payload
        elif ct == "text/html":
            htmls.append(payload)
    return text, htmls


def edition_of(msg) -> dict | None:
    subject = str(email.header.make_header(email.header.decode_header(msg.get("Subject") or "")))
    if SUBJECT.lower() not in subject.lower():
        return None
    text, htmls = _parts(msg)
    m = (re.search(r"(\d{4}-\d{2}-\d{2})", subject) or re.search(r"Edition\s+(\d{4}-\d{2}-\d{2})", text))
    if m:
        date = m.group(1)
    else:
        d = email.utils.parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else None
        date = d.date().isoformat() if d else ""
    if not date:
        return None
    items = parse_text(text)
    if not items:
        for h in htmls:
            items = parse_html(h)
            if items:
                break
    seen, uniq = set(), []
    for it in items:
        k = it["id"] or it["url"]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)
    w = re.search(r"window\s+([A-Z][a-z]{2}\s*\d{1,2}\s*[–-]\s*(?:[A-Z][a-z]{2}\s*)?\d{1,2})", text)
    headline = re.sub(r"^.*?:\s*", "", subject) if ":" in subject else ""
    return {"date": date, "window": w.group(1) if w else "", "headline": headline[:160],
            "items": uniq[:MAX_ITEMS]}


# ------------------------------------------------------------------ mailbox
def _allowed_senders() -> set[str]:
    return {a.strip().lower() for a in (os.environ.get("GMAIL_ADDRESS", ""),
                                        os.environ.get("FEED_IMAP_USER", "")) if a.strip()}


def trusted(msg, allowed: set[str]) -> str:
    """'' if the message is from you, else the reason it is not."""
    addr = email.utils.parseaddr(msg.get("From") or "")[1].lower()
    if not allowed:
        return "no allowed senders configured"
    if addr not in allowed:
        return "sender not allowed"
    auth = " ".join(msg.get_all("Authentication-Results") or []).lower()
    # Gmail records the result on receipt; a self-sent message within one
    # account may carry none, which is still mail that never left Google.
    if auth and "dkim=pass" not in auth:
        return "no DKIM pass"
    return ""


def fetch_editions() -> tuple[list[dict], dict]:
    user = os.environ.get("FEED_IMAP_USER") or ""
    pw = os.environ.get("FEED_IMAP_PASS") or ""
    host = os.environ.get("FEED_IMAP_HOST") or "imap.gmail.com"
    stats = {"messages": 0, "rejected": {}}
    if not (user and pw):
        log("[weekly] FEED_IMAP_USER/PASS not set; nothing to read")
        return [], stats
    allowed = _allowed_senders()
    editions = {}
    M = imaplib.IMAP4_SSL(host)
    try:
        M.login(user, pw)
        for folder in FOLDERS:
            typ, _ = M.select(folder, readonly=True)      # never alters the mailbox
            if typ != "OK":
                continue
            typ, data = M.search(None, "SUBJECT", f'"{SUBJECT}"')
            nums = data[0].split() if typ == "OK" and data and data[0] else []
            for num in nums:
                typ, raw = M.fetch(num, "(RFC822)")
                if typ != "OK" or not raw or not raw[0]:
                    continue
                msg = email.message_from_bytes(raw[0][1])
                stats["messages"] += 1
                why = trusted(msg, allowed)
                if why:
                    stats["rejected"][why] = stats["rejected"].get(why, 0) + 1
                    continue
                ed = edition_of(msg)
                if not ed or not ed["items"]:
                    stats["rejected"]["no papers parsed"] = stats["rejected"].get("no papers parsed", 0) + 1
                    continue
                # a resend of the same edition replaces the earlier copy
                editions[ed["date"]] = ed
            break                                         # All Mail found: INBOX is inside it
    finally:
        try:
            M.logout()
        except Exception:                                  # noqa: BLE001
            pass
    return [editions[k] for k in sorted(editions)], stats


# ------------------------------------------------------------------ archive
def _norm_url(u: str) -> list[str]:
    u = u.strip()
    base = u.rstrip("/")
    return list({u, base, base + "/", base.replace("https://", "http://"),
                 base.replace("http://", "https://")})


def in_archive(con, it: dict) -> str:
    """uid of the archive row for this item, '' if none."""
    if it["id"]:
        uid = it["id"].lower()
        if con.execute("SELECT 1 FROM items WHERE uid=?", (uid,)).fetchone():
            return uid
    urls = _norm_url(it["url"])
    if it["id"].startswith("arxiv:"):
        aid = it["id"][6:]
        urls += [f"http://arxiv.org/abs/{aid}v1", f"https://arxiv.org/abs/{aid}"]
    row = con.execute(f"SELECT uid FROM items WHERE url IN ({','.join('?' * len(urls))}) LIMIT 1",
                      urls).fetchone()
    return row[0] if row else ""


def _resolver():
    import ingest_one                                     # noqa: PLC0415
    return ingest_one.resolve


def build_record(it: dict, ed_date: str, resolve) -> dict | None:
    if it["id"]:
        rec = resolve(it["id"])
        if not rec or not rec.get("title"):
            return None
        rec.setdefault("section", "1")
    else:
        import sources                                    # noqa: PLC0415
        if len(it["title"]) < 8 or sources._url_state(it["url"]) == "gone":
            return None
        host = urllib.parse.urlparse(it["url"]).netloc.replace("www.", "")
        rec = {"title": it["title"], "authors": "", "abstract": "", "url": it["url"],
               "date": ed_date, "source": f"weekly-digest:{host}"[:80], "section": 4}
    rec["weekly_digest"] = ed_date
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="count only; write nothing")
    ap.add_argument("--all", action="store_true", help="re-read editions already stored")
    ap.add_argument("--max", type=int, default=400, help="most papers to resolve in one run")
    args = ap.parse_args()

    editions, stats = fetch_editions()
    log(f"[weekly] {stats['messages']} digest emails, {len(editions)} editions parsed"
        + (f"; rejected: {stats['rejected']}" if stats["rejected"] else ""))
    if not editions:
        return

    con = store.connect()
    stored = json.loads(store.kv_get(con, KV_KEY, "{}") or "{}")
    todo = editions if args.all else [e for e in editions if e["date"] not in stored]
    log(f"[weekly] {len(stored)} editions already stored; {len(todo)} to process")

    missing, n_items, n_have = [], 0, 0
    for ed in todo:
        for it in ed["items"]:
            n_items += 1
            uid = in_archive(con, it)
            if uid:
                n_have += 1
            else:
                missing.append((ed["date"], it))
    kinds = {}
    for _, it in missing:
        k = it["id"].split(":")[0] if it["id"] else "link"
        if it["id"].startswith("doi:10.3386/"):
            k = "nber"
        elif it["id"].startswith("doi:10.2139/"):
            k = "ssrn"
        kinds[k] = kinds.get(k, 0) + 1
    log(f"[weekly] {n_items} papers listed: {n_have} already in the archive, "
        f"{len(missing)} missing {kinds}")
    for ed in todo:
        have = sum(1 for it in ed["items"] if in_archive(con, it))
        log(f"[weekly]   {ed['date']}: {len(ed['items'])} listed, {have} in archive")

    if args.dry_run:
        log("[weekly] dry run: nothing written")
        return

    resolve = _resolver()
    built, failed = [], 0
    for i, (d, it) in enumerate(missing[:args.max]):
        try:
            rec = build_record(it, d, resolve)
        except Exception as e:                             # noqa: BLE001
            rec = None
            log(f"[weekly] resolve error: {type(e).__name__}")
        if rec:
            built.append(rec)
        else:
            failed += 1
        if i + 1 < len(missing):
            time.sleep(0.9)                                # OpenAlex / arXiv politeness
    fresh = store.filter_new(con, built)
    store.save(con, fresh)

    # store editions with each item's archive uid, so the tab can link to it
    for ed in todo:
        for it in ed["items"]:
            it["uid"] = in_archive(con, it)
        stored[ed["date"]] = ed
    store.kv_set(con, KV_KEY, json.dumps(stored))
    con.commit()
    log(f"[weekly] added {len(fresh)} papers"
        + (f", {failed} could not be resolved" if failed else "")
        + (f", {len(missing) - args.max} left for the next run" if len(missing) > args.max else "")
        + f"; {len(stored)} editions stored")


if __name__ == "__main__":
    main()
