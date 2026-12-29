import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TEXT_ICON_COLORS, runState, textIcon, usageParts, initials } from '../src/lib/cardExtras.js'

test('text icons keep four characters and a safe colour', () => {
  assert.equal(textIcon({ settings: {} }), null)
  assert.equal(textIcon({ settings: { text_icon: { text: '  ' } } }), null)
  assert.deepEqual(textIcon({ settings: { text_icon: { text: '影视资料库', color: '#dc2626' } } }), { text: '影视资料', color: '#dc2626' })
  assert.equal(textIcon({ settings: { text_icon: { text: 'AB', color: 'red; background:url(x)' } } }).color, TEXT_ICON_COLORS[0])
})

test('container states map to a tone and a label', () => {
  assert.equal(runState(null), null)
  assert.equal(runState({ state: 'pending' }), null)
  assert.equal(runState({ state: 'unknown' }), null)
  assert.deepEqual(runState({ state: 'running' }), { tone: 'ok', label: '运行中' })
  assert.equal(runState({ state: 'running', health: 'unhealthy' }).tone, 'warn')
  assert.equal(runState({ state: 'exited' }).tone, 'error')
  assert.equal(runState({ state: 'removed' }).label, '容器已不在')
})

test('usage shows only for running containers with numbers', () => {
  assert.deepEqual(usageParts({ state: 'exited', cpu_percent: 1 }), [])
  assert.deepEqual(usageParts({ state: 'running' }), [])
  const parts = usageParts({ state: 'running', cpu_percent: 3.25, memory_bytes: 157286400 })
  assert.deepEqual(parts.map((part) => part.value), ['3.3%', '150 MB'])
  assert.equal(usageParts({ state: 'running', cpu_percent: 42.6 })[0].value, '43%')
})

test('initials tell apps without a picture apart', () => {
  const cases = { MoviePilot: 'MP', 'QM-Music': 'QM', Audiobookshelf: 'A', 道理鱼音乐: '道', ChineseSubFinder: 'CS', 'music-tag-web': 'MT', '阅读 WebView': '阅', IYUUPlus: 'IY', n8n: 'N8', '': '', '★ 收藏': '' }
  for (const [name, expected] of Object.entries(cases)) assert.equal(initials(name), expected, name)
})
