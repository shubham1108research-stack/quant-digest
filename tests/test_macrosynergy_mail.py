"""The Macrosynergy mail collector: python tests/test_macrosynergy_mail.py"""
import json
import pathlib
import sqlite3
import sys
from email.message import EmailMessage

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import sources   # noqa: E402

CLICK = "https://clicks.quant.macrosynergy.com/tk/"
NOTE = "https://macrosynergy.com/research/"
HOPS = {CLICK + "new": "/tk/2", CLICK + "2": NOTE + "new-note/?utm=1", CLICK + "held": NOTE + "held-note/",
        CLICK + "full": NOTE + "full-note/", CLICK + "evil": "https://evil.example/research/x/"}
asked = []


class Reply:
    def __init__(self, url):
        asked.append(url)
        self.headers = {"Location": HOPS[url]} if url in HOPS else {}

    def close(self):
        pass


def mail(mid, subject, link, button="Full research note and Python code"):
    m = EmailMessage()
    m["Message-Id"], m["Subject"], m["From"] = mid, subject, "Ralph <r@quant.macrosynergy.com>"
    m["Date"] = "Sun, 13 Dec 2026 10:00:00 +0000"
    m.set_content("plain")
    m.add_alternative(f"<style>x{{}}</style><p>Summary of {mid}.</p><a href='{link}'><b>{button}</b></a>"
                      f"<p>After</p><a href='{CLICK}unsub'>Unsubscribe</a>", subtype="html")
    return m.as_bytes()


class Box:
    mails = [mail("<1>", "Held title, spelled differently", CLICK + "held"),
             mail("<2>", "New on JPMaQS: data", CLICK + "data", "Documentation"),
             mail("<3>", "New note", CLICK + "new"),
             mail("<4>", "New note - correct link", CLICK + "new"),
             mail("<5>", "Evil", CLICK + "evil"),
             mail("<6>", "Full", CLICK + "full")]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"']

    def select(self, box, readonly=False):
        assert readonly and box == '"[Gmail]/All Mail"'
        return "OK", [b""]

    def search(self, *a):
        assert a[-1] == '"from:quant.macrosynergy.com"'
        return "OK", [b"1 2 3 4 5 6"]

    def fetch(self, num, what):
        assert "PEEK" in what
        return "OK", [(b"", self.mails[int(num) - 1])]


sources.requests.get = lambda url, **k: Reply(url)
con = sqlite3.connect(":memory:")
con.execute("CREATE TABLE items (uid TEXT, url TEXT, meta TEXT)")
con.execute("CREATE TABLE embeddings (uid TEXT)")
con.executemany("INSERT INTO items VALUES (?,?,?)", [
    ("h", "https://www.macrosynergy.com/research/held-note/", json.dumps({"title": "Held", "rank_score": 7})),
    ("f", NOTE + "full-note/", json.dumps({"title": "Full", "abstract": "already here"}))])
con.executemany("INSERT INTO embeddings VALUES (?)", [("h",), ("f",)])

seen = set()
out, done = sources._macrosynergy_mail(Box(), seen, print, con)
assert [(x["title"], x["url"]) for x in out] == [("New note", NOTE + "new-note/")], out
assert out[0]["abstract"] == "Summary of <4>." and out[0]["section"] == 4, out
assert set(done) == {"<1>", "<2>", "<3>", "<4>", "<6>"}                    # <5> is retried, never added
meta = {u: json.loads(m) for u, m in con.execute("SELECT uid, meta FROM items")}
assert meta["h"]["abstract"] == "Summary of <1>." and meta["h"]["rank_score"] == 7 and meta["h"]["title"] == "Held"
assert meta["f"] == {"title": "Full", "abstract": "already here"}
assert con.execute("SELECT uid FROM embeddings").fetchall() == [("f",)]
assert not any("unsub" in u or "evil.example" in u or u.startswith(NOTE) for u in asked), asked
assert sources._macrosynergy_mail(Box(), set(done), print, con)[0] == []
print("macrosynergy mail: ok")
