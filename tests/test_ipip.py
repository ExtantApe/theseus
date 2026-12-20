"""Tests for the IPIP-NEO-120 test. Stdlib only: python3 tests/test_ipip.py. Uses a temporary store, never ~/.me."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "engine/tools"
sys.path.insert(0, str(TOOLS))
sys.dont_write_bytecode = True
import me  # noqa: E402
import ipip  # noqa: E402


class Key(unittest.TestCase):
    def test_shape(self):
        items = ipip.KEY["items"]
        self.assertEqual([i["n"] for i in items], list(range(1, 121)))
        self.assertEqual(Counter(i["facet"] for i in items), Counter({f: 4 for d in ipip.KEY["domains"].values() for f in d["facets"]}))
        self.assertEqual(len({i["text"] for i in items}), 120)
        self.assertEqual([i["facet"] for i in items[:6]], ["N1", "E1", "O1", "A1", "C1", "N2"])
        self.assertEqual(len(ipip.KEY["scale"]), 5)

    def test_known_keys(self):
        by = {i["text"]: i for i in ipip.KEY["items"]}
        self.assertEqual((by["Worry about things."]["facet"], by["Worry about things."]["key"]), ("N1", "+"))
        self.assertEqual((by["Act without thinking."]["facet"], by["Act without thinking."]["key"]), ("C6", "-"))
        self.assertEqual((by["Am not easily annoyed."]["facet"], by["Am not easily annoyed."]["key"]), ("N2", "-"))


class Scoring(unittest.TestCase):
    def test_all_threes_is_the_middle(self):
        sc = ipip.score({n: 3 for n in range(1, 121)})
        self.assertTrue(all(v == 12 for v in sc["facets"].values()))
        self.assertTrue(all(v == 72 for v in sc["domains"].values()))

    def test_reverse_keying(self):
        ans = {n: (5 if i["key"] == "+" else 1) for n, i in ipip.ITEMS.items()}
        sc = ipip.score(ans)
        self.assertTrue(all(v == 20 for v in sc["facets"].values()))
        self.assertTrue(all(v == 120 for v in sc["domains"].values()))
        self.assertEqual(ipip.level(120, 24, 120), "high")
        self.assertEqual(ipip.level(24, 24, 120), "low")

    def test_needs_every_answer(self):
        with self.assertRaises(KeyError):
            ipip.score({1: 3})


class Sittings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / ".me"
        os.environ["ME_HOME"] = str(self.root)
        me.init(self.root)
        self.s = me.Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("ME_HOME", None)

    def test_two_sittings_then_results(self):
        out = io.StringIO()
        first = iter(["4"] * 50 + ["x", "q"])
        with contextlib.redirect_stdout(out):
            ipip.run(self.s, ask=lambda _: next(first), out=print)
        prog = json.loads((self.root / "tests/ipip-neo-120/in-progress.json").read_text())
        self.assertEqual(len(prog["answers"]), 50)
        rest = iter(["2"] * 70)
        with contextlib.redirect_stdout(out):
            ipip.run(self.s, ask=lambda _: next(rest), out=print)
        self.assertFalse((self.root / "tests/ipip-neo-120/in-progress.json").exists())
        files = list((self.root / "tests/ipip-neo-120").glob("*.json"))
        self.assertEqual(len(files), 1)
        rec = json.loads(files[0].read_text())
        self.assertEqual(len(rec["answers"]), 120)
        text = (self.root / "topics/personality.md").read_text()
        self.assertIn("## Neuroticism", text)
        self.assertIn("Cautiousness:", text)
        self.assertIn("aren't percentiles", text)
        j = (self.root / "journal.md").read_text().splitlines()[-1]
        self.assertIn("topics/personality.md | replaced with new IPIP-NEO-120 results", j)
        self.assertEqual(len(ipip.Session(self.s).history()), 1)

    def test_bad_answers(self):
        sess = ipip.Session(self.s)
        sess.start()
        for n, v in ((0, 3), (121, 3), (1, 6), (1, 0)):
            with self.assertRaises(me.StoreError):
                sess.answer(n, v)

    def test_mcp_tools(self):
        def call(*reqs):
            inp = "\n".join(json.dumps(r) for r in reqs) + "\n"
            out = subprocess.run([sys.executable, str(TOOLS / "mcp_server.py")], input=inp, capture_output=True, text=True,
                                 env={**os.environ, "ME_HOME": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
            return [json.loads(l) for l in out.stdout.splitlines()]
        names = {t["name"] for t in call({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[0]["result"]["tools"]}
        self.assertTrue({"start_test", "answer_test_item", "test_results"} <= names)
        reqs = [{"jsonrpc": "2.0", "id": 0, "method": "tools/call", "params": {"name": "start_test", "arguments": {}}}]
        reqs += [{"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": "answer_test_item", "arguments": {"item": n, "answer": 3}}}
                 for n in range(1, 121)]
        res = call(*reqs)
        self.assertIn("Next: item 1", res[0]["result"]["content"][0]["text"])
        self.assertIn("Results saved", res[-1]["result"]["content"][0]["text"])
        self.assertIn("72 of 120 (middling)", (self.root / "topics/personality.md").read_text())

    def test_import_slot(self):
        f = Path(self.tmp.name) / "via.json"
        f.write_text('{"Curiosity": 4.2}')
        with contextlib.redirect_stdout(io.StringIO()):
            ipip.main(["import", "VIA", str(f)], self.s)
        self.assertEqual(len(list((self.root / "tests/via").glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
