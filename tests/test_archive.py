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


def gmail_msg(mid, thread, when, frm, to, subject, body, labels=("INBOX",), html=False, attachment=None):
    data = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
    part = {"mimeType": "text/html" if html else "text/plain", "body": {"data": data}}
    parts = [part] + ([{"mimeType": "application/pdf", "filename": attachment, "body": {"attachmentId": "a1"}}] if attachment else [])
    return {"id": mid, "threadId": thread, "labelIds": list(labels), "internalDate": str(int(when.timestamp() * 1000)),
            "payload": {"mimeType": "multipart/mixed", "parts": parts,
                        "headers": [{"name": "From", "value": frm}, {"name": "To", "value": to}, {"name": "Subject", "value": subject}]}}


class FakeGmail:
    """Stands in for gmail_source.Gmail. Newest first, like the real list call."""
    queries = []

    def __init__(self, account, store):
        self.account, self.store = account, store

    def list_ids(self, query, limit):
        FakeGmail.queries.append(query)
        ids = sorted(self.store, key=lambda i: -int(self.store[i]["internalDate"]))
        return iter(ids[:limit])

    def message(self, mid):
        return self.store[mid]


NOW = dt.datetime.now(dt.timezone.utc)
MAIL = {
    "a@example.com": {
        "m1": gmail_msg("m1", "t1", NOW - dt.timedelta(days=3), "Sam Rivera <sam@example.com>", "a@example.com", "Hike", "Trailhead at 8?"),
        "m2": gmail_msg("m2", "t1", NOW - dt.timedelta(days=2), "a@example.com", "sam@example.com", "Re: Hike", "<p>Yes &amp; bring water</p>",
                        labels=("SENT",), html=True, attachment="map.pdf"),
        "m3": gmail_msg("m3", "t2", NOW - dt.timedelta(days=1), "Shop <deals@example.com>", "a@example.com", "Sale", "50% off",
                        labels=("INBOX", "CATEGORY_PROMOTIONS")),
        "m4": gmail_msg("m4", "t3", NOW - dt.timedelta(hours=5), "x@example.com", "a@example.com", "Spam", "win", labels=("SPAM",)),
    },
    "b@example.com": {
        "n1": gmail_msg("n1", "u1", NOW - dt.timedelta(days=1), "Pat <pat@example.com>", "b@example.com, sam@example.com", "Plans", "Group plans"),
    },
}


