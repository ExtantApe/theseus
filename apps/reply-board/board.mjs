#!/usr/bin/env node
// The reply board: node apps/reply-board/board.mjs --feed <folder> [--port <n>]
// The feed folder can also come from THESEUS_REPLY_FEED. Details: docs/reply-board.md
import { realpathSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { createBoard } from './lib/http.mjs'
import { openFeed, FeedError } from './lib/feed.mjs'

const HELP = `Reply board: the people waiting on a reply from you, with your drafts, on this Mac only.

  node apps/reply-board/board.mjs --feed <folder> [--port <number>]

  --feed <folder>   the folder of per-person files from Theseus
                    (or set THESEUS_REPLY_FEED)
  --port <number>   a fixed port; by default any free port is used

Nothing is ever sent from the board. It only reads and saves files in the feed folder.`

export function parseArgs (argv, env) {
  const out = { feed: null, port: 0, help: false }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    const [flag, inline] = a.startsWith('--') && a.includes('=') ? [a.slice(0, a.indexOf('=')), a.slice(a.indexOf('=') + 1)] : [a, undefined]
    const next = () => { const v = inline ?? argv[++i]; if (v === undefined || v === '') throw new FeedError('usage', `${flag} needs a value.`); return v }
    if (flag === '--help' || flag === '-h') out.help = true
    else if (flag === '--feed') out.feed = next()
    else if (flag === '--port') {
      const v = next()
      if (!/^\d+$/.test(v) || Number(v) > 65535) throw new FeedError('usage', `--port has to be a number from 0 to 65535, and ${v} isn't.`)
      out.port = Number(v)
    } else throw new FeedError('usage', `The board doesn't know ${a}. Run it with --help to see what it takes.`)
  }
  if (!out.feed && env.THESEUS_REPLY_FEED) out.feed = env.THESEUS_REPLY_FEED
  return out
}

async function main () {
  let args
  try { args = parseArgs(process.argv.slice(2), process.env) } catch (e) { console.error(e.message); process.exit(2) }
  if (args.help) { console.log(HELP); return }
  if (!args.feed) {
    console.error('The board needs to know where the feed folder is. Give it with --feed <folder>, or set THESEUS_REPLY_FEED.')
    process.exit(2)
  }
  let feed
  try { feed = await openFeed(args.feed) } catch (e) { console.error(e.message); process.exit(2) }
  const board = createBoard({ feed })
  let opened
  try { opened = await board.listen(args.port) } catch (e) {
    console.error(e.code === 'EADDRINUSE' ? `Port ${args.port} is already in use. Pick another with --port, or leave it out to use any free port.` : `The board couldn't start (${e.code || 'unknown error'}).`)
    process.exit(1)
  }
  console.log(`Reply board for ${feed.dir}\n\nOpen this link in your browser. It works only on this Mac, and only until you stop the board:\n\n  ${opened.url}\n\nPress Ctrl-C to stop.`)
  const stop = () => { board.close().then(() => process.exit(0)) }
  process.on('SIGINT', stop)
  process.on('SIGTERM', stop)
}

const invoked = (() => { try { return realpathSync(process.argv[1]) } catch { return null } })()
if (invoked === fileURLToPath(import.meta.url)) main()
