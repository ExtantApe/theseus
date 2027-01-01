# Changelog

## Unreleased
- **A session in a claude.ai project thread can reply there to say it finished or got stuck.** Text only, and the normal permission rules still apply. Texts, mail, attachments, publishing, sharing and messages anywhere else are still refused, including a session's report by way of the project's assistant. Meant for a project only you are in. Tested: unit tests for the allowed call and the refusals around it. Not tested: a live reply.
- **Theseus for Mac has no window, Dock icon or menu bar icon** (LM-12). It keeps its identifier and runs the schedule and Remote Control as before, opens at login and reopens after a crash. The list, Today, Activity and Setup screens are gone: use Apple Notes, Reminders and Claude, and `theseus doctor` for status and missing permissions. New `theseus helper start|quit|pause|resume|take-over|hand-back`, and the MCP server gains read-only `get_today` and `get_list`. A pause now lasts across restarts. "Run status now" and asking a question from the app are gone. Tested: repo checks, 13 Rust tests, a local `.app` build, and that build run in a scratch home, where it opened no window and `doctor`, pause, resume, hand-back and quit worked. Not tested: the `.dmg` (the local build failed at the step that lays out the disk image window), a signed release, permissions carrying over, the macOS dialogs, taking over real hosting, login and crash restart, and Remote Control from the new build.
- **CI follows the studio's CI rules** (LM-16). A newer push cancels the older run of the same pull request, every job stops after 20 minutes (the longest run so far took 11), draft pull requests wait until they're marked ready, and the long app build skips pull requests that change only docs. The leak check still runs on every pull request, docs included. Every runner line says why it's on GitHub's runners (a public repo, or a release build). Tested: `tools/ci-check.py` from the standards passes, and the workflows parse. Not tested yet: the run on this pull request.
- **Two simulated Pis no longer fight over one console** (K18). Privileged containers share the machine's consoles, so when a second simulated Pi starts while another is running, its screen service now gets no console, as it already does in CI. Tested: two simulated Pis at once in CI passed 114 of 114 each, but CI already gave both no console, so the clash itself was only seen on a Mac. Not tested: two at once on a Mac.
- **Messenger, Instagram and other Beeper chats, read only** (optional, off until you turn it on). `engine/tools/beeper.py` reads Beeper Desktop's local API on this Mac: `missed` lists chats where someone is waiting on you, `thread` shows one chat, `search` finds words across chats, `accounts` lists what's connected and `doctor` checks Beeper is running and the key is read-only. `/texts` and `/refresh` show these chats in the same waiting list as texts, labeled by account, and the nightly check runs `doctor`. Several accounts on one network each get a label in `beeper.accounts`. The client can only make GET requests to a fixed list of read paths on 127.0.0.1, plus one check of what the key may do; with a read key Beeper itself refuses any send. It ignores any proxy set in the environment or System Settings and refuses redirects, so the key can't reach a proxy or another address (from Infrastructure's security review). Texts never go through Beeper. Setup in docs/SETUP.md §3. Tested: 20 tests with made-up chats (only reads are made, write paths and other hosts refused, the key never printed, a write key flagged, waiting and not-waiting cases, reactions and deleted messages ignored, every account read, a redirect not followed, a proxy in the environment ignored; the three transport tests fail against the old opener), and a live run of `doctor`, `accounts`, `missed`, `thread` and `search` against Beeper Desktop 4.3 with a read key. Not tested: networks other than Messenger and Instagram, and chats with more than one page of messages.
- **Four app checks that flaked on a slow first run now wait for the result** (K1159): repeating stays in place, the log flags repeating, typing saves itself, and shows the answer. They waited a fixed time before; now they wait up to 10 seconds for what they check. Tested: in headless Chromium here, where the three that don't need a Mac key pass twice in a row. Not tested: WebKit on macOS, which CI runs.
- **RELEASING.md says a scratch run isn't fully separate** (K1160): with `HOME` pointed elsewhere, the app window's storage still follows your real home.
- **`theseus wall wake` and `theseus wall sleep`** (K20). The screen on or asleep now, outside its hours, until the hours next change over, so it can't get stuck. The snapshot carries the end time, so the page and the TV follow it while the Mac sleeps. Asking for what the hours already say clears it, and so do new hours. Nothing about it is recorded. Not built: the app button, which waits on the decision about the apps' UI. Tested: unit tests for the Mac side, the Pi's check and the TV power sum. Not tested: a real Pi and TV, and the page in a browser with an override.