class Gmail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = archive.connect(T / "gmail.db")

    def test_parse(self):
        import gmail_source
        m = gmail_source.parse(MAIL["a@example.com"]["m2"], "a@example.com")
        self.assertTrue(m["from_me"])
        self.assertEqual(m["others"], ["sam@example.com"])
        self.assertIn("Yes & bring water", m["text"])
        self.assertTrue(m["text"].startswith("Subject: Re: Hike"))
        self.assertEqual(m["attachments"], "map.pdf")
        self.assertIsNone(gmail_source.parse(MAIL["a@example.com"]["m4"], "a@example.com"))

    def test_sync_two_accounts_skips_promotions_and_spam(self):
        cfg = {**archive.config(), "gmail_accounts": ["A@example.com", "b@example.com"], "gmail_max_per_run": 100}
        n = archive.sync_gmail(self.con, cfg, make=lambda acc: FakeGmail(acc, MAIL[acc]))
        self.assertEqual(n, 3)
        self.assertTrue(all("-category:promotions" in q and "-in:spam" in q for q in FakeGmail.queries))
        rows = self.con.execute("SELECT account, source_msg_id FROM messages WHERE source = 'gmail' ORDER BY source_msg_id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("a@example.com", "m1"), ("a@example.com", "m2"), ("b@example.com", "n1")])
        conv = self.con.execute("SELECT * FROM conversations WHERE source = 'gmail' AND source_conv_id = 't1'").fetchone()
        self.assertEqual(conv["is_group"], 0)
        group = self.con.execute("SELECT is_group FROM conversations WHERE source_conv_id = 'u1'").fetchone()
        self.assertEqual(group["is_group"], 1)
        self.assertEqual(archive.sync_gmail(self.con, cfg, make=lambda acc: FakeGmail(acc, MAIL[acc])), 0, "a second run adds nothing")

    def test_backfill_continues_over_runs(self):
        con = archive.connect(T / "gmail-backfill.db")
        cfg = {**archive.config(), "gmail_accounts": ["a@example.com"], "gmail_max_per_run": 1}
        make = lambda acc: FakeGmail(acc, MAIL[acc])
        archive.sync_gmail(con, cfg, make=make)
        self.assertIsNone(archive.get_cursor(con, "gmail", "a@example.com", "_backfill"))
        for _ in range(4):
            archive.sync_gmail(con, cfg, make=make)
        self.assertEqual(archive.get_cursor(con, "gmail", "a@example.com", "_backfill"), "done")
        self.assertEqual(con.execute("SELECT count(*) FROM messages").fetchone()[0], 2)
        self.assertEqual(con.execute("SELECT count(*) FROM skipped").fetchone()[0], 2, "promotion and spam are remembered, not refetched")

    def test_no_sign_in_is_a_clear_error(self):
        import gmail_source
        if gmail_source.keychain_get(gmail_source.TOKEN_ITEM, "nobody@example.com"):
            self.skipTest("a token exists for the test address")
        with self.assertRaises(gmail_source.GmailError):
            gmail_source.Gmail("nobody@example.com", creds={"client_id": "x", "client_secret": "y"}, fetch=lambda *a: {})

    def test_keychain_lookup_keeps_each_flag_with_its_value(self):
        import gmail_source
        from unittest import mock
        seen = []

        def run(args, **kw):
            seen.append(args)
            return mock.Mock(returncode=0, stdout="secret\n")
        with mock.patch.object(gmail_source.subprocess, "run", run):
            self.assertEqual(gmail_source.keychain_get("theseus-gmail", "a@example.com"), "secret")
            gmail_source.keychain_get("theseus-gmail-client")
        with_account, without = seen
        self.assertEqual(with_account[with_account.index("-s") + 1], "theseus-gmail")
        self.assertEqual(with_account[with_account.index("-a") + 1], "a@example.com")
        self.assertEqual(with_account[-1], "-w")
        self.assertEqual(without[without.index("-s") + 1], "theseus-gmail-client")
        self.assertNotIn("-a", without)

    def test_token_refresh_uses_the_fetcher(self):
        import gmail_source
        seen = []

        def fetch(url, data=None, token=None):
            seen.append((url, token))
            if url == gmail_source.TOKEN_URL:
                return {"access_token": "tok"}
            return {"messages": [{"id": "z"}]}
        g = gmail_source.Gmail("a@example.com", fetch=fetch, refresh_token="r", creds={"client_id": "x", "client_secret": "y"})
        self.assertEqual(list(g.list_ids("after:1", 10)), ["z"])
        self.assertEqual(seen[1][1], "tok")
        self.assertTrue(seen[1][0].startswith(gmail_source.API + "/messages?"))


class RollupCap(unittest.TestCase):
    def test_calls_stop_at_the_cap(self):
        con = archive.connect(T / "cap.db")
        cid = archive.conversation(con, "imessage", "x", "c", "Cap", False, None)
        for d in range(10):
            archive.upsert_message(con, {"source": "imessage", "account": "x", "source_msg_id": f"m{d}", "conv_id": cid,
                                         "sent_at": f"2026-01-{d + 10:02d}T12:00:00Z", "from_me": True, "sender_handle": None,
                                         "sender_name": None, "text": "hi", "attachments": "", "edited": False, "unsent": False})
        calls = []

        def fake(prompt):
            calls.append(prompt)
            return [{"topic": "t", "summary": "s", "ids": [0]}]
        archive.rollup(con, max_days=30, summarize=fake, max_calls=8)
        self.assertLessEqual(len(calls), 8)
        self.assertEqual(con.execute("SELECT count(*) FROM rollups WHERE level = 'day'").fetchone()[0], 2)


class Installer(unittest.TestCase):
    def test_me_and_archive_never_replace_the_engine(self):
        import subprocess
        ws = T / "old-ws"
        (ws / "engine/tools").mkdir(parents=True, exist_ok=True)
        (ws / "engine/tools/local_only.py").write_text("# mine\n")
        for flag in ("--me", "--archive"):
            r = subprocess.run(["bash", str(ROOT / "install.sh"), flag], capture_output=True, text=True,
                               env={**os.environ, "THESEUS_HOME": str(ws), "THESEUS_SKIP_MAC": "1"})
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("--update first", r.stdout)
            self.assertTrue((ws / "engine/tools/local_only.py").exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
