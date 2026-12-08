# Reply board

The reply board is a page on your Mac that shows everyone waiting on a reply from you. Pick a person on the left and the right side shows what they said, your draft, the questions Theseus has for you and its suggestions. You can edit the draft, answer the questions, tick someone off as done, and save. It never sends anything. There's no send button, and the code has no way to reach the internet or any messaging app. Tests fail if that changes.

**Status:** tested with made-up people in headless Chrome and WebKit, at desktop and phone width, in light and dark mode. It hasn't been used with a real Theseus feed yet, because the app doesn't write one yet, and it hasn't been tried with VoiceOver.

## Starting it

```bash
node apps/reply-board/board.mjs --feed /path/to/feed
```

Theseus hasn't settled where its feed folder lives, so the board doesn't guess: you give the folder with `--feed`, or set `THESEUS_REPLY_FEED` once in your shell profile and leave the flag off. Without either, the board stops and says so.

It prints a link like `http://127.0.0.1:52011/#key=…`. Open that link in your browser. The long code after `#key=` is new every time the board starts and is what lets the page read and save, so a bookmark won't work after a restart. Press Ctrl-C in Terminal to stop the board.

`--port <number>` picks a fixed port. Otherwise any free port is used.

Node 22 or later is the only requirement. The board has no dependencies.

## What it shows

- **The list**, with what needs you first: needs your input, then draft ready, ready to send, waiting on them and sent. Within each, the longest wait comes first.
- **Anyone waiting 14 days or more** gets a "2 weeks or more" tag next to the day count, in orange. The words are there so the color isn't the only sign.
- **People marked done** are hidden until you tick "Show people marked done".
- **Replies it can't open** sit at the top of the list as "Can't open this reply". Everyone else still shows. The reason, such as "The file isn't valid JSON", is folded away under "Details for whoever looks after Theseus", with the file name. The board doesn't change a file it couldn't open.
- **Where this is stored**, folded away under the list and under each person, gives the replies folder and where Theseus keeps its copy of the draft.
- **Check for updates** reads the folder again. Unsaved edits stay.

## Saving

Edits stay on the page until you choose **Save draft and answers** (or press ⌘S). The list marks anyone with unsaved edits, and switching between people keeps them. If you try to close the tab with unsaved edits, the browser asks first. Saving keeps your place: focus stays where it was, and pressing Save twice sends one save. Anything you type while a save is on its way stays as an unsaved change.

Ticking **I've dealt with this (mark done)**, or **Mark <name> as done** in the list, saves straight away.

If the reply was changed after the page opened it (Theseus ran again, or another window saved), nothing is saved and the page says so. You can load the newer version and keep what you typed, or load it and drop what you typed. Either way you see the newer version before anything is written.

A save that would make the file bigger than 2 MB is refused with nothing written, because the board couldn't open the file again afterwards.

## The feed

One JSON file per person, named `<slug>.json`, in the feed folder:

| Field | What it is | Can the board change it? |
|---|---|---|
| `slug` | a to z, 0 to 9 and hyphens; matches the file name | no |
| `name` | the person's name | no |
| `channel` | `text`, `email`, `slack` or `jira` | no |
| `status` | `needs-input`, `draft-ready`, `ready-to-send`, `sent` or `waiting-on-them` | no |
| `waitingSince` | a date, like `2026-12-01` | no |
| `summary`, `fullSummary` | one line, and the longer story | no |
| `draft` | `{ "path", "text" }`, where Theseus keeps the draft, and its text | only `draft.text` |
| `done` | true or false | yes |
| `openQuestions` | `[{ "id", "text", "answer" }]` | only each `answer` |
| `suggestions` | `[{ "id", "text" }]` | no. "Add to draft" copies the text into the draft and leaves the suggestion alone |
| `saved` | `null`, or `{ "at", "by" }` | set to the time and `"board"` on every save |
| `updated` | when the file last changed | set on every save |

Every other byte of the file stays as it was, including keys the board doesn't know about, their order and their spacing, and a byte order mark at the start if the file has one. The board changes a value by replacing just that value in the text. It writes `draft.text` into the feed file only. It never writes to `draft.path`, which is Theseus's to pick up.

Limits: a feed file can be up to 2 MB, a draft up to 50,000 characters and an answer up to 5,000.

## Security

The board holds private messages, so it's strict about who it talks to.

- It listens on 127.0.0.1 only, so other computers can't reach it.
- It answers only requests addressed to `127.0.0.1` or `localhost` on its own port. That stops a web page from pointing its own name at your Mac to read the board (DNS rebinding).
- Reading and saving need the per-run key, sent as a header. The key travels in the link's `#` part, which browsers don't send to servers, and the page moves it out of the address bar as soon as it opens.
- Saves also have to come from the board's own page (the Origin header), as JSON. There are no CORS headers, so other sites can't read or write.
- The page loads nothing from anywhere else. Its Content-Security-Policy allows only the board's own script, style and data, with no inline script. Text from the feed is always put on the page as text, never as HTML.
- File names are checked against `^[a-z0-9-]+$`, files are opened without following links, and a file that is a link is refused.
- Saves are written to a temporary file and renamed into place, so a crash can't leave half a file. The file is kept private to your account (mode 0600).
- The board checks the file hasn't changed twice before it swaps the new one in, the second time just before the rename. If Theseus writes the file in the instant between that check and the rename, Theseus's write is lost. That window is a fraction of a millisecond. Closing it fully needs a lock that Theseus would also have to respect.
- Because a save writes a new file and renames it, a hard link to the old file keeps the old contents, and the file's mode is reset to 0600 whatever it was before.
- If a save was cut off, for example by the Mac losing power, the board's temporary file (named like `.sam-okafor.json.0123456789ab.tmp`) can be left in the folder. On start, the board removes files with exactly that kind of name that are ordinary files over a minute old. Nothing else is touched.
- The board never logs message text.

## Tests

```bash
node --test apps/reply-board/test/*.test.mjs   # 40 tests, part of scripts/ci-checks.sh
node apps/reply-board/e2e.mjs                  # 14 checks of the page in a real browser
```

The tests use made-up people from `apps/reply-board/test/fixtures/people.json`, each in its own temp folder that's removed afterwards. They cover the contract round trip, every write rule, each security rule with a refusal, conflicts, malformed files and color contrast. The no-send test scans the board's files for send buttons, message links and outbound calls, and runs a whole session with every outbound network function and child process replaced by one that fails loudly.