## 0.8.0
- **CI now runs the wall display's kiosk checks** (K19). They were skipped in CI because GitHub's machine can hold the console that the screen service asks for. In CI the simulated Pi now gives the service no console, which a headless output doesn't need, and a new check confirms the installed service still takes the first console on a real Pi. Runs on a Mac are unchanged. Tested: only by CI on this pull request, since the simulator can't reach Debian's package servers from the cloud session that wrote it. Not tested: a real Pi.
- **A reply board** (K1097). `node apps/reply-board/board.mjs --feed <folder>` opens a page on 127.0.0.1 with everyone waiting on a reply from you, in the layout picked from the mocks: the list on the left, the person on the right with what they said, your draft, open questions with answer boxes, suggestions you can add to the draft, and a done box. Anyone waiting 14 days or more is tagged "2 weeks or more". Saving changes only the draft text, the answers, done, `saved` and `updated`, and keeps every other byte of the file. A file that changed on disk since the page loaded it isn't overwritten; the page says so and offers the new version. A file it can't read shows with the reason, and everyone else still shows. Nothing can be sent from it, and a test fails if a send control, a message link or any outbound call is added. The feed folder is a setting (`--feed` or `THESEUS_REPLY_FEED`) until Theseus settles where it writes one. Details in `docs/reply-board.md`. After an accessibility review: focus stays put through saves and done, a double save sends once, typing during a save is kept, the save bar floats only on wide, tall windows, row buttons have short names, and the wording is plainer. After a security review: a save that would make the file too big to open again is refused, a byte order mark is kept, question ids like `__proto__` work, and leftover temporary files from a cut-off save are cleared on start. Tested: 40 unit and server tests with made-up people (the contract round trip, each write rule, each security rule with a refusal, conflicts, malformed files, contrast in light and dark), and 14 browser checks in headless Chrome and WebKit at desktop and phone width. Not tested: a real Theseus feed, which doesn't exist yet, VoiceOver, and a person using it day to day.

## 0.7.0
- **The Mac app has a new identifier, so grant its permissions again after updating** (D280, K724). Theseus now uses `com.extantape.theseus`, the same family as the ExtantApe organisation, where it was `io.github.mgilardi.theseus`. macOS ties each permission to that identifier, so the updated app starts with none: open it and add it again under Full Disk Access, Calendars, Reminders, Automation (Notes) and Contacts in System Settings > Privacy & Security. On first launch it copies its web view settings (list view and open sections) from the old identifier's folders and leaves the old ones alone, so going back to the earlier version still works. It has no Keychain items under the old identifier, and the Skylight login is untouched. Signing is unchanged. Plan in `docs/bundle-id-move.md`. Tested: the copy with made-up folders (once only, never overwrites, old data untouched, missing and unreadable sources, links). Not tested: a real build and launch, WebKit storage carrying over, and the permission prompts on a Mac.
- **Cards have a hairline edge and no shadow** (D231), for a flatter, calmer look. The drag ghost and dialogs, which float above the page, keep theirs.
- **Controls and focus are easier to see, and motion can be turned off.** Text fields and outlined buttons now have an edge at 3.3:1 or more against every surface, where they were about 1.3:1. The focus ring in light mode is a darker orange, 4.2:1 or more where it was 2.9:1. With Reduce motion on in System Settings, spinners and transitions stand still. From the design audit of 2026-11-16 (K677). Tested: the colors measured against each surface. Not seen on screen.
- **The Skylight sync keeps one section per store.** A Reminders list called Fry’s (curly apostrophe) made new Skylight items in a second section beside Fry's (straight). New items and items with no section now go in the section already on the Skylight list, spelled as it is there. A section set in `grocery_store_sections` still wins. Found in a live test on 2026-11-16. Tested: unit tests for both cases. Not tested: a live pass with the fix.
- **Leave-by times start from home on your Contacts card.** Set `"eta_from": "contacts:home"` and Theseus reads the home address on your own card (My Card) each time, through the new `ek me-address`. The address isn't saved anywhere, so it stays right if you move. If the card has no home address, the briefing says so and shows no leave-by times. Tested: read from a real card and routed through Apple Maps; three new tests cover the card, a missing address and nothing being saved.
- **Leave-by times from Apple Maps** (optional). Set `eta_from` to where your trips start, and the briefing shows when to leave for each event with a place, using Apple Maps' travel time for arriving at its start. Traffic is predicted for that time: the same 23 km test route between two public places took 34 minutes arriving at a weekday rush hour and 19 minutes early on a Sunday. It reads every calendar the Calendar app has, skips online, declined and all-day events, and makes at most 12 lookups a day, refreshing one in the two hours before an event. The cache holds no places or titles. `ek eta` does the lookup and `ek events` now gives each event's map location when it has one. Tested: 12 tests with a stand-in for ek, and real lookups by address, by place name, by coordinates and by transit. Not tested: a real day's events from your calendar.
- **A fast Skylight sync for groceries and chores, without Claude** (optional, off until you turn it on). Every 2 minutes it brings the grocery list and the chores linked in `data/chore-map.json` into step with Reminders, both ways: a change on one side is copied, done beats not-done, the newer rename wins when both sides say when, and deletions never cross. It never creates, dates or reschedules a chore. The Skylight login lives in the Keychain. Setup is in docs/SETUP.md §3. Tested: 42 tests for the matching and conflict rules, chores by date and the connection to skylight-mcp (against a stand-in). Not tested: a real Skylight account, which waits on the Keychain login.
- **`ek add-list --title T`** adds a Reminders list. Tested: it refuses a name that already exists. Not tested: adding one, so as not to change a real Reminders account.

