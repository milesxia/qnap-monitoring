// Pure layout logic for the home page's services: merging a saved personal
// layout with the cards the server returns, moving items around, and packing
// groups into rows. The server stores the result as opaque JSON per user and
// device.

export const UNGROUPED = '__ungrouped__'
export const SIZES = ['auto', 's', 'w']
export const CAROUSEL_CHOICES = [0, 10, 20, 30, 60]

export function emptyLayout() {
  return { version: 2, sections: [], items: [], carousel_seconds: 0 }
}

// A plain address: not a container, a monitored node or a connected service.
export function isSite(card) {
  const settings = card?.settings || {}
  return card?.card_type !== 'container' && !settings.container && !settings.node_monitor?.node_id && !settings.integration_instance_id
}

// Layouts saved before 11.0.0-alpha.8 had four sizes; the two big ones become wide.
function sizeOf(item, version) {
  if (version >= 2) return SIZES.includes(item.size) ? item.size : 'auto'
  return item.size === 'l' || item.size === 'w' ? 'w' : 'auto'
}

function byAdminOrder(a, b) {
  return (a.sort_order ?? 0) - (b.sort_order ?? 0) || String(a.title).localeCompare(String(b.title))
}

// Saved items keep their personal order, group, size and hidden flag. Cards the
// user may no longer see are dropped; new cards join their admin group at the end.
export function mergeLayout(saved, groups, cards) {
  const source = saved && typeof saved === 'object' ? saved : emptyLayout()
  const version = Number(source.version) || 1
  const cardById = new Map(cards.map((card) => [card.card_id, card]))
  const groupIds = new Set(groups.map((group) => group.group_id))
  const homeOf = (card) => (card.group_id && groupIds.has(card.group_id) ? card.group_id : UNGROUPED)
  const items = []
  const seen = new Set()
  for (const item of Array.isArray(source.items) ? source.items : []) {
    if (!item || typeof item.id !== 'string' || seen.has(item.id) || !cardById.has(item.id)) continue
    seen.add(item.id)
    const card = cardById.get(item.id)
    const group = item.group === UNGROUPED || groupIds.has(item.group) ? item.group : homeOf(card)
    items.push({ id: item.id, group, size: sizeOf(item, version), hidden: Boolean(item.hidden) })
  }
  const groupRank = new Map([...groups].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)).map((group, index) => [group.group_id, index]))
  const rank = (card) => groupRank.get(homeOf(card)) ?? groups.length
  const fresh = cards.filter((entry) => !seen.has(entry.card_id)).sort((a, b) => rank(a) - rank(b) || byAdminOrder(a, b))
  for (const card of fresh) {
    items.push({ id: card.card_id, group: homeOf(card), size: 'auto', hidden: false })
  }
  const sections = []
  const known = (id) => sections.some((section) => section.id === id)
  // The old page kept addresses without a group at the very end; the new one starts with them.
  for (const section of version >= 2 && Array.isArray(source.sections) ? source.sections : []) {
    if (section && (groupIds.has(section.id) || section.id === UNGROUPED) && !known(section.id)) {
      sections.push({ id: section.id, collapsed: Boolean(section.collapsed) })
    }
  }
  const sitesFirst = cards.some((card) => homeOf(card) === UNGROUPED) && cards.filter((card) => homeOf(card) === UNGROUPED).every(isSite)
  if (sitesFirst && !known(UNGROUPED) && !sections.length) sections.push({ id: UNGROUPED, collapsed: false })
  const ordered = [...groups].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || String(a.name).localeCompare(String(b.name)))
  for (const group of ordered) if (!known(group.group_id)) sections.push({ id: group.group_id, collapsed: false })
  if (!known(UNGROUPED)) sections.push({ id: UNGROUPED, collapsed: false })
  const seconds = Number(source.carousel_seconds)
  return { version: 2, sections, items, carousel_seconds: CAROUSEL_CHOICES.includes(seconds) ? seconds : 0 }
}

// Moves an item into `group`, before `beforeId` (or to the end of the group).
export function moveItem(layout, id, group, beforeId = null) {
  const index = layout.items.findIndex((item) => item.id === id)
  if (index < 0 || id === beforeId) return layout
  const items = [...layout.items]
  const [item] = items.splice(index, 1)
  const moved = { ...item, group }
  let at = beforeId ? items.findIndex((entry) => entry.id === beforeId) : -1
  if (at < 0) {
    const last = items.map((entry) => entry.group).lastIndexOf(group)
    at = last < 0 ? items.length : last + 1
  }
  items.splice(at, 0, moved)
  return { ...layout, items }
}

