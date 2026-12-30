"""Tests for the read-only Beeper reader. Stdlib only: python3 tests/test_beeper.py.
Nothing here talks to Beeper: a fake transport answers with made-up chats."""
import datetime as dt
import http.server
import json
import os
import sys
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine/tools"))
sys.dont_write_bytecode = True
import beeper as bp  # noqa: E402

NOW = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)


def ts(hours_ago):
    return (NOW - dt.timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")


def msg(i, hours_ago, mine=False, text="hi", kind="TEXT", deleted=False, sender="Sam Rivera"):
    return {"id": str(i), "sortKey": str(i), "timestamp": ts(hours_ago), "isSender": mine, "type": kind,
            "text": text, "isDeleted": deleted, "senderName": "me" if mine else sender, "isUnread": not mine,
            "accountID": "fb1", "chatID": "c1"}


ACCOUNTS = [
    {"accountID": "matrix", "network": "Beeper", "status": "connected"},
    {"accountID": "fb1", "network": "Facebook", "status": "connected"},
    {"accountID": "fb2", "network": "Facebook", "status": "connected"},
    {"accountID": "ig1", "network": "Instagram", "status": "connected"},
]


class Fake:
    """Answers like Beeper Desktop's API and records every call."""

    def __init__(self, chats=None, messages=None, scope="read", active=True):
        self.calls = []
        self.chats = chats or []
        self.msgs = messages or {}
        self.scope, self.active = scope, active

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url))
        u = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(u.query)
        if method == "POST":
            return 200, json.dumps({"active": self.active, "scope": self.scope}).encode()
        if u.path == "/v1/info":
            return 200, json.dumps({"app": {"version": "4.3"}, "server": {"status": "running", "remote_access": False}}).encode()
        if u.path == "/v1/accounts":
            return 200, json.dumps(ACCOUNTS).encode()
        if u.path == "/v1/chats/search":
            ids = set(q.get("accountIDs", []))
            items = [c for c in self.chats if c["accountID"] in ids]
            if q.get("type") == ["single"]:
                items = [c for c in items if c["type"] == "single"]
            if "query" in q:
                items = [c for c in items if q["query"][0].lower() in c["title"].lower()]
            return 200, json.dumps({"items": items, "hasMore": False}).encode()
        if u.path.endswith("/messages"):
            cid = urllib.parse.unquote(u.path.split("/")[3])
            items = sorted(self.msgs.get(cid, []), key=lambda m: m["timestamp"], reverse=True)
            return 200, json.dumps({"items": items, "hasMore": False}).encode()
        if u.path.startswith("/v1/chats/"):
            cid = urllib.parse.unquote(u.path.split("/")[3])
            for c in self.chats:
                if c["id"] == cid:
                    return 200, json.dumps(c).encode()
            return 404, b'{"message":"not found"}'
        if u.path == "/v1/messages/search":
            return 200, json.dumps({"items": [msg(9, 5, text="dinner?")], "chats": {"c1": {"title": "Sam Rivera"}}}).encode()
        return 404, b"{}"


def chat(cid, title, account="fb1", network="Facebook", kind="single", **extra):
    c = {"id": cid, "title": title, "accountID": account, "network": network, "type": kind,
         "isArchived": False, "isReadOnly": False, "isMuted": False}
    c.update(extra)
    return c


def make(fake, cfg=None):
    client = bp.Client(token="secret-test-token", transport=fake)
    return bp.Beeper(cfg or {}, client=client, now=NOW)


class ReadOnly(unittest.TestCase):
    def test_refuses_write_paths(self):
        c = bp.Client(token="t", transport=Fake())
        for path in ["/v1/chats/c1/messages/5/reactions", "/v1/focus", "/v1/chats/c1/read", "/v1/assets/upload"]:
            with self.assertRaises(bp.BeeperError):
                c.get(path)

    def test_only_get_and_one_token_check(self):
        f = Fake(chats=[chat("c1", "Sam Rivera")], messages={"c1": [msg(1, 3)]})
        b = make(f)
        b.missed(); b.doctor(); b.search("dinner")
        methods = {(m, urllib.parse.urlparse(u).path) for m, u in f.calls if m != "GET"}
        self.assertEqual(methods, {("POST", "/oauth/introspect")})

    def test_refuses_remote_host(self):
        with self.assertRaises(bp.BeeperError):
            bp.Client("http://beeper.example.com:23373", token="t")

    def test_token_never_in_output(self):
        f = Fake(chats=[chat("c1", "Sam Rivera")], messages={"c1": [msg(1, 3)]})
        b = make(f)
        blob = json.dumps([b.doctor(), b.missed(), b.accounts()])
        self.assertNotIn("secret-test-token", blob)

    def test_doctor_flags_a_write_key(self):
        r = make(Fake(scope="read write")).doctor()
        self.assertFalse(r["ok"])
        key = next(c for c in r["checks"] if c["check"] == "key")
        self.assertIn("write", key["detail"])

    def test_doctor_passes_read_key(self):
        r = make(Fake()).doctor()
        self.assertTrue(r["ok"], r)


