// Reply board page. Every piece of text from the feed goes in with textContent, never as HTML.
// The only network call is to this board's own /api/, and nothing here can send a message.
'use strict'

const LABEL = { 'needs-input': 'Needs your input', 'draft-ready': 'Draft ready', 'ready-to-send': 'Ready to send', 'waiting-on-them': 'Waiting on them', sent: 'Sent' }
const ORDER = { 'needs-input': 0, 'draft-ready': 1, 'ready-to-send': 2, 'waiting-on-them': 3, sent: 4 }
const CHANNEL = { text: 'text message', email: 'email', slack: 'Slack', jira: 'Jira' }
const LONG_WAIT_DAYS = 14
const LONG_WAIT_TAG = '2 weeks or more'
const KEY_STORE = 'reply-board-key'
const NARROW = '(max-width: 48rem)'

// saving holds the people whose save is on its way, so a second click or ⌘S can't send the
// same starting version twice and come back as a false conflict.
const state = { people: [], feed: '', sel: null, showDone: false, edits: new Map(), problems: new Map(), saving: new Set(), loaded: false }
const $ = s => document.querySelector(s)

function h (tag, attrs, ...kids) {
  const e = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue
    if (k === 'class') e.className = v
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v)
    else e.setAttribute(k, v === true ? '' : String(v))
  }
  for (const c of kids) if (c !== null && c !== undefined && c !== false) e.append(c)
  return e
}

// The key from the link printed in Terminal. It's moved out of the address bar straight away,
// and kept for this tab only, so a reload still works.
function boardKey () {
  const m = /^#key=([A-Za-z0-9_-]+)$/.exec(location.hash)
  if (m) {
    sessionStorage.setItem(KEY_STORE, m[1])
    history.replaceState(null, '', location.pathname)
  }
  return sessionStorage.getItem(KEY_STORE)
}
const KEY = boardKey()

