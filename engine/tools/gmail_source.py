#!/usr/bin/env python3
"""Gmail as an archive source, through Google's official Gmail API, read only (scope gmail.readonly). Several accounts.

Each account signs in once in the browser (`theseus archive gmail-login you@example.com`). The OAuth client you create in
Google Cloud lives in the login Keychain (item `theseus-gmail-client`); each account's refresh token lives there too
(item `theseus-gmail`, account = the address). Nothing is stored in files except the messages themselves, in the archive.

It never sends, never changes labels, and never marks anything read. Python 3.9+ standard library only.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import html
import http.server
import json
import re
import secrets
import subprocess
import threading
import urllib.parse
import urllib.request
import webbrowser
from email.utils import getaddresses, parseaddr

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
CLIENT_ITEM = "theseus-gmail-client"
TOKEN_ITEM = "theseus-gmail"
SKIP_LABELS = {"SPAM", "TRASH", "DRAFT", "CHAT"}
MAX_TEXT = 20000


class GmailError(Exception):
    pass


# ---------------------------------------------------------------- Keychain

def keychain_get(service: str, account: str | None = None) -> str | None:
    args = ["/usr/bin/security", "find-generic-password", "-s", service]
    if account:
        args += ["-a", account]
    args.append("-w")   # last: print only the secret
    r = subprocess.run(args, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def keychain_set(service: str, account: str, secret: str):
    r = subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", secret],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise GmailError(f"Couldn't save to the Keychain: {r.stderr.strip()[:200]}")


def client() -> dict:
    raw = keychain_get(CLIENT_ITEM)
    if not raw:
        raise GmailError(f"There's no Google OAuth client in the Keychain (item '{CLIENT_ITEM}'). See docs/ARCHIVE.md, Gmail.")
    data = json.loads(raw)
    data = data.get("installed") or data.get("web") or data
    if not data.get("client_id") or not data.get("client_secret"):
        raise GmailError(f"The Keychain item '{CLIENT_ITEM}' has no client_id and client_secret.")
    return data


# ---------------------------------------------------------------- HTTP

def http_json(url: str, data: dict | None = None, token: str | None = None) -> dict:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise GmailError(f"Google answered {e.code}: {detail}") from None


class Gmail:
    """One account. `fetch` is swappable so tests never reach Google."""

    def __init__(self, account: str, fetch=http_json, refresh_token: str | None = None, creds: dict | None = None):
        self.account = account.lower()
        self.fetch = fetch
        self.creds = creds or client()
        self.refresh_token = refresh_token or keychain_get(TOKEN_ITEM, self.account)
        if not self.refresh_token:
            raise GmailError(f"{self.account} hasn't signed in yet. Run: theseus archive gmail-login {self.account}")
        self._token = None

    def token(self) -> str:
        if not self._token:
            r = self.fetch(TOKEN_URL, {"client_id": self.creds["client_id"], "client_secret": self.creds["client_secret"],
                                       "refresh_token": self.refresh_token, "grant_type": "refresh_token"})
            if "access_token" not in r:
                raise GmailError(f"Google didn't give a token for {self.account}. Sign in again: theseus archive gmail-login {self.account}")
            self._token = r["access_token"]
        return self._token

    def get(self, path: str, **params) -> dict:
        q = urllib.parse.urlencode([(k, x) for k, v in params.items() if v is not None for x in (v if isinstance(v, list) else [v])])
        return self.fetch(f"{API}{path}" + (f"?{q}" if q else ""), None, self.token())

    def list_ids(self, query: str, limit: int):
        page = None
        n = 0
        while True:
            r = self.get("/messages", q=query, maxResults=500, pageToken=page)
            for m in r.get("messages", []):
                yield m["id"]
                n += 1
                if n >= limit:
                    return
            page = r.get("nextPageToken")
            if not page:
                return

    def message(self, mid: str) -> dict:
        return self.get(f"/messages/{mid}", format="full")


# ---------------------------------------------------------------- parsing

def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return html.unescape(s)


def body_text(payload: dict) -> str:
    """The plain-text part if there is one, otherwise the HTML part as text. Attachments are only named."""
    plain, rich = [], []

    def walk(p):
        mime = p.get("mimeType", "")
        data = (p.get("body") or {}).get("data")
        if data and not p.get("filename"):
            if mime == "text/plain":
                plain.append(_b64(data))
            elif mime == "text/html":
                rich.append(strip_html(_b64(data)))
        for c in p.get("parts") or []:
            walk(c)
    walk(payload)
    text = "\n".join(plain) if plain else "\n".join(rich)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def attachment_names(payload: dict) -> list[str]:
    out = []

    def walk(p):
        if p.get("filename"):
            out.append(p["filename"])
        for c in p.get("parts") or []:
            walk(c)
    walk(payload)
    return out


def parse(msg: dict, account: str) -> dict | None:
    """One Gmail message as an archive row, or None if it should be skipped."""
    labels = set(msg.get("labelIds") or [])
    if labels & SKIP_LABELS:
        return None
    h = {x["name"].lower(): x["value"] for x in (msg.get("payload") or {}).get("headers") or []}
    sender_name, sender = parseaddr(h.get("from", ""))
    sender = sender.lower()
    to = [a.lower() for _, a in getaddresses([h.get("to", ""), h.get("cc", "")]) if a]
    from_me = "SENT" in labels or sender == account
    others = sorted({a for a in ([*to] if from_me else [sender, *to]) if a and a != account})
    subject = " ".join(h.get("subject", "").split()) or "(no subject)"
    body = body_text(msg.get("payload") or {})
    when = dt.datetime.fromtimestamp(int(msg["internalDate"]) / 1000, dt.timezone.utc)
    return {"id": msg["id"], "thread": msg.get("threadId") or msg["id"], "sent_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "from_me": from_me, "sender": None if from_me else sender, "sender_name": None if from_me else (sender_name or sender),
            "others": others, "subject": subject, "labels": sorted(labels),
            "text": (f"Subject: {subject}\n\n{body}")[:MAX_TEXT], "attachments": ", ".join(attachment_names(msg.get("payload") or {}))}


# ---------------------------------------------------------------- sign-in (once per account, by the owner)

def login(account: str, open_browser=webbrowser.open) -> str:
    """Google's installed-app flow with PKCE and a one-time listener on 127.0.0.1. Stores only the refresh token, in the Keychain."""
    account = account.lower()
    c = client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Done. You can close this tab and go back to Terminal.".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{srv.server_address[1]}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent",
        "login_hint": account})
    print(f"Opening Google sign-in for {account}. If no browser opens, visit:\n{url}")
    open_browser(url)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    t.join(timeout=300)
    srv.server_close()
    if "code" not in got:
        raise GmailError("Sign-in didn't finish within 5 minutes, or Google sent an error. Nothing was saved.")
    r = http_json(TOKEN_URL, {"client_id": c["client_id"], "client_secret": c["client_secret"], "code": got["code"],
                              "code_verifier": verifier, "redirect_uri": redirect, "grant_type": "authorization_code"})
    if not r.get("refresh_token"):
        raise GmailError("Google didn't send a refresh token. Remove Theseus's access in your Google account and sign in again.")
    if SCOPE not in r.get("scope", SCOPE).split():
        raise GmailError("Google didn't grant read access to Gmail. Nothing was saved.")
    who = (http_json(f"{API}/profile", None, r["access_token"]).get("emailAddress") or "").lower()
    if who != account:
        raise GmailError(f"You signed in as {who or 'someone else'}, not {account}. Nothing was saved.")
    keychain_set(TOKEN_ITEM, account, r["refresh_token"])
    return f"Signed in: {account}. Its key is in the login Keychain (item '{TOKEN_ITEM}')."
