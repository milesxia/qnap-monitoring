import assert from 'node:assert/strict'
import { test } from 'node:test'
import { formatField } from '../src/lib/format.js'

test('live fields format by their value type and unit', () => {
  assert.equal(formatField({ value: null }), '—')
  assert.equal(formatField({ value: 42.345, value_type: 'percent' }), '42.3%')
  assert.equal(formatField({ value: 'online', value_type: 'status' }), '在线')
  assert.equal(formatField({ value: 'rebuilding', value_type: 'status' }), 'rebuilding')
  assert.equal(formatField({ value: 7200, value_type: 'number', unit: 's' }), '2 小时')
  assert.equal(formatField({ value: 172800, value_type: 'number', unit: 's' }), '2 天')
  assert.equal(formatField({ value: 12, value_type: 'number', unit: 'ticks' }), '12')
  assert.equal(formatField({ value: 3.14159, value_type: 'number', unit: '个' }), '3.14 个')
  assert.match(formatField({ value: 2048, value_type: 'number', unit: 'B/s' }), /\/s$/)
  assert.equal(formatField({ value: 'v1.2', value_type: 'string' }), 'v1.2')
})
