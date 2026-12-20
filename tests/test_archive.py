"""Tests for the message archive. Stdlib only: python3 tests/test_archive.py.
Uses a made-up chat.db, a fake Beeper API, a fake summarizer and a fake age command. Never real messages or keys."""
import base64
import datetime as dt
import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = tempfile.TemporaryDirectory()
T = Path(TMP.name)
WS = T / "ws"
WS.mkdir()
(WS / "config.json").write_text(json.dumps({"contact_overrides": {"+15555550101": "Sam Rivera"}, "my_handles": ["+15555550100"]}))
os.environ.update({"THESEUS_HOME": str(WS), "IMSG_CHAT_DB": str(T / "chat.db"), "IMSG_AB_DIR": str(T / "none"),
                   "THESEUS_ARCHIVE": str(WS / "archive"), "ME_HOME": str(T / ".me")})
sys.path.insert(0, str(ROOT / "engine/tools"))
sys.dont_write_bytecode = True
import me  # noqa: E402
import archive  # noqa: E402

APPLE = 978307200


def apple_ns(d: dt.datetime) -> int:
    return int((d.timestamp() - APPLE) * 1e9)


def make_chat_db(path: Path, messages):
    con = sqlite3.connect(str(path))
    con.executescript("""
    CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
    CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT, display_name TEXT, style INTEGER, service_name TEXT);
    CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
    CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
    CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB, is_from_me INTEGER, date INTEGER,
      is_read INTEGER, handle_id INTEGER, associated_message_type INTEGER, associated_message_guid TEXT, item_type INTEGER,
      cache_has_attachments INTEGER, service TEXT, date_edited INTEGER, date_retracted INTEGER, destination_caller_id TEXT, account TEXT);
    CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, transfer_name TEXT, filename TEXT, mime_type TEXT);
    CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
    INSERT INTO handle VALUES (1, '+15555550101'), (2, '+15555550102');
    INSERT INTO chat VALUES (1, '+15555550101', NULL, 45, 'iMessage'), (2, 'chat123', 'Book Club', 43, 'iMessage');
    INSERT INTO chat_handle_join VALUES (1, 1), (2, 1), (2, 2);
    """)
    for i, (chat, from_me, handle, when, text) in enumerate(messages, 1):
        con.execute("INSERT INTO message VALUES (?, ?, ?, NULL, ?, ?, 1, ?, 0, NULL, 0, 0, 'iMessage', 0, 0, NULL, NULL)",
                    (i, f"guid-{i}", text, int(from_me), apple_ns(when), 0 if from_me else handle))
        con.execute("INSERT INTO chat_message_join VALUES (?, ?)", (chat, i))
    con.commit()
    con.close()


D1 = dt.datetime(2026, 3, 2, 9, 0).astimezone()
D2 = dt.datetime(2026, 3, 3, 18, 30).astimezone()
MESSAGES = [(1, False, 1, D1, "are we still on for the hike saturday"),
            (1, True, 0, D1 + dt.timedelta(minutes=5), "yes, trailhead at 8"),
            (2, False, 2, D2, "next book is the lighthouse one"),
            (2, True, 0, D2 + dt.timedelta(minutes=1), "love it")]

FAKE_SUMMARIZER = T / "fake_summarizer.py"
FAKE_SUMMARIZER.write_text("""import json, re, sys
text = sys.stdin.read()
ids = [int(x) for x in re.findall(r"^\\[(\\d+)\\]", text, re.M)]
label = "book picks" if "book" in text else "weekend plans"
print("Here you go:\\n" + json.dumps([{"topic": label, "summary": "They talked it over.", "ids": ids}]))
""")
os.environ["THESEUS_SUMMARIZER"] = f"{sys.executable} {FAKE_SUMMARIZER}"

FAKE_AGE = T / "age"
FAKE_AGE.write_text(f"""#!{sys.executable}
import base64, sys
a = sys.argv[1:]
out = a[a.index("-o") + 1] if "-o" in a else None
if "--encrypt" in a:
    assert a.count("-r") == 3, "three recipients"
    open(out, "wb").write(b"AGE-FAKE\\n" + base64.b64encode(sys.stdin.buffer.read()))
else:
    ident = sys.stdin.read().strip()
    assert ident.startswith("AGE-SECRET-KEY-"), "identity on stdin"
    data = open(a[-1], "rb").read()
    sys.stdout.buffer.write(base64.b64decode(data.split(b"\\n", 1)[1]))
""")
FAKE_AGE.chmod(0o700)
os.environ["THESEUS_AGE"] = str(FAKE_AGE)