async function api (path, { method = 'GET', body } = {}) {
  if (!path.startsWith('/api/')) throw new Error('The board only talks to itself.')
  let res
  try {
    res = await fetch(path, {
      method,
      headers: { 'x-reply-board-token': KEY || '', ...(body ? { 'content-type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store',
      credentials: 'same-origin',
      redirect: 'error',
    })
  } catch {
    return { status: 0, data: { message: 'The board isn\'t answering. Check it\'s still running in Terminal, then try again. What you typed is still here.' } }
  }
  let data = {}
  try { data = await res.json() } catch {}
  return { status: res.status, data }
}

function say (text, urgent) {
  const el = urgent ? $('#alert') : $('#live')
  el.textContent = ''
  setTimeout(() => { el.textContent = text }, 50)
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`
const narrow = () => matchMedia(NARROW).matches
// Calendar days, so someone waiting since Nov 3 has waited 35 days on Dec 8 at any hour.
function days (r) {
  const since = new Date(r.waitingSince.length === 10 ? r.waitingSince + 'T12:00:00' : r.waitingSince)
  const today = new Date()
  const a = Date.UTC(since.getFullYear(), since.getMonth(), since.getDate())
  const b = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())
  return Math.max(0, Math.round((b - a) / 864e5))
}
const longWait = r => !r.done && days(r) >= LONG_WAIT_DAYS
function niceDay (iso) {
  const d = new Date(iso.length === 10 ? iso + 'T12:00:00' : iso)
  if (Number.isNaN(+d)) return iso
  const opts = { month: 'short', day: 'numeric' }
  if (d.getFullYear() !== new Date().getFullYear()) opts.year = 'numeric'
  return d.toLocaleDateString('en-US', opts)
}
function niceTime (iso) {
  const d = new Date(iso)
  if (Number.isNaN(+d)) return iso
  return niceDay(iso) + ', ' + d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
}

const person = slug => state.people.find(p => p.key === slug)
const edit = slug => state.edits.get(slug)
const dirty = slug => { const e = edit(slug); return !!e && ('draft' in e || Object.keys(e.answers).length > 0) }
const draftOf = p => edit(p.key)?.draft ?? p.record.draft.text
const answerOf = (p, q) => edit(p.key)?.answers[q.id] ?? q.answer
const nameOf = p => p.ok ? p.record.name : 'this reply'

function changeEdit (p, fn) {
  let e = edit(p.key)
  // Answers are kept in an object with no prototype, so question ids like __proto__ or toString
  // are ordinary keys.
  if (!e) { e = { base: p.version, answers: Object.create(null) }; state.edits.set(p.key, e) }
  fn(e)
  if (e.draft === p.record.draft.text) delete e.draft
  for (const q of p.record.openQuestions) if (e.answers[q.id] === q.answer) delete e.answers[q.id]
  if (!dirty(p.key)) state.edits.delete(p.key)
}

function savedText (p) {
  if (state.saving.has(p.key)) return 'Saving…'
  if (dirty(p.key)) return 'Unsaved changes'
  return p.record.saved ? `Last saved ${niceTime(p.record.saved.at)}` : 'Not saved from the board yet'
}

// Re-drawing the page replaces its elements, so this notes which one had focus and where the
// page was scrolled, and puts both back afterwards. If the focused element is gone (someone
// marked done drops out of the list), focus goes to the row now in the same place.
function rerender ({ list = true, detail = true } = {}) {
  const active = document.activeElement
  const id = active?.id || null
  const rowIndex = active?.closest?.('#list li') ? [...$('#list').children].indexOf(active.closest('#list li')) : -1
  const inCheckbox = active?.matches?.('#list input[type=checkbox]')
  const scroll = [window.scrollX, window.scrollY]
  const selStart = active && 'selectionStart' in active ? [active.selectionStart, active.selectionEnd] : null
  if (list) renderList()
  if (detail) renderDetail(false)
  let target = id ? document.getElementById(id) : null
  if (!target && rowIndex >= 0) {
    const rows = $('#list').children
    const row = rows[Math.min(rowIndex, rows.length - 1)]
    target = row?.querySelector(inCheckbox ? 'input[type=checkbox]' : '.pick') || row?.querySelector('.pick') || $('#showdone')
  }
  if (target && target !== document.activeElement && active && active !== document.body) {
    target.focus({ preventScroll: true })
    if (selStart && 'selectionStart' in target) { try { target.setSelectionRange(...selStart) } catch {} }
  }
  window.scrollTo(...scroll)
}

// The list keeps everyone the server gave, in the mock's order: what needs you first, then the
// longest wait. Replies that couldn't be opened go to the top, so they're not missed.
function visible () {
  return state.people
    .filter(p => !p.ok || state.showDone || !p.record.done || p.key === state.sel)
    .sort((a, b) => {
      if (!a.ok || !b.ok) return (a.ok - b.ok) || a.file.localeCompare(b.file)
      return ORDER[a.record.status] - ORDER[b.record.status] || a.record.waitingSince.localeCompare(b.record.waitingSince) || a.record.name.localeCompare(b.record.name)
    })
}

function renderList () {
  const ul = $('#list')
  ul.textContent = ''
  for (const p of visible()) {
    const current = p.key === state.sel
    const sumId = `sum-${p.key}`
    const pick = h('button', { class: 'pick', type: 'button', id: `pick-${p.key}`, 'aria-current': current ? 'true' : null, 'aria-describedby': sumId, onclick: () => choose(p.key) })
    if (!p.ok) {
      pick.setAttribute('aria-label', 'Can\'t open this reply')
      pick.append(h('strong', {}, 'Can\'t open this reply'), h('span', { class: 'meta', id: sumId }, `File: ${p.file}`))
      ul.append(h('li', { class: 'row' + (current ? ' current' : '') }, h('span', { class: 'spacer', 'aria-hidden': 'true' }), pick))
      continue
    }
    const r = p.record
    const d = days(r)
    const tags = [LABEL[r.status], longWait(r) ? LONG_WAIT_TAG : null, plural(d, 'day', 'days'), dirty(p.key) ? 'unsaved changes' : null].filter(Boolean)
    pick.setAttribute('aria-label', `${r.name}, ${tags.join(', ')}`)
    const cb = h('input', { type: 'checkbox', id: `done-${p.key}`, 'aria-label': `Mark ${r.name} as done`, onchange: e => setDone(p, e.target.checked, e.target) })
    cb.checked = r.done
    pick.append(
      h('strong', {}, r.name),
      h('span', { class: 'meta' },
        h('span', { class: 'badge' }, LABEL[r.status]), ' ',
        longWait(r) ? h('span', { class: 'badge long' }, LONG_WAIT_TAG) : null, longWait(r) ? ' ' : null,
        h('span', { class: 'days' + (longWait(r) ? ' long-text' : '') }, plural(d, 'day', 'days')),
        h('span', { class: 'unsaved-mark', id: `unsaved-${p.key}` }, dirty(p.key) ? ' · Unsaved' : '')),
      h('span', { class: 'meta', id: sumId }, r.summary))
    ul.append(h('li', { class: 'row' + (current ? ' current' : '') + (r.done ? ' isdone' : '') }, cb, pick))
  }
  const readable = state.people.filter(p => p.ok)
  const open = readable.filter(p => !p.record.done).length
  const doneCount = readable.length - open
  const bad = state.people.length - readable.length
  $('#count').textContent = !state.loaded ? '' : [plural(open, 'person', 'people') + ' to reply to', doneCount ? `${doneCount} marked done` : null, bad ? `${bad} couldn't be opened` : null].filter(Boolean).join(', ') + '.'
  $('#showdone-text').textContent = `Show people marked done (${doneCount})`
  const where = $('#feed')
  where.textContent = ''
  if (state.feed) where.append(h('details', { class: 'where' }, h('summary', {}, 'Where this is stored'), h('p', {}, 'Your replies are saved in this folder on your Mac:'), h('p', { class: 'path' }, state.feed)))
}

// While someone types, only their row's "Unsaved" mark changes, so the list isn't redrawn on
// every key press.
function refreshRow (p) {
  const mark = document.getElementById(`unsaved-${p.key}`)
  if (mark) mark.textContent = dirty(p.key) ? ' · Unsaved' : ''
  const pick = document.getElementById(`pick-${p.key}`)
  if (pick && p.ok) {
    const r = p.record
    const tags = [LABEL[r.status], longWait(r) ? LONG_WAIT_TAG : null, plural(days(r), 'day', 'days'), dirty(p.key) ? 'unsaved changes' : null].filter(Boolean)
    pick.setAttribute('aria-label', `${r.name}, ${tags.join(', ')}`)
  }
}

// On a wide screen the person shows beside the list, so focus stays on the row. On a phone the
// person shows below the list, so focus moves to their name.
function choose (slug) {
  state.sel = slug
  if (narrow()) {
    renderList()
    renderDetail(true)
  } else {
    rerender()
    document.getElementById(`pick-${slug}`)?.focus()
    $('#detail').scrollTop = 0
  }
}

function banner (p) {
  const prob = state.problems.get(p.key)
  if (!prob) return null
  if (prob.kind === 'conflict') {
    const keep = h('button', { class: 'act', type: 'button', onclick: () => loadNew(p.key, true) }, 'Load the newer version and keep what I typed')
    const drop = h('button', { class: 'alt', type: 'button', onclick: () => loadNew(p.key, false) }, 'Load the newer version and drop what I typed')
    return h('div', { class: 'banner', id: 'problem' },
      h('p', {}, h('strong', {}, `${nameOf(p)} was changed after you opened it, so nothing was saved.`)),
      h('p', {}, 'Theseus may have updated it, or you saved it in another window. What you typed is still here. Load the newer version, check it, then save again.'),
      h('div', { class: 'actions' }, keep, drop))
  }
  return h('div', { class: 'banner', id: 'problem' }, h('p', {}, h('strong', {}, prob.message)))
}

function renderDetail (focus) {
  const m = $('#detail')
  m.textContent = ''
  const p = person(state.sel)
  if (!KEY) {
    m.append(h('h2', { tabindex: '-1', id: 'detail-title' }, 'Open the board from its link'), h('p', {}, 'This page needs the full link the board showed in Terminal when it started. Copy the whole link, including the part after the # sign, into the address bar.'))
    return
  }
  if (!state.loaded) { m.append(h('p', { role: 'status' }, 'Loading…')); return }
  if (!p) {
    m.append(h('p', { role: 'status' }, state.people.length ? 'Pick a person on the left to see what they said and your draft.' : 'No one is waiting on a reply. When Theseus finds someone, choose Check for updates.'))
    return
  }
  const back = h('button', { class: 'alt back', type: 'button', onclick: () => { const b = document.getElementById(`pick-${p.key}`); (b || $('#list-title')).focus(); b?.scrollIntoView({ block: 'center' }) } }, 'Back to the list')
  const title = h('h2', { tabindex: '-1', id: 'detail-title' })
  m.append(back, title)

  if (!p.ok) {
    title.textContent = 'Can\'t open this reply'
    m.append(banner(p) || '',
      h('p', {}, 'The board couldn\'t open this one, so it can\'t show who it\'s for. It won\'t change it. Theseus may fix it the next time it prepares replies. Choose Check for updates to look again.'),
      h('details', { class: 'where' }, h('summary', {}, 'Details for whoever looks after Theseus'),
        h('p', {}, `File: ${p.file}`), h('p', {}, p.reason)))
    if (focus) focusTitle(title)
    return
  }

  const r = p.record
  const d = days(r)
  title.textContent = r.name
  const doneBox = h('input', { type: 'checkbox', id: 'done-detail', onchange: e => setDone(p, e.target.checked, e.target) })
  doneBox.checked = r.done
  m.append(
    h('p', { class: 'facts' },
      h('span', { class: 'badge' }, LABEL[r.status]), ' ',
      longWait(r) ? h('span', { class: 'badge long' }, LONG_WAIT_TAG) : null, longWait(r) ? ' ' : null,
      `By ${CHANNEL[r.channel]}. Waiting since ${niceDay(r.waitingSince)} (${plural(d, 'day', 'days')}).`),
    h('p', {}, r.summary),
    h('label', { class: 'donebox', for: 'done-detail' }, doneBox, 'I\'ve dealt with this (mark done)'),
    banner(p) || '',
    h('h3', {}, 'What was said'),
    h('p', { class: 'story' }, r.fullSummary))

  const stateClass = () => 'state ' + (state.saving.has(p.key) || dirty(p.key) ? 'dirty' : r.saved ? 'ok' : 'plain')
  const st = h('span', { class: stateClass(), id: 'save-state' }, savedText(p))
  const markDirty = () => {
    st.textContent = savedText(p)
    st.className = stateClass()
    refreshRow(p)
  }

  const ta = h('textarea', { id: 'draft', class: 'draft', spellcheck: 'true' })
  ta.value = draftOf(p)
  ta.addEventListener('input', () => { changeEdit(p, e => { e.draft = ta.value }); markDirty(); refreshAdded() })
  m.append(h('h3', {}, 'Draft'), h('label', { class: 'field', for: 'draft' }, 'Your draft (never sent from here)'), ta)

  m.append(h('h3', {}, 'Questions for you'))
  if (!r.openQuestions.length) m.append(h('p', {}, 'No open questions.'))
  r.openQuestions.forEach((q, i) => {
    const id = `answer-${i}`
    const box = h('textarea', { id, class: 'answer', rows: '2' })
    box.value = answerOf(p, q)
    box.addEventListener('input', () => { changeEdit(p, e => { e.answers[q.id] = box.value }); markDirty() })
    m.append(h('div', { class: 'card' }, h('label', { class: 'field', for: id }, q.text), box))
  })

  m.append(h('h3', {}, 'Suggestions'))
  if (!r.suggestions.length) m.append(h('p', {}, 'No suggestions.'))
  const added = []
  const refreshAdded = () => { for (const [s, note] of added) note.textContent = ta.value.includes(s.text) ? 'In your draft' : '' }
  r.suggestions.forEach((s, i) => {
    const note = h('span', { class: 'in-draft' })
    added.push([s, note])
    const btn = h('button', {
      class: 'alt', type: 'button', id: `add-${i}`, 'aria-describedby': `suggestion-${i}`,
      onclick: () => {
        ta.value += (ta.value ? '\n\n' : '') + s.text
        changeEdit(p, e => { e.draft = ta.value })
        markDirty(); refreshAdded()
        say('Suggestion added to the end of the draft. Remember to save.')
      },
    }, 'Add to draft')
    m.append(h('div', { class: 'card' }, h('p', { id: `suggestion-${i}` }, s.text), h('div', { class: 'actions' }, btn, note)))
  })
  refreshAdded()

  m.append(h('details', { class: 'where' }, h('summary', {}, 'Where this is stored'),
    h('p', {}, 'Saving puts your draft and answers in this person\'s file in your replies folder. Theseus keeps its own copy of the draft here:'),
    h('p', { class: 'path' }, r.draft.path)))

  const saveLabel = r.openQuestions.length ? 'Save draft and answers' : 'Save draft'
  // aria-disabled, so the button keeps focus while a save is on its way.
  const saveBtn = h('button', { class: 'act', type: 'button', id: 'save', 'aria-disabled': state.saving.has(p.key) ? 'true' : null, onclick: () => save(p.key) }, saveLabel)
  m.append(h('div', { class: 'savebar' }, saveBtn, st, h('span', { class: 'shortcut' }, isMac() ? 'or press ⌘S' : 'or press Ctrl+S')))
  if (focus) focusTitle(title)
}

// On a phone the detail sits under the list, so bring its top into view, then focus the name.
function focusTitle (title) {
  title.focus({ preventScroll: true })
  $('#detail').scrollIntoView({ block: 'start' })
}

const isMac = () => /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)

function replacePerson (fresh) {
  const key = fresh.slug
  const i = state.people.findIndex(p => p.key === key)
  const entry = { ...fresh, key }
  if (i >= 0) state.people[i] = entry
  else state.people.push(entry)
  return entry
}

async function save (slug) {
  const p = person(slug)
  if (!p || !p.ok) return
  if (state.saving.has(slug)) return
  const e = edit(slug)
  if (!e) { say('Nothing has changed since the last save.'); return }
  const body = { version: e.base }
  if ('draft' in e) body.draft = e.draft
  if (Object.keys(e.answers).length) body.answers = Object.assign(Object.create(null), e.answers)
  state.saving.add(slug)
  setSaving(slug)
  const res = await api(`/api/people/${encodeURIComponent(slug)}`, { method: 'PUT', body })
  state.saving.delete(slug)
  if (res.status === 200) {
    const fresh = replacePerson(res.data)
    // Anything typed while the save was on its way stays as an unsaved change on top of it.
    const now = edit(slug)
    state.edits.delete(slug)
    if (now) {
      changeEdit(fresh, x => {
        if ('draft' in now && now.draft !== body.draft) x.draft = now.draft
        for (const [id, a] of Object.entries(now.answers)) if (!body.answers || !Object.hasOwn(body.answers, id) || a !== body.answers[id]) x.answers[id] = a
      })
    }
    state.problems.delete(slug)
    rerender()
    say(`Saved ${fresh.record.name}'s ${fresh.record.openQuestions.length ? 'draft and answers' : 'draft'}.`)
    return
  }
  setSaving(slug)
  handleFailure(slug, res)
}

// Shows a save in progress without redrawing, so nothing loses focus.
function setSaving (slug) {
  if (state.sel !== slug) return
  const btn = $('#save')
  const st = $('#save-state')
  const p = person(slug)
  if (btn) { if (state.saving.has(slug)) btn.setAttribute('aria-disabled', 'true'); else btn.removeAttribute('aria-disabled') }
  if (st && p) { st.textContent = savedText(p); st.className = 'state dirty' }
}

function handleFailure (slug, res) {
  if (res.status === 409) {
    state.problems.set(slug, { kind: 'conflict', current: res.data.current })
    rerender()
    say(`${nameOf(person(slug))} was changed after you opened it, so nothing was saved. What you typed is still here. Choose a button in the message to load the newer version.`, true)
    $('#problem button')?.focus()
    return
  }
  const message = res.data?.message || 'Something went wrong. What you typed is still here; try again.'
  state.problems.set(slug, { kind: 'error', message })
  rerender()
  say(message, true)
}

async function loadNew (slug, keepEdits) {
  const prob = state.problems.get(slug)
  let fresh = prob?.current
  if (!fresh) {
    const res = await api(`/api/people/${encodeURIComponent(slug)}`)
    if (res.status !== 200) { handleFailure(slug, res); return }
    fresh = res.data
  }
  const old = edit(slug)
  const p = replacePerson(fresh)
  state.problems.delete(slug)
  state.edits.delete(slug)
  if (keepEdits && old && p.ok) {
    changeEdit(p, e => {
      if ('draft' in old) e.draft = old.draft
      for (const [id, a] of Object.entries(old.answers)) if (p.record.openQuestions.some(q => q.id === id)) e.answers[id] = a
    })
  }
  renderList(); renderDetail(false)
  $('#detail-title')?.focus()
  say(keepEdits ? 'Loaded the newer version. What you typed is kept as unsaved changes. Check it, then save.' : 'Loaded the newer version.')
}

async function setDone (p, value, control) {
  if (state.saving.has(p.key)) {
    if (control) control.checked = !value
    say('Still saving. Try again in a moment.')
    return
  }
  const before = p.version
  state.saving.add(p.key)
  const res = await api(`/api/people/${encodeURIComponent(p.key)}`, { method: 'PUT', body: { version: before, done: value } })
  state.saving.delete(p.key)
  if (res.status === 200) {
    const fresh = replacePerson(res.data)
    const e = edit(p.key)
    if (e && e.base === before) e.base = fresh.version // our own save, so pending edits are still on top of the latest file
    state.problems.delete(p.key)
    rerender({ detail: state.sel === p.key })
    say(`${fresh.record.name} marked ${value ? 'done' : 'not done'}.`)
    return
  }
  if (control) control.checked = !value
  if (state.sel !== p.key) { state.sel = p.key }
  handleFailure(p.key, res)
}

async function load (announce) {
  if (!KEY) { state.loaded = true; renderList(); renderDetail(false); return }
  const res = await api('/api/people')
  if (res.status !== 200) {
    state.loaded = true
    $('#detail').textContent = ''
    $('#detail').append(h('h2', { tabindex: '-1', id: 'detail-title' }, 'The board couldn\'t load your replies'), h('p', {}, res.data?.message || 'Choose Check for updates to try again.'))
    say(res.data?.message || 'The board couldn\'t load your replies.', true)
    return
  }
  state.feed = res.data.feed
  state.people = res.data.people.map((p, i) => ({ ...p, key: p.slug ?? `unreadable-${i}` }))
  state.loaded = true
  // Pending edits stay. If their file moved on meanwhile, say so now rather than at save time.
  for (const [slug, e] of state.edits) {
    const p = person(slug)
    if (!p) state.edits.delete(slug)
    else if (!p.ok || p.version !== e.base) state.problems.set(slug, { kind: 'conflict', current: p })
  }
  if (!person(state.sel)) state.sel = (visible().find(p => p.ok && !p.record.done) || visible()[0])?.key ?? null
  rerender()
  if (announce) say(`Up to date. ${$('#count').textContent}`)
}

$('#showdone').addEventListener('change', e => { state.showDone = e.target.checked; rerender({ detail: false }) })
$('#reload').addEventListener('click', () => load(true))
// The skip link goes to the person's name, which shows a focus ring, rather than the whole panel.
$('.skip').addEventListener('click', e => {
  const target = $('#detail-title')
  if (!target) return
  e.preventDefault()
  target.focus()
})
document.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 's') {
    e.preventDefault()
    if (state.sel) save(state.sel)
  }
})
window.addEventListener('beforeunload', e => { if (state.edits.size) { e.preventDefault(); e.returnValue = '' } })
load(false)
