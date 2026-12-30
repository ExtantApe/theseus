"""Tests for the ~/.me profile store and the MCP server. Stdlib only: python3 tests/test_me.py. Uses a temporary store, never ~/.me."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "engine/tools"
sys.path.insert(0, str(TOOLS))
sys.dont_write_bytecode = True
import me  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / ".me"
        os.environ["ME_HOME"] = str(self.root)
        me.init(self.root)
        self.s = me.Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("ME_HOME", None)

    def journal(self):
        return [l for l in (self.root / "journal.md").read_text().splitlines() if l.startswith("- ")]


class Init(Base):
    def test_layout_and_permissions(self):
        for d in ("topics", "projects", "proposals", "tests", "people", "groups"):
            self.assertTrue((self.root / d).is_dir(), d)
            self.assertEqual(stat.S_IMODE((self.root / d).stat().st_mode), 0o700, d)
        for f in ("me.md", "rules.md", "policy.json", "journal.md", "topics/basics.md", "topics/voice.md",
                  "topics/personality.md", "topics/values.md"):
            self.assertEqual(stat.S_IMODE((self.root / f).stat().st_mode), 0o600, f)
        self.assertEqual(json.loads((self.root / "policy.json").read_text()), {"state": "on", "spec": "0.2"})
        self.assertFalse((self.root / "README.md").exists())

    def test_rules_lines_match_the_spec(self):
        import re
        rx = re.compile(r'- (stop|ask):[ \t]*([^|]*?)[ \t]*\|[ \t]*tools:[ \t]*([^|]*?)[ \t]*\|[ \t]*since[ \t]+([^ \t|]+)'
                        r'(?:[ \t]*\|[ \t]*asked[ \t]+([^ \t|]+))?[ \t]*\|[ \t]*"(.*)"[ \t]*')
        rules = [l for l in (self.root / "rules.md").read_text().splitlines() if l.startswith("- ")]
        self.assertEqual(len(rules), 2)
        for l in rules:
            self.assertTrue(rx.fullmatch(l), l)
            self.assertNotIn("{{now}}", l)

    def test_rerun_never_overwrites(self):
        (self.root / "me.md").write_text("mine\n")
        self.assertEqual(me.init(self.root), [])
        self.assertEqual((self.root / "me.md").read_text(), "mine\n")

    def test_import_copies_profile_and_voice(self):
        other = Path(self.tmp.name) / "other"
        prof, voice = Path(self.tmp.name) / "p.md", Path(self.tmp.name) / "v.md"
        prof.write_text("# Profile\nhello\n")
        voice.write_text("# Voice\nshort\n")
        me.init(other, prof, voice)
        self.assertEqual((other / "topics/basics.md").read_text(), "# Profile\nhello\n")
        self.assertEqual((other / "topics/voice.md").read_text(), "# Voice\nshort\n")
        self.assertTrue(prof.exists() and voice.exists())

    def test_every_created_file_is_journaled(self):
        paths = {l.split(" | ")[1] for l in self.journal()}
        self.assertIn("me.md", paths)
        self.assertIn("topics/voice.md", paths)
        for l in self.journal():
            self.assertEqual(len(l[2:].split(" | ")), 5, l)


class Reading(Base):
    def test_show_and_topics(self):
        self.assertIn("# Me", self.s.me())
        self.assertEqual(self.s.topics(), ["basics", "personality", "values", "voice"])
        self.assertIn("# Voice", self.s.topic("voice"))

    def test_bad_names_and_paths(self):
        for bad in ("../me", "Voice", "a/b"):
            with self.assertRaises(me.StoreError):
                self.s.topic(bad)
        with self.assertRaises(me.StoreError):
            self.s.path("../secrets")

    def test_symlink_inside_store_is_missing(self):
        target = Path(self.tmp.name) / "outside.md"
        target.write_text("outside\n")
        (self.root / "topics/linked.md").symlink_to(target)
        self.assertNotIn("linked", self.s.topics())
        with self.assertRaises(me.StoreError):
            self.s.topic("linked")

    def test_memory_off(self):
        (self.root / "policy.json").write_text('{"state": "off", "spec": "0.2"}\n')
        with self.assertRaises(me.StoreError):
            self.s.me()
        (self.root / "policy.json").write_text('{"state": "on", "state": "on"}\n')
        self.assertFalse(self.s.memory_on())
        (self.root / "policy.json").unlink()
        self.assertTrue(self.s.memory_on() is False)  # the journal shows policy.json was set once, so a missing file means off

    def test_no_store(self):
        empty = me.Store(Path(self.tmp.name) / "none")
        with self.assertRaises(me.StoreError):
            empty.me()


class Proposals(Base):
    def test_propose_never_edits_the_target(self):
        before = (self.root / "topics/values.md").read_bytes()
        pid = self.s.propose("topics/values.md", "Family time comes first.", "You said so twice this week.", agent="t")
        self.assertEqual((self.root / "topics/values.md").read_bytes(), before)
        self.assertRegex(pid, r"^\d{8}T\d{6}Z-[a-z0-9]{6}$")
        p = self.s.proposals()[0]
        self.assertTrue(p["valid"])
        self.assertEqual(p["meta"]["status"], "pending")
        self.assertEqual(stat.S_IMODE(p["file"].stat().st_mode), 0o600)

    def test_accept_appends_once_and_journals_twice(self):
        pid = self.s.propose("topics/values.md", "Family time comes first.", "basis")
        n = len(self.journal())
        self.assertEqual(self.s.decide(pid, True), "topics/values.md")
        text = (self.root / "topics/values.md").read_text()
        self.assertTrue(text.endswith("\nFamily time comes first.\n"))
        self.assertEqual(text.count("Family time comes first."), 1)
        lines = self.journal()[n:]
        self.assertEqual([l.split(" | ")[2] for l in lines], ["accepted", "added text from a proposal"])
        self.assertTrue(lines[1].endswith(f"authority: accepted proposal {pid}"))
        self.assertNotIn("Family", "".join(lines))
        self.assertIn("status: accepted", self.s.proposals()[0]["file"].read_text())
        with self.assertRaises(me.StoreError):
            self.s.decide(pid, True)

    def test_append_rules(self):
        self.assertIsNone(me.Store._append("a\nX\n", "X"))
        self.assertIsNone(me.Store._append("X\n", "X\n\n"))
        self.assertEqual(me.Store._append("a", "X"), "a\nX\n")
        self.assertEqual(me.Store._append("a\r\nb\r\n", "X\nY"), "a\r\nb\r\nX\r\nY\r\n")
        self.assertEqual(me.Store._append(None, "X"), "X\n")

    def test_refused_words_never_come_back(self):
        pid = self.s.propose("me.md", "Likes  mornings.", "b")
        self.s.decide(pid, False)
        self.assertIn("status: refused", (self.root / f"proposals/{pid}.md").read_text())
        with self.assertRaises(me.StoreError):
            self.s.propose("topics/basics.md", "Likes mornings.", "b")

    def test_invalid_proposal_is_never_applied_and_counts_as_refused(self):
        (self.root / "proposals/20260101T000000Z-abcd.md").write_text("---\nStatus: Refused\n---\n\nNo cats.\n")
        p = self.s.proposals()[0]
        self.assertFalse(p["valid"])
        with self.assertRaises(me.StoreError):
            self.s.decide("20260101T000000Z-abcd", True)
        with self.assertRaises(me.StoreError):
            self.s.propose("me.md", "No cats.", "b")

    def test_rules_and_watches_are_off_limits(self):
        for t in ("rules.md", "watches.md", "people/x/themes.md", "../x.md"):
            with self.assertRaises(me.StoreError):
                self.s.propose(t, "x", "b")

    def test_body_status_line_is_content(self):
        pid = self.s.propose("me.md", "status: accepted", "b")
        self.assertEqual(self.s.proposals()[0]["meta"]["status"], "pending")
        self.s.decide(pid, False)

    def test_review_flow(self):
        a = self.s.propose("me.md", "One.", "b")
        b = self.s.propose("me.md", "Two.", "b")
        c = self.s.propose("me.md", "Three.", "b")
        answers = iter(["y", "n", "s"])
        with contextlib.redirect_stdout(io.StringIO()):
            me.review(self.s, ask=lambda _: next(answers))
        status = {p["id"]: p["meta"]["status"] for p in self.s.proposals()}
        self.assertEqual(status, {a: "accepted", b: "refused", c: "pending"})

    def test_lock_held_by_someone_else(self):
        (self.root / ".me.lock").write_text("other host\n")
        pid = self.s.propose("me.md", "x", "b")
        with self.assertRaises(me.StoreError):
            self.s.decide(pid, True)
        self.assertTrue((self.root / ".me.lock").exists())


class Slugs(unittest.TestCase):
    def test_plain_names_stay_readable(self):
        self.assertEqual(me.slug("Sam Rivera"), "sam-rivera")
        self.assertEqual(me.slug("Book Club!"), "book-club")

    def test_other_scripts_and_accents_get_a_fingerprint(self):
        a, b = me.slug("\u30d1\u30f3"), me.slug("\u30e0\u30fc")
        self.assertRegex(a, r"^name-[0-9a-f]{8}$")
        self.assertNotEqual(a, b)
        self.assertRegex(me.slug("Jos\u00e9"), r"^jose-[0-9a-f]{8}$")
        self.assertNotEqual(me.slug("Jos\u00e9"), me.slug("Jose"))
        self.assertLessEqual(len(me.slug("x" * 200)), 64)
        with self.assertRaises(me.StoreError):
            me.slug("  ")


class Themes(Base):
    def test_round_trip_and_since(self):
        lines = [me.theme_line("school | pickups", "2026-01-02", "2026-03-04", 7, ["imessage:1", "imessage:9"]),
                 me.theme_line("weekend plans", "2025-05-01", "2025-06-01", 3, ["beeper:x"])]
        self.s.write_private("people/sam-rivera/themes.md", "# Themes\n" + "\n".join(lines) + "\n")
        t = self.s.themes("person", "Sam Rivera")
        self.assertEqual([x["label"] for x in t["themes"]], ["school / pickups", "weekend plans"])
        self.assertEqual(t["themes"][0]["rows"], ["imessage:1", "imessage:9"])
        self.assertEqual(len(self.s.themes("person", "sam rivera", since="2026-01-01")["themes"]), 1)

    def test_private_writes_stay_in_private_folders(self):
        with self.assertRaises(me.StoreError):
            self.s.write_private("topics/x.md", "x")


class Mcp(Base):
    def call(self, *reqs):
        inp = "\n".join(json.dumps(r) for r in reqs) + "\n"
        out = subprocess.run([sys.executable, str(TOOLS / "mcp_server.py")], input=inp, capture_output=True, text=True,
                             env={**os.environ, "ME_HOME": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
        return [json.loads(l) for l in out.stdout.splitlines()]

    def test_handshake_list_and_calls(self):
        res = self.call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                        {"jsonrpc": "2.0", "method": "notifications/initialized"},
                        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_me", "arguments": {}}},
                        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "propose_change",
                         "arguments": {"target": "topics/values.md", "text": "Kindness.", "basis": "test"}}},
                        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_topic", "arguments": {"name": "../x"}}},
                        {"jsonrpc": "2.0", "id": 6, "method": "nope"})
        self.assertEqual([r["id"] for r in res], [1, 2, 3, 4, 5, 6])
        self.assertEqual(res[0]["result"]["protocolVersion"], "2025-06-18")
        names = {t["name"] for t in res[1]["result"]["tools"]}
        self.assertTrue({"get_me", "get_topic", "get_personality_summary", "get_person_themes", "get_group_themes",
                         "propose_change"} <= names)
        for bad in ("send", "post", "write_", "delete", "apply"):
            self.assertFalse(any(bad in n for n in names), bad)
        self.assertIn("Standing rules", res[2]["result"]["content"][0]["text"])
        self.assertFalse(res[3]["result"]["isError"])
        self.assertTrue(res[4]["result"]["isError"])
        self.assertEqual(res[5]["error"]["code"], -32601)
        self.assertNotIn("Kindness", (self.root / "topics/values.md").read_text())

    def test_themes_tool_has_no_quotes(self):
        self.s.write_private("groups/book-club/themes.md", me.theme_line("next book", "2026-01-01", "2026-02-01", 4, ["imessage:3"]) + "\n")
        res = self.call({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": "get_group_themes", "arguments": {"name": "Book Club"}}})
        text = res[0]["result"]["content"][0]["text"]
        self.assertIn("next book: 4 times", text)
        self.assertIn("never quotes", text)


class Cli(Base):
    def test_help_lists_the_commands(self):
        help_text = (ROOT / "engine/commands.txt").read_text()
        for c in ("theseus me", "theseus people themes", "theseus test"):
            self.assertIn(c, help_text)

    def test_skill_is_short_and_has_front_matter(self):
        text = (ROOT / "engine/skills/theseus/SKILL.md").read_text()
        self.assertTrue(text.startswith("---\nname: theseus\ndescription: "))
        self.assertLess(len(text.splitlines()), 500)

    def test_templates_hold_nothing_personal(self):
        for p in (ROOT / "engine/templates/me").rglob("*"):
            if p.is_file():
                self.assertNotRegex(p.read_text(), r"@|\d{3}[-. ]\d{4}", p.name)


if __name__ == "__main__":
    unittest.main(verbosity=1)
