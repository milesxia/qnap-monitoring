// Pure layout logic for the service desktop: merging a saved personal layout
// with the cards the server currently returns, and moving items around.
// The server stores the result as opaque JSON per user, device and mode.

export const UNGROUPED = '__ungrouped__'
export const SIZES = ['s', 'm', 'l', 'w']
export const CAROUSEL_CHOICES = [0, 10, 20, 30, 60]

export function emptyLayout() {
  return { version: 1, sections: [], items: [], carousel_seconds: 0 }
}

function defaultSize(card) {
  return card?.settings?.integration_instance_id ? 'm' : 's'
}

function byAdminOrder(a, b) {
  return (a.sort_order ?? 0) - (b.sort_order ?? 0) || String(a.title).localeCompare(String(b.title))
}

// Saved items keep their personal order, group, size and hidden flag. Cards the
// user may no longer see are dropped; new cards join their admin group at the end.
export function mergeLayout(saved, groups, cards) {
  const source = saved && typeof saved === 'object' ? saved : emptyLayout()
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
    items.push({ id: item.id, group, size: SIZES.includes(item.size) ? item.size : defaultSize(card), hidden: Boolean(item.hidden) })
  }
  const groupRank = new Map([...groups].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)).map((group, index) => [group.group_id, index]))
  const rank = (card) => groupRank.get(homeOf(card)) ?? groups.length
  const fresh = cards.filter((entry) => !seen.has(entry.card_id)).sort((a, b) => rank(a) - rank(b) || byAdminOrder(a, b))
  for (const card of fresh) {
    items.push({ id: card.card_id, group: homeOf(card), size: defaultSize(card), hidden: false })
  }
  const sections = []
  const known = (id) => sections.some((section) => section.id === id)
  for (const section of Array.isArray(source.sections) ? source.sections : []) {
    if (section && (groupIds.has(section.id) || section.id === UNGROUPED) && !known(section.id)) {
      sections.push({ id: section.id, collapsed: Boolean(section.collapsed) })
    }
  }
  const ordered = [...groups].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || String(a.name).localeCompare(String(b.name)))
  for (const group of ordered) if (!known(group.group_id)) sections.push({ id: group.group_id, collapsed: false })
  if (!known(UNGROUPED)) sections.push({ id: UNGROUPED, collapsed: false })
  const seconds = Number(source.carousel_seconds)
  return { version: 1, sections, items, carousel_seconds: CAROUSEL_CHOICES.includes(seconds) ? seconds : 0 }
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
export function buildView(layout, groups, { includeEmpty = false } = {}) {
  const names = new Map(groups.map((group) => [group.group_id, group.name]))
  return layout.sections
    .map((section) => ({
      ...section,
      name: section.id === UNGROUPED ? '未分组' : names.get(section.id) || '',
      items: layout.items.filter((item) => item.group === section.id && !item.hidden),
    }))
    .filter((section) => includeEmpty || section.items.length)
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
