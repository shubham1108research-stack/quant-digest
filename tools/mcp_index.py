#!/usr/bin/env python3
"""A compact copy of the archive for the /mcp connector.

WHY NOT archive.json. The browser parses archive.json (~20 MB, ~30 fields per
paper) once per visit, which is fine for a page. The /mcp Function runs in a
Cloudflare isolate with a 128 MB memory ceiling, and a parsed 20 MB JSON
document costs several times its size in objects. So this writes only what the
connector's tools return, aligned ROW FOR ROW with vec.json so the Function
never has to build a uid -> metadata join over two files:

    docs/connector/meta.json    {"build", "n", "fields", "rows": [[...], ...]}
    docs/connector/sum/N.json   {"build", "rows": {"<row>": "<summary>"}}  (SUM_SHARD rows each)
    docs/connector/queue.json   {"build", "n", "rows": {"<uid>": {...metadata, "abstract"}}}

WHY docs/connector AND NOT docs/mcp. Cloudflare Access has a bypass for /mcp
so claude.ai can reach the OAuth-protected endpoint, and that bypass also
matches every path UNDER /mcp/: files deployed there were readable by anyone.
The Function reads these files through env.ASSETS, an internal fetch that never
meets Access, so they belong behind the login like the rest of the site.

queue.json is the daily scoring queue (tools/claude_queue.py pending) with
ABSTRACTS. They are not in archive.json, because an unscored paper is not
published yet; get_paper falls back to this file so the Claude routine can read
a queued paper's abstract through the connector. Abstracts are never committed
(the repo is public; docs/connector/ is gitignored) and are served only to an
OAuth-authenticated connector call.

Summaries are sharded because a search returns at most 25 papers, and reading
25 summaries should not cost loading 22,000.

The build stamp is vec.json's own, so a skewed pair is detectable the same way
abs/N.json skew is (see tools/embed.py, BUILD STAMP).

    python tools/mcp_index.py          # after portal.build and tools/embed.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import archive_files   # noqa: E402
DOCS = ROOT / "docs"
OUT = DOCS / "connector"
SUM_SHARD = 512
QUEUE_MAX = 2000          # claude_queue.MAX_RECORDS: no routine reads further
FIELDS = ["uid", "title", "authors", "date", "source", "url", "score",
          "relevance_category", "topic", "sleeves", "unverified"]


def _list(v):
    """sleeves arrive as a list or as its JSON text, depending on the writer."""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = [v] if v else []
    return [str(s) for s in v] if isinstance(v, list) else []


def _authors(v):
    if isinstance(v, str):
        return v[:200]
    return ", ".join(map(str, v or []))[:200]


def write_queue(build, out=None):
    """docs/connector/queue.json from state.db. Best-effort: with no state.db the
    connector simply has no queued papers to describe, which it reports."""
    import claude_queue
    out = out or OUT
    rows = {}
    try:
        import store
        con = store.connect()
        try:
            pend = claude_queue.pending(con)
        finally:
            con.close()
    except Exception as e:                                  # noqa: BLE001
        print(f"[mcp_index] queue.json: no queue ({type(e).__name__}: {e})", flush=True)
        pend = []
    for fs, uid, title, m in pend[:QUEUE_MAX]:
        rows[uid] = {
            "title": title[:400], "authors": _authors(m.get("authors")),
            "date": str(m.get("date") or "")[:10], "first_seen": fs[:10],
            "source": (m.get("source") or "")[:60], "url": m.get("url") or "",
            "doi": m.get("doi") or "",
            "abstract": (m.get("abstract") or "").strip()[:claude_queue.ABSTRACT_MAX],
            "read_code": claude_queue.read_code(uid, m.get("abstract")),
        }
    (out / "queue.json").write_text(json.dumps(
        {"build": build, "n": len(rows), "outstanding": len(pend), "rows": rows},
        separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    with_abs = sum(1 for r in rows.values() if r["abstract"])
    print(f"[mcp_index] queue.json: {len(rows)} queued papers, {with_abs} with an abstract",
          flush=True)
    return len(rows)


def main():
    vec_path, arch_path = DOCS / "vec.json", DOCS / "archive.json"
    for p in (vec_path, arch_path):
        if not p.exists():
            print(f"[mcp_index] {p.name} is missing; run portal.build and "
                  "tools/embed.py first", flush=True)
            sys.exit(1)
    vec = json.loads(vec_path.read_text(encoding="utf-8"))
    uids = vec.get("uids") or []
    build = vec.get("build") or ""
    by_uid = {x.get("uid"): x for x in archive_files.read(DOCS)
              if x.get("uid")}

    out = OUT
    sumdir = out / "sum"
    sumdir.mkdir(parents=True, exist_ok=True)
    for old in sumdir.glob("*.json"):
        old.unlink()

    rows, missing = [], 0
    shard = {}
    for i, uid in enumerate(uids):
        x = by_uid.get(uid)
        if x is None:
            # A vector with no archive record cannot be described. Keep the row
            # so row indices still line up with vec.bin; the Function skips it.
            missing += 1
            rows.append([uid, "", "", "", "", "", None, "", "", [], True])
        else:
            rows.append([
                uid,
                (x.get("title") or "")[:300],
                (x.get("authors") or "")[:160],
                (x.get("date") or x.get("seen") or "")[:10],
                (x.get("source") or "")[:60],
                x.get("url") or "",
                x.get("score"),
                x.get("relevance_category") or "",
                x.get("topic") or "",
                _list(x.get("sleeves")),
                bool(x.get("unverified")),
            ])
            s = (x.get("summary") or "").strip()
            if s:
                shard[str(i)] = s[:600]
        if (i + 1) % SUM_SHARD == 0 or i == len(uids) - 1:
            (sumdir / f"{i // SUM_SHARD}.json").write_text(
                json.dumps({"build": build, "rows": shard}, separators=(",", ":")),
                encoding="utf-8")
            shard = {}

    (out / "meta.json").write_text(json.dumps(
        {"build": build, "n": len(rows), "sum_shard": SUM_SHARD,
         "fields": FIELDS, "rows": rows}, separators=(",", ":"), default=str),
        encoding="utf-8")
    size = (out / "meta.json").stat().st_size / 1e6
    print(f"[mcp_index] {len(rows)} rows ({missing} without an archive record), "
          f"meta.json {size:.1f} MB, {len(list(sumdir.glob('*.json')))} summary shards",
          flush=True)
    write_queue(build, out)


if __name__ == "__main__":
    main()
