#!/usr/bin/env python3
"""The ~/.me profile store: one page every bot reads first, topics, proposals and a journal.

It follows the thou store format, spec 0.2 (github.com/block/me.md, protocol/STORE.md). The section numbers in
comments (S6.8 and so on) point there. Theseus adds three folders other hosts ignore: tests/, people/ and groups/.

Nothing here sends anything or reaches the network. Agents only propose; the owner decides with `theseus me review`.
Python 3.9+ standard library only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sys
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

SPEC = "0.2"
ENGINE = Path(__file__).resolve().parents[1]
TEMPLATES = ENGINE / "templates" / "me"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}\.md$")
PROPOSAL_RE = re.compile(r"^(\d{8}T\d{6}Z-[a-z0-9]{4,})\.md$")
TARGET_RE = re.compile(r"^(me\.md|(topics|projects)/[a-z0-9][a-z0-9._-]{0,63}\.md)$")
KEY_RE = re.compile(r"^[a-z][a-z-]*$")
SLUG_RE = re.compile(r"[^a-z0-9]+")
REQUIRED = ("status", "target", "proposed-by", "proposed-at", "basis")


class StoreError(Exception):
    """Something the owner should read, in plain words."""


def version() -> str:
    try:
        return (ENGINE / "VERSION").read_text().strip()
    except OSError:
        return "dev"


def host_name(agent: str | None = None) -> str:
    h = f"theseus {version()}"
    return f"{h} ({agent})" if agent else h


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def store_root() -> Path:
    """S1.1: ME_HOME if set, otherwise ~/.me."""
    return Path(os.environ.get("ME_HOME") or Path.home() / ".me").expanduser()


def slug(name: str) -> str:
    s = SLUG_RE.sub("-", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()).strip("-")[:55].strip("-")
    if not s or s != SLUG_RE.sub("-", name.lower()).strip("-")[:55].strip("-"):
        # Names in other scripts, or with letters lost on the way to ASCII, get a short fingerprint so two never share a folder.
        tag = hashlib.sha256(unicodedata.normalize("NFC", name.strip()).encode()).hexdigest()[:8]
        s = f"{s}-{tag}" if s else f"name-{tag}"
    if not name.strip():
        raise StoreError("A name can't be empty.")
    return s


class Store:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else store_root()

    # ------------------------------------------------------------ paths and presence
    def path(self, rel: str) -> Path:
        """A path inside the store. Refuses .., absolute paths and symbolic links inside the store (S2.4, S2.7)."""
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            raise StoreError(f"'{rel}' isn't a path inside the store.")
        p = self.root / rel
        cur = self.root
        for part in Path(rel).parts:
            cur = cur / part
            if cur.is_symlink():
                raise StoreError(f"{rel} is a symbolic link, so it's treated as missing.")
        return p

    def present(self) -> bool:
        me = self.root / "me.md"
        return me.exists() and not me.is_symlink()

    def memory_on(self) -> bool:
        """S5.1 and S5.2."""
        pol = self.root / "policy.json"
        if pol.is_symlink():
            return False
        if not pol.exists():
            j = self.root / "journal.md"
            if j.is_symlink() or not j.exists():
                return True
            try:
                text = j.read_text(encoding="utf-8")
            except OSError:
                return False
            return not any(len(f) >= 2 and f[1] == "policy.json" for f in
                           ([x.strip() for x in line[2:].split(" | ")] for line in text.splitlines() if line.startswith("- ")))
        try:
            def no_dupes(pairs):
                keys = [k for k, _ in pairs]
                if len(keys) != len(set(keys)):
                    raise ValueError("duplicate key")
                return dict(pairs)
            obj = json.loads(pol.read_text(encoding="utf-8"), object_pairs_hook=no_dupes)
        except (OSError, ValueError):
            return False
        return isinstance(obj, dict) and obj.get("state") == "on"

    def writable(self) -> bool:
        """S5.4: write only when spec says 0.2 (or there's no policy file)."""
        pol = self.root / "policy.json"
        if not pol.exists():
            return True
        try:
            return json.loads(pol.read_text(encoding="utf-8")).get("spec", "0.1") == SPEC
        except (OSError, ValueError, AttributeError):
            return False

    def require_on(self):
        if not self.present():
            raise StoreError(f"There's no profile at {self.root} yet. Make one with: theseus me init")
        if not self.memory_on():
            raise StoreError("Memory is off in policy.json, so nothing is read or written.")

    # ------------------------------------------------------------ reading
    def read(self, rel: str) -> str:
        self.require_on()
        p = self.path(rel)
        if not p.is_file():
            raise StoreError(f"There's no {rel} in the profile.")
        return p.read_text(encoding="utf-8")

    def me(self) -> str:
        return self.read("me.md")

    def topics(self) -> list[str]:
        self.require_on()
        d = self.root / "topics"
        if not d.is_dir() or d.is_symlink():
            return []
        return sorted(p.name[:-3] for p in d.iterdir() if NAME_RE.match(p.name) and p.is_file() and not p.is_symlink())

    def topic(self, name: str) -> str:
        name = name[:-3] if name.endswith(".md") else name
        if not NAME_RE.match(name + ".md"):
            raise StoreError(f"'{name}' isn't a topic name. Topic names are lowercase, like voice or values.")
        return self.read(f"topics/{name}.md")

    # ------------------------------------------------------------ writing safely (S8)
    @contextmanager
    def lock(self):
        lock = self.root / ".me.lock"
        token = secrets.token_hex(12)
        for _ in range(30):
            try:
                fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                time.sleep(0.1)
        else:
            raise StoreError(f"Another program holds {lock}. If nothing is writing to your profile, delete that file and try again.")
        with os.fdopen(fd, "w") as f:
            f.write(f"{token} {socket.gethostname()} {now_utc()}\n")
        try:
            yield
        finally:
            try:
                if lock.read_text().startswith(token):
                    lock.unlink()
            except OSError:
                pass

    def write(self, rel: str, change) -> bool:
        """S8.4 with the lock already held. `change` maps the old text (or None) to the new text. Returns whether anything changed."""
        p = self.path(rel)
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        for _ in range(5):
            before = p.read_bytes() if p.exists() else None
            new = change(before.decode("utf-8") if before is not None else None)
            if new is None or (before is not None and new.encode("utf-8") == before):
                return False
            tmp = p.parent / f".{p.name}.{secrets.token_hex(4)}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(new.encode("utf-8"))
            again = p.read_bytes() if p.exists() else None
            if again != before:
                tmp.unlink()
                continue
            os.replace(tmp, p)
            return True
        raise StoreError(f"{rel} kept changing while I tried to save it. Nothing changed.")

    def journal(self, rel: str, change: str, authority: str, agent: str | None = None):
        """S7.1, S8.1: append one line, never rewrite."""
        j = self.root / "journal.md"
        if j.is_symlink():
            raise StoreError(f"Changed {rel}, but journal.md is a link, so there's no receipt for it.")
        change = change.replace("|", "/").replace("\n", " ")
        line = f"- {now_utc()} | {rel} | {change} | host: {host_name(agent)} | authority: {authority}\n"
        lead = ""
        if j.exists() and j.stat().st_size:
            with open(j, "rb") as f:
                f.seek(-1, 2)
                lead = "" if f.read(1) == b"\n" else "\n"
        fd = os.open(j, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(lead + line)

    # ------------------------------------------------------------ proposals (S6)
    @staticmethod
    def normalize(body: str) -> str:
        return re.sub(r"\s+", " ", unicodedata.normalize("NFC", body).strip())

    @staticmethod
    def parse_proposal(text: str):
        """(front matter dict, body) or raises ValueError for an invalid proposal (S6.3 to S6.6)."""
        lines = text.replace("\r\n", "\n").split("\n")
        if not lines or lines[0] != "---":
            raise ValueError("it doesn't start with ---")
        try:
            end = lines.index("---", 1)
        except ValueError:
            raise ValueError("its front matter never ends")
        fm = {}
        for line in lines[1:end]:
            if not line.strip() or line.startswith("#"):
                continue
            if ": " not in line and not line.endswith(":"):
                raise ValueError(f"'{line}' isn't key: value")
            k, _, v = line.partition(":")
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] == '"':
                v = v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            if not KEY_RE.match(k) or k in fm:
                raise ValueError(f"key '{k}' is malformed or repeated")
            fm[k] = v
        for k in REQUIRED:
            if not fm.get(k):
                raise ValueError(f"it has no {k}")
        if fm["status"] not in ("pending", "accepted", "refused"):
            raise ValueError(f"status '{fm['status']}' isn't pending, accepted or refused")
        if not TARGET_RE.match(fm["target"]):
            raise ValueError(f"target '{fm['target']}' isn't me.md, topics/<name>.md or projects/<name>.md")
        body = lines[end + 1:]
        if body and body[0] == "":
            body = body[1:]
        body = "\n".join(body)
        if not Store.normalize(body):
            raise ValueError("its body is empty")
        return fm, body

    def proposals(self) -> list[dict]:
        """Every file in proposals/, valid or not."""
        d = self.root / "proposals"
        out = []
        if not d.is_dir() or d.is_symlink():
            return out
        for p in sorted(d.iterdir(), key=lambda p: (p.name[:16], p.stat().st_mtime_ns)):
            if p.name.startswith(".") or not p.name.endswith(".md") or p.is_symlink():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            m = PROPOSAL_RE.match(p.name)
            try:
                if not m or len(m.group(1)) > 64:
                    raise ValueError("its file name isn't <UTC time>-<id>.md")
                fm, body = self.parse_proposal(text)
                out.append({"id": m.group(1), "file": p, "meta": fm, "body": body, "valid": True})
            except ValueError as e:
                parts = text.split("\n---", 1)
                body = parts[1] if len(parts) > 1 and text.startswith("---") else text
                out.append({"id": p.name[:-3], "file": p, "meta": {"status": "refused"}, "body": body, "valid": False, "why": str(e)})
        return out

    def propose(self, target: str, text: str, basis: str, agent: str | None = None, words_from: str | None = None) -> str:
        """Write a pending proposal. Never edits the target."""
        self.require_on()
        if not self.writable():
            raise StoreError("policy.json names a spec this version can't write, so I can't propose anything.")
        if target in ("rules.md", "watches.md"):
            raise StoreError(f"Nothing can propose a change to {target}. Only you can change it.")
        if not TARGET_RE.match(target):
            raise StoreError(f"'{target}' isn't a place a proposal can go: me.md, topics/<name>.md or projects/<name>.md.")
        if not self.normalize(text):
            raise StoreError("There's nothing in that proposal.")
        if not basis.strip():
            raise StoreError("A proposal needs a reason (its basis).")
        norm = self.normalize(text)
        for p in self.proposals():
            if p["meta"].get("status") == "refused" and self.normalize(p["body"]) == norm:
                raise StoreError("You already said no to those same words, so I won't propose them again.")
        d = self.root / "proposals"
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        when = dt.datetime.now(dt.timezone.utc)
        meta = {"status": "pending", "target": target, "proposed-by": host_name(agent),
                "proposed-at": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "basis": " ".join(basis.split())}
        if words_from in ("person", "pasted", "agent"):
            meta["words-from"] = words_from
        content = "---\n" + "".join(f"{k}: {v}\n" for k, v in meta.items()) + "---\n\n" + text.rstrip("\n") + "\n"
        for _ in range(20):
            pid = f"{when:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
            try:
                fd = os.open(d / f"{pid}.md", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            return pid
        raise StoreError("Couldn't find a free proposal name.")

    @staticmethod
    def _append(target_text: str | None, body: str) -> str | None:
        """S6.8: append the body once."""
        text = body.rstrip("\r\n")
        if target_text is None:
            return text + "\n"
        first = target_text.find("\n")
        nl = "\r\n" if first > 0 and target_text[first - 1] == "\r" else "\n"
        text = text.replace("\r\n", "\n").replace("\n", nl)
        if target_text == text + nl or target_text.endswith(nl + text + nl):
            return None
        if target_text and not target_text.endswith("\n"):
            target_text += nl
        return target_text + text + nl

    def _set_status(self, text: str, status: str) -> str:
        lines = text.split("\n")
        end = lines.index("---", 1) if "---" in lines[1:] else lines.index("---\r", 1)
        out, seen = [], set()
        for i, line in enumerate(lines):
            if 0 < i < end:
                key = line.split(":", 1)[0]
                if key == "status":
                    line = f"status: {status}"
                elif key == "decided-at":
                    line = f"decided-at: {now_utc()}"
                elif key == "decided-via":
                    line = f"decided-via: {host_name()}"
                seen.add(key)
            if i == end:
                if "decided-at" not in seen:
                    out.append(f"decided-at: {now_utc()}")
                if "decided-via" not in seen:
                    out.append(f"decided-via: {host_name()}")
            out.append(line)
        return "\n".join(out)

    def decide(self, pid: str, accept: bool) -> str:
        """S8.6: only called on the owner's own yes or no."""
        self.require_on()
        if not self.writable():
            raise StoreError("policy.json names a spec this version can't write.")
        match = [p for p in self.proposals() if p["id"] == pid]
        if not match:
            raise StoreError(f"There's no proposal {pid}.")
        p = match[0]
        if not p["valid"]:
            raise StoreError(f"Proposal {pid} is invalid ({p['why']}), so it can't be applied.")
        if p["meta"]["status"] != "pending":
            raise StoreError(f"Proposal {pid} was already {p['meta']['status']}.")
        target = p["meta"]["target"]
        rel = f"proposals/{pid}.md"
        with self.lock():
            fm, body = self.parse_proposal(self.path(rel).read_text(encoding="utf-8"))
            if fm["status"] != "pending":
                raise StoreError(f"Proposal {pid} was already {fm['status']}.")
            if accept:
                self.write(target, lambda old: self._append(old, body))
            self.write(rel, lambda old: self._set_status(old, "accepted" if accept else "refused"))
        self.journal(rel, "accepted" if accept else "refused", "person direct")
        if accept:
            self.journal(target, "added text from a proposal", f"accepted proposal {pid}")
        return target

    # ------------------------------------------------------------ owner's direct writes
    def set_topic(self, name: str, text: str, change: str):
        """The owner's own action (for example finishing a test) replaces a whole topic file."""
        self.require_on()
        if not NAME_RE.match(name + ".md"):
            raise StoreError(f"'{name}' isn't a topic name.")
        rel = f"topics/{name}.md"
        with self.lock():
            changed = self.write(rel, lambda old: text)
        if changed:
            self.journal(rel, change, "person direct")

    def write_private(self, rel: str, text: str):
        """Theseus-only folders (tests/, people/, groups/). Other hosts ignore them; they aren't journaled (S2.2)."""
        self.require_on()
        if rel.split("/", 1)[0] not in ("tests", "people", "groups"):
            raise StoreError(f"{rel} isn't in a Theseus-only folder.")
        with self.lock():
            self.write(rel, lambda old: text)

    # ------------------------------------------------------------ people and groups
    def themes(self, kind: str, name: str, since: str | None = None) -> dict:
        """Labels, dates, counts and source row ids. Never quotes."""
        self.require_on()
        folder = {"person": "people", "group": "groups"}[kind]
        key = slug(name)
        base = self.root / folder / key
        out = {"name": key, "summary": None, "themes": []}
        if kind == "person" and (base / "summary.md").is_file():
            out["summary"] = (base / "summary.md").read_text(encoding="utf-8")
        tf = base / "themes.md"
        if not tf.is_file():
            raise StoreError(f"There are no themes for {name} yet. Build them with: theseus {folder} refresh \"{name}\"")
        for line in tf.read_text(encoding="utf-8").splitlines():
            t = parse_theme(line)
            if t and (not since or t["last"] >= since):
                out["themes"].append(t)
        return out


THEME_RE = re.compile(r"^- (?P<label>[^|]+?) \| first (?P<first>\d{4}-\d\d-\d\d) \| last (?P<last>\d{4}-\d\d-\d\d) \| count (?P<count>\d+) \| rows (?P<rows>.*)$")


def parse_theme(line: str) -> dict | None:
    m = THEME_RE.match(line.strip())
    if not m:
        return None
    return {"label": m["label"].strip(), "first": m["first"], "last": m["last"], "count": int(m["count"]),
            "rows": [r for r in m["rows"].split(",") if r.strip()]}


def theme_line(label: str, first: str, last: str, count: int, rows: list[str]) -> str:
    label = " ".join(label.replace("|", "/").split())[:80]
    return f"- {label} | first {first} | last {last} | count {count} | rows {','.join(rows[:50])}"


# ---------------------------------------------------------------- setting it up

def init(root: Path | None = None, profile: Path | None = None, voice: Path | None = None) -> list[str]:
    """Create the store from the blank templates. Run only at the owner's request (S1.3). Never overwrites."""
    root = Path(root) if root else store_root()
    old = os.umask(0o077)
    made = []
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for d in ("topics", "projects", "proposals", "tests", "people", "groups"):
            (root / d).mkdir(mode=0o700, exist_ok=True)
        for src in sorted(TEMPLATES.rglob("*")):
            if src.is_dir() or src.name == "README.md" and src.parent == TEMPLATES:
                continue
            rel = src.relative_to(TEMPLATES)
            dst = root / rel
            if dst.exists():
                continue
            dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            text = src.read_text(encoding="utf-8").replace("{{now}}", now_utc())
            if rel.as_posix() == "topics/basics.md" and profile and profile.is_file():
                text = profile.read_text(encoding="utf-8")
            if rel.as_posix() == "topics/voice.md" and voice and voice.is_file():
                text = voice.read_text(encoding="utf-8")
            dst.write_text(text, encoding="utf-8")
            os.chmod(dst, 0o600)
            made.append(rel.as_posix())
        s = Store(root)
        for rel in made:
            if rel != "journal.md":
                s.journal(rel, "created from the Theseus template" if rel not in ("topics/basics.md", "topics/voice.md")
                          or not (profile or voice) else "created from the existing Theseus profile", "person direct")
    finally:
        os.umask(old)
    return made


# ---------------------------------------------------------------- command line

HELP = """theseus me: your profile, read by every assistant on this Mac
  theseus me init [--import]           make ~/.me (with --import, copy profile.md and data/voice.md into topics)
  theseus me show [topic]              print me.md, or one topic (basics, voice, personality, values ...)
  theseus me topics                    list the topics
  theseus me propose <target> "<text>" [--basis "why"]   suggest an addition; nothing changes until you say yes
  theseus me review                    go through pending proposals: y, n, or s to skip
  theseus me where                     print where the profile lives
theseus people themes <name> [--since YYYY-MM-DD] · theseus people refresh <name> · theseus groups themes <name>
theseus test start | resume | results [--history]     the IPIP-NEO-120 personality test"""


def take(args: list[str], flag: str):
    if flag in args:
        i = args.index(flag)
        if i + 1 >= len(args):
            raise StoreError(f"{flag} needs a value.")
        val = args[i + 1]
        del args[i:i + 2]
        return val
    return None


def cmd_me(args: list[str], ws: Path | None = None):
    s = Store()
    sub = args[0] if args else "show"
    rest = args[1:]
    if sub == "init":
        prof = voice = None
        if "--import" in rest:
            ws = ws or Path.home() / "Theseus"
            prof, voice = ws / "profile.md", ws / "data" / "voice.md"
        made = init(s.root, prof, voice)
        print(f"Your profile is at {s.root}." + (f" Made: {', '.join(made)}." if made else " Everything was already there."))
        print("Every assistant on this Mac reads me.md first, so keep only what they all should know in it.")
    elif sub == "where":
        print(s.root)
    elif sub == "show":
        print((s.topic(rest[0]) if rest else s.me()).rstrip())
    elif sub == "topics":
        print("\n".join(s.topics()) or "No topics yet.")
    elif sub == "propose":
        basis = take(rest, "--basis") or "You asked for this from the command line."
        if len(rest) != 2:
            raise StoreError('Use: theseus me propose <target> "<text>"   (target: me.md, topics/<name>.md or projects/<name>.md)')
        target = rest[0] if "/" in rest[0] or rest[0] == "me.md" else f"topics/{rest[0].removesuffix('.md')}.md"
        pid = s.propose(target, rest[1], basis, words_from="person")
        print(f"Proposed ({pid}). Nothing changes until you say yes: theseus me review")
    elif sub == "review":
        review(s)
    else:
        print(HELP)


def review(s: Store, ask=input):
    s.require_on()
    bad = [p for p in s.proposals() if not p["valid"]]
    for p in bad:
        print(f"Skipping {p['file'].name}: it's invalid ({p['why']}).")
    pending = [p for p in s.proposals() if p["valid"] and p["meta"]["status"] == "pending"]
    if not pending:
        print("Nothing waiting for you.")
        return
    for p in pending:
        m = p["meta"]
        print(f"\n{p['id']} → {m['target']}\n  from {m['proposed-by']} · why: {m['basis']}\n")
        print("  " + p["body"].rstrip().replace("\n", "\n  "))
        answer = ask("\nAdd this? y / n / s (skip) ").strip().lower()
        if answer in ("y", "yes"):
            print(f"Added to {s.decide(p['id'], True)}.")
        elif answer in ("n", "no"):
            s.decide(p["id"], False)
            print("Refused. It won't be proposed again in those words.")
        else:
            print("Left for later.")


def cmd_people(kind: str, args: list[str], ws: Path | None = None):
    s = Store()
    if len(args) < 2 or args[0] not in ("themes", "refresh"):
        print(HELP)
        return
    since = take(args, "--since")
    name = " ".join(args[1:])
    if args[0] == "refresh":
        try:
            import archive
        except ImportError:
            raise StoreError("Refreshing themes needs the message archive, which isn't installed here yet.")
        print(archive.refresh_themes(kind, name, s))
        return
    t = s.themes(kind, name, since)
    if t["summary"]:
        print(t["summary"].rstrip() + "\n")
    print("\n".join(f"{x['label']}: {x['count']} times, {x['first']} to {x['last']}" for x in t["themes"]) or "No themes in that range.")


def main(argv: list[str] | None = None, ws: Path | None = None):
    argv = list(sys.argv[1:] if argv is None else argv)
    group = argv[0] if argv else "me"
    try:
        if group == "me":
            cmd_me(argv[1:], ws)
        elif group in ("people", "groups"):
            cmd_people("person" if group == "people" else "group", argv[1:], ws)
        elif group == "test":
            import ipip
            ipip.main(argv[1:], Store())
        else:
            print(HELP)
    except StoreError as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
