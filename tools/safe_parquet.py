#!/usr/bin/env python3
"""Append-only sharded parquet writes. Nothing existing is ever rewritten.

WHY THIS EXISTS. `grobid_stage.append_passages` reads the WHOLE parquet, adds
the new rows, and rewrites the whole file -- every flush. Over an 8,800-paper
ingest at 25 papers per flush that is ~350 complete rewrites of an 84 MB file,
and during each one the entire corpus is a partial file on disk.

That window is not theoretical. 8,697 papers and ~215,000 passages were lost
when a stray `rm` removed the `.part` mid-write: the subsequent `tmp.replace()`
left a file with valid PAR1 magic at both ends and a destroyed thrift footer.
Unreadable, unrecoverable, twelve hours of GROBID gone -- from ONE bad moment
touching ONE temp file.

THE FIX IS TO STOP REWRITING. Each flush writes a NEW shard:

    export/catalog/recovered_passages/part-00001-<pid>.parquet

Existing shards are opened read-only, ever. The worst a crash, a stray delete
or a power cut can now cost is the single shard being written -- typically 25
papers, re-extractable from PDFs that are still on disk.

Three further guards, each cheap:

  * WRITE THEN RENAME, with the temp carrying the writer's pid, so two writers
    cannot collide on one temp name (the exact collision that caused the loss).
  * READ BACK EVERY SHARD before the state file records those papers as done.
    A shard that cannot be re-opened is deleted and the papers stay pending --
    better to redo 25 papers than to trust a file nobody has verified.
  * A LOCK FILE holding the pid, so a second ingest refuses to start rather
    than interleaving with the first.

pyarrow reads a directory of parquets as one table, so `pq.read_table(dir)`
returns the whole corpus and no merge step is required for querying. Use
`merge()` only to produce a single file for export.
"""
import json
import os
import pathlib
import time

import pyarrow as pa
import pyarrow.parquet as pq

COLS = ("uid", "title", "section", "seq", "text", "extractor", "has_formula",
        "source")


class Locked(Exception):
    """Another writer holds this dataset."""


def _table(rows):
    cols = {}
    for k in COLS:
        if k == "seq":
            cols[k] = [int(r.get(k) or 0) for r in rows]
        elif k == "has_formula":
            cols[k] = [bool(r.get(k)) for r in rows]
        else:
            cols[k] = [str(r.get(k) or "") for r in rows]
    return pa.table(cols)


def lock(d):
    """Refuse to start if another writer is alive. Returns the lock path."""
    d = pathlib.Path(d)
    d.mkdir(parents=True, exist_ok=True)
    p = d / ".writer.lock"
    if p.exists():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
        except Exception:                                      # noqa: BLE001
            old = {}
        pid = old.get("pid")
        if pid and _alive(pid):
            raise Locked("pid {} is writing {} (since {})"
                         .format(pid, d, old.get("started")))
        # stale lock from a dead process -- safe to take over
    p.write_text(json.dumps({"pid": os.getpid(),
                             "started": time.strftime("%Y-%m-%d %H:%M:%S")}),
                 encoding="utf-8")
    return p


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False
    except Exception:                                          # noqa: BLE001
        return False


def unlock(p):
    try:
        pathlib.Path(p).unlink()
    except OSError:
        pass


def write_shard(rows, d):
    """Write one shard and PROVE it reads back. Returns (path, n_rows).

    Raises if the shard cannot be re-opened, having already removed it -- the
    caller must then leave those papers pending rather than record them done.
    """
    d = pathlib.Path(d)
    d.mkdir(parents=True, exist_ok=True)
    n = 1 + max([int(p.name.split("-")[1]) for p in d.glob("part-*.parquet")]
                or [0])
    final = d / "part-{:05d}-{}.parquet".format(n, os.getpid())
    tmp = d / ".tmp-{}-{}.parquet".format(os.getpid(), n)
    pq.write_table(_table(rows), tmp, compression="zstd", compression_level=9)
    tmp.replace(final)
    try:
        back = pq.read_table(final, columns=["uid"]).num_rows
    except Exception as e:                                     # noqa: BLE001
        final.unlink(missing_ok=True)
        raise RuntimeError("shard failed verification: {}".format(e))
    if back != len(rows):
        final.unlink(missing_ok=True)
        raise RuntimeError("shard row count {} != {}".format(back, len(rows)))
    return final, back


def read(d, columns=None):
    """The whole dataset. Skips (and names) any shard that will not open."""
    d = pathlib.Path(d)
    good, bad = [], []
    for p in sorted(d.glob("part-*.parquet")):
        try:
            good.append(pq.read_table(p, columns=columns))
        except Exception:                                      # noqa: BLE001
            bad.append(p)
    if bad:
        print("  WARNING: {} unreadable shard(s): {}"
              .format(len(bad), ", ".join(p.name for p in bad)))
    if not good:
        return None
    return pa.concat_tables(good, promote_options="default")


def merge(d, out):
    """Collapse the shards into one file, for export. Never needed to query."""
    t = read(d)
    if t is None:
        return 0
    out = pathlib.Path(out)
    tmp = out.with_suffix(".tmp-{}".format(os.getpid()))
    pq.write_table(t, tmp, compression="zstd", compression_level=19)
    tmp.replace(out)
    return t.num_rows


if __name__ == "__main__":
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else "export/catalog/recovered_passages"
    t = read(d)
    if t is None:
        print("no shards in {}".format(d))
    else:
        print("{}: {:,} rows across {} shards".format(
            d, t.num_rows, len(list(pathlib.Path(d).glob("part-*.parquet")))))