class Accounts(unittest.TestCase):
    def test_labels_and_skips(self):
        cfg = {"beeper": {"accounts": [{"account_id": "fb1", "label": "Personal Messenger"},
                                        {"account_id": "fb2", "label": "Studio Messenger"}]}}
        b = make(Fake(), cfg)
        got = {a["account_id"]: (a["label"], a["skipped"]) for a in b.accounts()}
        self.assertEqual(got["fb1"], ("Personal Messenger", False))
        self.assertEqual(got["fb2"], ("Studio Messenger", False))
        self.assertEqual(got["ig1"], ("Instagram", False))
        self.assertTrue(got["matrix"][1])
        self.assertEqual(b.read_account_ids(), ["fb1", "fb2", "ig1"])

    def test_reads_every_account_of_a_network(self):
        f = Fake(chats=[chat("c1", "Sam Rivera", "fb1"), chat("c2", "Alex Kim", "fb2"), chat("c3", "Jo Park", "ig1", "Instagram")],
                 messages={"c1": [msg(1, 2)], "c2": [msg(2, 4)], "c3": [msg(3, 6)]})
        items = make(f).missed()
        self.assertEqual({i["chat_id"] for i in items}, {"c1", "c2", "c3"})


class Missed(unittest.TestCase):
    def run_missed(self, msgs, **kw):
        f = Fake(chats=[chat("c1", "Sam Rivera")], messages={"c1": msgs})
        return make(f).missed(**kw)

    def test_waiting_when_they_spoke_last(self):
        items = self.run_missed([msg(1, 30, mine=True, text="see you"), msg(2, 5, text="are you coming?"), msg(3, 4, text="ok")])
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["count"], 2)
        self.assertTrue(it["question"])
        self.assertEqual(it["waiting"], "5h")
        self.assertEqual(it["my_last"]["text"], "see you")

    def test_not_waiting_when_i_replied(self):
        self.assertEqual(self.run_missed([msg(1, 5), msg(2, 3, mine=True)]), [])

    def test_reactions_and_deleted_dont_count(self):
        items = self.run_missed([msg(1, 5, mine=True), msg(2, 4, kind="REACTION", text="👍"), msg(3, 3, deleted=True, text="x")])
        self.assertEqual(items, [])

    def test_old_waits_drop_off(self):
        self.assertEqual(self.run_missed([msg(1, 24 * 10)], days=7), [])

    def test_groups_and_archived_left_out_by_default(self):
        f = Fake(chats=[chat("g1", "Team", kind="group"), chat("c9", "Old", isArchived=True)],
                 messages={"g1": [msg(1, 2)], "c9": [msg(2, 2)]})
        self.assertEqual(make(f).missed(), [])
        self.assertEqual([i["chat_id"] for i in make(f).missed(groups=True)], ["g1"])

    def test_skipped_network_never_read(self):
        f = Fake(chats=[chat("m1", "Beeper Tips", "matrix", "Beeper")], messages={"m1": [msg(1, 2)]})
        self.assertEqual(make(f).missed(), [])
        self.assertFalse(any("m1" in u for _, u in f.calls))


class Lookup(unittest.TestCase):
    def test_thread_by_title(self):
        f = Fake(chats=[chat("c1", "Sam Rivera")], messages={"c1": [msg(1, 5), msg(2, 4, mine=True)]})
        b = make(f)
        self.assertEqual(b.find_chat("Sam")["id"], "c1")
        self.assertEqual(len(b.messages("c1")), 2)

    def test_unknown_chat(self):
        with self.assertRaises(bp.BeeperError):
            make(Fake()).find_chat("Nobody Here")

    def test_search_labels_results(self):
        rows = make(Fake()).search("dinner")
        self.assertEqual(rows[0]["chat"], "Sam Rivera")
        self.assertEqual(rows[0]["account"], "Facebook")


class Transport(unittest.TestCase):
    """The real transport: no proxy, no redirects. Uses throwaway servers on 127.0.0.1."""

    def serve(self, handler_cls):
        srv = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def test_opener_has_no_proxy_and_refuses_redirects(self):
        kinds = [type(h) for h in bp.OPENER.handlers]
        self.assertIn(bp.NoRedirect, kinds)
        self.assertNotIn(urllib.request.HTTPRedirectHandler, kinds)
        # An empty ProxyHandler replaces the default one and registers nothing, so no proxy is left.
        self.assertFalse([h for h in bp.OPENER.handlers
                          if isinstance(h, urllib.request.ProxyHandler) and getattr(h, "proxies", {})])

    def test_redirect_is_not_followed(self):
        seen = []

        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        tport = self.serve(Target)

        class Redirector(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{tport}/v1/accounts")
                self.end_headers()

            def log_message(self, *a):
                pass

        c = bp.Client(f"http://127.0.0.1:{self.serve(Redirector)}", token="secret-test-token")
        with self.assertRaises(bp.BeeperError):
            c.get("/v1/accounts")
        self.assertEqual(seen, [], "the redirect target must never be called")

    def test_proxy_in_environment_is_ignored(self):
        hits = []

        class Api(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(b"[]")

            def log_message(self, *a):
                pass

        port = self.serve(Api)
        keys = ("http_proxy", "HTTP_PROXY", "no_proxy", "NO_PROXY")
        old = {k: os.environ.get(k) for k in keys}
        os.environ["http_proxy"] = os.environ["HTTP_PROXY"] = "http://127.0.0.1:9"  # nothing listens there
        os.environ.pop("no_proxy", None); os.environ.pop("NO_PROXY", None)
        try:
            opener = bp.make_opener()  # built while the proxy is set, as a real run would be
            with opener.open(urllib.request.Request(f"http://127.0.0.1:{port}/v1/accounts"), timeout=5) as r:
                self.assertEqual(r.status, 200)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertEqual(hits, ["/v1/accounts"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
