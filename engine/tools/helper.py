"""
helper.py: `theseus doctor` and `theseus helper`, for Theseus.app, which has no window.

The app writes what it's doing and what macOS lets it do to status.json, and takes requests as small files, all in
~/Library/Application Support/Theseus/helper. It has to be the app that reports its permissions: a check run from Terminal
would show Terminal's. The names here match apps/desktop/src-tauri/src/lib.rs.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

APP_ID = "com.extantape.theseus"
STALE_SECONDS = 90  # the app rewrites its status every couple of seconds; a permission check or a take-over can hold that up
USAGE = "Usage: theseus helper start|quit|pause|resume|take-over|hand-back"

PRIVACY = "System Settings → Privacy & Security"
# status key: (name, what to do when it's refused)
PERMISSIONS = {
    "developer_tools": ("Apple's command line tools", "In Terminal, run: xcode-select --install"),
    "claude": ("Claude Code", "Install it from https://claude.com/claude-code, then: theseus helper quit && theseus helper start"),
    "full_disk_access": ("Full Disk Access", f"In {PRIVACY} → Full Disk Access, click + and add Theseus. macOS never asks for this one."),
    "calendars": ("Calendars", f"In {PRIVACY} → Calendars, turn on Theseus."),
    "reminders": ("Reminders", f"In {PRIVACY} → Reminders, turn on Theseus."),
}


def control_dir():
    return Path.home() / "Library/Application Support/Theseus/helper"


def quit_marker():
    return Path(os.environ.get("THESEUS_QUIT_MARKER") or f"/tmp/theseus-quit-{os.getuid()}")


def running_status(now=None):
    """What the app last wrote, or None if no app is running to have written it."""
    try:
        status = json.loads((control_dir() / "status.json").read_text())
        pid, updated = int(status["pid"]), float(status["updated"])
        os.kill(pid, 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return status if (now or time.time()) - updated <= STALE_SECONDS else None


def report(status):
    """(lines to print, whether something needs doing)."""
    if status is None:
        return (["Theseus.app isn't running, so I can't check what macOS lets it do.", "Start it with: theseus helper start"], True)
    lines = [f"Theseus.app {status.get('version', '?')} is running."]
    wrong = False
    engine = status.get("engine_version")
    if engine and engine != status.get("version"):
        lines.append(f"The engine in your workspace is {engine}, not the app's version. Update it: ./install.sh --update from your copy of Theseus.")
    permissions = status.get("permissions") or {}
    for key, (name, fix) in PERMISSIONS.items():
        state = permissions.get(key) or "unknown"
        if state == "ok":
            lines.append(f"✓ {name}")
            continue
        wrong = True
        if state == "ask":
            lines.append(f"✗ {name}: macOS hasn't asked yet. Run theseus helper quit && theseus helper start, then click Allow.")
        elif state == "denied":
            lines.append(f"✗ {name} is missing. {fix}")
        else:
            lines.append(f"? {name}: couldn't check. Update the engine: ./install.sh --update from your copy of Theseus.")
    lines.append(f"· Notes and Contacts: macOS can't be asked without showing a dialog. If notes or names are missing, look under {PRIVACY} → Automation and Contacts.")
    if status.get("paused"):
        lines.append("Paused: no checks, briefings or Remote Control. Run: theseus helper resume")
    elif not status.get("hosting"):
        lines.append("The app isn't running the schedule or Remote Control yet. It takes over by itself once it has its permissions, or run: theseus helper take-over")
    else:
        lines.append(f"Remote Control: {status.get('remote') or 'starting'}")
    for label, key in (("Running now", "job_running"), ("Last run", "last_job"), ("Last check", "last_check"), ("Last request", "last_request")):
        if status.get(key):
            lines.append(f"{label}: {status[key]}")
    return (lines, wrong)


def doctor():
    lines, wrong = report(running_status())
    print("\n".join(lines))
    sys.exit(1 if wrong else 0)


def request(word):
    folder = control_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / ".request.tmp"
    tmp.write_text(word + "\n")
    os.replace(tmp, folder / "request")


def main(args):
    if len(args) != 1:
        print(USAGE, file=sys.stderr)
        sys.exit(2)
    command = args[0]
    if command == "start":
        quit_marker().unlink(missing_ok=True)
        if subprocess.call(["/usr/bin/open", "-g", "-b", APP_ID]) != 0:
            print("Couldn't open Theseus.app. Is it in Applications?", file=sys.stderr)
            sys.exit(1)
        print("Theseus.app is starting. Check it with: theseus doctor")
    elif command == "quit":
        # The app quits when it sees this, and the watchdog leaves it closed until `start` or a restart of the Mac.
        os.close(os.open(quit_marker(), os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644))
        print("Theseus.app is quitting. It stays closed until: theseus helper start")
    elif command == "pause":
        control_dir().mkdir(parents=True, exist_ok=True)
        (control_dir() / "paused").write_text("")
        print("Paused: no checks, briefings or Remote Control until: theseus helper resume")
    elif command == "resume":
        (control_dir() / "paused").unlink(missing_ok=True)
        print("Resumed.")
    elif command in ("take-over", "hand-back"):
        if running_status() is None:
            print("Theseus.app isn't running. Start it first: theseus helper start", file=sys.stderr)
            sys.exit(1)
        request(command)
        print("Asked the app. See what it did with: theseus doctor")
    else:
        print(USAGE, file=sys.stderr)
        sys.exit(2)
