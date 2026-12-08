// The feed folder: one JSON file per person, written by Theseus. The board reads every file,
// and writes back only a person's draft text, their answers, done, saved and updated.
// Every other byte of the file stays as it was, including keys the board doesn't know.
import { createHash, randomBytes } from 'node:crypto'
import { constants as C } from 'node:fs'
import { lstat, open, readdir, realpath, rename, unlink, stat } from 'node:fs/promises'
import { join } from 'node:path'
import { parseWithSpans, member, applyEdits, SpanError } from './spans.mjs'

export const SLUG = /^[a-z0-9-]+$/
export const MAX_SLUG = 100
export const MAX_FILE_BYTES = 2 * 1024 * 1024
export const MAX_DRAFT_CHARS = 50_000
export const MAX_ANSWER_CHARS = 5_000
export const CHANNELS = ['text', 'email', 'slack', 'jira']
export const STATUSES = ['needs-input', 'draft-ready', 'ready-to-send', 'sent', 'waiting-on-them']

export class FeedError extends Error {
  constructor (code, message) { super(message); this.code = code }
}

export async function openFeed (dir) {
  if (!dir) throw new FeedError('no-feed', 'No feed folder was given.')
  let real
  try { real = await realpath(dir) } catch { throw new FeedError('no-feed', `The feed folder ${dir} doesn't exist.`) }
  const s = await stat(real)
  if (!s.isDirectory()) throw new FeedError('no-feed', `${dir} is a file, and the feed has to be a folder.`)
  const feed = { dir: real, locks: new Map() }
  await clearStaleTemp(feed)
  return feed
}

// The board's own temporary files, named exactly as savePerson names them.
export const TEMP_NAME = /^\.[a-z0-9-]{1,100}\.json\.[0-9a-f]{12}\.tmp$/
export const STALE_TEMP_MS = 60_000

// A save that was cut off (the Mac lost power mid-write) can leave one of the board's
// temporary files behind. On start, the board removes those it would have made, if they're
// ordinary files over a minute old. Nothing else in the folder is touched.
export async function clearStaleTemp (feed, now = Date.now()) {
  let removed = 0
  for (const name of await readdir(feed.dir)) {
    if (!TEMP_NAME.test(name)) continue
    const file = join(feed.dir, name)
    try {
      const info = await lstat(file)
      if (!info.isFile() || now - info.mtimeMs < STALE_TEMP_MS) continue
      await unlink(file)
      removed++
    } catch {}
  }
  return removed
}

export const validSlug = slug => typeof slug === 'string' && slug.length <= MAX_SLUG && SLUG.test(slug)

const isStr = v => typeof v === 'string'
const isDay = v => isStr(v) && /^\d{4}-\d{2}-\d{2}(T[0-9:.]+(Z|[+-]\d{2}:\d{2})?)?$/.test(v) && !Number.isNaN(Date.parse(v.length === 10 ? v + 'T12:00:00' : v))

// Returns the first thing wrong with a record, in words a person can act on, or null.
export function problemWith (r, slug) {
  if (!r || typeof r !== 'object' || Array.isArray(r)) return 'The file holds something other than one person.'
  if (r.slug !== slug) return `The "slug" inside the file doesn't match its file name (${slug}.json).`
  if (!isStr(r.name) || !r.name.trim()) return 'The "name" field is missing.'
  if (!CHANNELS.includes(r.channel)) return `The "channel" field has to be one of ${CHANNELS.join(', ')}.`
  if (!STATUSES.includes(r.status)) return `The "status" field has to be one of ${STATUSES.join(', ')}.`
  if (!isDay(r.waitingSince)) return 'The "waitingSince" field has to be a date like 2026-12-01.'
  if (!isStr(r.summary)) return 'The "summary" field is missing.'
  if (!isStr(r.fullSummary)) return 'The "fullSummary" field is missing.'
  if (!r.draft || typeof r.draft !== 'object' || !isStr(r.draft.path) || !isStr(r.draft.text)) return 'The "draft" field needs a "path" and a "text".'
  if (typeof r.done !== 'boolean') return 'The "done" field has to be true or false.'
  if (!Array.isArray(r.openQuestions)) return 'The "openQuestions" field has to be a list.'
  const ids = new Set()
  for (const q of r.openQuestions) {
    if (!q || !isStr(q.id) || !q.id || !isStr(q.text) || !isStr(q.answer)) return 'Each open question needs an "id", a "text" and an "answer".'
    if (ids.has(q.id)) return `Two open questions share the id "${q.id}".`
    ids.add(q.id)
  }
  if (!Array.isArray(r.suggestions) || r.suggestions.some(s => !s || !isStr(s.id) || !isStr(s.text))) return 'Each suggestion needs an "id" and a "text".'
  if (r.saved !== null && (!r.saved || typeof r.saved !== 'object' || !isStr(r.saved.at) || !isStr(r.saved.by))) return 'The "saved" field has to be empty (null) or have "at" and "by".'
  if (!isStr(r.updated)) return 'The "updated" field is missing.'
  return null
}

