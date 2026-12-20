import assert from 'node:assert/strict'
import { test } from 'node:test'
import { DESKTOP_TEMPLATES, UNGROUPED, buildView, effectiveSize, mergeLayout, moveItem, pickUrl, shiftItem, shiftSection, templateFor, updateItem } from '../src/desktop/layout.js'

const groups = [{ group_id: 'g-media', name: '影音', sort_order: 0 }, { group_id: 'g-dl', name: '下载', sort_order: 10 }]
const cards = [
  { card_id: 'jf', title: 'Jellyfin', group_id: 'g-media', sort_order: 0, settings: { integration_instance_id: 'i1' } },
  { card_id: 'plex', title: 'Plex', group_id: 'g-media', sort_order: 10, settings: {} },
  { card_id: 'qb', title: 'qBittorrent', group_id: 'g-dl', sort_order: 0, settings: {} },
  { card_id: 'nas', title: 'NAS', group_id: null, sort_order: 0, settings: {} },
]

test('a first layout follows the admin order and default sizes', () => {
  const layout = mergeLayout(null, groups, cards)
  assert.deepEqual(layout.sections.map((s) => s.id), ['g-media', 'g-dl', UNGROUPED])
  assert.deepEqual(layout.items.map((i) => [i.id, i.group, i.size]), [['jf', 'g-media', 'm'], ['plex', 'g-media', 's'], ['qb', 'g-dl', 's'], ['nas', UNGROUPED, 's']])
})

test('saved choices survive, gone cards drop out and new cards join their group', () => {
  const saved = { sections: [{ id: 'g-dl', collapsed: true }, { id: 'gone' }], items: [
    { id: 'qb', group: 'g-media', size: 'l' }, { id: 'deleted-card', group: 'g-dl' }, { id: 'plex', group: 'g-dl', hidden: true, size: 'zzz' },
  ], carousel_seconds: 20 }
  const layout = mergeLayout(saved, groups, cards)
  assert.deepEqual(layout.sections.map((s) => [s.id, s.collapsed]), [['g-dl', true], ['g-media', false], [UNGROUPED, false]])
  assert.deepEqual(layout.items.map((i) => [i.id, i.group, i.size, i.hidden]), [
    ['qb', 'g-media', 'l', false], ['plex', 'g-dl', 's', true], ['jf', 'g-media', 'm', false], ['nas', UNGROUPED, 's', false],
  ])
  assert.equal(layout.carousel_seconds, 20)
  assert.equal(mergeLayout({ carousel_seconds: 7 }, groups, cards).carousel_seconds, 0)
})

test('items whose saved group disappeared go back to the card group', () => {
  const layout = mergeLayout({ items: [{ id: 'qb', group: 'deleted-group' }] }, groups, cards)
  assert.equal(layout.items.find((i) => i.id === 'qb').group, 'g-dl')
})

test('moving across groups and to the end of a group', () => {
  let layout = mergeLayout(null, groups, cards)
  layout = moveItem(layout, 'qb', 'g-media', 'jf')
  assert.deepEqual(buildView(layout, groups)[0].items.map((i) => i.id), ['qb', 'jf', 'plex'])
  layout = moveItem(layout, 'jf', 'g-dl')
  assert.deepEqual(buildView(layout, groups, { includeEmpty: true })[1].items.map((i) => i.id), ['jf'])
  layout = moveItem(layout, 'nas', 'g-media')
  assert.deepEqual(buildView(layout, groups)[0].items.map((i) => i.id), ['qb', 'plex', 'nas'])
})

test('shifting skips hidden neighbours and stops at the edges', () => {
  let layout = mergeLayout(null, groups, [...cards, { card_id: 'emby', title: 'Emby', group_id: 'g-media', sort_order: 20, settings: {} }])
  layout = updateItem(layout, 'plex', { hidden: true })
  layout = shiftItem(layout, 'emby', -1)
  assert.deepEqual(buildView(layout, groups)[0].items.map((i) => i.id), ['emby', 'jf'])
  assert.equal(shiftItem(layout, 'emby', -1), layout)
  layout = shiftItem(layout, 'emby', 1)
  assert.deepEqual(buildView(layout, groups)[0].items.map((i) => i.id), ['jf', 'emby'])
})

test('sections reorder and empty ones are hidden outside edit mode', () => {
  let layout = mergeLayout(null, groups, cards.filter((c) => c.card_id !== 'nas'))
  layout = shiftSection(layout, 'g-dl', -1)
  assert.deepEqual(buildView(layout, groups).map((s) => s.id), ['g-dl', 'g-media'])
  assert.deepEqual(buildView(layout, groups, { includeEmpty: true }).map((s) => s.name), ['下载', '影音', '未分组'])
})

test('the internal address is used only from a home network', () => {
  const card = { internal_url: 'http://192.168.1.10:8096', external_url: 'https://media.example.com' }
  for (const host of ['192.168.1.5', '10.0.0.2', '172.20.1.1', 'nas.local', 'localhost', '[fd12::1]']) assert.equal(pickUrl(card, host), card.internal_url, host)
  for (const host of ['panel.example.com', '172.32.0.1', '8.8.8.8']) assert.equal(pickUrl(card, host), card.external_url, host)
  assert.equal(pickUrl({ internal_url: 'http://x' }, 'panel.example.com'), 'http://x')
  assert.equal(pickUrl({}, 'nas.local'), '')
})

test('desktop templates: ten layouts, kept per saved layout, unknown ones fall back', () => {
  assert.deepEqual(DESKTOP_TEMPLATES.map((t) => t.id), ['s01', 's02', 's03', 's04', 's05', 's06', 's07', 's08', 's09', 's10'])
  assert.equal(mergeLayout(null, groups, cards).template, 's01')
  assert.equal(mergeLayout({ template: 's04' }, groups, cards).template, 's04')
  assert.equal(mergeLayout({ template: 'x99' }, groups, cards).template, 's01')
  assert.equal(templateFor({ template: 'nope' }).id, 's01')
})

test('templates with a fixed size override each tile, others keep the own size', () => {
  const item = { id: 'jf', size: 'l' }
  assert.equal(effectiveSize({ template: 's01' }, item), 'l')
  assert.equal(effectiveSize({ template: 's03' }, item), 'l')
  assert.equal(effectiveSize({ template: 's02' }, item), 's')
  assert.equal(effectiveSize({ template: 's04' }, item), 'm')
  assert.equal(effectiveSize({ template: 's09' }, { id: 'x', size: 's' }), 'l')
})

test('node monitor cards start large', () => {
  const layout = mergeLayout(null, [], [{ card_id: 'node', title: 'Backup NAS', settings: { node_monitor: { node_id: 'n1' } } }])
  assert.equal(layout.items[0].size, 'l')
})
