// The server's security rules, each with a refusal test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync, chmodSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { makeFeed, call, HERE } from './helpers.mjs'
import { openFeed } from '../lib/feed.mjs'
import { createBoard, MAX_BODY_BYTES } from '../lib/http.mjs'

const TOKEN = 'made-up-test-token-made-up-test-token-0123'

async function start (t, people) {
  const { dir } = makeFeed(t, people)
  const board = createBoard({ feed: await openFeed(dir), token: TOKEN })
  const { port, url } = await board.listen(0)
  t.after(() => board.close())
  const origin = `http://127.0.0.1:${port}`
  const key = { 'x-reply-board-token': TOKEN }
  const get = (path, headers = {}) => call(port, { path, headers: { ...key, ...headers } })
  const put = (slug, body, headers = {}) => call(port, { method: 'PUT', path: `/api/people/${slug}`, headers: { ...key, origin, 'content-type': 'application/json', 'sec-fetch-site': 'same-origin', ...headers }, body })
  return { dir, board, port, url, origin, key, get, put }
}

test('it listens on 127.0.0.1 only, and the link carries the key in the fragment', async t => {
  const { board, url, port } = await start(t)
  assert.equal(board.server.address().address, '127.0.0.1')
  assert.equal(url, `http://127.0.0.1:${port}/#key=${TOKEN}`)
})

test('each run gets its own random key', async t => {
  const { dir } = makeFeed(t)
  const feed = await openFeed(dir)
  const a = createBoard({ feed }).token
  const b = createBoard({ feed }).token
  assert.notEqual(a, b)
  assert.ok(a.length >= 43)
})

test('a request with any other Host is refused (DNS rebinding)', async t => {
  const { port, get } = await start(t)
  for (const host of ['evil.example', `evil.example:${port}`, `127.0.0.1:${port + 1}`, '127.0.0.1', `0.0.0.0:${port}`, `localhost.evil.example:${port}`, `[::1]:${port}`, null]) {
    for (const path of ['/', '/api/people']) {
      const r = await get(path, { host })
      // Node itself answers 400 when there's no Host at all.
      assert.equal(r.status, host === null ? 400 : 421, `${host} ${path}`)
      assert.ok(!r.text.includes('Sam'), 'no data in the refusal')
    }
  }
  assert.equal((await get('/', { host: `localhost:${port}` })).status, 200)
  assert.equal((await get('/api/people', { host: `localhost:${port}` })).status, 200)
})

test('the data needs the key; the page itself holds no data', async t => {
  const { port, get } = await start(t)
  const page = await call(port, { path: '/' })
  assert.equal(page.status, 200)
  assert.ok(!page.text.includes('Sam Okafor'))
  assert.equal((await call(port, { path: '/api/people' })).status, 401)
  assert.equal((await call(port, { path: '/api/people/sam-okafor' })).status, 401)
  assert.equal((await get('/api/people', { 'x-reply-board-token': 'wrong' })).status, 401)
  assert.equal((await get('/api/people', { 'x-reply-board-token': TOKEN.slice(0, -1) + 'x' })).status, 401)
  assert.equal((await call(port, { path: `/api/people?key=${TOKEN}` })).status, 401, 'a key in the query string does not count')
  const ok = await get('/api/people')
  assert.equal(ok.status, 200)
  assert.equal(ok.json.people.length, 7)
})

test('a read from another site is refused even with the key', async t => {
  const { get } = await start(t)
  assert.equal((await get('/api/people', { 'sec-fetch-site': 'cross-site' })).status, 403)
  assert.equal((await get('/api/people', { 'sec-fetch-site': 'same-site' })).status, 403)
  assert.equal((await get('/api/people', { 'sec-fetch-site': 'same-origin' })).status, 200)
})

