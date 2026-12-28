import assert from 'node:assert/strict'
import { test } from 'node:test'
import { niceMax, niceRateMax, smoothPath, windowOf } from '../src/lib/chart.js'

const numbers = (path) => [...path.matchAll(/-?\d+(?:\.\d+)?/g)].map((match) => Number(match[0]))

test('the curve passes through every point and never leaves their range', () => {
  const values = [0, 100, 0, 0, 40, 100, 100, 20]
  const path = smoothPath(values.map((value, index) => [index * 10, value]))
  const ys = numbers(path).filter((_, index) => index % 2)
  assert.ok(Math.min(...ys) >= 0 && Math.max(...ys) <= 100, 'no overshoot above 100% or below 0')
  assert.equal(path.match(/C/g).length, values.length - 1)
  assert.ok(path.startsWith('M0 0C'))
})

test('missing measurements leave a gap; a single one is a dot', () => {
  assert.equal(smoothPath([]), '')
  assert.equal(smoothPath([[0, null], [1, null]]), '')
  assert.equal(smoothPath([[5, 7]]), 'M5 7h0.01')
  assert.equal(smoothPath([[0, 1], [1, 2], [2, null], [3, 4], [4, 5]]).match(/M/g).length, 2)
})

test('axes end on round numbers above the highest value', () => {
  assert.equal(niceMax([3, 71], 1), 80)
  assert.equal(niceMax([], 200), 300)
  assert.ok(niceMax([99.9]) >= 99.9)
  const MB = 1024 * 1024
  assert.equal(niceRateMax([48.6e6]) / MB, 60)
  assert.equal(niceRateMax([0, null]) / 1024, 300)
  for (const value of [1, 999, 1e5, 3.3e6, 1.2e8, 2e9]) assert.ok(niceRateMax([value], 1) >= value, String(value))
})

test('the window has a fixed length with the newest value last', () => {
  assert.deepEqual(windowOf([1, 2], 4), [null, null, 1, 2])
  assert.deepEqual(windowOf([1, 2, 3], 2), [2, 3])
})
