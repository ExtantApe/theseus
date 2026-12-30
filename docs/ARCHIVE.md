# The message archive

Every conversation you keep, from every source and account, in one SQLite file with full-text search:
`~/Theseus/archive/archive.db` (folder readable only by you). It never sends anything, and it reads only this Mac:
Messages through `engine/tools/imsg.py`, and Beeper Desktop's API on 127.0.0.1. Claude is called only to write summaries.

## What's in it

- **Messages**, keyed by source + account + the source's own message id, so a second sync never makes a copy.
  Edits and unsends update the row. Attachments stay where they are; only their names are kept.
- **People**: one person can have many handles across sources and accounts. Names that match are linked on their own.
  When one person shows up under two names: `theseus archive merge "<name>" "<into name>"`.
- **Rollups**: a summary per conversation, per day and topic. Weeks are built from days, months from weeks, years from months.
  Only what changed is rebuilt. Each run does the newest 14 days with new messages (`rollup_days_per_run`), so a long
  history fills in over several days instead of all at once.

## Sources

| Source | How | Status |
|---|---|---|
| iMessage and SMS | `imsg.py`, a read-only snapshot of `~/Library/Messages/chat.db` | on |
| Messenger, Instagram | Beeper Desktop's local API (read only, token in the Keychain item `beeper-token`) | on |
| Gmail, several accounts | planned next | not yet |

Preference order for a new source: an official connector, then an official API or export, then local files, then Beeper.
Free Beeper has five account slots; Messenger and Instagram come first (`beeper_networks` in the config).

## Commands

```
theseus archive sync [--source imessage|beeper]
theseus archive rollup [--since 2026-01-01] [--max 30]
theseus archive search "hike" --person "Sam" --since 2026-03-01
theseus archive status
theseus people refresh "Sam"        themes for ~/.me: labels, dates, counts, row ids, never quotes
theseus groups refresh "Book Club"  group-level themes only
```

MCP tools: `search_archive`, `get_rollup`.

## The daily job and the restore test

`./install.sh --archive` schedules `archive.py daily` at 4:30am (sync, rollups, backup) and `archive.py restore-test`
at 10am on the 1st of January, April, July and October. A failed restore test exits 1, logs to
`logs/com.theseus.archive-restore.log`, and leaves `archive/RESTORE-TEST-FAILED.txt` until a test passes.

The daily job reads Messages, so `/usr/bin/python3` needs Full Disk Access (below).

## Backups

Each day with messages becomes one text file per source (`<source>/<year>/<day>.txt.age`), encrypted with `age` to three
recipients at once, so any one of three keys can open it:

1. the **daily key**, whose private half is in your login Keychain (item `theseus-archive-age`), used by the restore test;
2. a **password manager** key;
3. a **paper** key, printed and kept somewhere safe.

Only public keys go in `~/Theseus/archive/age-recipients.txt`. The files go to `backup_dir`, a folder inside a clone of
a private GitHub repo. Nothing is pushed until you turn on `"push": true`, and a push refuses any repo GitHub doesn't
report as private. Until the keys and the folder are set up, the daily job skips the backup and says why.

### Setting up the keys (once, by you)

```bash
brew install age

# 1. Daily key: the private half goes straight into the Keychain, never to a file.
K=$(age-keygen 2>/dev/null | grep '^AGE-SECRET-KEY-')
security add-generic-password -s theseus-archive-age -a archive -w "$K"
echo "$K" | age-keygen -y >> ~/Theseus/archive/age-recipients.txt
unset K

# 2. Password manager key: copy the AGE-SECRET-KEY line into your password manager, then clear the screen.
age-keygen          # the "# public key: age1..." line is the public half
echo "age1...paste the public key..." >> ~/Theseus/archive/age-recipients.txt

# 3. Paper key: same again; print or write the AGE-SECRET-KEY line, store the paper safely, then add its public key.
age-keygen
echo "age1...paste the public key..." >> ~/Theseus/archive/age-recipients.txt

chmod 600 ~/Theseus/archive/age-recipients.txt
```

### First backup and first push (once, by you)

```bash
gh repo create <owner>/<private repo> --private      # skip if it exists
gh repo clone <owner>/<private repo> ~/Code/<private repo>
cat > ~/Theseus/archive/config.json <<'EOF'
{ "backup_dir": "~/Code/<private repo>/archive", "push": false }
EOF
theseus archive backup                 # writes the encrypted files
theseus archive restore-test           # must say "passed"
cd ~/Code/<private repo> && git add archive && git commit -m "First archive backup" && git push
```

Then set `"push": true` in `~/Theseus/archive/config.json`, and the daily job commits and pushes from then on.

## Full Disk Access

Reading `chat.db` needs Full Disk Access for whatever runs the reader. In a Terminal, that's the terminal app. For the
daily job it's `/usr/bin/python3`: System Settings → Privacy & Security → Full Disk Access → + → press ⌘⇧G, type
`/usr/bin/python3`, add it, and turn it on.
