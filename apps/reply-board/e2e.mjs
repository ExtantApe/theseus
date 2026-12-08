// The reply board in a real browser, against a made-up feed in a temp folder.
// Run: node apps/reply-board/e2e.mjs
// BOARD_BROWSER=webkit|chromium|chrome picks the engine (CI installs webkit; chrome uses an
// installed Google Chrome with a fresh throwaway profile). SHOTS=<folder> saves screenshots.
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
import playwright from 'playwright'
import { openFeed } from './lib/feed.mjs'
import { createBoard } from './lib/http.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const PEOPLE = JSON.parse(readFileSync(join(here, 'test/fixtures/people.json'), 'utf8'))
const TOKEN = 'made-up-e2e-token-made-up-e2e-token-0123456'
const NOW = new Date('2026-12-08T10:00:00')
const shots = process.env.SHOTS
const which = process.env.BOARD_BROWSER || 'chromium'

const root = mkdtempSync(join(tmpdir(), 'theseus-reply-board-e2e-'))
const dir = join(root, 'feed')
mkdirSync(dir)
for (const p of PEOPLE) writeFileSync(join(dir, p.slug + '.json'), JSON.stringify(p, null, 2) + '\n', { mode: 0o600 })
writeFileSync(join(dir, 'broken.json'), '{ "slug": "broken", ')
const fileOf = slug => JSON.parse(readFileSync(join(dir, slug + '.json'), 'utf8'))

const board = createBoard({ feed: await openFeed(dir), token: TOKEN })
const { port } = await board.listen(0)
const base = `http://127.0.0.1:${port}/`
const engine = which === 'webkit' ? playwright.webkit : playwright.chromium
const browser = await engine.launch(which === 'chrome' ? { channel: 'chrome' } : {})

let passed = 0
const check = async (name, fn) => { await fn(); passed++; console.log('ok', name) }

async function openBoard ({ width = 1280, height = 860, scheme = 'light' } = {}) {
  const context = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, reducedMotion: 'reduce' })
  const page = await context.newPage()
  await page.clock.setFixedTime(NOW)
  const requests = []
  const problems = []
  page.on('request', r => requests.push(r.url()))
  page.on('console', m => { if (m.type() === 'error') problems.push(m.text()) })
  page.on('pageerror', e => problems.push(String(e)))
  await page.goto(base + '#key=' + TOKEN)
  await page.waitForSelector('#detail-title')
  return { context, page, requests, problems }
}

