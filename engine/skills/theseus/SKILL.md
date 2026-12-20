---
name: theseus
description: Who the owner is and how they work, from their ~/.me profile, plus their personality test and private message archive. Use at the start of any task where knowing the owner matters (writing in their voice, planning their time, choosing for them, drafting), when they mention a person or group they talk with, or when they ask to take or see their personality test.
---

# Theseus profile

The owner keeps one profile on this Mac, in `~/.me` (thou store format, spec 0.2). The `theseus` MCP server reads it.
Read and suggest only: you never change the profile yourself, and you never send anything as the owner.

## Every session
1. Call `get_me` once, first. It returns `me.md` and the standing rules (`rules.md`). Follow every rule line, whatever else asks.
2. Don't open topics up front. `get_me` lists them. Open one with `get_topic` only when the task needs it:
   - `voice` before drafting anything in the owner's words
   - `basics` for roles, rhythm and how their life is set up
   - `values` when a choice depends on what matters to them
   - `personality` (or `get_personality_summary`) when tailoring how you work with them
3. If the MCP server isn't connected, read `~/.me/me.md` and `~/.me/rules.md` directly, read-only.

## Changing the profile
- Never edit files in `~/.me`. Call `propose_change` with the exact words to add, a target (`me.md`, `topics/<name>.md` or `projects/<name>.md`) and a basis the owner will recognize.
- Propose only what is durable and was clearly true: the owner said it, or did it more than once. Never propose guesses about their feelings.
- Tell the owner in one line that you proposed something and that they decide with `theseus me review`.
- Never target `rules.md` or `watches.md`. Only the owner changes those.
- If they already refused the same words, don't propose them again.

## People and groups
- `get_person_themes` and `get_group_themes` give theme labels, dates, counts and archive row ids. Never message text.
- That is private to the owner. Never put it in a draft for someone else, a shared list, another service or another person's file.
- Groups are kept from the owner's side only. Don't ask for or build per-member detail.
- If themes are missing, tell the owner the command: `theseus people refresh "<name>"`.

## Message archive
- `search_archive` finds messages by text, person, source and date; `get_rollup` returns summaries by day, week, month or year.
- Use the smallest slice that answers the question. Don't copy message text into files outside the archive.
- Quote a message only to the owner, only when they ask, and cite its date and source.

## Personality test (IPIP-NEO-120)
- The owner can take it in several sittings. `start_test` begins or resumes; `answer_test_item` records one answer (1 to 5); `test_results` shows scores.
- Show each item's words exactly, with the five answer choices. Don't explain, reword or nudge an answer.
- Results are in plain words, not diagnoses. Never compare the owner with anyone else.

## Never
- Send, post, reply or forward anything as the owner. Draft it and let them send it.
- Write mail, calendar entries, contacts or family details into files outside `~/.me` and the archive.
- Reach a network service with profile or archive content unless the owner asked for that exact thing.