test('a save needs the key, the board\'s own origin and JSON (CSRF)', async t => {
  const { dir, get, put, origin, port } = await start(t)
  const original = readFileSync(join(dir, 'sam-okafor.json'), 'utf8')
  const { version } = (await get('/api/people/sam-okafor')).json
  const body = { version, done: true }
  const refusals = [
    [{ 'x-reply-board-token': null }, 401],
    [{ 'x-reply-board-token': 'wrong' }, 401],
    [{ origin: null }, 403],
    [{ origin: 'http://evil.example' }, 403],
    [{ origin: `http://localhost:${port}` }, 403], // doesn't match the Host it was sent to
    [{ origin: 'null' }, 403],
    [{ 'sec-fetch-site': 'cross-site' }, 403],
    [{ 'sec-fetch-site': 'same-site' }, 403],
    [{ 'content-type': 'text/plain' }, 415],
    [{ 'content-type': 'application/x-www-form-urlencoded' }, 415],
    [{ 'content-type': null }, 415],
  ]
  for (const [headers, status] of refusals) {
    const r = await put('sam-okafor', body, headers)
    assert.equal(r.status, status, JSON.stringify(headers))
  }
  assert.equal(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'), original)
  const ok = await put('sam-okafor', body, { origin })
  assert.equal(ok.status, 200)
  assert.equal(ok.json.record.done, true)
  assert.deepEqual(ok.json.record.saved.by, 'board')
})

test('there are no CORS headers, and OPTIONS is refused', async t => {
  const { port, get, put } = await start(t)
  const pre = await call(port, { method: 'OPTIONS', path: '/api/people/sam-okafor', headers: { origin: 'http://evil.example', 'access-control-request-method': 'PUT' } })
  assert.equal(pre.status, 405)
  const responses = [pre, await get('/'), await get('/api/people'), await call(port, { path: '/api/people' }), await put('sam-okafor', { version: 'a'.repeat(64), done: true })]
  for (const r of responses) {
    assert.ok(!Object.keys(r.headers).some(h => h.startsWith('access-control-')), 'no Access-Control headers')
  }
})

test('every response carries the security headers, and the page has no inline script or style', async t => {
  const { port, get } = await start(t)
  for (const path of ['/', '/board.js', '/board.css', '/api/people', '/nope']) {
    const r = await get(path)
    const csp = r.headers['content-security-policy']
    assert.match(csp, /default-src 'none'/, path)
    assert.match(csp, /script-src 'self'/)
    assert.match(csp, /connect-src 'self'/)
    assert.match(csp, /frame-ancestors 'none'/)
    assert.ok(!/unsafe-inline|unsafe-eval|https?:|\*/.test(csp), 'nothing external, nothing inline')
    assert.equal(r.headers['x-content-type-options'], 'nosniff')
    assert.equal(r.headers['referrer-policy'], 'no-referrer')
    assert.equal(r.headers['cache-control'], 'no-store')
  }
  const html = (await call(port, { path: '/' })).text
  for (const tag of html.match(/<script\b[^>]*>/g)) assert.match(tag, /src="\/board\.js"/)
  assert.ok(!/<script\b[^>]*>[^<]+<\/script>/.test(html), 'no inline script')
  assert.ok(!/\sstyle=|<style/.test(html), 'no inline style')
  assert.ok(!/\son[a-z]+=/.test(html), 'no inline event handlers')
})

test('only the fixed page files are served, and paths can\'t reach other files', async t => {
  const { get } = await start(t)
  for (const path of ['/../package.json', '/public/board.js', '/board.mjs', '/lib/feed.mjs', '/%2e%2e/package.json', '/etc/passwd', '/index.html', '/api', '/api/people/sam-okafor/extra', '/api/people/%2e%2e']) {
    const r = await get(path)
    assert.ok([404].includes(r.status), `${path} gave ${r.status}`)
  }
  for (const path of ['/api/people/..%2F..%2Fetc%2Fpasswd', '/api/people/Sam', '/api/people/sam_okafor', '/api/people/sam.okafor']) {
    assert.equal((await get(path)).status, 400, path)
  }
})

test('a save body over the size limit is refused', async t => {
  const { dir, put, get } = await start(t)
  const original = readFileSync(join(dir, 'sam-okafor.json'), 'utf8')
  const { version } = (await get('/api/people/sam-okafor')).json
  const big = JSON.stringify({ version, draft: 'x'.repeat(MAX_BODY_BYTES) })
  const r = await put('sam-okafor', big)
  assert.equal(r.status, 413)
  assert.equal(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'), original)
  assert.equal((await put('sam-okafor', { version, draft: 'x'.repeat(60_000) })).status, 413, 'the draft limit applies too')
  assert.equal((await put('sam-okafor', '{"version": ')).status, 400)
  assert.equal((await put('sam-okafor', { version, status: 'sent' })).status, 400)
})

test('a conflict comes back as 409 with the file as it is now', async t => {
  const { dir, put, get } = await start(t)
  const { version } = (await get('/api/people/sam-okafor')).json
  const changed = JSON.parse(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'))
  changed.status = 'draft-ready'
  writeFileSync(join(dir, 'sam-okafor.json'), JSON.stringify(changed))
  const r = await put('sam-okafor', { version, draft: 'mine' })
  assert.equal(r.status, 409)
  assert.equal(r.json.conflict, true)
  assert.match(r.json.message, /nothing was saved/)
  assert.equal(r.json.current.record.status, 'draft-ready')
  assert.equal(JSON.parse(readFileSync(join(dir, 'sam-okafor.json'), 'utf8')).draft.text, '')
})

test('unreadable files are listed with a reason, and the others still load', async t => {
  const { dir, get } = await start(t)
  writeFileSync(join(dir, 'broken.json'), '{ nope')
  const r = await get('/api/people')
  assert.equal(r.status, 200)
  assert.equal(r.json.people.filter(p => p.ok).length, 7)
  const broken = r.json.people.find(p => p.file === 'broken.json')
  assert.equal(broken.ok, false)
  assert.match(broken.reason, /valid JSON/)
  assert.equal((await get('/api/people/nobody')).status, 404)
})

test('the server never logs message text, even when a save fails', async t => {
  const { dir, put, get } = await start(t)
  const lines = []
  const orig = { log: console.log, error: console.error, warn: console.warn, info: console.info }
  for (const k of Object.keys(orig)) console[k] = (...a) => lines.push(a.join(' '))
  const secret = 'Made-up private words 7f3a'
  try {
    const { version } = (await get('/api/people/sam-okafor')).json
    assert.equal((await put('sam-okafor', { version, draft: secret })).status, 200)
    const v2 = (await get('/api/people/sam-okafor')).json.version
    chmodSync(dir, 0o500)
    try {
      const r = await put('sam-okafor', { version: v2, draft: secret + ' again', answers: { q1: secret } })
      assert.equal(r.status, 500)
      assert.match(r.json.message, /still on the page/)
    } finally { chmodSync(dir, 0o700) }
    await put('sam-okafor', { version: v2, draft: secret, status: secret })
    await put('sam-okafor', `{"broken": "${secret}`)
  } finally { Object.assign(console, orig) }
  assert.ok(lines.length >= 1, 'the failure was logged')
  for (const line of lines) {
    assert.ok(!line.includes(secret) && !line.includes('Sam'), `log line holds no message text: ${line}`)
  }
  assert.deepEqual(readdirSync(dir).filter(n => n.startsWith('.')), [], 'no temporary file left behind')
})

test('the page script never writes HTML from data', () => {
  const js = readFileSync(join(HERE, '../public/board.js'), 'utf8')
  for (const bad of ['innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'DOMParser', 'createContextualFragment', 'srcdoc']) {
    assert.ok(!js.includes(bad), `board.js uses ${bad}`)
  }
  assert.ok(!/setAttribute\(\s*['"]style/.test(js) && !/\.style\b/.test(js), 'no inline styles, which the CSP would block')
})
