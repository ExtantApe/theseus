# Reply board

Everyone waiting on a reply from you, with your drafts, as a page on 127.0.0.1. It never sends anything. How to use it, the feed format and the security rules are in [docs/reply-board.md](../../docs/reply-board.md).

```bash
node apps/reply-board/board.mjs --feed <folder>
```

| File | What it is |
|---|---|
| `board.mjs` | Starts the board: reads `--feed`, `--port` and `THESEUS_REPLY_FEED`, prints the link |
| `lib/http.mjs` | The server: Host, key and origin checks, security headers, the fixed list of page files |
| `lib/feed.mjs` | Reads and checks feed files, and saves the four fields the board may change |
| `lib/spans.mjs` | Finds where each value sits in a file, so a save replaces only those values |
| `public/` | The page: plain HTML, CSS and JavaScript, no dependencies |
| `test/` | `node --test apps/reply-board/test/*.test.mjs`, with made-up people |
| `e2e.mjs` | The page in a real browser: `node apps/reply-board/e2e.mjs` (`BOARD_BROWSER=webkit` or `chrome`, `SHOTS=<folder>` for screenshots) |
