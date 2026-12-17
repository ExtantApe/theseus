"""Tests for reading the iPhone alarm list. Stdlib only: python3 tests/test_alarms.py. Uses a made-up alarm file, never iCloud Drive."""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "engine/tools/alarms.py"
sys.path.insert(0, str(ROOT / "engine/tools"))
sys.dont_write_bytecode = True
import alarms  # noqa: E402


class Parsing(unittest.TestCase):
    def test_times_in_every_shape_the_shortcut_sends(self):
        cases = {"6:45 AM": "06:45", "6:45 PM": "18:45", "12:00 AM": "00:00", "12:30 PM": "12:30",
                 "6:45 a.m.": "06:45", "06:45": "06:45", "21:05": "21:05",
                 "Jan 1, 2001 at 6:45 AM": "06:45", "2001-01-01T06:45:00-07:00": "06:45"}
        for raw, want in cases.items():
            self.assertEqual(alarms.parse_time(raw), want, raw)

    def test_no_time_gives_none(self):
        for raw in ("", "Wake up", "soon"):
            self.assertIsNone(alarms.parse_time(raw), raw)

    def test_repeats(self):
        self.assertIsNone(alarms.parse_repeat(""))
        self.assertIsNone(alarms.parse_repeat("Never"))
        self.assertEqual(alarms.parse_repeat("Every Day"), list(range(7)))
        self.assertEqual(alarms.parse_repeat("Weekdays"), [0, 1, 2, 3, 4])
        self.assertEqual(alarms.parse_repeat("Weekends"), [5, 6])
        self.assertEqual(alarms.parse_repeat("Monday, Wednesday, Friday"), [0, 2, 4])
        self.assertEqual(alarms.parse_repeat("Tue Thu"), [1, 3])

    def test_a_short_name_inside_a_word_is_not_a_day(self):
        self.assertIsNone(alarms.parse_repeat("sunrise"))

    def test_on_off_and_unknown(self):
        for s in ("Yes", "true", "1", "on", "Enabled"):
            self.assertIs(alarms.parse_bool(s), True, s)
        for s in ("No", "false", "0", "off", "Disabled"):
            self.assertIs(alarms.parse_bool(s), False, s)
        self.assertIsNone(alarms.parse_bool(""))


class Reading(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="theseus-alarms-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "alarms.txt"

    def run_tool(self, *args):
        env = {**os.environ, "ALARMS_FILE": str(self.file), "THESEUS_HOME": str(self.dir)}
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=env)

    def test_missing_file_says_how_to_set_it_up(self):
        out = json.loads(self.run_tool().stdout)
        self.assertFalse(out["ok"])
        self.assertIn("Shortcut", out["error"])
        self.assertEqual(out["alarms"], [])
        p = self.run_tool("--text")
        self.assertNotEqual(p.returncode, 0)

    def test_reads_sorts_and_picks_tomorrow(self):
        tomorrow = (dt.date.today() + dt.timedelta(days=1)).weekday()
        other = (tomorrow + 3) % 7
        names = alarms.DAYS
        self.file.write_text("\n".join([
            "UPDATED|Dec 17, 2026 at 9:00 PM",
            f"ALARM|7:30 AM|Gym|{names[tomorrow].title()}|Yes",
            "ALARM|6:00 AM|6:00 AM|Never|Yes",          # no label: Shortcuts names it by its time
            f"ALARM|5:15 AM|Not tomorrow|{names[other].title()}|Yes",
            "ALARM|8:00 AM|Off one|Every Day|No",
            "ALARM|9:00 AM|Unknown state|Every Day|",
            "ALARM|10:00",                               # too short to be an alarm
            "junk line",
        ]))
        out = json.loads(self.run_tool().stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["updated"], "Dec 17, 2026 at 9:00 PM")
        self.assertEqual(out["count"], 5)
        self.assertEqual([a["time"] for a in out["alarms"]], ["05:15", "06:00", "07:30", "08:00", "09:00"])
        six = next(a for a in out["alarms"] if a["time"] == "06:00")
        self.assertIsNone(six["label"])
        self.assertIsNone(six["repeat_days"])
        self.assertIsNone(next(a for a in out["alarms"] if a["time"] == "09:00")["enabled"])
        self.assertEqual([a["time"] for a in out["active_tomorrow"]], ["06:00", "07:30", "09:00"])
        self.assertFalse(out["stale"])

    def test_an_old_file_is_stale(self):
        self.file.write_text("ALARM|7:00 AM|Up|Every Day|Yes\n")
        old = dt.datetime.now().timestamp() - 31 * 3600
        os.utime(self.file, (old, old))
        out = json.loads(self.run_tool().stdout)
        self.assertTrue(out["stale"])
        self.assertIn("STALE", self.run_tool("--text").stdout)

    def test_text_view(self):
        self.file.write_text("ALARM|7:00 AM||Weekdays|Yes\nALARM|8:00 AM|Late|Never|No\n")
        p = self.run_tool("--text")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("iPhone alarms (2)", p.stdout)
        self.assertIn("[on ] 07:00  (no label)  · Weekdays", p.stdout)
        self.assertIn("[off] 08:00  Late  · Never", p.stdout)

    def test_never_writes_to_the_alarm_file(self):
        text = "UPDATED|now\nALARM|7:00 AM|Up|Every Day|Yes\n"
        self.file.write_text(text)
        before = self.file.stat().st_mtime
        self.run_tool()
        self.run_tool("--text")
        self.assertEqual(self.file.read_text(), text)
        self.assertEqual(self.file.stat().st_mtime, before)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["alarms.txt"])


if __name__ == "__main__":
    unittest.main()
