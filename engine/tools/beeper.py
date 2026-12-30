#!/usr/bin/env python3
"""
beeper.py: READ-ONLY access to chats bridged by Beeper Desktop (Messenger, Instagram and others).

Talks to Beeper Desktop's local API on this Mac (127.0.0.1 only). It never sends, reacts, edits,
archives or marks anything read: the client can only make GET requests, plus one token check.
Use a read-scope key (Beeper Desktop → Settings → Developer) and keep it in Keychain; Beeper
itself then refuses any write, even if this file were changed.

Texts (iMessage, SMS) are NOT read here: they come from imsg.py. Networks listed in
config.json → beeper.skip_networks (default: Beeper's own chat, iMessage, SMS) are left out.

Commands
  doctor                                   is Beeper running, is the key read-only, which accounts
  accounts                                 accounts with their labels
  missed  [--days 7] [--groups] [--muted] [--show 3]
                                           chats where the last real message is from someone else
  thread  WHO_OR_CHAT_ID [--last 40]       recent messages in one chat (title or participant name)
  search  QUERY [--days 30] [--who NAME] [--limit 20]
                                           literal word search across chats
Output: text; add --json for JSON.

Config (config.json → "beeper", all optional):
  "url": "http://127.0.0.1:23373"
  "keychain_service": "beeper-token"          Keychain item holding the read key
  "accounts": [{"account_id": "…", "label": "Personal Messenger"}]
                                              labels for several accounts of one network; unlisted
                                              accounts are read too, labeled by network
  "skip_networks": ["Beeper", "iMessage", "SMS"]
The key can also come from the BEEPER_TOKEN environment variable. It is never printed or saved.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

WS = Path(os.environ.get("THESEUS_HOME") or Path(__file__).resolve().parents[2])
CONFIG_PATH = WS / "config.json"
DEFAULT_URL = "http://127.0.0.1:23373"
DEFAULT_SKIP = ["Beeper", "iMessage", "SMS"]
LOOPBACK = {"127.0.0.1", "localhost", "::1"}

# The only paths this client may call. Everything here is a read.
READ_PATHS = [
    re.compile(r"^/v1/info$"),
    re.compile(r"^/v1/accounts$"),
    re.compile(r"^/v1/chats/search$"),
    re.compile(r"^/v1/chats/[^/]+$"),
    re.compile(r"^/v1/chats/[^/]+/messages$"),
    re.compile(r"^/v1/messages/search$"),
]
INTROSPECT = "/oauth/introspect"  # the one POST: asks Beeper what the key may do


class BeeperError(Exception):
    pass


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text())
        except Exception as e:  # noqa: BLE001
            print(f"warning: config.json unreadable ({e}); using defaults", file=sys.stderr)
    return {}


def keychain_token(service: str) -> str | None:
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    tok = out.stdout.strip()
    return tok or None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so the key is never carried to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect to {newurl} refused", headers, fp)


def make_opener():
    """An opener with no proxy (so a proxy set in the environment or System Settings never sees the
    key) and no redirects. Beeper Desktop answers on 127.0.0.1 directly, so it needs neither."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


OPENER = make_opener()


def urlopen_transport(method, url, headers, body, timeout):
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise BeeperError(f"Beeper Desktop isn't answering at {url.split('/v1')[0]} ({e}). "
                          "Open Beeper Desktop and turn on Settings → Developer → Desktop API.") from None


class Client:
    """GET-only client for Beeper Desktop's local API."""

    def __init__(self, url=DEFAULT_URL, token=None, transport=urlopen_transport, timeout=15):
        host = urllib.parse.urlparse(url).hostname or ""
        if host not in LOOPBACK:
            raise BeeperError(f"beeper.url must point at this Mac (127.0.0.1), not {host!r}.")
        self.url = url.rstrip("/")
        self.token = token
        self.transport = transport
        self.timeout = timeout

    def _headers(self):
        if not self.token:
            raise BeeperError("No Beeper key. Put a read-only key in Keychain (item 'beeper-token') "
                              "or set BEEPER_TOKEN.")
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}

    def get(self, path: str, params: dict | None = None):
        if not any(p.match(path) for p in READ_PATHS):
            raise BeeperError(f"refusing {path}: not a read path")
        q = ""
        if params:
            q = "?" + urllib.parse.urlencode(
                [(k, x) for k, v in params.items() if v is not None
                 for x in (v if isinstance(v, (list, tuple)) else [v])])
        status, raw = self.transport("GET", self.url + path + q, self._headers(), None, self.timeout)
        return self._decode(path, status, raw)

    def token_scope(self) -> dict:
        """Ask Beeper what this key may do (OAuth token introspection). Sends nothing to any chat."""
        body = urllib.parse.urlencode({"token": self.token or ""}).encode()
        status, raw = self.transport("POST", self.url + INTROSPECT,
                                     {"Content-Type": "application/x-www-form-urlencoded"}, body, self.timeout)
        return self._decode(INTROSPECT, status, raw)

    @staticmethod
    def _decode(path, status, raw):
        try:
            data = json.loads(raw or b"null")
        except ValueError:
            data = None
        if status == 401:
            raise BeeperError("Beeper refused the key (401). Make a new read-only key in Beeper Desktop "
                              "→ Settings → Developer and save it in Keychain.")
        if 300 <= status < 400:
            raise BeeperError(f"Beeper {path} → {status}: redirects are refused, so the key stays on this Mac")
        if status >= 400:
            msg = (data or {}).get("message") if isinstance(data, dict) else None
            raise BeeperError(f"Beeper {path} → {status}: {msg or 'error'}")
        return data


