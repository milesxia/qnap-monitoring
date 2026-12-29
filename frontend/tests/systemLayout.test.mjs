import assert from 'node:assert/strict'
import { test } from 'node:test'

const { normalizeAppearance, WINDOW_IDS } = await import('../src/design/designs.js')
const { packParts } = await import('../src/home/layout.js')
// These two need Vue, which is only there after npm ci.
const layout = await import('../src/lib/systemLayout.js').catch(() => null)
const { appearance } = layout ? await import('../src/lib/appearance.js') : {}

test('parts of different heights leave no holes', () => {
  const { places, height } = packParts([{ span: 2, height: 600 }, { span: 2, height: 300 }, { span: 2, height: 150 }, { span: 2, height: 100 }], 2, 10)
  assert.deepEqual(places.map(({ unit, top }) => [unit, top]), [[0, 0], [2, 0], [2, 310], [2, 470]])
  assert.equal(height, 600)
})
test('two narrow parts stand side by side and the next one starts in line again', () => {
  const { places } = packParts([{ span: 2, height: 100 }, { span: 1, height: 50 }, { span: 1, height: 80 }, { span: 2, height: 40 }, { span: 1, height: 30 }, { span: 2, height: 20 }], 1, 10)
  assert.deepEqual(places.map(({ unit, width, top }) => [unit, width, top]), [[0, 2, 0], [0, 1, 110], [1, 1, 110], [0, 2, 200], [0, 1, 250], [0, 2, 290]])
})
test('a narrow part without a partner gets the whole column', () => {
  const parts = [{ span: 1, height: 50 }, { span: 2, height: 40 }, { span: 1, height: 30 }, { span: 1, height: 30 }]
  assert.deepEqual(packParts(parts, 1, 10, true).places.map(({ unit, width }) => [unit, width]), [[0, 2], [0, 2], [0, 1], [1, 1]])
  assert.equal(packParts(parts, 1, 10).places[0].width, 1)
})
test('a wide part starts below everything', () => {
  const { places, height } = packParts([{ span: 2, height: 100 }, { span: 2, height: 50 }, { span: 4, height: 10 }], 2, 10)
  assert.deepEqual([places[2].unit, places[2].top, height], [0, 110, 120])
  assert.equal(packParts([], 2, 10).height, 0)
})
test('arrangements from alpha.9 are kept and odd ones cleaned', () => {
  const old = normalizeAppearance({ design: 'dots', homeWindows: ['fans', 'temps', 'x'], homeSwap: true })
  assert.deepEqual(old.systemLayout, { wide: { order: ['main', 'fans', 'temps'], sizes: {}, hidden: [] }, phone: null })
  assert.equal(old.phoneSwap, true, 'the phone followed the same switch before')
  assert.equal(normalizeAppearance({ homeSwap: true, phoneSwap: false }).phoneSwap, false)
  const odd = normalizeAppearance({ systemLayout: { wide: { order: ['fans', 'fans', 7], sizes: { fans: 'narrow', temps: 'huge' }, hidden: ['cpu', 'x'] }, phone: 'x' } })
  assert.deepEqual(odd.systemLayout, { wide: { order: ['fans'], sizes: { fans: 'narrow' }, hidden: ['cpu'] }, phone: null })
  assert.deepEqual(normalizeAppearance({}).systemLayout.wide.order, WINDOW_IDS)
})
test('the phone gets its own arrangement with the first change there', { skip: !layout }, () => {
  layout.screenKind.value = 'phone'
  layout.hideWindow('fans')
  layout.resizeWindow('temps', 'narrow')
  layout.moveWindow('device', 0)
  assert.equal(layout.shownWindows.value[0], 'device')
  assert.deepEqual(layout.hiddenWindows.value, ['fans'])
  layout.screenKind.value = 'wide'
  assert.ok(layout.shownWindows.value.includes('fans'))
  assert.equal(layout.windowSize('temps'), 'auto')
  layout.setPlace('wide', 'right'); layout.setPlace('phone', 'bottom')
  assert.deepEqual([appearance.homeDirection, appearance.homeSwap, appearance.phoneSwap], ['row', true, true])
  layout.swapSides()
  assert.deepEqual([layout.placeOf('wide'), layout.placeOf('phone')], ['left', 'bottom'])
  layout.screenKind.value = 'phone'
  layout.resetSystem()
  assert.equal(appearance.systemLayout.phone, null)
})
