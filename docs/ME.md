# Your profile (~/.me)

One profile on your Mac that every assistant reads first: Theseus, and any Claude Code session, in any folder.
It follows the thou store format, spec 0.2 (github.com/block/me.md, `protocol/STORE.md`), so other hosts that follow it can read it too.

## Set it up

```bash
./install.sh --me
```

That makes `~/.me` (folders readable only by you), copies your Theseus `profile.md` into `topics/basics.md` and `data/voice.md`
into `topics/voice.md` if you have them (the originals stay), adds the `theseus` MCP server for every Claude Code session on
this Mac (`claude mcp add --scope user`), and copies the `theseus` skill to `~/.claude/skills/theseus/`. Running it again
never overwrites your profile.

## What's in it

| Path | What |
|---|---|
| `me.md` | one page every assistant reads at the start of every session |
| `rules.md` | standing rules every assistant follows, such as never sending anything as you. Delete a line to lift it |
| `policy.json` | the on/off switch. `"state": "off"` stops every read and write |
| `journal.md` | one line per change: what changed, never the words |
| `topics/` | basics, voice, personality, values, and anything you add. Opened only when a task needs them |
| `projects/` | one file per project |
| `proposals/` | changes assistants suggest. Nothing changes until you say yes |
| `tests/` | your personality test answers (Theseus only) |
| `people/<name>/` | what you and one person talk about: theme labels, dates, counts and archive row ids. Never quotes |
| `groups/<name>/` | the same for a group chat, from your side only. Never per-member files |

## Commands

```
theseus me                         print me.md
theseus me show voice              print one topic
theseus me propose values "Weekends are for family."    suggest an addition
theseus me review                  say yes or no to what's waiting
theseus people themes "Sam"        what you and Sam talk about
```

## The MCP server

`engine/tools/mcp_server.py` is a local stdio server. Tools: `get_me`, `get_topic`, `get_personality_summary`,
`get_person_themes`, `get_group_themes`, `propose_change`, plus the test and archive tools when those are installed.
It reads and suggests only: nothing applies a change, sends anything, or reaches the network.

## The personality test

```
theseus test start          begin, or pick up where you stopped (type q to stop)
theseus test results        your latest results in plain words
theseus test results --history
```

The IPIP-NEO-120 (Johnson, 2014) has 120 short statements from the public-domain International Personality Item Pool
(ipip.ori.org). Answers and scores stay in `~/.me/tests/ipip-neo-120/<date>.json`, and a plain summary goes to
`topics/personality.md`. Scores are 30 facets (4 to 20) and 5 domains (24 to 120). There are no population norms here,
so "low", "middling" and "high" say where a score sits in its own range, not how you compare with others.

VIA and HEXACO are copyrighted, so they aren't built in. If you take one elsewhere, keep its scores with
`theseus test import <name> <scores.json>`.