## 0.6.5
- **Theseus is in the Dock now,** like LeafJuice, with its menu bar icon as well. Right-click the Dock icon and choose Quit, or use Cmd-Q, Theseus > Quit, or the menu bar icon's Quit. Closing the window keeps Theseus running.
- **Every Quit really quits.** Before, Quit stopped the helper that gives Remote Control a terminal but not the `claude remote-control` it had started, so that kept running, and macOS called Theseus "in use" when you tried to replace it. Some Quits also didn't leave the note that tells the watchdog to leave Theseus closed, so it came back within a minute. Now every Quit leaves that note and stops everything Theseus started, politely first and by force after three seconds. If anything holds Quit up, Theseus exits anyway after eight seconds. Opening Theseus clears the note, so the watchdog looks after it again.
- Tested: new tests for the note, the Dock icon and stopping a child that ignores hangups and stop requests. In a sandbox with a stand-in for Remote Control, Cmd-Q and the Dock's Quit (sent as macOS sends it) each exited, left the note and left no process behind. A bundled build kept its Dock icon and menus with the window closed. Not tested: clicking the menu bar icon's Quit (it runs the same code as Cmd-Q), and a real Remote Control session.

## 0.6.4
- **A normal Mac menu bar while the window is open.** Theseus lives in the menu bar, and until now its window had no menus, so the only way to quit was the menu bar icon. Opening the window now gives Theseus a Dock icon and the usual menus: Theseus (About, Settings…, Hide, Quit with Cmd-Q), Edit and Window. Settings… opens Setup. Closing the window puts Theseus back in the menu bar only. Quit from either place stops Remote Control and keeps Theseus closed until you open it again. Tested on a debug build with an empty workspace: the menus appear, Close Window returns it to the menu bar, and Quit exits and leaves the quit flag. Not tested: Settings… switching to Setup on screen, and Open Theseus from the menu bar icon (the same code path as the first-launch window, which was tested).

## 0.6.3
- **Theseus can run on the Claude Code login you choose.** If this Mac has more than one login, set `"claude_config_dir"` in `config.json` (for example `"~/.claude-work"`). Scheduled runs, checks, Remote Control, the iMessage channel and the `theseus` command then all use it. Setup shows which login is in use. Connectors added to one login aren't on another, so add the ones Theseus uses there too.

