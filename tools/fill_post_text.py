#!/usr/bin/env python3
"""Give unscored title-only posts their own text, read from their own page.

A live, unscored paper with no usable abstract and no DOI or arXiv id
(claude_queue.scorable is False) is held out of the scoring queue: nearly all
are practitioner posts (Man Group, AQR, Research Affiliates ...). This opens
each post's page in a headless browser and stores the page's own summary --
og:description, or its opening paragraphs -- as the abstract, through the same
extractor the daily firm scrape uses (firms._enrich). The post then joins the
scoring queue by itself.

  - robots.txt is honoured; one page at a time with a pause between.
  - A legal interstitial, a fragment or a page that is not about the post
    (store.is_junk_abstract) is not stored.
  - The embedding is dropped so the next Semantic Index run rebuilds it.
  - Logs counts only: Actions logs on this public repository are public.

    python tools/fill_post_text.py [--dry-run] [--limit N] [--delay 1.0]
"""

import argparse
import collections
import json
import pathlib
import re
import sys
import time
import urllib.robotparser
from urllib.parse import urlsplit

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import firms                                            # noqa: E402
import store                                            # noqa: E402
from claude_queue import scorable                       # noqa: E402

MIN_WORDS = 20      # below this it is a teaser, not a summary
PDF_MAX_BYTES = 25_000_000
_PDF = re.compile(r"\.pdf($|\?)", re.I)
_ABS_END = re.compile(r"\b(?:keywords?|key words|jel(?: classification)?(?: codes?)?|"
                      r"1\.?\s+introduction|i\.\s+introduction|introduction)\s*[:.\n]", re.I)


def pdf_summary(text: str) -> str:
    """The abstract from a PDF's first pages, else its first real paragraph.

    pdftotext keeps line breaks; a blank line separates paragraphs."""
    text = (text or "").replace("\f", "\n\n")
    m = re.search(r"(?im)^\s*abstract\s*[:.\-\u2014]?\s*(?:\n|$)|\babstract\s*[:.\u2014]\s*", text)
    if m:
        body = text[m.end():]
        e = _ABS_END.search(body)
        body = body[:e.start()] if e else body
        out = re.sub(r"\s+", " ", body).strip()
        if len(out.split()) >= MIN_WORDS:
            return out[:1500]
    for para in re.split(r"\n\s*\n", text):
        para = re.sub(r"\s+", " ", para).strip()
        if len(para.split()) >= 40 and not firms._is_boilerplate(para):
            return para[:1500]
    return ""


def read_pdf(url: str) -> str:
    """First two pages of a PDF as text, through poppler's pdftotext."""
    import subprocess
    import tempfile
    import requests
    r = requests.get(url, headers={"User-Agent": firms._UA}, timeout=60, stream=True)
    if r.status_code != 200:
        return ""
    data = b""
    for chunk in r.iter_content(1 << 16):
        data += chunk
        if len(data) > PDF_MAX_BYTES:
            return ""
    if not data.startswith(b"%PDF"):
        return ""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        out = subprocess.run(["pdftotext", "-f", "1", "-l", "2", "-enc", "UTF-8", f.name, "-"],
                             capture_output=True, timeout=60)
    return out.stdout.decode("utf-8", "replace")


def candidates(con) -> list:
    out = []
    for uid, title, meta in con.execute("SELECT uid, title, meta FROM items").fetchall():
        try:
            m = json.loads(meta or "{}")
        except ValueError:
            continue
        if m.get("retired") or m.get("rank_score") is not None:
            continue
        if scorable(uid, title, m, store):
            continue
        url = str(m.get("url") or "")
        if not url.startswith("http"):
            continue
        out.append((uid, title or "", m))
    return out


def _source(m) -> str:
    s = str(m.get("source") or "?")
    return s if len(s) <= 40 else s[:40]


def usable(text: str, title: str) -> str:
    """'' if the text is fit to store, else why not."""
    if not text:
        return "no text on page"
    if firms._is_boilerplate(text):
        return "legal notice instead of text"
    if len(text.split()) < MIN_WORDS:
        return "too short"
    if store.is_junk_abstract(text, title):
        return "not about the post"
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--pdf-only", action="store_true",
                    help="only the posts whose link is a PDF")
    a = ap.parse_args()

    con = store.connect()
    todo = candidates(con)
    if a.pdf_only:
        todo = [t for t in todo if _PDF.search(t[2]["url"])]
    if a.limit:
        todo = todo[:a.limit]
    has_emb = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='embeddings'").fetchone()
    print(f"[posts] {len(todo)} unscored posts with no text", flush=True)

    n = collections.Counter()
    per_src = collections.defaultdict(collections.Counter)
    robots = {}

    def allowed(url):
        host = "{0.scheme}://{0.netloc}".format(urlsplit(url))
        if host not in robots:
            rp = urllib.robotparser.RobotFileParser(host + "/robots.txt")
            try:
                rp.read()
            except Exception:                           # noqa: BLE001
                rp = None                               # unreadable: allowed
            robots[host] = rp
        rp = robots[host]
        return rp is None or rp.can_fetch(firms._UA, url)

    from playwright.sync_api import sync_playwright
    quiet = lambda msg: None                            # firms logs urls; we log counts
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for i, (uid, title, m) in enumerate(todo):
            url = m["url"]
            src = _source(m)
            is_pdf = bool(_PDF.search(url))
            if not allowed(url):
                why = "robots.txt disallows"
            else:
                it = {"url": url}
                if is_pdf:
                    try:
                        text = pdf_summary(read_pdf(url))
                    except Exception:                   # noqa: BLE001
                        text = ""
                else:
                    firms._enrich(browser, it, quiet)
                    text = (it.get("abstract") or "").strip()
                why = usable(text, title)
                time.sleep(a.delay)
                if not why:
                    why = "filled"
                    if not a.dry_run:
                        m["abstract"] = text
                        m["abstract_from"] = "pdf" if is_pdf else "page"
                        if not m.get("date") and it.get("date"):
                            m["date"] = it["date"]
                        if not m.get("authors") and it.get("authors"):
                            m["authors"] = it["authors"]
                        con.execute("UPDATE items SET meta=? WHERE uid=?",
                                    (json.dumps(m, default=str), uid))
                        if has_emb:
                            con.execute("DELETE FROM embeddings WHERE uid=?", (uid,))
            if is_pdf:
                why = "pdf: " + why
            n[why] += 1
            per_src[src][why] += 1
            if (i + 1) % 100 == 0:
                print(f"[posts] {i + 1}/{len(todo)} read, {n['filled'] + n['pdf: filled']} filled", flush=True)
                if not a.dry_run:
                    con.commit()
        browser.close()
    if not a.dry_run:
        con.commit()
    con.close()

    for k, v in n.most_common():
        print(f"[posts]   {k}: {v}", flush=True)
    for src, c in sorted(per_src.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"[posts]   {src}: {sum(c.values())} posts, {c['filled'] + c['pdf: filled']} filled", flush=True)
    print("[posts] dry run: nothing saved" if a.dry_run
          else f"[posts] saved: {n['filled'] + n['pdf: filled']} posts given text", flush=True)


if __name__ == "__main__":
    main()
