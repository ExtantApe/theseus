// The feed contract: what the board reads, what it may write, and what it leaves alone.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { writeFileSync, readFileSync, statSync, readdirSync, symlinkSync, mkdirSync, chmodSync, utimesSync } from 'node:fs'
import { join } from 'node:path'
import { makeFeed, person, tempRoot } from './helpers.mjs'
import { openFeed, listPeople, readPerson, savePerson, FeedError, MAX_DRAFT_CHARS, MAX_ANSWER_CHARS, MAX_FILE_BYTES } from '../lib/feed.mjs'
import { parseWithSpans, applyEdits, member, SpanError } from '../lib/spans.mjs'

const NOW = new Date('2026-12-08T15:04:05.000Z')
const now = () => NOW

// A feed file written by hand, with keys the board doesn't know, odd spacing, escapes, a
// number JavaScript can't hold exactly and no newline at the end. Each {{…}} is one of the
// values the board may change.
const TEMPLATE = `{
\t"schema": 3,  "slug": "sam-okafor",
  "name": "Sam Okafor", "channel": "email", "status": "needs-input",
  "waitingSince": "2026-11-03",
  "summary": "Caf\\u00e9 backups", "fullSummary": "Sam asked\\twhy.",
  "big": 12345678901234567890, "ratio": 1.50, "nested": {"keep": [1, 2.0, {"x": null}], "emoji": "\\ud83d\\ude00"},
  "draft": {"path": "replies/sam-okafor/draft.txt", "text": {{draft}}, "source": "theseus"},
  "done": {{done}},
  "openQuestions": [
    {"id": "q1", "text": "Settings?", "answer": {{a1}}, "asked": "2026-11-04"},
    {"id": "q2", "text": "Wait?", "answer": {{a2}}}
  ],
  "suggestions": [{"id": "s1", "text": "Apologise first.", "weight": 0.25}],
  "saved": {{saved}},
  "updated": {{updated}},
  "x-theseus": {"run": "abc", "order": ["z", "a"]}
}`
const fill = v => TEMPLATE.replace(/\{\{(\w+)\}\}/g, (_, k) => v[k])
const ORIGINAL = { draft: '"caf\\u00e9"', done: 'false', a1: '""', a2: '"later"', saved: 'null', updated: '"2026-12-02T09:00:00Z"' }

async function feedWith (t, text, slug = 'sam-okafor') {
  const { dir } = makeFeed(t, [])
  writeFileSync(join(dir, slug + '.json'), text, { mode: 0o600 })
  return { dir, feed: await openFeed(dir) }
}

test('a save changes only draft text, answers, done, saved and updated, and keeps every other byte', async t => {
  const { dir, feed } = await feedWith(t, fill(ORIGINAL))
  const before = await readPerson(feed, 'sam-okafor')
  assert.equal(before.ok, true, before.reason)
  const r = await savePerson(feed, 'sam-okafor', { version: before.version, draft: 'Hi Sam,\n"thanks"', answers: { q1: 'No' }, done: true }, { now })
  assert.equal(r.conflict, false)
  const stamp = JSON.stringify(NOW.toISOString())
  const expected = fill({ ...ORIGINAL, draft: JSON.stringify('Hi Sam,\n"thanks"'), a1: '"No"', done: 'true', saved: `{"at":${stamp},"by":"board"}`, updated: stamp })
  assert.equal(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'), expected)
  assert.equal(r.current.record.big, 12345678901234567890)
  assert.deepEqual(r.current.record['x-theseus'], { run: 'abc', order: ['z', 'a'] })
})

test('a value sent back unchanged keeps its original spelling in the file', async t => {
  const { dir, feed } = await feedWith(t, fill(ORIGINAL))
  const before = await readPerson(feed, 'sam-okafor')
  await savePerson(feed, 'sam-okafor', { version: before.version, draft: 'café', answers: { q2: 'later' }, done: false }, { now })
  const text = readFileSync(join(dir, 'sam-okafor.json'), 'utf8')
  assert.match(text, /"text": "caf\\u00e9"/)
  assert.match(text, /"answer": "later"/)
  assert.match(text, /"done": false/)
})

test('the board refuses to change anything outside its four fields', async t => {
  const { dir, feed } = await feedWith(t, fill(ORIGINAL))
  const original = readFileSync(join(dir, 'sam-okafor.json'), 'utf8')
  const { version } = await readPerson(feed, 'sam-okafor')
  for (const key of ['status', 'summary', 'fullSummary', 'suggestions', 'name', 'slug', 'channel', 'waitingSince', 'saved', 'updated', 'openQuestions', 'x-theseus', '__proto__']) {
    const change = JSON.parse(`{"version": "${version}", ${JSON.stringify(key)}: "changed"}`)
    await assert.rejects(savePerson(feed, 'sam-okafor', change, { now }), e => e instanceof FeedError && e.code === 'bad-request', key)
  }
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, draft: 5 }, { now }), FeedError)
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, done: 'yes' }, { now }), FeedError)
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, answers: ['x'] }, { now }), FeedError)
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, answers: { q1: 7 } }, { now }), FeedError)
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, answers: { q9: 'new question' } }, { now }), /isn't in the file/)
  await assert.rejects(savePerson(feed, 'sam-okafor', { version }, { now }), /nothing to save/)
  await assert.rejects(savePerson(feed, 'sam-okafor', { draft: 'x' }, { now }), /which version/)
  await assert.rejects(savePerson(feed, 'sam-okafor', null, { now }), FeedError)
  assert.equal(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'), original)
})