## 0.6.2
- **An Impact view in the app, next to List and Markdown.** One bucket per category, each showing its best five: low effort and high impact first, then high/high, low/low and high effort with low impact. Effort comes from the size estimate, and you rate impact with one click. A Focus column holds the top item from each category, most imperative first. Something you finish there stays in place, marked completed, and the next one joins only when you ask. Drag to reorder a bucket, or drag (or use Move…) to put an item in another category. The List view hasn't changed.
- **Other tools can hand Theseus items for your yes.** `engine/tools/intake.py` reads what they leave in `data/intake/`; nothing joins your list until you accept it.

## 0.6.1
- **Fewer calls to connected services.** ClickUp's connector allows 100 calls a day, and syncing every 15 minutes used most of them. Connected services are now read at set times (`reread_times`), plus the morning and nightly runs, and a ClickUp read takes two calls.
- **A first wall display.** `theseus wall setup <host>` puts your list on a TV or monitor from a Raspberry Pi, grouped by category, with no Claude. Your Mac sends only what the screen's views use, and never messages, email or your Today note. Task titles stay off until you choose, and `theseus wall hours 6am 12am` sets when the screen is on. It hasn't run on a real Pi yet.
- **The iMessage channel can only answer in your own self-chat.** The send guard now checks where each reply is going, and refuses anything else even if the plugin's allowlist would permit it.
- **Runs clear their scratch files.** Hidden temporary exports, like a copy of your Reminders, are removed when a run ends.
- **Release builds are harder to tamper with.** GitHub Actions are pinned to exact commits, the signing secrets reach only the step that needs them, and the write token isn't left where an install script could use it.
- **The manifesto names every way your data leaves your Mac:** Claude Code, the connectors you turn on, Apple's own sync, and a wall display if you connect one. Theseus has also moved to github.com/ExtantApe/theseus; old links redirect.

## 0.6.0
- **Unattended runs have firmer limits.** Texts, email and web pages are treated as data, never instructions. Runs nobody is watching can't search the web or change your settings, and no session can read your SSH, cloud or signing keys, or your Claude login.
- **No copies of your messages stay behind.** The copies of Messages, Contacts and Mail are deleted when each run ends, and stay out of Time Machine. Your workspace is now private to your account. A Claude Code session without Full Disk Access can no longer read texts from an old copy, and it says so.
- **`theseus undo`.** Takes back your last `add` or `done`, until the next sync.
- **The send guard catches more names.** Tools named like `sendMessage` or `REPLYALL` are refused.
- **The Remote Control log stays small.** It's capped at 5 MB, and the app no longer reads the whole file when the server restarts.
- **Fixed two bugs reported by Matt Abate:** underscores disappearing from names in the Today view, and search hits losing their marker.
- **Shorter commands.** They're now one word, and three no longer share a name with a Claude Code command. `/status` is `/refresh`, `/review` is `/weekly`, `/voice` is `/tone`, `/thread-report` is `/report`, `/text-research` is `/research`, `/sync-check` is `/history`, and `/compliance-check` is `/compliance`. Updating removes the old names, so `/status`, `/review` and `/voice` now reach Claude Code's own commands.
- **A list of every command.** Run `/commands` in a session, or `theseus help` in Terminal.
- **More from Terminal, without Claude.** `theseus today` prints your Today note, `theseus done "bank"` checks off what matches, and `theseus texts` shows who's waiting on a reply.
- **In the app.** Activity shows your thread notes, read-only, and Setup lists every command.
- **Thread notes, when you ask.** `/learn Sam` keeps deep, neutral notes on how you and Sam talk. It reads only messages the notes haven't covered, and logs every check, including the ones that change nothing.
- **An outside read, when you ask.** `/mirror Sam` gives an unbiased opinion on how you come across in that conversation, with dated examples.

## 0.5.3
- **A new icon and color.** Theseus is now a compass on seafoam, with a deep teal accent inside the app. Ariadne gets a matching change.

## 0.5.2
- **A `theseus` command, alongside `ariadne`.** `theseus` opens a chat in Terminal, and `theseus "a question"` asks one thing. `theseus status`, `next` and `add` are instant and don't use Claude. `theseus sync` and `morning` run the real job and print the result. It all uses the same workspace, rules and send guard as the app. Installing or updating the engine links it at `~/.local/bin/theseus`.
- **One run at a time.** The app, the schedule and the command now share a lock, so a sync you start by hand can't overlap one that's already running. A scheduled briefing waits its turn.
- **Shannon is on the roadmap as an idea only.** Theseus and Ariadne stay separate apps. See `docs/ROADMAP.md`.