# ----------------------------------------------------------------- helpers

def parse_ts(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def fmt_age(when: dt.datetime, now: dt.datetime) -> str:
    mins = int((now - when).total_seconds() // 60)
    if mins < 60:
        return f"{max(mins, 1)}m"
    if mins < 48 * 60:
        return f"{mins // 60}h"
    return f"{mins // 1440}d"


def is_real(m: dict) -> bool:
    """A message a person wrote, not a reaction, notice or deleted message."""
    if m.get("isDeleted"):
        return False
    t = (m.get("type") or "TEXT").upper()
    if t in {"REACTION", "NOTICE", "STATE", "MEMBERSHIP", "HIDDEN"}:
        return False
    return bool((m.get("text") or "").strip()) or t in {"IMAGE", "VIDEO", "AUDIO", "VOICE", "FILE", "STICKER", "LOCATION"}


def msg_text(m: dict) -> str:
    t = (m.get("text") or "").strip()
    if t:
        return t
    return f"[{(m.get('type') or 'attachment').lower()}]"


class Beeper:
    def __init__(self, cfg: dict | None = None, client: Client | None = None, now: dt.datetime | None = None):
        self.cfg = (cfg if cfg is not None else load_config()).get("beeper", {}) or {}
        if client is None:
            token = os.environ.get("BEEPER_TOKEN") or keychain_token(self.cfg.get("keychain_service", "beeper-token"))
            client = Client(self.cfg.get("url", DEFAULT_URL), token)
        self.c = client
        self.now = now or dt.datetime.now(dt.timezone.utc)
        self.skip = {n.lower() for n in self.cfg.get("skip_networks", DEFAULT_SKIP)}
        self.labels = {a.get("account_id"): a.get("label") for a in self.cfg.get("accounts", []) if a.get("account_id")}
        self._accounts = None

    def accounts(self) -> list[dict]:
        if self._accounts is None:
            out = []
            for a in self.c.get("/v1/accounts") or []:
                network = a.get("network") or (a.get("bridge") or {}).get("type") or "?"
                aid = a.get("accountID")
                out.append({"account_id": aid, "network": network,
                            "label": self.labels.get(aid) or network,
                            "status": a.get("status"),
                            "skipped": network.lower() in self.skip})
            self._accounts = out
        return self._accounts

    def read_account_ids(self) -> list[str]:
        return [a["account_id"] for a in self.accounts() if not a["skipped"]]

    def label_for(self, account_id: str, network: str | None = None) -> str:
        for a in self.accounts():
            if a["account_id"] == account_id:
                return a["label"]
        return self.labels.get(account_id) or network or account_id

    def chats(self, since: dt.datetime, groups=False, muted=False, query=None, scope=None, limit=200) -> list[dict]:
        ids = self.read_account_ids()
        if not ids:
            return []
        out, cursor = [], None
        while True:
            page = self.c.get("/v1/chats/search", {
                "accountIDs": ids, "lastActivityAfter": since.isoformat().replace("+00:00", "Z"),
                "type": "any" if groups else "single", "includeMuted": str(muted).lower(),
                "inbox": None if query else "primary", "query": query, "scope": scope,
                "limit": min(limit, 200), "cursor": cursor, "direction": "before" if cursor else None})
            items = (page or {}).get("items", [])
            out += [c for c in items if (c.get("network") or "").lower() not in self.skip]
            if not (page or {}).get("hasMore") or not items or len(out) >= limit:
                return out[:limit]
            cursor = page.get("oldestCursor")

    def messages(self, chat_id: str, want: int = 40) -> list[dict]:
        """Newest `want` messages, oldest first."""
        got, cursor = [], None
        while len(got) < want:
            page = self.c.get(f"/v1/chats/{urllib.parse.quote(chat_id, safe='')}/messages",
                              {"cursor": cursor, "direction": "before" if cursor else None})
            items = (page or {}).get("items", [])
            got += items
            if not page or not page.get("hasMore") or not items:
                break
            cursor = page.get("oldestCursor")
        got.sort(key=lambda m: (m.get("timestamp") or "", m.get("sortKey") or ""))
        return got[-want:]

    def find_chat(self, who: str) -> dict:
        if re.fullmatch(r"[!#]?[\w.:@=+/-]+", who) and not re.search(r"\s", who):
            try:
                c = self.c.get(f"/v1/chats/{urllib.parse.quote(who, safe='')}", {"maxParticipantCount": 0})
                if c and c.get("id"):
                    return c
            except BeeperError:
                pass
        since = self.now - dt.timedelta(days=3650)
        for scope in ("titles", "participants"):
            hits = self.chats(since, groups=True, muted=True, query=who, scope=scope, limit=10)
            if hits:
                return hits[0]
        raise BeeperError(f"No Beeper chat matches {who!r}.")

    def missed(self, days=7, groups=False, muted=False, show=3) -> list[dict]:
        since = self.now - dt.timedelta(days=days)
        items = []
        for c in self.chats(since, groups=groups, muted=muted):
            if c.get("isArchived") or c.get("isReadOnly"):
                continue
            msgs = [m for m in self.messages(c["id"], want=40) if is_real(m)]
            if not msgs or msgs[-1].get("isSender"):
                continue
            trailing = []
            for m in reversed(msgs):
                if m.get("isSender"):
                    break
                trailing.append(m)
            trailing.reverse()
            first = parse_ts(trailing[0].get("timestamp"))
            if not first or first < since:
                continue
            mine = next((m for m in reversed(msgs) if m.get("isSender")), None)
            blob = " ".join(msg_text(m) for m in trailing)
            items.append({
                "conversation": c.get("title") or "?", "chat_id": c["id"],
                "network": c.get("network"), "account": self.label_for(c.get("accountID"), c.get("network")),
                "is_group": c.get("type") == "group", "muted": bool(c.get("isMuted")),
                "waiting_since": first.isoformat(), "waiting": fmt_age(first, self.now),
                "count": len(trailing), "unread": sum(1 for m in trailing if m.get("isUnread")),
                "question": "?" in blob,
                "their_messages": [{"from": m.get("senderName"), "when": m.get("timestamp"), "text": msg_text(m)}
                                   for m in trailing[-show:]],
                "my_last": {"when": mine.get("timestamp"), "text": msg_text(mine)} if mine else None,
            })
        items.sort(key=lambda x: (x["is_group"], not x["question"], x["waiting_since"]))
        return items

    def search(self, query, days=30, who=None, limit=20) -> list[dict]:
        ids = self.read_account_ids()
        chat_ids = [self.find_chat(who)["id"]] if who else None
        page = self.c.get("/v1/messages/search", {
            "query": query, "accountIDs": None if chat_ids else ids, "chatIDs": chat_ids,
            "dateAfter": (self.now - dt.timedelta(days=days)).isoformat().replace("+00:00", "Z"),
            "limit": max(1, min(limit, 20)), "excludeLowPriority": "false"})
        chats = (page or {}).get("chats") or {}
        out = []
        for m in (page or {}).get("items", []):
            ch = chats.get(m.get("chatID")) if isinstance(chats, dict) else None
            out.append({"chat": (ch or {}).get("title") or m.get("chatID"), "chat_id": m.get("chatID"),
                        "account": self.label_for(m.get("accountID")), "from": "me" if m.get("isSender") else m.get("senderName"),
                        "when": m.get("timestamp"), "text": msg_text(m)})
        return out

    def doctor(self) -> dict:
        r = {"ok": True, "checks": []}

        def add(name, ok, detail):
            r["checks"].append({"check": name, "ok": ok, "detail": detail})
            r["ok"] = r["ok"] and ok

        try:
            info = self.c.get("/v1/info") or {}
            srv = info.get("server") or {}
            add("Beeper Desktop", srv.get("status") == "running",
                f"{(info.get('app') or {}).get('version', '?')}, remote access {'on' if srv.get('remote_access') else 'off'}")
        except BeeperError as e:
            add("Beeper Desktop", False, str(e))
            return r
        try:
            scope = self.c.token_scope() or {}
            scopes = set((scope.get("scope") or "").split())
            if not scope.get("active"):
                add("key", False, "Beeper says this key isn't active. Make a new read-only key.")
            elif scopes - {"read"}:
                add("key", False, f"this key can also {', '.join(sorted(scopes - {'read'}))}. "
                                  "Theseus wants a read-only key: make one and save it as 'beeper-token'.")
            else:
                add("key", True, "read-only")
        except BeeperError as e:
            add("key", False, str(e))
        try:
            accts = self.accounts()
            read = [a for a in accts if not a["skipped"]]
            add("accounts", bool(read), ", ".join(f"{a['label']} ({a['status']})" for a in read) or "no accounts to read")
            down = [a["label"] for a in read if a["status"] not in (None, "connected")]
            if down:
                add("connections", False, "not connected: " + ", ".join(down) + ". Sign in again in Beeper Desktop.")
        except BeeperError as e:
            add("accounts", False, str(e))
        try:
            self.chats(self.now - dt.timedelta(days=1), limit=1)
            add("chat search", True, "works")
        except BeeperError as e:
            add("chat search", False, str(e))
        return r


# ----------------------------------------------------------------- commands

def out(a, data, text_fn):
    if a.json:
        print(json.dumps(data, indent=1, ensure_ascii=False))
    else:
        text_fn(data)


def cmd_doctor(a, b):
    r = b.doctor()

    def show(r):
        for c in r["checks"]:
            print(f"{'✓' if c['ok'] else '✗'} {c['check']}: {c['detail']}")
    out(a, r, show)
    return 0 if r["ok"] else 1


def cmd_accounts(a, b):
    def show(rows):
        for x in rows:
            print(f"- {x['label']} · {x['network']} · {x['status']}{' · skipped' if x['skipped'] else ''}")
    out(a, b.accounts(), show)


def cmd_missed(a, b):
    items = b.missed(a.days, a.groups, a.muted, a.show)

    def show(items):
        print(f"# Waiting on you (Beeper) — last {a.days} days ({len(items)})\n")
        if not items:
            print("Nobody waiting on Messenger, Instagram or other Beeper chats.")
        for it in items:
            tags = [it["account"]]
            if it["question"]:
                tags.append("❓ question")
            if it["unread"]:
                tags.append(f"🔵 {it['unread']} unread")
            if it["is_group"]:
                tags.append("👥 group")
            print(f"## {it['conversation']} — waiting {it['waiting']}  {' · '.join(tags)}")
            if it["my_last"]:
                print(f"> you last said: {it['my_last']['text'][:140]}")
            for m in it["their_messages"]:
                print(f"- {m['text'][:400]}")
            print()
    out(a, items, show)


def cmd_thread(a, b):
    chat = b.find_chat(a.who)
    msgs = [m for m in b.messages(chat["id"], want=a.last) if is_real(m)]
    data = {"chat": chat.get("title"), "chat_id": chat["id"], "network": chat.get("network"),
            "account": b.label_for(chat.get("accountID"), chat.get("network")),
            "messages": [{"from": "me" if m.get("isSender") else m.get("senderName"),
                          "when": m.get("timestamp"), "text": msg_text(m)} for m in msgs]}

    def show(d):
        print(f"# {d['chat']} · {d['account']}\n")
        for m in d["messages"]:
            print(f"[{(m['when'] or '')[:16].replace('T', ' ')}] {m['from']}: {m['text']}")
    out(a, data, show)


def cmd_search(a, b):
    rows = b.search(a.query, a.days, a.who, a.limit)

    def show(rows):
        for r in rows:
            print(f"[{(r['when'] or '')[:16].replace('T', ' ')}] {r['chat']} · {r['from']}: {r['text'][:300]}")
        if not rows:
            print("No matches.")
    out(a, rows, show)


def main(argv=None):
    p = argparse.ArgumentParser(description="Read-only Beeper Desktop reader for Theseus.")
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sub.add_parser("accounts").set_defaults(fn=cmd_accounts)
    s = sub.add_parser("missed"); s.add_argument("--days", type=int, default=7)
    s.add_argument("--groups", action="store_true"); s.add_argument("--muted", action="store_true")
    s.add_argument("--show", type=int, default=3); s.set_defaults(fn=cmd_missed)
    s = sub.add_parser("thread"); s.add_argument("who"); s.add_argument("--last", type=int, default=40)
    s.set_defaults(fn=cmd_thread)
    s = sub.add_parser("search"); s.add_argument("query"); s.add_argument("--days", type=int, default=30)
    s.add_argument("--who"); s.add_argument("--limit", type=int, default=20); s.set_defaults(fn=cmd_search)
    a = p.parse_args(argv)
    try:
        rc = a.fn(a, Beeper())
    except BeeperError as e:
        print(f"beeper: {e}", file=sys.stderr)
        return 2
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
