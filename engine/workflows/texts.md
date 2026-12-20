---
description: Who's waiting on a text reply, with offers to draft
argument-hint: [days, default 7] [groups]
---
Arguments: "$ARGUMENTS". Run `python3 engine/tools/imsg.py --fresh missed --days N` where N is the number in the arguments (default 7). Add `--groups` if the arguments mention groups.
If `config.json → integrations.beeper` is true, also run `python3 engine/tools/beeper.py missed --days N` (same `--groups`) for Messenger, Instagram and other Beeper chats. If it fails, say so in one line and carry on with texts.
Present people first, then groups, texts and Beeper chats in one list sorted by wait. One line each: who · where (Texts, or the Beeper account label) · waiting how long · gist · ❓ if they asked something.
Then offer: "Want to knock some out? Pick names or say 'sprint'." For a sprint, prep the 3–5 easiest in as-if-they-asked mode (engine/RULES.md §6–7).
