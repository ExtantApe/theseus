// WCAG 2.2 AA contrast for every color pair the page uses, in light and dark, read straight
// from board.css so a color change that breaks contrast fails here.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { HERE } from './helpers.mjs'

const css = readFileSync(join(HERE, '../public/board.css'), 'utf8')
const allOf = (text, re) => { const out = []; let m; while ((m = re.exec(text))) out.push(m); return out }
const vars = block => Object.fromEntries(allOf(block, /--([\w-]+):\s*(#[0-9a-f]{6})\b/gi).map(m => [m[1], m[2]]))
const light = vars(css.slice(css.indexOf(':root'), css.indexOf('@media (prefers-color-scheme: dark)')))
const dark = { ...light, ...vars(css.slice(css.indexOf('@media (prefers-color-scheme: dark)'), css.indexOf('* { box-sizing'))) }

const lum = hex => {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }

// [foreground, background, minimum]
const PAIRS = [
  ...['bg', 'side', 'panel', 'field', 'sel', 'warn-soft', 'bad-soft'].map(bg => ['text', bg, 4.5]),
  ...['bg', 'side', 'panel', 'sel'].map(bg => ['muted', bg, 4.5]),
  ['accent-text', 'primary', 4.5],
  ...['bg', 'side', 'panel', 'sel', 'warn-soft'].map(bg => ['warn-text', bg, 4.5]),
  ...['bg', 'panel'].map(bg => ['ok', bg, 4.5]),
  ...['bad-soft', 'side', 'panel'].map(bg => ['bad', bg, 4.5]),
  ...['bg', 'side', 'panel', 'field'].map(bg => ['control', bg, 3]),
  ...['bg', 'side', 'panel', 'sel', 'warn-soft', 'bad-soft'].map(bg => ['focus', bg, 3]),
  ['accent', 'side', 3], // the edge of the selected row
  ['primary', 'bg', 3], // the Save button against the page
]

for (const [mode, colors] of [['light', light], ['dark', dark]]) {
  test(`contrast in ${mode} mode meets WCAG AA`, () => {
    for (const [fg, bg, min] of PAIRS) {
      assert.ok(colors[fg] && colors[bg], `--${fg} and --${bg} are defined`)
      const r = ratio(colors[fg], colors[bg])
      assert.ok(r >= min, `--${fg} on --${bg} is ${r.toFixed(2)}:1, needs ${min}:1`)
    }
  })
}
