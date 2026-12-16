"""docs/archive.json, split so no file nears the Cloudflare Pages limit.

Pages refuses any file over 25 MiB, and a refused file fails the whole deploy.
The archive was one 20 MB file growing every day. Now:

    archive.json             {"n": 26249, "parts": ["archive-<hash>-0.json", ...]}
    archive-<hash>-<i>.json  the papers, in order, at most PART_BYTES each

Parts are added as it grows. The hash is of the content, so a page that reads
the index just before a deploy and the parts just after gets a missing file and
an error, never half of one build and half of another.
"""

import hashlib
import json
import pathlib

PART_BYTES = 12_000_000


def write(docs, rows) -> list[str]:
    docs = pathlib.Path(docs)
    parts, cur, size = [], [], 2
    h = hashlib.sha256()
    for r in rows:
        # nulls and padding were a sixth of the file; the page reads a missing
        # field and a null one the same way
        b = json.dumps({k: v for k, v in r.items() if v is not None},
                       separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
        if cur and size + len(b) + 1 > PART_BYTES:
            parts.append(cur)
            cur, size = [], 2
        cur.append(b)
        size += len(b) + 1
        h.update(b)
    parts.append(cur)
    names = [f"archive-{h.hexdigest()[:12]}-{i}.json" for i in range(len(parts))]
    for name, p in zip(names, parts):
        (docs / name).write_bytes(b"[" + b",".join(p) + b"]")
    (docs / "archive.json").write_text(json.dumps({"n": len(rows), "parts": names}),
                                       encoding="utf-8")
    for old in docs.glob("archive-*-*.json"):
        if old.name not in names:
            old.unlink()
    return names


def read(docs) -> list[dict]:
    """Every paper, whichever shape is on disk (the copy in git is one array)."""
    docs = pathlib.Path(docs)
    top = json.loads((docs / "archive.json").read_text(encoding="utf-8"))
    if isinstance(top, list):
        return top
    rows = [r for p in top["parts"]
            for r in json.loads((docs / p).read_text(encoding="utf-8"))]
    if len(rows) != top["n"]:
        raise ValueError(f"archive parts hold {len(rows)} papers, expected {top['n']}")
    return rows
