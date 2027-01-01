# ADR 0002: Theseus never sends on the user's behalf
**Status:** accepted · 2026-11-03
**Decision:** No messages, emails, Slack posts, comments or invites to other people, ever. Drafts only. `engine/tools/send_guard.py` refuses anything that sends, on every connector and in every session; a few known sending tools are also denied by name in the workspace settings. If the guard can't decide, the call is blocked.
**Why:** Theseus helps people live their lives; it doesn't live their lives for them. Trust is the product.
**Consequences:** features like "auto-reply" are out of scope. The app offers Copy and "Open in Messages", never Send.

**Update 2026-12-31:** a session running in a thread of the user's claude.ai project may reply in that thread to say it finished or got stuck. The send guard lets through one exact call, `mcp__hearthbot__post_message` with `text` and nothing else, to the normal permission rules. Attachments, messages to other sessions or to the project's assistant, and every other send stay refused. This counts as telling the user only in a project nobody else is in; the guard decides from the call alone and can't see who is in the project.
