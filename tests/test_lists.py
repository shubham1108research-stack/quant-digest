"""The portal lists in R2: a deploy must never put back an older list.
Run: python tests/test_lists.py"""
import io
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
import dbsync                                           # noqa: E402

CFG = {"R2_BUCKET": "b"}


class Fake:
    def __init__(self):
        self.o, self.fail = {}, False

    def get_object(self, Bucket, Key):
        if self.fail:
            raise RuntimeError("503")
        if Key not in self.o:
            raise RuntimeError("NoSuchKey")
        return {"Body": io.BytesIO(self.o[Key])}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.o[Key] = Body

    def copy_object(self, Bucket, Key, CopySource):
        self.o[Key] = self.o[CopySource["Key"]]


def job(cli, git, change=None):
    """One workflow run on a fresh checkout. Returns (pull rc, site, push fn)."""
    d = tempfile.mkdtemp()
    os.chdir(d)
    os.mkdir("docs")
    for n in dbsync.LISTS:
        pathlib.Path("docs", n).write_text(json.dumps(git))
    rc = dbsync.listpull(cli=cli, cfg=CFG)
    p = pathlib.Path("docs/monthly.json")
    if change is not None:
        p.write_text(json.dumps(change))

    def push():
        os.chdir(d)
        return dbsync.listpush(cli=cli, cfg=CFG)
    return rc, json.loads(p.read_text()), push


GIT = {"2026-07": [1], "2026-08": [1]}
NEW = {**GIT, "2026-12": [1, 2]}
K = "lists/monthly.json"
c = Fake()
# empty bucket: seeds from git, with the change
_, _, push = job(c, GIT, NEW)
assert push() == 0 and json.loads(c.o[K]) == NEW and "lists/nber.json" in c.o
# a later deploy from the same stale git ships the new list, and uploads nothing
before = dict(c.o)
for _ in range(2):
    rc, site, push = job(c, GIT)
    assert rc == 0 and site == NEW and push() == 0 and c.o == before
# a deploy that overlaps a digest does not undo it
_, _, deploy_push = job(c, GIT)
NEWER = {**NEW, "2027-01": [1]}
_, _, digest_push = job(c, GIT, NEWER)
assert digest_push() == 0 and deploy_push() == 0
assert json.loads(c.o[K]) == NEWER and json.loads(c.o[K + ".prev"]) == NEW
# two writers: the second, based on an older copy, is refused
_, _, a = job(c, GIT, {**NEWER, "2027-02": [1]})
_, _, b = job(c, GIT, {**NEWER, "2027-03": [1]})
assert a() == 0 and b() == 1 and "2027-02" in json.loads(c.o[K])
# losing a month, or an empty list, is refused
live = c.o[K]
for bad in (GIT, {}, []):
    _, _, push = job(c, GIT, bad)
    assert push() == 1 and c.o[K] == live
# R2 down: the deploy stops instead of shipping git's copy
c.fail = True
assert job(c, GIT)[0] == 1
print("lists: ok")
