// Shared test setup. Every test makes its own feed folder under the system temp folder,
// records it, and removes exactly that folder when the test ends, pass or fail.
// The people are made up (fixtures/people.json).
import { mkdtempSync, mkdirSync, rmSync, writeFileSync, readFileSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { request } from 'node:http'

export const HERE = dirname(fileURLToPath(import.meta.url))
export const PEOPLE = JSON.parse(readFileSync(join(HERE, 'fixtures/people.json'), 'utf8'))

export function tempRoot (t) {
  const root = mkdtempSync(join(tmpdir(), 'theseus-reply-board-test-'))
  t.after(() => { if (existsSync(root)) rmSync(root, { recursive: true, force: true }) })
  return root
}

export function makeFeed (t, people = PEOPLE) {
  const root = tempRoot(t)
  const dir = join(root, 'feed')
  mkdirSync(dir)
  for (const p of people) writeFileSync(join(dir, p.slug + '.json'), JSON.stringify(p, null, 2) + '\n', { mode: 0o600 })
  return { root, dir }
}

export const person = (slug, over = {}) => ({ ...structuredClone(PEOPLE.find(p => p.slug === slug)), ...over })

// A raw HTTP call, so tests can set any Host, Origin or header a browser would refuse to.
export function call (port, { method = 'GET', path = '/', headers = {}, body } = {}) {
  const all = { host: `127.0.0.1:${port}`, ...headers }
  for (const k of Object.keys(all)) if (all[k] === null) delete all[k] // null means leave the header out
  return new Promise((resolve, reject) => {
    const req = request({ host: '127.0.0.1', port, method, path, headers: all, setHost: false }, res => {
      const chunks = []
      res.on('data', c => chunks.push(c))
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8')
        let json = null
        try { json = JSON.parse(text) } catch {}
        resolve({ status: res.statusCode, headers: res.headers, text, json })
      })
    })
    req.on('error', reject)
    if (body !== undefined) req.write(typeof body === 'string' || Buffer.isBuffer(body) ? body : JSON.stringify(body))
    req.end()
  })
}
