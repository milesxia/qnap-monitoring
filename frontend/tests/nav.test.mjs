import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { CONTAINER_PAGES, ICONS, MAIN_NAV, OLD_ADDRESSES, PATHS, SETTINGS } from '../src/shell/nav.js'

const router = readFileSync(new URL('../src/router.js', import.meta.url), 'utf8')
const settings = SETTINGS.flatMap((section) => section.pages.map((page) => `/settings/${page.path}`))
const known = new Set(['/', '/monitor', '/nodes', '/settings', '/account', ...CONTAINER_PAGES.map((page) => (page.path ? `/containers/${page.path}` : '/containers')), ...settings])

test('the top bar has five places, and each address exists once', () => {
  assert.deepEqual(MAIN_NAV.map((item) => item.title), ['首页', '监控', '容器', '节点', '设置'])
  for (const item of MAIN_NAV) assert.ok(ICONS[item.key] && known.has(item.to), item.to)
  assert.equal(new Set(settings).size, settings.length)
})

test('every page in the lists has a component, loaded when it is opened', () => {
  const pages = [...router.matchAll(/^  (\w+): \(\) => import\('([^']+)'\)/gm)].map((match) => match[1])
  for (const page of [...CONTAINER_PAGES, ...SETTINGS.flatMap((section) => section.pages)]) assert.ok(pages.includes(page.page), page.page)
  assert.equal(new Set(pages).size, pages.length)
})

test('addresses from earlier versions lead somewhere', () => {
  for (const [from, to] of Object.entries(OLD_ADDRESSES)) assert.ok(from.startsWith('/admin') && known.has(to), `${from} -> ${to}`)
  assert.equal(Object.keys(OLD_ADDRESSES).length, 18)
  for (const path of Object.values(PATHS)) assert.ok(known.has(path), path)
})