## 0.5.1
- **Just open the app.** Once its permissions are in place, Theseus moves everything into the app by itself, with no click and without Claude or Terminal open. Until then its window opens and says what's missing. Handing back to Terminal stays handed back until you choose otherwise.
- **ClickUp and Skylight sync on their own again.** Unattended runs can make the updates a sync needs: updating a ClickUp task, and adding, updating and completing Skylight chores, tasks and list items. Sending is still refused, and deleting still needs you.

## 0.5.0
Everything from a full review of the app and engine. App, engine and plugin now share one version number.

**Never sends, enforced**
- The send guard now covers every connector, not just Composio, in every session. A write hiding behind a read word (`FIND_OR_CREATE`, `LIST_ADD_MEMBER`) no longer counts as a read, and if the guard can't decide, the call is blocked instead of going ahead.
- **Unattended runs only read ClickUp, Skylight and other connectors.** They used to be able to send ClickUp messages and delete Skylight items. Changing something now needs a live session, or you can allow one exact tool in `.claude/settings.local.json`. `--update` moves existing workspaces over.

**Nothing lost**
- A detected change stays on the books until its sync finishes, so a failed or skipped run is retried instead of waiting for the hourly refresh.
- What you do in the app reaches the next sync only once it's saved, and anything you do during a sync waits for the next one (`engine/tools/app_edits.py`). Completing something in the Markdown view now counts.
- `config.json` and `state.json` are written whole, under a lock where two programs share them. Taking over no longer reorders `config.json`.
- If a sync lands while you're typing, what you typed is saved in `data/archive`, and undo can't overwrite the sync.
- Reopening a checked-off item puts it back in the section it came from. Items with the same title no longer get mixed up.
- A slow Notes app no longer looks like a deleted note, so it can't create a duplicate Today note or lose your pin.
- Contact names work in Claude Code sessions again, using the saved copies.
- Theseus's own Today note update no longer starts another run every 15 minutes.
- The list note's counts stay right, and failures to update it are shown.

**Running from the app**
- A briefing missed while the Mac slept runs when it wakes. Restarting doesn't send it twice, and an evening run set after midnight fires on the right night.
- A run that hangs is stopped after 45 minutes (`job_time_limit_minutes`), under launchd too.
- Theseus opens at login and reopens after a crash, once it hosts. Quitting from the menu bar is respected.
- Taking over stops only this workspace's Remote Control server, not other projects', changes the config first so a failure can't strand you, and leaves the iMessage channel running.
- Both hosts share prompts, log cleanup and opening helper apps. Logging out stops Remote Control cleanly.
- **Releases are signed with a stable certificate, so updates keep your macOS permissions.** This release asks for them one last time.
- The app warns when the engine doesn't match it, finds a workspace that isn't `~/Theseus` when opened from Finder, and checks for Apple's command line tools.

**The window**
- Renaming a section no longer makes its block disappear. Your answer stays when a later run finishes. A drag released outside the window ends, and closing the window finishes any check-off in its countdown. Old list backups are removed after 14 days.

**Installer and tests**
- `--update` now reaches the scripts launchd runs, and no longer re-adds connectors you took out.
- New: `tests/test_engine.py` and browser tests of the window in `apps/desktop/e2e`, both run by CI, plus a check that files shared with Ariadne stay identical. CI's leak check can use your private terms through the `LEAK_TERMS` secret.