test('text fields have size limits', async t => {
  const { dir, feed } = await feedWith(t, fill(ORIGINAL))
  const original = readFileSync(join(dir, 'sam-okafor.json'), 'utf8')
  const { version } = await readPerson(feed, 'sam-okafor')
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, draft: 'x'.repeat(MAX_DRAFT_CHARS + 1) }, { now }), e => e.code === 'too-long')
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, answers: { q1: 'x'.repeat(MAX_ANSWER_CHARS + 1) } }, { now }), e => e.code === 'too-long')
  assert.equal(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'), original)
  const ok = await savePerson(feed, 'sam-okafor', { version, draft: 'x'.repeat(MAX_DRAFT_CHARS) }, { now })
  assert.equal(ok.conflict, false)
})

test('a file changed on disk since it was read is not overwritten', async t => {
  const { dir, feed } = await feedWith(t, fill(ORIGINAL))
  const { version } = await readPerson(feed, 'sam-okafor')
  const theirs = fill({ ...ORIGINAL, draft: '"Theseus wrote a new draft"' })
  writeFileSync(join(dir, 'sam-okafor.json'), theirs)
  const r = await savePerson(feed, 'sam-okafor', { version, draft: 'mine' }, { now })
  assert.equal(r.conflict, true)
  assert.equal(r.current.record.draft.text, 'Theseus wrote a new draft')
  assert.equal(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'), theirs)
  const again = await savePerson(feed, 'sam-okafor', { version: r.current.version, draft: 'mine' }, { now })
  assert.equal(again.conflict, false)
})

test('two saves from the same version: one wins, the other gets a conflict', async t => {
  const { feed } = await feedWith(t, fill(ORIGINAL))
  const { version } = await readPerson(feed, 'sam-okafor')
  const results = await Promise.all([
    savePerson(feed, 'sam-okafor', { version, draft: 'first' }, { now }),
    savePerson(feed, 'sam-okafor', { version, draft: 'second' }, { now }),
  ])
  assert.deepEqual(results.map(r => r.conflict).sort(), [false, true])
})

test('saves are atomic, leave no temporary files and keep the file private (0600)', async t => {
  const { dir, feed } = await feedWith(t, fill(ORIGINAL))
  chmodSync(join(dir, 'sam-okafor.json'), 0o644)
  const { version } = await readPerson(feed, 'sam-okafor')
  await savePerson(feed, 'sam-okafor', { version, done: true }, { now })
  assert.equal(statSync(join(dir, 'sam-okafor.json')).mode & 0o777, 0o600)
  assert.deepEqual(readdirSync(dir), ['sam-okafor.json'])
})

test('a failed write leaves the file as it was and removes its temporary file', async t => {
  const { dir, feed } = await feedWith(t, fill(ORIGINAL))
  const original = readFileSync(join(dir, 'sam-okafor.json'), 'utf8')
  const { version } = await readPerson(feed, 'sam-okafor')
  chmodSync(dir, 0o500)
  try {
    await assert.rejects(savePerson(feed, 'sam-okafor', { version, done: true }, { now }), e => e.code === 'write-failed' && /still on the page/.test(e.message))
  } finally {
    chmodSync(dir, 0o700) // so the cleanup can remove it
  }
  assert.equal(readFileSync(join(dir, 'sam-okafor.json'), 'utf8'), original)
  assert.deepEqual(readdirSync(dir), ['sam-okafor.json'])
})

test('every fixture person round-trips: unknown keys survive and only allowed fields change', async t => {
  const people = ['alex-rivera', 'sam-okafor', 'priya-nair', 'chris-dalton'].map(s => person(s, { 'x-extra': { from: 'a later Theseus', list: [1, 2] } }))
  const { dir } = makeFeed(t, people)
  const feed = await openFeed(dir)
  for (const p of people) {
    const before = await readPerson(feed, p.slug)
    const answers = Object.fromEntries(p.openQuestions.map(q => [q.id, q.answer + ' (edited)']))
    const r = await savePerson(feed, p.slug, { version: before.version, draft: p.draft.text + '\nP.S.', answers, done: !p.done }, { now })
    const after = JSON.parse(readFileSync(join(dir, p.slug + '.json'), 'utf8'))
    const expected = structuredClone(p)
    expected.draft.text += '\nP.S.'
    for (const q of expected.openQuestions) q.answer += ' (edited)'
    expected.done = !p.done
    expected.saved = { at: NOW.toISOString(), by: 'board' }
    expected.updated = NOW.toISOString()
    assert.deepEqual(after, expected, p.slug)
    assert.deepEqual(Object.keys(after), Object.keys(expected), 'key order stays')
    assert.equal(r.current.version.length, 64)
  }
})

test('a missing "saved" key is not added by accident elsewhere; the record must have it', async t => {
  const p = person('mei-tanaka')
  delete p.saved
  const { dir } = makeFeed(t, [p])
  const r = await readPerson(await openFeed(dir), 'mei-tanaka')
  assert.equal(r.ok, false)
  assert.match(r.reason, /saved/)
})

test('malformed files show as unreadable, and everyone else still shows', async t => {
  const { dir } = makeFeed(t, [person('alex-rivera'), person('mei-tanaka')])
  const outside = join(tempRoot(t), 'elsewhere.json')
  writeFileSync(outside, JSON.stringify(person('sam-okafor', { slug: 'linked' })))
  const bad = {
    'not-json': '{"slug": "not-json",',
    'wrong-slug': JSON.stringify(person('alex-rivera')),
    'no-name': JSON.stringify(person('alex-rivera', { slug: 'no-name', name: '' })),
    'bad-status': JSON.stringify(person('alex-rivera', { slug: 'bad-status', status: 'sending' })),
    'bad-channel': JSON.stringify(person('alex-rivera', { slug: 'bad-channel', channel: 'fax' })),
    'bad-date': JSON.stringify(person('alex-rivera', { slug: 'bad-date', waitingSince: 'last week' })),
    'bad-done': JSON.stringify(person('alex-rivera', { slug: 'bad-done', done: 'no' })),
    'bad-question': JSON.stringify(person('alex-rivera', { slug: 'bad-question', openQuestions: [{ id: 'q1', text: 'x' }] })),
    'same-question': JSON.stringify(person('alex-rivera', { slug: 'same-question', openQuestions: [{ id: 'q1', text: 'a', answer: '' }, { id: 'q1', text: 'b', answer: '' }] })),
    'a-list': '[1, 2]',
    'two-dones': JSON.stringify(person('alex-rivera', { slug: 'two-dones' })).replace('"done":false', '"done":false,"done":true'),
  }
  for (const [slug, text] of Object.entries(bad)) writeFileSync(join(dir, slug + '.json'), text)
  writeFileSync(join(dir, 'not-utf8.json'), Buffer.from([0x7b, 0xff, 0xfe, 0x7d]))
  writeFileSync(join(dir, 'too-big.json'), Buffer.alloc(2 * 1024 * 1024 + 1, 0x20))
  writeFileSync(join(dir, 'Bad Name.json'), JSON.stringify(person('alex-rivera')))
  writeFileSync(join(dir, '.sam-okafor.json.abc.tmp'), 'half a file')
  writeFileSync(join(dir, 'notes.txt'), 'not part of the feed')
  symlinkSync(outside, join(dir, 'linked.json'))
  symlinkSync(join(dir, 'alex-rivera.json'), join(dir, 'inside-link.json'))
  mkdirSync(join(dir, 'a-folder.json'))

  const list = await listPeople(await openFeed(dir))
  const ok = list.filter(p => p.ok).map(p => p.slug)
  assert.deepEqual(ok, ['alex-rivera', 'mei-tanaka'])
  const unreadable = Object.fromEntries(list.filter(p => !p.ok).map(p => [p.file, p.reason]))
  for (const slug of Object.keys(bad)) assert.ok(unreadable[slug + '.json'], `${slug} is listed as unreadable`)
  assert.match(unreadable['two-dones.json'], /appears twice/)
  assert.match(unreadable['not-utf8.json'], /UTF-8/)
  assert.match(unreadable['too-big.json'], /2 MB/)
  assert.match(unreadable['Bad Name.json'], /a to z/)
  assert.match(unreadable['linked.json'], /link/)
  assert.match(unreadable['inside-link.json'], /link/)
  assert.match(unreadable['a-folder.json'], /ordinary file/)
  assert.ok(!list.some(p => p.file.startsWith('.') || p.file === 'notes.txt'), 'temporary and other files are skipped')
  for (const p of list.filter(p => !p.ok)) assert.equal(p.record, undefined, 'nothing from an unreadable file is passed on')
})

test('a symlinked file is never written through', async t => {
  const { dir } = makeFeed(t, [])
  const outside = join(tempRoot(t), 'target.json')
  const text = JSON.stringify(person('sam-okafor'))
  writeFileSync(outside, text)
  symlinkSync(outside, join(dir, 'sam-okafor.json'))
  const feed = await openFeed(dir)
  const r = await savePerson(feed, 'sam-okafor', { version: 'a'.repeat(64), done: true }, { now })
  assert.equal(r.conflict, true)
  assert.equal(r.current.ok, false)
  assert.equal(readFileSync(outside, 'utf8'), text)
})

test('slugs outside a-z, 0-9 and hyphens are refused, so no path can leave the feed folder', async t => {
  const { dir } = makeFeed(t)
  const feed = await openFeed(dir)
  for (const slug of ['../sam-okafor', '..', 'sam/okafor', 'Sam', 'sam_okafor', 'sam.okafor', '', 'sam okafor', '%2e%2e', 'a'.repeat(101)]) {
    const r = await readPerson(feed, slug)
    assert.equal(r.ok, false, slug)
    await assert.rejects(savePerson(feed, slug, { version: 'a'.repeat(64), done: true }, { now }), e => e.code === 'bad-slug', slug)
  }
})

test('the feed folder has to exist and be a folder', async t => {
  const root = tempRoot(t)
  await assert.rejects(openFeed(join(root, 'nope')), /doesn't exist/)
  writeFileSync(join(root, 'file'), '')
  await assert.rejects(openFeed(join(root, 'file')), /has to be a folder/)
  await assert.rejects(openFeed(''), /No feed folder/)
})

test('the span reader matches JSON.parse, splices in place and refuses duplicate keys', () => {
  const text = '{ "a" : [1, {"b": "x\\"y"}], "c": {}, "d": "\\u00e9" }'
  const tree = parseWithSpans(text)
  assert.equal(text.slice(member(tree, 'a').start, member(tree, 'a').end), '[1, {"b": "x\\"y"}]')
  assert.equal(applyEdits(text, [{ node: member(member(tree, 'a').items[1], 'b'), json: '"z"' }]), '{ "a" : [1, {"b": "z"}], "c": {}, "d": "\\u00e9" }')
  assert.equal(applyEdits(text, [{ object: member(tree, 'c'), key: 'new', json: '1' }]), '{ "a" : [1, {"b": "x\\"y"}], "c": {"new": 1}, "d": "\\u00e9" }')
  assert.throws(() => parseWithSpans('{"a": 1, "a": 2}'), SpanError)
  assert.throws(() => parseWithSpans('{"a": 1,}'), SyntaxError)
})

test('a save that would push the file over 2 MB is refused, so nobody gets locked out', async t => {
  const p = person('sam-okafor', { 'x-history': 'h'.repeat(MAX_FILE_BYTES - 30_000) })
  const { dir } = makeFeed(t, [p])
  const feed = await openFeed(dir)
  const original = readFileSync(join(dir, 'sam-okafor.json'))
  const { version, ok } = await readPerson(feed, 'sam-okafor')
  assert.equal(ok, true)
  await assert.rejects(savePerson(feed, 'sam-okafor', { version, draft: 'x'.repeat(MAX_DRAFT_CHARS) }, { now }), e => e.code === 'too-long' && /bigger than 2 MB.*Nothing was saved/.test(e.message))
  assert.deepEqual(readFileSync(join(dir, 'sam-okafor.json')), original)
  assert.deepEqual(readdirSync(dir), ['sam-okafor.json'])
  const small = await savePerson(feed, 'sam-okafor', { version, draft: 'short' }, { now })
  assert.equal(small.conflict, false)
})

test('a byte order mark at the start of a file is kept on save', async t => {
  const { dir, feed } = await feedWith(t, '﻿' + fill(ORIGINAL))
  const before = await readPerson(feed, 'sam-okafor')
  assert.equal(before.ok, true, before.reason)
  const r = await savePerson(feed, 'sam-okafor', { version: before.version, done: true }, { now })
  const bytes = readFileSync(join(dir, 'sam-okafor.json'))
  assert.deepEqual([...bytes.subarray(0, 3)], [0xef, 0xbb, 0xbf])
  const stamp = JSON.stringify(NOW.toISOString())
  assert.equal(bytes.subarray(3).toString('utf8'), fill({ ...ORIGINAL, done: 'true', saved: `{"at":${stamp},"by":"board"}`, updated: stamp }))
  const again = await readPerson(feed, 'sam-okafor')
  assert.equal(again.version, r.current.version, 'the version the page gets matches the bytes on disk')
})

test('a file nested too deeply says so, rather than calling it invalid', async t => {
  const { dir } = makeFeed(t, [])
  writeFileSync(join(dir, 'deep.json'), '['.repeat(200_000) + ']'.repeat(200_000))
  const r = await readPerson(await openFeed(dir), 'deep')
  assert.equal(r.ok, false)
  assert.match(r.reason, /too deeply nested to read/)
})

test('question ids like __proto__, constructor and toString are ordinary ids', async t => {
  const p = person('sam-okafor', { openQuestions: ['__proto__', 'constructor', 'toString'].map(id => ({ id, text: `Question ${id}?`, answer: '' })) })
  const { dir } = makeFeed(t, [p])
  const feed = await openFeed(dir)
  const { version } = await readPerson(feed, 'sam-okafor')
  const answers = JSON.parse('{"__proto__": "one", "constructor": "two", "toString": "three"}')
  const r = await savePerson(feed, 'sam-okafor', { version, answers }, { now })
  assert.deepEqual(r.current.record.openQuestions.map(q => q.answer), ['one', 'two', 'three'])
  assert.deepEqual(JSON.parse(readFileSync(join(dir, 'sam-okafor.json'), 'utf8')).openQuestions.map(q => q.answer), ['one', 'two', 'three'])
  assert.equal(Object.getPrototypeOf(answers), Object.prototype, 'nothing was polluted')
})

test('on start, only the board\'s own temporary files over a minute old are removed', async t => {
  const { dir } = makeFeed(t, [person('sam-okafor')])
  const old = (Date.now() - 5 * 60_000) / 1000
  const files = {
    '.sam-okafor.json.0123456789ab.tmp': true, // the board's own, old: removed
    '.sam-okafor.json.ba9876543210.tmp': false, // the board's own, fresh: kept
    '.sam-okafor.json.tmp': false,
    '.Sam.json.0123456789ab.tmp': false,
    'sam-okafor.json.0123456789ab.tmp': false,
    '.sam-okafor.json.0123456789ab.tmp.bak': false,
    '.notes.txt': false,
  }
  for (const [name, isOld] of Object.entries(files)) {
    writeFileSync(join(dir, name), 'x')
    if (isOld || name !== '.sam-okafor.json.ba9876543210.tmp') utimesSync(join(dir, name), old, old)
  }
  const outside = join(tempRoot(t), 'keep.txt')
  writeFileSync(outside, 'x')
  symlinkSync(outside, join(dir, '.linked.json.0123456789ab.tmp'))
  await openFeed(dir)
  const left = readdirSync(dir).sort()
  assert.ok(!left.includes('.sam-okafor.json.0123456789ab.tmp'))
  for (const name of Object.keys(files).filter(n => !files[n])) assert.ok(left.includes(name), `${name} is kept`)
  assert.ok(left.includes('.linked.json.0123456789ab.tmp'), 'a link is never removed')
  assert.equal(readFileSync(outside, 'utf8'), 'x')
  assert.ok(left.includes('sam-okafor.json'))
})
