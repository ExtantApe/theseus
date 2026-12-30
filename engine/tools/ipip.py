#!/usr/bin/env python3
"""The IPIP-NEO-120 personality test (Johnson, 2014; public domain items from ipip.ori.org), taken in as many sittings as you like.

Answers stay on this Mac in ~/.me/tests/ipip-neo-120/. Scoring is local: 30 facets of 4 items (4 to 20) and 5 domains of
6 facets (24 to 120). There are no population norms here, so levels are where a score falls in its own range, not percentiles.
VIA and HEXACO are copyrighted and not built; `theseus test import <name> <file.json>` keeps scores you got elsewhere.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

import me

KEY = json.loads((Path(__file__).resolve().parents[1] / "data" / "ipip-neo-120.json").read_text(encoding="utf-8"))
ITEMS = {i["n"]: i for i in KEY["items"]}
TEST = "ipip-neo-120"
DIR = f"tests/{TEST}"
PROGRESS = f"{DIR}/in-progress.json"


def facet_name(code: str) -> str:
    return KEY["domains"][code[0]]["facets"][code]


def level(score: float, lo: float, hi: float) -> str:
    pos = (score - lo) / (hi - lo)
    return "low" if pos < 0.35 else "high" if pos > 0.65 else "middling"


def score(answers: dict) -> dict:
    """answers: {item number: 1..5}. All 120 are needed."""
    facets: dict[str, int] = {}
    for n, item in ITEMS.items():
        a = int(answers[str(n)] if str(n) in answers else answers[n])
        if a not in (1, 2, 3, 4, 5):
            raise ValueError(f"item {n}: {a} isn't 1 to 5")
        facets[item["facet"]] = facets.get(item["facet"], 0) + (a if item["key"] == "+" else 6 - a)
    domains = {d: sum(facets[f] for f in info["facets"]) for d, info in KEY["domains"].items()}
    return {"facets": facets, "domains": domains}


def summary(scores: dict, when: str) -> str:
    lines = ["# Personality", "",
             f"IPIP-NEO-120 (public domain, Johnson 2014), taken {when}. Scored on this Mac. "
             "Levels say where each score sits in its own range (low, middling, high). They aren't percentiles or a diagnosis.", ""]
    for d, info in KEY["domains"].items():
        s = scores["domains"][d]
        lines.append(f"## {info['name']}: {s} of 120 ({level(s, 24, 120)})")
        for f, name in info["facets"].items():
            v = scores["facets"][f]
            lines.append(f"- {name}: {v} of 20 ({level(v, 4, 20)})")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class Session:
    def __init__(self, store: me.Store):
        self.s = store

    def _progress(self) -> dict | None:
        try:
            return json.loads(self.s.read(PROGRESS))
        except me.StoreError:
            return None

    def _save(self, p: dict):
        self.s.write_private(PROGRESS, json.dumps(p, indent=1) + "\n")

    def start(self) -> dict:
        p = self._progress()
        if p is None:
            p = {"test": TEST, "started": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "answers": {}}
            self._save(p)
        return p

    def next_item(self, p: dict) -> dict | None:
        return next((ITEMS[n] for n in sorted(ITEMS) if str(n) not in p["answers"]), None)

    def answer(self, n: int, value: int) -> dict:
        if n not in ITEMS:
            raise me.StoreError(f"There's no item {n}. Items run from 1 to 120.")
        if value not in (1, 2, 3, 4, 5):
            raise me.StoreError("Answers run from 1 (very inaccurate) to 5 (very accurate).")
        p = self._progress()
        if p is None:
            raise me.StoreError("There's no test in progress. Start one with: theseus test start")
        p["answers"][str(n)] = value
        if len(p["answers"]) == len(ITEMS):
            return {"done": True, "result": self.finish(p)}
        self._save(p)
        return {"done": False, "answered": len(p["answers"])}

    def finish(self, p: dict) -> str:
        sc = score(p["answers"])
        today = dt.date.today().isoformat()
        rel = f"{DIR}/{today}.json"
        n = 2
        while (self.s.root / rel).exists():
            rel, n = f"{DIR}/{today}-{n}.json", n + 1
        record = {"test": TEST, "started": p["started"], "finished": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                  "answers": {k: p["answers"][k] for k in sorted(p["answers"], key=int)}, "scores": sc}
        self.s.write_private(rel, json.dumps(record, indent=1) + "\n")
        text = summary(sc, today)
        self.s.set_topic("personality", text, "replaced with new IPIP-NEO-120 results")
        (self.s.root / PROGRESS).unlink()
        return text

    def history(self) -> list[dict]:
        d = self.s.root / DIR
        out = []
        for f in sorted(d.glob("*.json")) if d.is_dir() else []:
            if re.match(r"^\d{4}-\d\d-\d\d(-\d+)?\.json$", f.name):
                rec = json.loads(f.read_text())
                out.append({"file": f.name, "finished": rec.get("finished"), "scores": rec["scores"]})
        return out


def prompt_text(item: dict, answered: int) -> str:
    scale = "  ".join(f"{i}={s}" for i, s in enumerate(KEY["scale"], 1))
    return f"[{answered + 1}/120] Describe yourself as you generally are now.\n  I... {item['text']}\n  {scale}"


def run(store: me.Store, ask=input, out=print):
    sess = Session(store)
    p = sess.start()
    out(f"IPIP-NEO-120: 120 short statements, about 15 minutes in all. Type 1 to 5, or q to stop and pick up later.")
    while True:
        item = sess.next_item(p)
        if item is None:
            break
        out("\n" + prompt_text(item, len(p["answers"])))
        a = ask("> ").strip().lower()
        if a in ("q", "quit", "stop", ""):
            out(f"Saved {len(p['answers'])} of 120. Pick up with: theseus test resume")
            return
        if a not in ("1", "2", "3", "4", "5"):
            out("Please type 1, 2, 3, 4 or 5 (or q to stop).")
            continue
        r = sess.answer(item["n"], int(a))
        if r["done"]:
            out("\nDone. Your results are in topics/personality.md:\n\n" + r["result"])
            return
        p = sess._progress()


def main(args: list[str], store: me.Store):
    sub = args[0] if args else "start"
    sess = Session(store)
    if sub in ("start", "resume"):
        run(store)
    elif sub == "results":
        if "--history" in args:
            h = sess.history()
            if not h:
                print("You haven't finished the test yet.")
            for r in h:
                ds = ", ".join(f"{KEY['domains'][d]['name']} {v}" for d, v in r["scores"]["domains"].items())
                print(f"{r['file'][:-5]}: {ds}")
        else:
            print(store.topic("personality").rstrip())
        p = sess._progress()
        if p:
            print(f"\nA test is in progress: {len(p['answers'])} of 120 answered. Continue with: theseus test resume")
    elif sub == "import" and len(args) == 3:
        name = me.slug(args[1])
        data = json.loads(Path(args[2]).read_text())
        store.write_private(f"tests/{name}/{dt.date.today().isoformat()}.json", json.dumps({"test": name, "imported": True, "scores": data}, indent=1) + "\n")
        print(f"Kept your {args[1]} scores in tests/{name}/. They aren't scored or interpreted here.")
    else:
        print("theseus test start | resume | results [--history] | import <test name> <scores.json>")


# ---------------------------------------------------------------- MCP tools (picked up by mcp_server.py)

def _start(_):
    sess = Session(me.Store())
    p = sess.start()
    item = sess.next_item(p)
    head = (f"IPIP-NEO-120: {len(p['answers'])} of 120 answered. Show the owner each item's words exactly, with the five choices, "
            "and record their answer with answer_test_item. Don't reword, explain or nudge.\n\n")
    return head + (f"Next: item {item['n']}\n" + prompt_text(item, len(p["answers"])) if item else "All answered.")


def _answer(a):
    sess = Session(me.Store())
    r = sess.answer(int(a["item"]), int(a["answer"]))
    if r["done"]:
        return "That was the last one. Results saved to topics/personality.md:\n\n" + r["result"]
    item = sess.next_item(sess._progress())
    return f"Saved ({r['answered']} of 120). Next: item {item['n']}\n" + prompt_text(item, r["answered"])


def _results(a):
    s = me.Store()
    sess = Session(s)
    if a.get("history"):
        h = sess.history()
        return json.dumps(h, indent=1) if h else "No finished tests yet."
    try:
        return s.topic("personality")
    except me.StoreError:
        return "No results yet."


S = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
MCP_TOOLS = {
    "start_test": ("Start or resume the owner's IPIP-NEO-120 personality test. Returns progress and the next item to show them.", S, _start),
    "answer_test_item": ("Record the owner's own answer to one test item: 1 very inaccurate to 5 very accurate. Only their answer, never a guess.",
                         {"type": "object", "properties": {"item": {"type": "integer", "minimum": 1, "maximum": 120},
                                                           "answer": {"type": "integer", "minimum": 1, "maximum": 5}},
                          "required": ["item", "answer"], "additionalProperties": False}, _answer),
    "test_results": ("The owner's personality test results in plain words; with history, every finished test's scores.",
                     {"type": "object", "properties": {"history": {"type": "boolean"}}, "required": [], "additionalProperties": False}, _results),
}
