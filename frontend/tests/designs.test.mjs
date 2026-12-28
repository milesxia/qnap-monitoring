import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { DEFAULTS, DESIGNS, SCHEMES, SPLIT_MAX, SPLIT_MIN, clampSplit, normalizeAppearance } from '../src/design/designs.js'
import { parseColor } from '../src/lib/wallpaperModel.js'

const css = readFileSync(new URL('../src/design/tokens.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
function tokens(design, scheme) {
  const found = {}
  for (const [, selector, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const text = selector.trim()
    if (![':root', `:root[data-design="${design}"]`, `:root[data-design="${design}"][data-scheme="${scheme}"]`].includes(text)) continue
    for (const [, name, value] of body.matchAll(/(--[\w-]+):\s*([^;]+);/g)) found[name] = value.trim()
  }
  const resolve = (value) => value.replace(/var\((--[\w-]+)\)/g, (_, name) => resolve(found[name] || ''))
  return Object.fromEntries(Object.entries(found).map(([name, value]) => [name, resolve(value)]))
}
const over = (top, bottom) => ({ r: top.r * top.a + bottom.r * (1 - top.a), g: top.g * top.a + bottom.g * (1 - top.a), b: top.b * top.a + bottom.b * (1 - top.a), a: 1 })
const light = ({ r, g, b }) => { const [x, y, z] = [r, g, b].map((v) => { const c = v / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4 }); return 0.2126 * x + 0.7152 * y + 0.0722 * z }
const contrast = (a, b) => { const [x, y] = [light(a), light(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }

test('six designs, each in light and dark, with the same set of colours', () => {
  assert.deepEqual(DESIGNS.map((item) => item.id), ['glass', 'blocks', 'type', 'dots', 'grid', 'keys'])
  assert.deepEqual(SCHEMES.map(([id]) => id), ['auto', 'light', 'dark'])
  const needed = ['--skin-bg', '--skin-text', '--skin-muted', '--skin-surface', '--skin-surface-strong', '--skin-input', '--skin-border', '--skin-accent', '--on-accent', '--line', '--line-2', '--area', '--track', '--ok', '--warn', '--bad', '--nav-on', '--nav-on-text']
  for (const { id } of DESIGNS) {
    const [day, night] = ['light', 'dark'].map((scheme) => tokens(id, scheme))
    assert.deepEqual(Object.keys(day).sort(), Object.keys(night).sort(), `${id}: light and dark define the same names`)
    for (const name of needed) assert.ok(day[name] && night[name], `${id} lacks ${name}`)
  }
})

test('text is readable on every surface of every design', () => {
  for (const { id } of DESIGNS) {
    for (const scheme of ['light', 'dark']) {
      const t = tokens(id, scheme)
      const bg = parseColor(t['--skin-bg'])
      const on = (name) => over(parseColor(t[name]), bg)
      const check = (text, back, least) => {
        const value = contrast(over(parseColor(t[text]), on(back)), on(back))
        assert.ok(value >= least, `${id} ${scheme}: ${text} on ${back} is ${value.toFixed(2)}`)
      }
      for (const back of ['--skin-surface', '--skin-surface-strong', '--skin-bg']) {
        check('--skin-text', back, 7)
        check('--skin-muted', back, 4.5)
      }
      for (const text of ['--bad', '--warn', '--ok', '--skin-accent']) check(text, '--skin-surface', 4.5)
      check('--on-accent', '--skin-accent', 4.5)
      check('--nav-on-text', '--nav-on', 4.5)
      check('--line', '--skin-surface', 3)
      check('--line-2', '--skin-surface', 3)
    }
  }
})

test('appearance settings fall back one by one', () => {
  assert.deepEqual(normalizeAppearance(null), DEFAULTS)
  const mixed = normalizeAppearance({ design: 'dots', scheme: 'neon', motion: 'soft', homeSplit: 500, homeDirection: 'column', homeSwap: 'yes' })
  assert.deepEqual([mixed.design, mixed.scheme, mixed.motion, mixed.homeDirection], ['dots', DEFAULTS.scheme, 'soft', 'column'])
  assert.ok(mixed.homeSplit >= SPLIT_MIN && mixed.homeSplit <= SPLIT_MAX)
  assert.equal(clampSplit(-5), SPLIT_MIN)
})