// Swaps an item with its visible neighbour in the same group (keyboard and touch fallback).
export function shiftItem(layout, id, delta) {
  const item = layout.items.find((entry) => entry.id === id)
  if (!item) return layout
  const siblings = layout.items.filter((entry) => entry.group === item.group && !entry.hidden)
  const position = siblings.findIndex((entry) => entry.id === id)
  const target = siblings[position + delta]
  if (!target) return layout
  const before = delta < 0 ? target.id : siblings[position + delta + 1]?.id || null
  return moveItem(layout, id, item.group, before)
}

export function updateItem(layout, id, changes) {
  return { ...layout, items: layout.items.map((item) => (item.id === id ? { ...item, ...changes } : item)) }
}

export function shiftSection(layout, id, delta) {
  const sections = [...layout.sections]
  const index = sections.findIndex((section) => section.id === id)
  const target = index + delta
  if (index < 0 || target < 0 || target >= sections.length) return layout
  ;[sections[index], sections[target]] = [sections[target], sections[index]]
  return { ...layout, sections }
}

export function toggleSection(layout, id) {
  return { ...layout, sections: layout.sections.map((section) => (section.id === id ? { ...section, collapsed: !section.collapsed } : section)) }
}

// Sections with their visible items, in display order.
export function buildView(layout, groups, { includeEmpty = false, cards = [] } = {}) {
  const names = new Map(groups.map((group) => [group.group_id, group.name]))
  const cardById = new Map(cards.map((card) => [card.card_id, card]))
  return layout.sections
    .map((section) => {
      const items = layout.items.filter((item) => item.group === section.id && !item.hidden)
      const sites = items.length > 0 && items.every((item) => isSite(cardById.get(item.id)))
      return { ...section, items, sites, name: section.id === UNGROUPED ? (sites ? '网址' : '未分组') : names.get(section.id) || '' }
    })
    .filter((section) => includeEmpty || section.items.length)
}

// How many columns fit, and how tall tiles are, for each tile size.
export const TILE_MIN = { s: 104, m: 126, l: 160 }
const PHONE_MIN = { s: 78, m: 100, l: 150 } // four, three or two to a row

export function columnsFor(width, tileSize, gap = 12) {
  const sizes = width < 520 ? PHONE_MIN : TILE_MIN
  return Math.max(2, Math.min(10, Math.floor((width + gap) / ((sizes[tileSize] || sizes.m) + gap))))
}

// Places groups side by side in rows of `cols` columns. A group keeps its place
// in the order, except that a later one may fill the end of a row it fits into.
// Space left at the end of a row goes to the tiles, so a row has no hole unless
// its tiles would become wider than three columns.
// Large cards of a group stand side by side, each under the shortest column so far. What stays free
// beside or under them is filled with the first small tiles of the group.
export const CARD_MIN = 330

export function cardColumns(width, gap, cards, tiles, cols) {
  const room = Math.max(1, Math.floor((width + gap) / (CARD_MIN + gap)))
  if (room <= cards) return room
  // One more column for tiles alone, if there are enough of them for two lines.
  return cards + (tiles >= 2 * Math.max(1, Math.floor(cols / (cards + 1))) ? 1 : 0)
}

export function freeLines(heights, columns, line) {
  const bottoms = Array(columns).fill(0)
  for (const height of heights) bottoms[bottoms.indexOf(Math.min(...bottoms))] += height
  const end = Math.max(...bottoms)
  return bottoms.map((bottom) => Math.max(0, Math.floor((end - bottom) / line + 0.2)))
}

function takeLines(cells, lines, span) {
  let used = 0
  let done = 0
  let count = 0
  for (const cell of cells) {
    const w = Math.min(cell.w, span)
    if (used + w > span) {
      done += 1
      used = 0
    }
    if (done >= lines) break
    used += w
    count += 1
  }
  return cells.splice(0, count)
}