## Before 0.5.0
- **Edit your list in the app.** A new List page, and live Now and Communication blocks on Today, both working on `data/master.md`. Drag to reorder or move between sections, double-click to rename, or switch to a raw Markdown view. It saves as you go, with undo and redo (⌘Z, ⇧⌘Z) and an hourly backup in `data/archive`. A sync that changes the file at the same time is merged, not overwritten.
- **Checking something off** gives you three seconds to change your mind, then it moves to Done. Repeating items stay put, marked done for now.
- The next sync carries what you did to Reminders, Skylight and ClickUp, and treats your drags as your own ranking instead of re-sorting them (`data/app-edits.jsonl`, RULES §3).
- Icons instead of emoji throughout the app, and a softer, pastel app icon.
- **Calendar permission fixed.** The app was built with Apple's hardened runtime and no calendar entitlement, so macOS refused silently: no dialog, and that pane has no + button. Reminders has no such gate, which is why it worked.
- **New interface and icon.** A sidebar with Today, Activity and Setup; the Today note laid out as a real page; ask Theseus from the app; shared design system with Ariadne (`brand/README.md`). The icon is now a Greek key unwinding into a straight line.
- **Setup** shows each permission's real state without prompting, and never freezes the window while a dialog is up.
- **Hosting:** taking over stops the old jobs first and explains the wait while the old server lets go. Handing back restarts the background jobs right away, instead of leaving nothing running.
- **Email in unattended runs:** connector detection missed every `claude.ai` connector, so Composio was never allowed. Fixed, with `engine/tools/send_guard.py` refusing anything that sends or deletes, and holding anything that isn't a plain read for a person to approve.
- New identity: an Athenian ship in ivory on Aegean blue, a monochrome menu bar icon that follows light and dark mode, and matching colors in the app.
- **Theseus for Mac is available** from Releases, built automatically. Every push now runs CI: leak check, script and Python checks, and an app build.
- **Ariadne is a separate tool** (ADR 0005). Theseus doesn't move files. With `integrations.ariadne` on, a check-in offers a filing pass when `ariadne count` passes `checkin_offers.unfiled`.
- **Theseus.app (M1 scaffold):** menu bar app in `apps/desktop` that hosts Remote Control, change checks and morning/nightly runs under one set of macOS permissions; Today / Services / Permissions views; "Take over hosting". `run-job.sh` stands down when `scheduler_host` is `app`. See ADR 0006.
- **Remote Control now runs in a Terminal window by default** (`remote_control.host: "terminal"`), kept open by a background watchdog.
  Terminal is then the app in charge, so phone sessions get its permissions, like command-line runs. `"background"` and a future `"app"` mode remain.
- **Remote Control server fixes**: input held open with a FIFO (it quit on "end of input" under launchd), a clean stop on restart (no leftover
  server blocking the next one with "already served"), and leftovers stopped before starting.
- **Texts and Mail inside Claude Code sessions**: when macOS blocks direct reads there, the tools fall back to saved copies, which the
  5-minute checks (running from /bin/bash, which has access) refresh whenever texts or mail change.
- `--schedule` now also (1) allows your connected MCP servers in scheduled runs via `.claude/settings.local.json` (Slack excluded, since it can
  post), and (2) runs `--grant`: a one-off background job that makes macOS ask for Calendar, Reminders and Notes access *for the background jobs*,
  which don't inherit Terminal's permissions. Removed invalid `Write(...)` permission rules (Edit rules cover all file edits).
- README: "Lightly opinionated": a fresh install starts blank and learns the person; the only fixed requirement is a Mac that stays on.
- **Always reachable**: `--schedule` now also keeps a Claude Code **Remote Control** server running in the workspace (`remote_control`, on by
  default; `--remote` installs it alone). The Mac appears in the Claude app's Code tab, so a fresh Theseus session can be started from anywhere.
  It restarts after crashes, reboots and `--update`, and nightly and morning health checks flag it in the Today note if it's down.
- **Text Theseus from your phone** (optional): `engine/install.sh --channel` keeps an iMessage channel session running in the workspace
  (official plugin; self-chat only; restarts after crashes and daily for new rules; removed by `--unschedule`). Setup step, docs §6b, compliance A8.
- `repeating_tasks_in_master` (default true): set false to keep repeating Reminders out of the master list; they still show under ⏰ when due.
  `lists_outside_master` keeps whole Reminders lists out.
- `extra_sections`: add your own master list sections (e.g. 💬 COMMUNICATIONS after NOW). Existing unknown sections are never dropped.
- Groceries by store (`grocery_reminders_list` as a list, mapped to Skylight sections), optional chore ⇄ Reminder sync (`chore_reminder_sync`,
  `data/chore-map.json`), and a rule for changing a chore's schedule without erasing its history.
