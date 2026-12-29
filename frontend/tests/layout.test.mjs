import assert from 'node:assert/strict'
import { test } from 'node:test'
import { UNGROUPED, buildView, cardColumns, columnsFor, freeLines, isSite, mergeLayout, moveItem, packSections, pickUrl, shiftItem, shiftSection, updateItem } from '../src/home/layout.js'

const groups = [{ group_id: 'g-media', name: '影音', sort_order: 0 }, { group_id: 'g-dl', name: '下载', sort_order: 10 }]
const cards = [
  { card_id: 'jf', title: 'Jellyfin', group_id: 'g-media', sort_order: 0, settings: { integration_instance_id: 'i1' } },
  { card_id: 'plex', title: 'Plex', group_id: 'g-media', sort_order: 10, settings: {} },
  { card_id: 'qb', title: 'qBittorrent', group_id: 'g-dl', sort_order: 0, settings: {} },
  { card_id: 'nas', title: 'NAS', group_id: null, sort_order: 0, settings: {} },
]

test('a first layout follows the admin order and default sizes', () => {
  const layout = mergeLayout(null, groups, cards)
  assert.deepEqual(layout.sections.map((s) => s.id), [UNGROUPED, 'g-media', 'g-dl'], 'plain addresses without a group come first')
  assert.deepEqual(layout.items.map((i) => [i.id, i.group, i.size]), [['jf', 'g-media', 'auto'], ['plex', 'g-media', 'auto'], ['qb', 'g-dl', 'auto'], ['nas', UNGROUPED, 'auto']])
})

test('saved choices survive, gone cards drop out and new cards join their group', () => {
  const saved = { version: 2, sections: [{ id: 'g-dl', collapsed: true }, { id: 'gone' }], items: [
    { id: 'qb', group: 'g-media', size: 'w' }, { id: 'deleted-card', group: 'g-dl' }, { id: 'plex', group: 'g-dl', hidden: true, size: 'zzz' },
  ], carousel_seconds: 20 }
  const layout = mergeLayout(saved, groups, cards)
  assert.deepEqual(layout.sections.map((s) => [s.id, s.collapsed]), [['g-dl', true], ['g-media', false], [UNGROUPED, false]])
  assert.deepEqual(layout.items.map((i) => [i.id, i.group, i.size, i.hidden]), [
    ['qb', 'g-media', 'w', false], ['plex', 'g-dl', 'auto', true], ['jf', 'g-media', 'auto', false], ['nas', UNGROUPED, 'auto', false],
  ])
  assert.equal(layout.carousel_seconds, 20)
  assert.equal(mergeLayout({ carousel_seconds: 7 }, groups, cards).carousel_seconds, 0)
})

test('layouts saved before alpha.8 keep order, groups and hidden cards; big sizes become wide', () => {
  const old = { version: 1, template: 's04', sections: [{ id: UNGROUPED }, { id: 'g-dl' }], items: [
    { id: 'qb', group: 'g-media', size: 'l' }, { id: 'plex', group: 'g-media', size: 'm', hidden: true }, { id: 'jf', group: 'g-dl', size: 's' },
  ], carousel_seconds: 30 }
  const layout = mergeLayout(old, groups, cards)
  assert.equal(layout.version, 2)
  assert.deepEqual(layout.items.slice(0, 3).map((i) => [i.id, i.group, i.size, i.hidden]), [['qb', 'g-media', 'w', false], ['plex', 'g-media', 'auto', true], ['jf', 'g-dl', 'auto', false]])
  assert.equal(layout.carousel_seconds, 30)
  assert.equal('template' in layout, false)
})

test('items whose saved group disappeared go back to the card group', () => {
  const layout = mergeLayout({ items: [{ id: 'qb', group: 'deleted-group' }] }, groups, cards)
  assert.equal(layout.items.find((i) => i.id === 'qb').group, 'g-dl')
})

const inGroup = (layout, id) => buildView(layout, groups, { includeEmpty: true }).find((section) => section.id === id).items

test('moving across groups and to the end of a group', () => {
  let layout = mergeLayout(null, groups, cards)
  layout = moveItem(layout, 'qb', 'g-media', 'jf')
  assert.deepEqual(inGroup(layout, 'g-media').map((i) => i.id), ['qb', 'jf', 'plex'])
  layout = moveItem(layout, 'jf', 'g-dl')
  assert.deepEqual(inGroup(layout, 'g-dl').map((i) => i.id), ['jf'])
  layout = moveItem(layout, 'nas', 'g-media')
  assert.deepEqual(inGroup(layout, 'g-media').map((i) => i.id), ['qb', 'plex', 'nas'])
})