const versionOf = bytes => createHash('sha256').update(bytes).digest('hex')

// Reads one person's file without following links. Anything odd comes back as
// { ok: false, reason } so the page can show it instead of hiding it.
export async function readPerson (feed, slug) {
  if (!validSlug(slug)) return { ok: false, slug, reason: 'That name has characters the board doesn\'t accept.' }
  const file = join(feed.dir, slug + '.json')
  let info
  try { info = await lstat(file) } catch { return { ok: false, slug, missing: true, reason: 'The file isn\'t in the feed folder any more.' } }
  if (info.isSymbolicLink()) return { ok: false, slug, reason: 'This file is a link to somewhere else, so the board won\'t open it.' }
  if (!info.isFile()) return { ok: false, slug, reason: 'This isn\'t an ordinary file.' }
  let fh
  try {
    fh = await open(file, C.O_RDONLY | C.O_NOFOLLOW | C.O_NONBLOCK)
    const s = await fh.stat()
    if (!s.isFile()) return { ok: false, slug, reason: 'This isn\'t an ordinary file.' }
    if (s.size > MAX_FILE_BYTES) return { ok: false, slug, reason: 'The file is larger than 2 MB, which is too big to be one person.' }
    const bytes = await fh.readFile()
    if (bytes.length > MAX_FILE_BYTES) return { ok: false, slug, reason: 'The file is larger than 2 MB, which is too big to be one person.' }
    let text
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes) } catch { return { ok: false, slug, reason: 'The file isn\'t plain UTF-8 text.' } }
    // The decoder drops a leading byte order mark; it's put back on save so the file keeps it.
    const bom = bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf
    let tree
    try { tree = parseWithSpans(text) } catch (e) {
      const reason = e instanceof SpanError ? `The file is ambiguous: ${e.message}.` : e instanceof RangeError ? 'The file is too deeply nested to read.' : 'The file isn\'t valid JSON.'
      return { ok: false, slug, reason }
    }
    const record = JSON.parse(text)
    const problem = problemWith(record, slug)
    if (problem) return { ok: false, slug, reason: problem }
    return { ok: true, slug, record, version: versionOf(bytes), text, tree, bom, mode: s.mode & 0o777 }
  } catch (e) {
    return { ok: false, slug, reason: e.code === 'ELOOP' ? 'This file is a link to somewhere else, so the board won\'t open it.' : 'The file couldn\'t be opened.' }
  } finally {
    await fh?.close()
  }
}

// Everyone in the feed. Files that start with a dot are skipped (the board's own temporary
// files look like that), and so is anything that isn't .json.
export async function listPeople (feed) {
  const names = (await readdir(feed.dir)).filter(n => n.endsWith('.json') && !n.startsWith('.')).sort()
  const out = []
  for (const name of names) {
    const slug = name.slice(0, -5)
    if (!validSlug(slug)) { out.push({ ok: false, slug: null, file: name, reason: 'The file name has characters the board doesn\'t accept. Names use only a to z, 0 to 9 and hyphens.' }); continue }
    const p = await readPerson(feed, slug)
    if (p.missing) continue
    out.push(publicView(p, name))
  }
  return out
}

export const publicView = (p, file = p.slug + '.json') => p.ok
  ? { ok: true, slug: p.slug, file, version: p.version, record: p.record }
  : { ok: false, slug: p.slug, file, reason: p.reason }

const ALLOWED_CHANGE = new Set(['version', 'draft', 'answers', 'done'])

// Checks what the page sent. Throws a FeedError with words for the page.
export function checkChange (change) {
  if (!change || typeof change !== 'object' || Array.isArray(change)) throw new FeedError('bad-request', 'The board sent something it shouldn\'t have. Reload the page and try again.')
  for (const k of Object.keys(change)) if (!ALLOWED_CHANGE.has(k)) throw new FeedError('bad-request', `The board can't change "${k}".`)
  if (!isStr(change.version) || !/^[0-9a-f]{64}$/.test(change.version)) throw new FeedError('bad-request', 'The save was missing which version of the file it started from. Reload the page and try again.')
  if ('draft' in change) {
    if (!isStr(change.draft)) throw new FeedError('bad-request', 'The draft has to be text.')
    if (change.draft.length > MAX_DRAFT_CHARS) throw new FeedError('too-long', `The draft is longer than ${MAX_DRAFT_CHARS.toLocaleString('en-US')} characters. Shorten it and save again.`)
  }
  if ('answers' in change) {
    const a = change.answers
    if (!a || typeof a !== 'object' || Array.isArray(a)) throw new FeedError('bad-request', 'The answers have to be a list of question ids and text.')
    for (const [id, text] of Object.entries(a)) {
      if (!isStr(text)) throw new FeedError('bad-request', 'Each answer has to be text.')
      if (text.length > MAX_ANSWER_CHARS) throw new FeedError('too-long', `An answer is longer than ${MAX_ANSWER_CHARS.toLocaleString('en-US')} characters. Shorten it and save again.`)
      if (!id) throw new FeedError('bad-request', 'An answer is missing its question.')
    }
  }
  if ('done' in change && typeof change.done !== 'boolean') throw new FeedError('bad-request', 'Done has to be yes or no.')
  if (!('draft' in change) && !('answers' in change) && !('done' in change)) throw new FeedError('bad-request', 'There was nothing to save.')
}

