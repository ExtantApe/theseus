# Theseus for Mac

A faceless app that **hosts** Theseus: no window, Dock icon or menu bar icon. Remote Control, the change checks, and the morning/nightly/sync runs all start from
Theseus.app. So you grant Full Disk Access, Calendars, Reminders and Notes **once, to Theseus.app**, and everything inherits it.
That replaces the Terminal window and the launchd jobs, which each had to be granted separately (and often couldn't be).

The engine doesn't change: rules, tools and workflows stay in your workspace (`~/Theseus`, or `$THESEUS_HOME`).

## Build (first time)

Needs Rust (`curl https://sh.rustup.rs -sSf | sh`), Node 20+, pnpm, and Xcode Command Line Tools.

```bash
cd ~/Code/theseus
pnpm install
pnpm --filter theseus-desktop icons    # makes the icon set from brand/icon-1024.png
pnpm app:dev                           # run it in development
pnpm app:build                         # → apps/desktop/src-tauri/target/release/bundle/macos/Theseus.app
cargo test --manifest-path src-tauri/Cargo.toml    # from apps/desktop
```

Copy `Theseus.app` into `/Applications`, and grant permissions after moving it. Your own builds are signed ad hoc, so each one asks for permissions again. Releases are signed with a stable certificate and keep them ([RELEASING.md](../../RELEASING.md)). To change the app without losing permissions, use a release.

## Getting started

Open Theseus. That's all it needs to run: you don't have to open Claude or Terminal.

1. Nothing appears on screen except macOS's own permission dialogs for Calendars and Reminders. Choose Allow. Notes and Contacts are asked for the first time they're used. Full Disk Access is the one macOS never asks about: open System Settings → Privacy & Security → Full Disk Access, click +, and choose Theseus.
2. Run `theseus doctor`. It reports what the app itself may do, in plain words.
3. Once it can read Messages, Calendars and Reminders, Theseus moves everything into the app by itself, within a minute. `theseus helper take-over` does the same right away. Either way, it:
   - sets `remote_control.host` and `scheduler_host` to `"app"` in `config.json`, so the old jobs stand down even if something below fails
   - stops the `com.theseus.*` launch agents and moves their plists to `data/archive/launchagents/`. The iMessage channel, if you use it, stays as it is
   - closes the Terminal Remote Control window and stops the server serving this workspace, and no other project's
   - adds a small launch agent, `com.theseus.watchdog`, that opens Theseus at login and reopens it after a crash. `theseus helper quit` keeps it closed until `theseus helper start` or a restart
4. Make sure the **Claude desktop app isn't also serving `~/Theseus` with Remote Control**. Only one copy can, so the other
   one keeps failing.

Changed your mind? `theseus helper hand-back` puts the background jobs and the Terminal window back, removes the watchdog, and stops the app taking over again (`auto_host: false` in `config.json`) until you run `theseus helper take-over`.

Remote Control can take a few minutes to return after switching, because the old server has to let go of the folder. The app retries by itself, and `theseus doctor` shows where it is.

## Controlling it

The app and the `theseus` command talk through small files in `~/Library/Application Support/Theseus/helper`: the app writes `status.json`, and `theseus helper` writes `request` or `paused`. The folder is outside the workspace, so scheduled Claude runs, which can only write there, can't drive the app. A pause lasts across restarts.

## What it runs

| Job | When | How |
|---|---|---|
| Remote Control | Always (unless paused) | `script -q /dev/null claude remote-control --name <name>`, restarted with backoff |
| Change check | Every `checks.every_minutes` | `engine/tools/changes.py`; a sync runs only when it exits 0 |
| Morning / nightly | Times from `engine/tools/schedule.py due` | `claude -p` with the prompt in `engine/scheduled/prompts.json`, once per day. A run missed while the Mac slept happens when it wakes, within 5 hours for the morning and 3 for the evening |

Only one Claude job runs at a time, and one that runs past `job_time_limit_minutes` (default 45) is stopped. A change counts as handled only when its sync finishes, so a failed run is retried. Output goes to `logs/app-<job>-<time>.out`, plus `logs/app.log`, `logs/checks.log` and
`logs/remote-control.log`.

## Your list

The app no longer shows your list. It lives in `data/master.md` and mirrors to Apple Notes and Reminders. Claude can read it through the MCP server (`get_today`, `get_list`), and `theseus add` and `theseus done` change it from Terminal.

## Not yet

Apple notarization and automatic updates, and notifications from the app (briefings still reach you through the pinned Today note and the Claude app). Releases: [RELEASING.md](../../RELEASING.md).
