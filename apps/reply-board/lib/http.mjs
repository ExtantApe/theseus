// The board's web server. It listens on 127.0.0.1 only and answers only the page served
// from that same address. It has no way to send anything anywhere: it reads and writes
// files in the feed folder, and that's all.
import { createServer } from 'node:http'
import { randomBytes, timingSafeEqual } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { listPeople, readPerson, savePerson, publicView, validSlug, FeedError } from './feed.mjs'

export const MAX_BODY_BYTES = 1024 * 1024
export const TOKEN_HEADER = 'x-reply-board-token'

const PUBLIC = fileURLToPath(new URL('../public/', import.meta.url))
// Fixed list: no part of a request's path is ever used to find a file to serve.
const STATIC = {
  '/': ['index.html', 'text/html; charset=utf-8'],
  '/board.css': ['board.css', 'text/css; charset=utf-8'],
  '/board.js': ['board.js', 'text/javascript; charset=utf-8'],
  '/icon.svg': ['icon.svg', 'image/svg+xml'],
}

const CSP = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self'",
  "connect-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
].join('; ')

const SECURITY_HEADERS = {
  'Content-Security-Policy': CSP,
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'X-Frame-Options': 'DENY',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Resource-Policy': 'same-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
  'Cache-Control': 'no-store',
}

export function createBoard ({ feed, token = randomBytes(32).toString('base64url'), now } = {}) {
  let port = null
  const tokenBuf = Buffer.from(token)
  const files = new Map()

  const send = (res, status, body, type = 'application/json; charset=utf-8', extra = {}) => {
    const buf = Buffer.isBuffer(body) ? body : Buffer.from(typeof body === 'string' ? body : JSON.stringify(body))
    res.writeHead(status, { ...SECURITY_HEADERS, 'Content-Type': type, 'Content-Length': buf.length, ...extra })
    res.end(buf)
  }
  const refuse = (res, status, message, extra) => send(res, status, { error: true, message }, undefined, extra)

  const allowedHosts = () => [`127.0.0.1:${port}`, `localhost:${port}`]
  const tokenOk = req => {
    const got = req.headers[TOKEN_HEADER]
    if (typeof got !== 'string') return false
    const buf = Buffer.from(got)
    return buf.length === tokenBuf.length && timingSafeEqual(buf, tokenBuf)
  }
  const sameOrigin = req => {
    const origin = req.headers.origin
    if (typeof origin !== 'string' || origin !== `http://${req.headers.host}`) return false
    const site = req.headers['sec-fetch-site']
    return site === undefined || site === 'same-origin'
  }
  const crossSiteRead = req => {
    const site = req.headers['sec-fetch-site']
    return site !== undefined && site !== 'same-origin' && site !== 'none'
  }

  const readBody = req => new Promise((resolve, reject) => {
    const declared = Number(req.headers['content-length'])
    if (declared > MAX_BODY_BYTES) { reject(new FeedError('too-big', 'too big')); return }
    const chunks = []
    let size = 0
    req.on('data', c => {
      size += c.length
      if (size > MAX_BODY_BYTES) { reject(new FeedError('too-big', 'too big')); req.pause(); return }
      chunks.push(c)
    })
    req.on('end', () => resolve(Buffer.concat(chunks)))
    req.on('error', reject)
  })

  const handle = async (req, res) => {
    // DNS rebinding: a page from elsewhere can point its own name at 127.0.0.1, but it
    // can't make the browser send our Host.
    if (!allowedHosts().includes(req.headers.host)) return refuse(res, 421, 'This board only answers at 127.0.0.1 or localhost on its own port.')
    let path
    try { path = new URL(req.url, 'http://127.0.0.1').pathname } catch { return refuse(res, 400, 'That address isn\'t valid.') }

    // No CORS: a preflight gets a plain refusal with no Access-Control headers.
    if (req.method === 'OPTIONS') return refuse(res, 405, 'That isn\'t something the board does.', { Allow: 'GET, PUT' })

    if (STATIC[path]) {
      if (req.method !== 'GET' && req.method !== 'HEAD') return refuse(res, 405, 'Only GET works here.', { Allow: 'GET, HEAD' })
      const [name, type] = STATIC[path]
      if (!files.has(name)) files.set(name, await readFile(PUBLIC + name))
      return send(res, 200, files.get(name), type)
    }

    const m = /^\/api\/people(?:\/([^/]*))?$/.exec(path)
    if (!m) return refuse(res, 404, 'There\'s nothing here.')
    if (!tokenOk(req)) return refuse(res, 401, 'Open the board with the full link it showed in Terminal, including the part after the # sign.')
    if (crossSiteRead(req)) return refuse(res, 403, 'Only the board\'s own page can use this.')
    const slug = m[1]
    if (slug !== undefined && !validSlug(slug)) return refuse(res, 400, 'That name has characters the board doesn\'t accept.')

    if (req.method === 'GET') {
      if (slug === undefined) return send(res, 200, { feed: feed.dir, people: await listPeople(feed) })
      const p = await readPerson(feed, slug)
      if (p.missing) return refuse(res, 404, 'This person\'s file isn\'t in the feed folder any more.')
      return send(res, 200, publicView(p))
    }

    if (req.method === 'PUT' && slug !== undefined) {
      if (!sameOrigin(req)) return refuse(res, 403, 'Only the board\'s own page can save.')
      if (!/^application\/json(;|$)/.test(req.headers['content-type'] || '')) return refuse(res, 415, 'Saves have to be sent as JSON.')
      let body
      try { body = await readBody(req) } catch { res.setHeader('Connection', 'close'); return refuse(res, 413, 'That save is too big. Shorten the draft and try again.') }
      let change
      try { change = JSON.parse(body.toString('utf8')) } catch { return refuse(res, 400, 'The board sent something it couldn\'t read. Reload the page and try again.') }
      try {
        const result = await savePerson(feed, slug, change, now ? { now } : undefined)
        if (result.conflict) {
          return send(res, 409, { error: true, conflict: true, message: 'This was changed after you opened it, so nothing was saved.', current: result.current })
        }
        return send(res, 200, result.current)
      } catch (e) {
        if (e instanceof FeedError) {
          const status = { 'bad-request': 400, 'too-long': 413, 'bad-slug': 400, missing: 404 }[e.code] || 500
          if (status === 500) console.error(`reply board: save failed (${e.code})`)
          return refuse(res, status, e.message)
        }
        throw e
      }
    }

    return refuse(res, 405, 'That isn\'t something the board does.', { Allow: slug === undefined ? 'GET' : 'GET, PUT' })
  }

  const server = createServer((req, res) => {
    handle(req, res).catch(e => {
      // Never log request bodies or file contents, only what kind of failure it was.
      console.error(`reply board: request failed (${e?.code || e?.name || 'error'})`)
      if (!res.headersSent) refuse(res, 500, 'Something went wrong on the board. Your edits are still on the page; try again.')
      else res.destroy()
    })
  })
  server.requestTimeout = 30_000
  server.headersTimeout = 10_000

  return {
    server,
    token,
    listen: (wanted = 0) => new Promise((resolve, reject) => {
      server.once('error', reject)
      server.listen(wanted, '127.0.0.1', () => {
        server.off('error', reject)
        port = server.address().port
        resolve({ port, url: `http://127.0.0.1:${port}/#key=${token}` })
      })
    }),
    close: () => new Promise(resolve => { server.closeAllConnections?.(); server.close(() => resolve()) }),
  }
}