// Builds the new file text from the old one, touching only the allowed values.
export function editText (current, change, now) {
  const { text, tree, record } = current
  const edits = []
  if ('draft' in change && change.draft !== record.draft.text) {
    edits.push({ node: member(member(tree, 'draft'), 'text'), json: JSON.stringify(change.draft) })
  }
  if ('answers' in change) {
    const qs = member(tree, 'openQuestions').items
    for (const [id, answer] of Object.entries(change.answers)) {
      const idx = record.openQuestions.findIndex(q => q.id === id)
      if (idx < 0) throw new FeedError('bad-request', 'One of the answers is for a question that isn\'t in the file any more. Reload to see the current questions.')
      if (record.openQuestions[idx].answer === answer) continue
      edits.push({ node: member(qs[idx], 'answer'), json: JSON.stringify(answer) })
    }
  }
  if ('done' in change && change.done !== record.done) edits.push({ node: member(tree, 'done'), json: JSON.stringify(change.done) })
  const at = now().toISOString()
  edits.push({ node: member(tree, 'saved'), json: JSON.stringify({ at, by: 'board' }) })
  edits.push({ node: member(tree, 'updated'), json: JSON.stringify(at) })
  return applyEdits(text, edits)
}

async function withLock (feed, slug, fn) {
  const prev = feed.locks.get(slug) || Promise.resolve()
  let release
  const mine = new Promise(resolve => { release = resolve })
  const chained = prev.then(() => mine)
  feed.locks.set(slug, chained)
  await prev
  try { return await fn() } finally {
    release()
    if (feed.locks.get(slug) === chained) feed.locks.delete(slug)
  }
}

// Saves a change. If the file changed on disk since the page read it, nothing is written and
// the result says so, with the file as it is now.
export async function savePerson (feed, slug, change, { now = () => new Date() } = {}) {
  if (!validSlug(slug)) throw new FeedError('bad-slug', 'That name has characters the board doesn\'t accept.')
  checkChange(change)
  return withLock(feed, slug, async () => {
    const current = await readPerson(feed, slug)
    if (!current.ok) {
      if (current.missing) throw new FeedError('missing', 'This person\'s file isn\'t in the feed folder any more, so nothing was saved.')
      return { conflict: true, current: publicView(current) }
    }
    if (current.version !== change.version) return { conflict: true, current: publicView(current) }
    const next = editText(current, change, now)
    const nextBytes = Buffer.concat([current.bom ? Buffer.from([0xef, 0xbb, 0xbf]) : Buffer.alloc(0), Buffer.from(next, 'utf8')])
    if (nextBytes.length > MAX_FILE_BYTES) throw new FeedError('too-long', 'Saving this would make the file bigger than 2 MB, and the board couldn\'t open it again. Nothing was saved. Shorten the draft or answers and save again.')
    const nextRecord = JSON.parse(next)
    if (problemWith(nextRecord, slug)) throw new FeedError('internal', 'The board made a change it couldn\'t check, so nothing was saved.')
    const file = join(feed.dir, slug + '.json')
    const tmp = join(feed.dir, `.${slug}.json.${randomBytes(6).toString('hex')}.tmp`)
    let fh
    try {
      fh = await open(tmp, C.O_WRONLY | C.O_CREAT | C.O_EXCL | C.O_NOFOLLOW, 0o600)
      await fh.chmod(0o600)
      await fh.writeFile(nextBytes)
      await fh.sync()
      await fh.close()
      fh = null
      // Look once more just before the swap, in case something wrote the file meanwhile.
      const again = await readPerson(feed, slug)
      if (!again.ok || again.version !== change.version) {
        await unlink(tmp)
        return { conflict: true, current: publicView(again) }
      }
      await rename(tmp, file)
    } catch (e) {
      await fh?.close().catch(() => {})
      await unlink(tmp).catch(() => {})
      throw new FeedError('write-failed', `The file couldn't be saved (${e.code || 'unknown error'}). Your edits are still on the page; try Save again.`)
    }
    return { conflict: false, current: { ok: true, slug, file: slug + '.json', version: versionOf(nextBytes), record: nextRecord } }
  })
}