export function packSections(sections, cols, widthOf) {
  const rest = sections.map((section) => {
    // Services shown as large cards stand above the tiles of their group, across the whole width.
    const panels = section.panels || []
    const cells = section.items.filter((item) => !panels.includes(item)).map((item) => ({ item, w: Math.min(cols, Math.max(1, widthOf(item))) }))
    const full = section.sites || section.collapsed || !cells.length || panels.length > 0
    return { section, cells, span: full ? cols : Math.min(cols, cells.reduce((sum, cell) => sum + cell.w, 0)), full }
  })
  const placed = []
  while (rest.length) {
    const row = [rest.shift()]
    let free = cols - row[0].span
    while (free > 0) {
      const next = rest.findIndex((entry) => !entry.full && entry.span <= free)
      if (next < 0) break
      const [entry] = rest.splice(next, 1)
      row.push(entry)
      free -= entry.span
    }
    if (free > 0) {
      const last = row[row.length - 1]
      last.span += Math.max(0, Math.min(free, last.cells.length * maxWidth(cols) - last.span))
    }
    placed.push(...row)
  }
  return placed.map((entry) => {
    const { free = [], ...section } = entry.section
    const span = Math.max(1, Math.floor(cols / Math.max(1, free.length)))
    const fills = free.map((lines, column) => ({ column, lines, span, cells: lines ? fillLines(takeLines(entry.cells, lines, span), span, cols) : [] })).filter((fill) => fill.cells.length)
    return { ...section, panels: section.panels || [], fills, span: Math.max(1, entry.span), cells: section.sites ? entry.cells : fillLines(entry.cells, entry.span, cols) }
  })
}

const maxWidth = (cols) => Math.min(cols, cols >= 5 ? 3 : 2)

function fillLines(cells, span, cols) {
  const result = []
  let line = []
  let used = 0
  const close = () => {
    let free = span - used
    // Tiles that are wide already (they carry figures) grow first, then from the left.
    const order = [...line].sort((a, b) => b.w - a.w)
    for (let pass = 0; free > 0 && pass < 3; pass += 1) {
      for (const cell of order) {
        if (free > 0 && cell.w < maxWidth(cols)) {
          cell.w += 1
          free -= 1
        }
      }
    }
    result.push(...line)
    line = []
    used = 0
  }
  for (const cell of cells) {
    const w = Math.min(cell.w, span)
    if (used + w > span) close()
    line.push({ item: cell.item, w })
    used += w
  }
  if (line.length) close()
  return result
}

// Chooses the address to open: the internal one when the panel itself is being
// reached over a home network address, otherwise the external one.
export function pickUrl(card, hostname) {
  const host = String(hostname || '').replace(/^\[|\]$/g, '').toLowerCase()
  const onLan = /^(10\.|127\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.)/.test(host)
    || host === 'localhost' || host.endsWith('.local') || host.endsWith('.lan') || host.endsWith('.home.arpa')
    || /^(fe80:|f[cd][0-9a-f]{2}:)/.test(host)
  const first = onLan ? card.internal_url : card.external_url
  return first || card.external_url || card.internal_url || ''
}

// Puts parts of different heights into columns without holes: each goes to the highest free place, in order. A column
// has two halves; a narrow part takes one, and the next narrow one goes beside it. One that
// stays alone gets the whole column with `fill`. `parts` are { span, height }.
export function packParts(parts, columns, gap, fill = false) {
  const ends = Array(columns * 2).fill(0)
  let open = -1 // the free half beside a narrow part
  const places = parts.map(({ span, height }) => {
    const width = Math.min(span, ends.length)
    let at = 0
    let top = Infinity
    if (width === 1 && open >= 0) {
      at = open
      top = ends[at]
    } else {
      for (let start = 0; start + width <= ends.length; start += 2) {
        const need = Math.max(...ends.slice(start, start + Math.max(width, 2)))
        if (need < top) [at, top] = [start, need]
      }
    }
    for (let unit = at; unit < at + width; unit += 1) ends[unit] = top + height + gap
    if (width === 1 && open !== at) {
      open = at + 1
      ends[open] = top // its partner starts level with it
    } else open = -1
    return { unit: at, width, top }
  })
  if (fill) places.forEach((place) => { if (place.width === 1 && !places.some((other) => other !== place && other.width === 1 && other.top === place.top && other.unit === (place.unit ^ 1))) place.width = 2 })
  return { places, height: Math.max(0, ...ends) - (parts.length ? gap : 0) }
}