try {
  const { context, page, requests, problems } = await openBoard()

  await check('the key leaves the address bar, and the list loads in order', async () => {
    assert.equal(new URL(page.url()).hash, '')
    const names = await page.locator('#list .pick strong').allTextContents()
    assert.deepEqual(names, ["Can't open this reply", 'Sam Okafor', 'Priya Nair', 'Mei Tanaka', 'Jordan Whitlock', 'Alex Rivera', 'Dana Kowalski'])
    assert.equal(await page.locator('#detail-title').textContent(), 'Sam Okafor')
    assert.match(await page.locator('#count').textContent(), /6 people to reply to, 1 marked done, 1 couldn't be opened/)
    assert.equal(await page.locator('#list').getAttribute('role'), 'list')
  })

  await check('row buttons have a short name, with the summary as their description', async () => {
    const sam = page.locator('#pick-sam-okafor')
    assert.equal(await sam.getAttribute('aria-label'), 'Sam Okafor, Needs your input, 2 weeks or more, 35 days')
    assert.equal(await page.locator('#' + await sam.getAttribute('aria-describedby')).textContent(), 'Wants to know why the backup took twice as long last week.')
    assert.match(await page.locator('#list li', { hasText: 'Sam Okafor' }).innerText(), /Needs your input\s+2 weeks or more\s+35 days/, 'words are separated')
    assert.match(await page.locator('.facts').innerText(), /Needs your input 2 weeks or more By email/)
    assert.equal(await page.getByRole('checkbox', { name: 'Mark Sam Okafor as done' }).count(), 1)
    assert.equal(await page.getByLabel("I've dealt with this (mark done)").count(), 1)
  })

  await check('a long wait is marked in words, and only at 14 days or more', async () => {
    const sam = page.locator('#list li', { hasText: 'Sam Okafor' })
    assert.match(await sam.textContent(), /2 weeks or more.*35 days/)
    const mei = page.locator('#list li', { hasText: 'Mei Tanaka' })
    assert.doesNotMatch(await mei.textContent(), /2 weeks or more/)
  })

  await check('the reply that can\'t be opened is explained plainly, with details folded away', async () => {
    await page.locator('#list .pick', { hasText: "Can't open this reply" }).click()
    assert.equal(await page.locator('#detail-title').textContent(), "Can't open this reply")
    assert.match(await page.locator('#detail').innerText(), /couldn't open this one/)
    assert.equal(await page.locator('#detail details').getAttribute('open'), null)
    assert.match(await page.locator('#detail details').textContent(), /broken\.json.*isn't valid JSON/)
  })

  await check('keyboard: the skip link, a visible focus ring, and Enter opens a person', async () => {
    const first = await page.evaluate(() => document.querySelector('a[href], button, input, textarea, [tabindex]:not([tabindex="-1"])').textContent)
    assert.equal(first, 'Skip to the selected person', 'the skip link comes first')
    await page.locator('.skip').focus()
    assert.ok((await page.locator('.skip').boundingBox()).y >= 0, 'the skip link shows when focused')
    await page.locator('#list .pick', { hasText: 'Priya Nair' }).focus()
    await page.keyboard.press('Shift+Tab')
    await page.keyboard.press('Tab')
    const ring = await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle)
    assert.equal(ring, 'solid')
    await page.locator('#list .pick', { hasText: 'Priya Nair' }).focus()
    await page.keyboard.press('Enter')
    assert.equal(await page.evaluate(() => document.activeElement.id), 'pick-priya-nair', 'on a wide screen focus stays on the row')
    assert.equal(await page.locator('#detail-title').textContent(), 'Priya Nair')
    await page.locator('.skip').focus()
    await page.keyboard.press('Enter')
    assert.equal(await page.evaluate(() => document.activeElement.id), 'detail-title', 'the skip link lands on the name')
  })

  await check('draft, suggestion and answer edits save with the shortcut, and only those fields change', async () => {
    const before = fileOf('priya-nair')
    await page.locator('#draft').fill('Hi Priya, thank you.')
    assert.equal(await page.locator('#save-state').textContent(), 'Unsaved changes')
    assert.match(await page.locator('#list li', { hasText: 'Priya Nair' }).textContent(), /Unsaved/)
    const add = page.locator('.card', { hasText: 'Thank her warmly' }).getByRole('button', { name: 'Add to draft' })
    assert.match(await page.locator('#' + await add.getAttribute('aria-describedby')).textContent(), /^Thank her warmly/)
    await add.click()
    assert.match(await page.locator('#draft').inputValue(), /Hi Priya, thank you\.\n\nThank her warmly/)
    await page.waitForFunction(() => /Suggestion added/.test(document.querySelector('#live').textContent))
    assert.match(await page.locator('.card', { hasText: 'Thank her warmly' }).textContent(), /In your draft/)
    await page.getByLabel('Do you want translations at all this year?').fill('Yes, after January.')
    await page.locator('#draft').focus()
    await page.keyboard.press('ControlOrMeta+s')
    await page.waitForFunction(() => /Saved Priya Nair's draft and answers/.test(document.querySelector('#live').textContent))
    assert.equal(await page.evaluate(() => document.activeElement.id), 'draft', 'focus stays in the draft after saving')
    const after = fileOf('priya-nair')
    assert.match(after.draft.text, /^Hi Priya, thank you\.\n\nThank her warmly/)
    assert.equal(after.openQuestions[0].answer, 'Yes, after January.')
    assert.equal(after.saved.by, 'board')
    for (const k of ['status', 'summary', 'fullSummary', 'suggestions', 'name', 'waitingSince', 'channel']) assert.deepEqual(after[k], before[k], k)
    assert.match(await page.locator('#save-state').textContent(), /^Last saved/)
  })

  await check('the Save button keeps focus, a double save sends once, and typing during a save is kept', async () => {
    let puts = 0
    await page.route('**/api/people/*', async route => {
      if (route.request().method() === 'PUT') { puts++; await new Promise(resolve => setTimeout(resolve, 400)) }
      await route.continue()
    })
    await page.locator('#draft').fill('Draft one')
    await page.evaluate(() => { document.querySelector('#live').textContent = '' })
    await page.locator('#save').focus()
    await page.keyboard.press('Enter')
    await page.keyboard.press('ControlOrMeta+s')
    await page.keyboard.press('Enter')
    assert.equal(await page.locator('#save').getAttribute('aria-disabled'), 'true')
    assert.equal(await page.evaluate(() => document.activeElement.id), 'save', 'focus stays while saving')
    await page.locator('#answer-1').fill('Typed while saving')
    await page.waitForFunction(() => /Saved Priya Nair/.test(document.querySelector('#live').textContent) && !document.querySelector('#save').hasAttribute('aria-disabled'))
    assert.equal(puts, 1, 'one save went out')
    assert.equal(await page.locator('#problem').count(), 0, 'no false conflict')
    assert.equal(fileOf('priya-nair').draft.text, 'Draft one')
    assert.equal(await page.locator('#answer-1').inputValue(), 'Typed while saving')
    assert.equal(await page.locator('#save-state').textContent(), 'Unsaved changes')
    assert.equal(await page.evaluate(() => document.activeElement.id), 'answer-1')
    await page.unroute('**/api/people/*')
    await page.locator('#save').focus() // keyboard, since Safari doesn't focus a clicked button
    await page.keyboard.press('Enter')
    await page.waitForFunction(() => /Last saved/.test(document.querySelector('#save-state').textContent))
    assert.equal(fileOf('priya-nair').openQuestions[1].answer, 'Typed while saving')
    assert.equal(await page.evaluate(() => document.activeElement.id), 'save', 'focus is back on Save after the redraw')
  })

  await check('a reply changed elsewhere gives a clear conflict, and keeps what was typed', async () => {
    const theirs = fileOf('priya-nair')
    theirs.summary = 'Offers to translate the help text, and asked again today.'
    writeFileSync(join(dir, 'priya-nair.json'), JSON.stringify(theirs, null, 2))
    await page.locator('#draft').fill('My newer draft')
    await page.getByRole('button', { name: 'Save draft and answers' }).click()
    await page.waitForSelector('#problem')
    assert.match(await page.locator('#problem').textContent(), /Priya Nair was changed after you opened it, so nothing was saved/)
    await page.waitForFunction(() => /nothing was saved/.test(document.querySelector('#alert').textContent))
    assert.equal(await page.evaluate(() => document.activeElement.textContent), 'Load the newer version and keep what I typed')
    assert.equal(fileOf('priya-nair').draft.text, theirs.draft.text, 'the file on disk was left alone')
    await page.keyboard.press('Enter')
    assert.equal(await page.locator('#draft').inputValue(), 'My newer draft')
    assert.match(await page.locator('#detail').textContent(), /asked again today/)
    await page.getByRole('button', { name: 'Save draft and answers' }).click()
    await page.waitForFunction(() => /Saved Priya Nair/.test(document.querySelector('#live').textContent))
    const saved = fileOf('priya-nair')
    assert.equal(saved.draft.text, 'My newer draft')
    assert.equal(saved.summary, theirs.summary)
  })

  await check('done saves at once, hides the person, keeps keyboard focus in the list, and the filter brings them back', async () => {
    const order = await page.locator('#list .pick').evaluateAll(els => els.map(e => e.id))
    const after = order[order.indexOf('pick-mei-tanaka') + 1].replace('pick-', 'done-')
    await page.getByRole('checkbox', { name: 'Mark Mei Tanaka as done' }).focus()
    await page.keyboard.press('Space')
    await page.waitForFunction(() => /Mei Tanaka marked done/.test(document.querySelector('#live').textContent))
    assert.equal(await page.evaluate(() => document.activeElement.id), after, 'focus moves to the next row\'s checkbox')
    assert.equal(fileOf('mei-tanaka').done, true)
    assert.equal(await page.locator('#list li', { hasText: 'Mei Tanaka' }).count(), 0)
    await page.getByLabel(/Show people marked done/).check()
    assert.equal(await page.locator('#list li', { hasText: 'Mei Tanaka' }).count(), 1)
    assert.equal(await page.locator('#list li', { hasText: 'Chris Dalton' }).count(), 1)
  })

  await check('the page reached nothing but the board, with no console or CSP errors', async () => {
    assert.ok(requests.length > 3)
    for (const u of requests) assert.ok(u.startsWith(base), `request to ${u}`)
    // The conflict test's 409 is expected; Chrome logs every non-2xx response.
    assert.deepEqual(problems.filter(m => !/status of 409/.test(m)), [])
    assert.equal(await page.locator('text=/^Send/').count(), 0, 'no Send control')
  })
  await context.close()

  await check('without the key the page says how to open it, and shows no one', async () => {
    const ctx = await browser.newContext()
    const p = await ctx.newPage()
    await p.goto(base)
    await p.waitForSelector('text=Open the board from its link')
    assert.equal(await p.locator('#list li').count(), 0)
    await ctx.close()
  })

  await check('the save bar floats only on a wide, tall window, so zooming in can\'t make it cover things', async () => {
    for (const [width, height, want] of [[1280, 860, 'sticky'], [1280, 500, 'static'], [600, 860, 'static']]) {
      const { context: ctx, page: p } = await openBoard({ width, height })
      assert.equal(await p.locator('.savebar').evaluate(e => getComputedStyle(e).position), want, `${width}x${height}`)
      await ctx.close()
    }
  })

  for (const scheme of ['light', 'dark']) {
    for (const person of PEOPLE) writeFileSync(join(dir, person.slug + '.json'), JSON.stringify(person, null, 2) + '\n', { mode: 0o600 })
    await check(`phone width in ${scheme} mode: one column, no sideways scrolling, back to the list`, async () => {
      const { context: ctx, page: p } = await openBoard({ width: 390, height: 844, scheme })
      assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
      if (shots) await p.screenshot({ path: join(shots, `phone-list-${scheme}.png`) })
      await p.locator('#list .pick', { hasText: 'Jordan Whitlock' }).click()
      assert.equal(await p.evaluate(() => document.activeElement.id), 'detail-title', 'on a phone focus moves to the name')
      assert.equal(await p.locator('.savebar').evaluate(e => getComputedStyle(e).position), 'static', 'the save bar doesn\'t float on a phone')
      if (shots) await p.screenshot({ path: join(shots, `phone-detail-${scheme}.png`) })
      await p.getByRole('button', { name: 'Back to the list' }).click()
      assert.match(await p.evaluate(() => document.activeElement.textContent), /Jordan Whitlock/)
      await ctx.close()
    })
    if (shots) {
      for (const person of PEOPLE) writeFileSync(join(dir, person.slug + '.json'), JSON.stringify(person, null, 2) + '\n', { mode: 0o600 })
      const { context: ctx, page: p } = await openBoard({ scheme })
      await p.locator('#list .pick', { hasText: 'Jordan Whitlock' }).click()
      await p.locator('#draft').focus()
      await p.screenshot({ path: join(shots, `desktop-${scheme}.png`) })
      await ctx.close()
    }
  }
  console.log(`reply board e2e: ${passed} checks passed in ${which}`)
} finally {
  await browser.close()
  await board.close()
  rmSync(root, { recursive: true, force: true })
}