test('shifting skips hidden neighbours and stops at the edges', () => {
  let layout = mergeLayout(null, groups, [...cards, { card_id: 'emby', title: 'Emby', group_id: 'g-media', sort_order: 20, settings: {} }])
  layout = updateItem(layout, 'plex', { hidden: true })
  layout = shiftItem(layout, 'emby', -1)
  assert.deepEqual(inGroup(layout, 'g-media').map((i) => i.id), ['emby', 'jf'])
  assert.equal(shiftItem(layout, 'emby', -1), layout)
  layout = shiftItem(layout, 'emby', 1)
  assert.deepEqual(inGroup(layout, 'g-media').map((i) => i.id), ['jf', 'emby'])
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

test('websites are told apart from containers, nodes and connected services', () => {
  assert.equal(isSite({ settings: {} }), true)
  assert.equal(isSite({ card_type: 'container' }), false)
  assert.equal(isSite({ settings: { container: { name: 'emby' } } }), false)
  assert.equal(isSite({ settings: { node_monitor: { node_id: 'n1' } } }), false)
  assert.equal(isSite({ settings: { integration_instance_id: 'i1' } }), false)
  const view = buildView(mergeLayout(null, [], [{ card_id: 'a', title: 'A', settings: {} }]), [], { cards: [{ card_id: 'a', settings: {} }] })
  assert.deepEqual([view[0].name, view[0].sites], ['网址', true])
})

test('phones get three standard tiles to a row, wide screens many more', () => {
  assert.deepEqual(['s', 'm', 'l'].map((size) => columnsFor(362, size)), [4, 3, 2])
  assert.equal(columnsFor(861, 'm'), 6)
  assert.ok(columnsFor(5000, 's') <= 10)
  assert.equal(columnsFor(0, 'm'), 2)
})

const section = (id, count, extra = {}) => ({ id, items: Array.from({ length: count }, (_, index) => ({ id: `${id}${index}` })), ...extra })

test('groups share rows without holes and without overflowing', () => {
  for (const cols of [2, 3, 4, 6, 7, 9]) {
    for (const counts of [[5, 1, 3, 2, 1, 2, 4], [1], [1, 1, 1], [14, 3], [2, 2, 2, 2]]) {
      const packed = packSections(counts.map((count, index) => section(`g${index}-`, count)), cols, () => 1)
      assert.equal(packed.length, counts.length)
      assert.equal(new Set(packed.flatMap((entry) => entry.cells.map((cell) => cell.item.id))).size, counts.reduce((a, b) => a + b, 0), 'every tile once')
      let used = 0
      for (const entry of packed) {
        assert.ok(entry.span >= 1 && entry.span <= cols)
        if (used + entry.span > cols) used = 0
        used += entry.span
        let line = 0
        for (const cell of entry.cells) {
          assert.ok(cell.w <= entry.span, 'a tile fits its group')
          line = line + cell.w > entry.span ? cell.w : line + cell.w
        }
      }
    }
  }
})

test('a later group fills the end of a row; websites and folded groups take a whole row', () => {
  const packed = packSections([section('web', 3, { sites: true }), section('media', 5), section('files', 3), section('home', 1)], 6, () => 1)
  assert.deepEqual(packed.map((entry) => [entry.id, entry.span]), [['web', 6], ['media', 5], ['home', 1], ['files', 6]])
  assert.equal(packSections([section('a', 2, { collapsed: true })], 6, () => 1)[0].span, 6)
  const wide = packSections([section('one', 1)], 6, () => 1)[0]
  assert.equal(wide.cells[0].w, 3, 'a lone tile grows, but not across the whole page')
})

test('the first small tiles stand beside and under the large cards', () => {
  assert.equal(cardColumns(900, 12, 2, 10, 6), 2)
  assert.equal(cardColumns(900, 12, 1, 10, 6), 2, 'a single card leaves half the width to tiles')
  assert.equal(cardColumns(900, 12, 1, 3, 6), 1, 'three tiles are too few for that')
  assert.equal(cardColumns(380, 12, 3, 10, 3), 1, 'phones: one below the other')
  assert.deepEqual(freeLines([357, 631], 2, 128), [2, 0])
  assert.deepEqual(freeLines([300], 2, 128), [0, 2])
  assert.deepEqual(freeLines([300, 200, 90], 2, 128), [0, 0], 'the third card goes under the shorter one')

  const items = Array.from({ length: 12 }, (_, index) => ({ id: `t${index}` }))
  const [group] = packSections([{ id: 'media', items, panels: items.slice(0, 2), free: [2, 0] }], 6, () => 1)
  assert.equal(group.fills.length, 1)
  assert.equal(group.fills[0].column, 0)
  assert.deepEqual(group.fills[0].cells.map((cell) => cell.item.id), ['t2', 't3', 't4', 't5', 't6', 't7'])
  assert.deepEqual(group.cells.map((cell) => cell.item.id), ['t8', 't9', 't10', 't11'])
  assert.equal(group.cells.reduce((sum, cell) => sum + cell.w, 0), 6, 'the last line is still filled')
})
