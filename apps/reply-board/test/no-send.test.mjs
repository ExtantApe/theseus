// The board never sends anything. This fails if a send button, a message or email code path,
// or any outbound network call is added.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { spawn } from 'node:child_process'
import { makeFeed, call, HERE } from './helpers.mjs'
const allOf = (text, re) => { const out = []; let m; while ((m = re.exec(text))) out.push(m); return out }

const APP = join(HERE, '..')
const STUB = join(HERE, 'no-outbound.mjs')

function shipped (dir = APP) {
  const out = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (name === 'test' || name === 'node_modules' || name === 'e2e.mjs' || name === 'README.md') continue
    if (statSync(full).isDirectory()) out.push(...shipped(full))
    else out.push(full)
  }
  return out
}

const ALLOWED_IMPORTS = new Set(['node:http', 'node:crypto', 'node:fs', 'node:fs/promises', 'node:path', 'node:url', './lib/http.mjs', './lib/feed.mjs', './feed.mjs', './spans.mjs'])
const FORBIDDEN = [
  [/\b(https?|http2|net|tls|dgram)\.(request|get|connect|createConnection|createSocket)\b/, 'an outbound socket or HTTP client'],
  [/['"]node:(net|tls|dgram|dns|https|http2|child_process|worker_threads|cluster|inspector)['"]/, 'a module that can reach out or run programs'],
  [/\brequire\s*\(/, 'require, which skips the import check'],
  [/\bimport\s*\(/, 'a dynamic import, which skips the import check'],
  [/\b(XMLHttpRequest|WebSocket|EventSource|sendBeacon|RTCPeerConnection|SharedWorker|ServiceWorker|serviceWorker|Worker)\b/, 'a browser network or background API'],
  [/\b(window\.open|location\.(assign|replace)\s*\(|location\.href\s*=|postMessage)\b/, 'navigation or messaging that could carry data away'],
  [/['"`(=]\s*(mailto|sms|smsto|imessage|tel|facetime|slack|jira|whatsapp|tg|x-apple[\w.-]*):/i, 'a message or app link'],
  [/\b(osascript|AppleScript|nodemailer|smtp|sendmail|twilio|SendGrid)\b/i, 'a mail or message library'],
  [/\b(send|post)_?(Message|Mail|Email|Text|Reply|Slack|Sms|Imessage|Chat)\b/i, 'a send-like function'],
  [/\beval\s*\(|new Function\b/, 'code from strings'],
  [/<form\b/i, 'a form, which could submit somewhere'],
]

test('the board\'s files hold no send button, no message code and no outbound calls', () => {
  const files = shipped()
  assert.ok(files.length >= 7, 'the scan sees the app')
  for (const file of files) {
    const name = relative(APP, file)
    if (file.endsWith('.svg') || file.endsWith('.json')) continue
    const text = readFileSync(file, 'utf8')
    for (const [re, what] of FORBIDDEN) assert.ok(!re.test(text), `${name} has ${what}: ${text.match(re)?.[0]}`)
    for (const m of allOf(text, /^\s*import\s[^'"]*['"]([^'"]+)['"]/gm)) assert.ok(ALLOWED_IMPORTS.has(m[1]), `${name} imports ${m[1]}`)
    // Addresses: only the board's own 127.0.0.1, built from the request it answered.
    for (const m of allOf(text, /https?:\/\/[^\s'"`)]*/g)) assert.match(m[0], /^http:\/\/(127\.0\.0\.1|\$\{)/, `${name} names ${m[0]}`)
    // No button or control on the page says send.
    if (name.startsWith('public/')) assert.ok(!/>\s*Send\b|['"`]Send\b|aria-label="Send|\bid="send/.test(text), `${name} has a Send control`)
  }
  const js = readFileSync(join(APP, 'public/board.js'), 'utf8')
  assert.equal(js.match(/\bfetch\s*\(/g).length, 1, 'one fetch, inside api()')
  assert.match(js, /if \(!path\.startsWith\('\/api\/'\)\) throw/)
  for (const f of files.filter(f => f.endsWith('.mjs'))) assert.ok(!/\bfetch\s*\(/.test(readFileSync(f, 'utf8')), `${relative(APP, f)} calls fetch`)
  const pkg = JSON.parse(readFileSync(join(APP, 'package.json'), 'utf8'))
  assert.equal(pkg.dependencies, undefined, 'no dependencies')
  assert.equal(pkg.devDependencies, undefined, 'no dev dependencies')
})

function runBoard (t, args, env = {}) {
  const child = spawn(process.execPath, ['--import', STUB, ...args], { cwd: APP, env: { PATH: process.env.PATH, ...env }, stdio: ['ignore', 'pipe', 'pipe'] })
  let out = ''
  let err = ''
  child.stdout.on('data', d => { out += d })
  child.stderr.on('data', d => { err += d })
  const done = new Promise(resolve => child.on('exit', code => resolve(code)))
  t.after(async () => { if (child.exitCode === null) { child.kill('SIGTERM'); await done } })
  return { child, done, out: () => out, err: () => err }
}

test('the trap really catches outbound calls (so the next test means something)', async t => {
  const r = runBoard(t, ['-e', "try { fetch('http://127.0.0.1:9') } catch {} try { require('node:dns').lookup('example.com', () => {}) } catch {} try { require('node:net').connect(9, '127.0.0.1') } catch {} try { require('node:child_process').spawn('true') } catch {}"])
  await r.done
  assert.match(r.err(), /OUTBOUND fetch/)
  assert.match(r.err(), /OUTBOUND dns\.lookup/)
  assert.match(r.err(), /OUTBOUND net\.connect/)
  assert.match(r.err(), /OUTBOUND child_process\.spawn/)
})

test('a full session with every outbound call trapped: list, read, save, conflict, done', async t => {
  const { dir } = makeFeed(t)
  const r = runBoard(t, ['board.mjs', '--feed', dir])
  const url = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('board did not start: ' + r.err())), 5000)
    const look = () => { const m = /http:\/\/127\.0\.0\.1:(\d+)\/#key=([\w-]+)/.exec(r.out()); if (m) { clearTimeout(timer); resolve(m) } else setTimeout(look, 20) }
    look()
  })
  const port = Number(url[1])
  const key = { 'x-reply-board-token': url[2] }
  const write = { ...key, origin: `http://127.0.0.1:${port}`, 'content-type': 'application/json' }
  assert.equal((await call(port, { path: '/' })).status, 200)
  assert.equal((await call(port, { path: '/board.js' })).status, 200)
  const list = await call(port, { path: '/api/people', headers: key })
  assert.equal(list.status, 200)
  const sam = list.json.people.find(p => p.slug === 'sam-okafor')
  const saved = await call(port, { method: 'PUT', path: '/api/people/sam-okafor', headers: write, body: { version: sam.version, draft: 'Hi Sam', answers: { q1: 'No' } } })
  assert.equal(saved.status, 200)
  const conflict = await call(port, { method: 'PUT', path: '/api/people/sam-okafor', headers: write, body: { version: sam.version, done: true } })
  assert.equal(conflict.status, 409)
  const done = await call(port, { method: 'PUT', path: '/api/people/sam-okafor', headers: write, body: { version: saved.json.version, done: true } })
  assert.equal(done.status, 200)
  assert.equal((await call(port, { path: '/api/people/sam-okafor', headers: { ...key, host: 'evil.example' } })).status, 421)
  r.child.kill('SIGTERM')
  assert.equal(await r.done, 0)
  assert.ok(!/OUTBOUND/.test(r.err()), `the board tried to reach out: ${r.err()}`)
})

test('the board explains what to do when it has no feed folder', async t => {
  const none = runBoard(t, ['board.mjs'])
  assert.equal(await none.done, 2)
  assert.match(none.err(), /--feed <folder>, or set THESEUS_REPLY_FEED/)
  const { dir } = makeFeed(t)
  const viaEnv = runBoard(t, ['board.mjs'], { THESEUS_REPLY_FEED: dir })
  await new Promise(resolve => { const look = () => /#key=/.test(viaEnv.out()) ? resolve() : setTimeout(look, 20); look() })
  viaEnv.child.kill('SIGTERM')
  assert.equal(await viaEnv.done, 0)
  const bad = runBoard(t, ['board.mjs', '--feed', dir, '--port', 'abc'])
  assert.equal(await bad.done, 2)
  assert.match(bad.err(), /--port has to be a number/)
  const unknown = runBoard(t, ['board.mjs', '--send'])
  assert.equal(await unknown.done, 2)
  assert.match(unknown.err(), /doesn't know --send/)
})