class FakeBeeper:
    def __init__(self):
        self.calls = []

    def get(self, path, **params):
        self.calls.append(path)
        if path == "/v1/accounts":
            return [{"accountID": "instagramgo", "network": "Instagram", "user": {"id": "me"}},
                    {"accountID": "facebookgo.1", "network": "Facebook", "user": {"id": "me"}},
                    {"accountID": "telegram", "network": "Telegram", "user": {"id": "me"}}]
        if path == "/v1/chats/search":
            if params["accountIDs"] == ["facebookgo.1"]:
                self.facebook = True
                return {"items": [], "hasMore": False}
            assert params["accountIDs"] == ["instagramgo"]
            return {"items": [{"id": "!ig1:beeper.local", "type": "single", "title": "Sam Rivera", "lastActivity": "2026-03-04T10:00:00Z",
                               "participants": {"items": [{"id": "@me", "isSelf": True}, {"id": "@sam", "username": "samr"}]}}],
                    "hasMore": False}
        if path.startswith("/v1/chats/"):
            return {"items": [{"id": "ig-m2", "timestamp": "2026-03-04T10:00:00Z", "isSender": True, "text": "see you saturday", "type": "TEXT"},
                              {"id": "ig-m1", "timestamp": "2026-03-04T09:00:00Z", "isSender": False, "senderID": "@sam", "senderName": "Sam",
                               "text": "saw the hike photos", "type": "TEXT", "attachments": [{"fileName": "trail.jpg", "type": "img"}]}],
                    "hasMore": False}
        raise AssertionError(path)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        make_chat_db(T / "chat.db", MESSAGES)
        me.init(T / ".me")
        cls.con = archive.connect()

    def test_1_sync_imessage_and_permissions(self):
        self.assertEqual(archive.sync_imessage(self.con), 4)
        self.assertEqual(stat.S_IMODE((WS / "archive").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((WS / "archive/archive.db").stat().st_mode), 0o600)
        self.assertEqual(archive.sync_imessage(self.con), 0, "a second sync adds nothing")
        conv = self.con.execute("SELECT * FROM conversations WHERE is_group = 0").fetchone()
        self.assertEqual(conv["title"], "Sam Rivera")
        h = self.con.execute("SELECT * FROM handles WHERE handle = '5555550101'").fetchone()
        self.assertEqual(h["person_id"], conv["person_id"])

    def test_2_beeper_only_the_chosen_networks(self):
        api = FakeBeeper()
        self.assertEqual(archive.sync_beeper(self.con, archive.config(), api), 2)
        self.assertFalse(any("telegram" in c for c in api.calls))
        self.assertTrue(getattr(api, "facebook", False), "Messenger is the Facebook network in Beeper")
        self.assertEqual(archive.network_source("Facebook"), "messenger")
        rows = self.con.execute("SELECT DISTINCT source, account FROM messages ORDER BY source").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("imessage", "this-mac"), ("instagram", "instagramgo")])
        sam = self.con.execute("SELECT count(DISTINCT c.id) n FROM conversations c JOIN people p ON p.id = c.person_id WHERE p.slug = 'sam-rivera'").fetchone()
        self.assertEqual(sam["n"], 2, "one person across two sources")
        self.assertEqual(archive.sync_beeper(self.con, archive.config(), FakeBeeper()), 0, "nothing new since lastActivity")
        with self.assertRaises(archive.ArchiveError):
            archive.Beeper({"beeper_url": "http://example.com", "beeper_keychain": "x"}, token="t")

    def test_3_search(self):
        r = archive.search(self.con, "hike")
        self.assertEqual({x["source"] for x in r}, {"imessage", "instagram"})
        self.assertEqual(len(archive.search(self.con, "hike", source="instagram")), 1)
        self.assertEqual(len(archive.search(self.con, person_name="Book Club")), 2)
        self.assertEqual(len(archive.search(self.con, since="2026-03-03")), 4)
        self.assertEqual(archive.search(self.con, 'hike" OR "x'), [], "words are quoted for FTS")

    def test_4_rollups_build_up_the_levels(self):
        built = archive.rollup(self.con)
        self.assertGreater(built, 0)
        levels = {r["level"] for r in self.con.execute("SELECT level FROM rollups")}
        self.assertEqual(levels, set(archive.LEVELS))
        self.assertEqual(archive.rollup(self.con), 0, "nothing changed, nothing rebuilt")
        r = archive.get_rollups(self.con, "month", "2026-03", "Sam")
        self.assertTrue(r and all(x["period"] == "2026-03" for x in r))
        self.assertEqual(archive.period_of("2026-03-02", "week"), "2026-W10")
        self.assertEqual(archive.first_day("2026-W10", "week"), "2026-03-02")

    def test_5_themes_have_no_quotes(self):
        s = me.Store(T / ".me")
        archive.refresh_themes("person", "Sam Rivera", s, self.con)
        themes = (T / ".me/people/sam-rivera/themes.md").read_text()
        summary = (T / ".me/people/sam-rivera/summary.md").read_text()
        self.assertIn("weekend plans", themes)
        for m in MESSAGES:
            self.assertNotIn(m[4], themes + summary)
        self.assertIn("instagram", summary)
        archive.refresh_themes("group", "Book Club", s, self.con)
        self.assertEqual(sorted(p.name for p in (T / ".me/groups/book-club").iterdir()), ["themes.md"])
        self.assertEqual(s.themes("group", "Book Club")["themes"][0]["label"], "book picks")
        with self.assertRaises(me.StoreError):
            archive.refresh_themes("person", "Nobody Here", s, self.con)

    def test_6_backup_needs_three_keys_then_round_trips(self):
        cfg = {**archive.config(), "backup_dir": str(T / "private/archive"), "recipients_file": str(T / "recipients.txt")}
        with self.assertRaises(archive.ArchiveError):
            archive.backup(self.con, cfg)
        (T / "recipients.txt").write_text("\n".join("age1" + c * 58 for c in "qpz") + "\n")
        files = archive.backup(self.con, cfg)
        self.assertEqual(len(files), 3)
        self.assertTrue(all(f.endswith(".txt.age") for f in files))
        blob = (T / "private/archive" / files[0]).read_bytes()
        self.assertNotIn(b"hike", blob)
        plain = base64.b64decode(blob.split(b"\n", 1)[1]).decode()
        self.assertNotIn("trail.jpg\n", plain.split("[attachments")[0])
        self.assertEqual(archive.backup(self.con, cfg), [], "unchanged days aren't rewritten")
        ident = "AGE-SECRET-KEY-1FAKE"
        self.assertIn("passed", archive.restore_test(self.con, cfg, identity=ident))
        p = T / "private/archive" / files[0]
        p.write_bytes(b"AGE-FAKE\n" + base64.b64encode(b"tampered"))
        with self.assertRaises(archive.ArchiveError) as e:
            archive.restore_test(self.con, cfg, sample=10, identity=ident)
        self.assertIn("RESTORE TEST FAILED", str(e.exception))

    def test_7_public_keys_only(self):
        (T / "bad.txt").write_text("AGE-SECRET-KEY-1ABC\nage1" + "q" * 58 + "\nage1" + "p" * 58 + "\n")
        with self.assertRaises(archive.ArchiveError):
            archive.recipients({"recipients_file": str(T / "bad.txt")})

    def test_8_mcp_tools(self):
        self.assertIn("hike", archive._search({"query": "hike"}))
        self.assertIn("2026-03", archive._rollup({"level": "month"}))

    def test_9_merge(self):
        a = archive.person(self.con, "samr ig")
        archive.link_handle(self.con, "instagram", "instagramgo", "samr2", a)
        archive.merge_people(self.con, "samr ig", "Sam Rivera")
        self.assertIsNone(self.con.execute("SELECT id FROM people WHERE slug = 'samr-ig'").fetchone())


if __name__ == "__main__":
    unittest.main(verbosity=1)