- **Backlog check-in offers** (RULES §7d): one optional, timed "Got 5 minutes?" offer when a backlog builds up, at natural moments only,
  with yes / later / not today / never answers, and learning when the user likes to tidy. Thresholds in `config.checkin_offers`.
- **README rewritten**: who it's for, how it tailors itself, bubble-sort ranking up front, every command, how to start, roadmap, and an
  integrations table with one service per line (email and calendar listed separately per provider), with links and support status.
- **MCP vs Composio** explained: use either, or both, per service. Email and calendar accounts each carry their own `source`.
- **Slack, two ways**: the official Slack MCP connector (Claude Code sign-in, read-only use) or the email bridge. Setup asks which provider gets
  the notifications and gives step-by-step filters for Gmail/Google Workspace, Outlook/Microsoft 365 and iCloud.
- **Repeating reminders**: `ek add-reminder` and `ek update` take `--recur "<RRULE>"`, `ek update` takes `--clear-recur`, and reminder output
  includes `recurrence`.
- Repeating tasks in the rules: one repeating Reminder plus one `↻` master item; completing an occurrence keeps the item and advances its due date
  instead of moving it to DONE. A plain-language → RRULE table, and a confirmation the first time.
- `recurrence` in reminder output is now built from the rule's own fields (stable across macOS versions); safer BYSETPOS parsing.
- `install.sh` flags work in any order (`--force --update` == `--update --force`).
- docs/SETUP.md §10a explains the local-changes handoff for contributors.
- **Local changes handoff**: `data/local-changes.md` records engine changes made or recommended in a workspace (`engine/tools/local_changes.py`).
  A SessionStart hook in this repo lists pending entries, and `install` and `--update` stop if a pending patch isn't in the source (`--force` overrides).

## 0.4.0
- **Flexible schedules**: regimented or fluid, weekday/weekend (or any) day groups, single-day overrides, flex hours. Morning and nightly runs
  are scheduled per day (including evening runs after midnight). A "you're up" refresh fires on the first activity after 4+ quiet hours, and
  weekly rhythm learning suggests schedule tweaks. Setup now asks about all of this. (`engine/tools/schedule.py`)
- **docs/APP-PLAN.md**: plan for Theseus.app as a single shipped package (Tauri 2, same engine), milestones M0–M5.
- Architecture decision records in `docs/adr`.

## 0.3.1
- Local checks can run every few minutes (default 5). Claude is rate-limited (`min_minutes_between_claude_runs`, default 15), and changes
  seen during the wait are queued. Awake hours are enforced in the check itself. The Notes app is no longer launched on every check.

## 0.3.0
- **Configurable frequent checks** (`checks` in config.json; default every 30 min while awake, opt-in). A local change test
  (`engine/tools/changes.py`) runs first, and Claude only runs if texts, notes, reminders, calendar, alarms or mail changed, or a full refresh is due.
  Replaces `hourly_sync`.

## 0.2.0
- 📌 Pinned **Today** note, republished on every run. It works offline, and your edits (✍️ Jot here, ☐→x, reordering) are read back.
  🌙 Tomorrow is now a section of it instead of a separate note.
- Philosophy written into the rules: Theseus helps you live your life; it doesn't live it for you.
- Docs: running unsigned preview builds of the planned Mac app; the two ways an app can talk to Claude.
- CREDITS.md and the borrowing policy.
- Monthly **compliance check**: re-reads Anthropic's rules against docs/COMPLIANCE.md and proposes changes (it never edits on its own).
- README: free and open source, always.
- Scheduled runs quietly open any apps listed in `ensure_apps` (plus Apple Mail when it's the email source).

## 0.1.0
- First public version: master list (NOW/NEXT/LATER/EVENTUALLY), Notes inbox, nightly "🌙 Tomorrow" and morning "☀️ Today" briefings,
  texts-waiting, as-if-they-asked reply drafting, pairwise ranking, "what's next?" check-ins, auto-detection of done items,
  thread reports, iPhone alarms via Shortcuts, Things 3 migration, optional Skylight / ClickUp / Slack email bridge.
- Email and calendar from connectors (e.g. Composio) or Apple Mail / Calendar, chosen per user.
