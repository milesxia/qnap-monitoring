<script setup>
// The other half of the home page: addresses first, then the Docker projects in
// their groups, one tile each. Tiles can be arranged per user and device.
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ApiError, apiGet, apiRequest } from '../lib/api.js'
import { appearance } from '../lib/appearance.js'
import { editActions, homeEditing, keepArrangement, resetSystem, restoreArrangement, screenKind } from '../lib/systemLayout.js'
import { TEXT_ICON_COLORS, copyText, runState } from '../lib/cardExtras.js'
import { confirmAction } from '../lib/confirm.js'
import { ACTING, confirmContainerAction, isRunning, runContainerAction } from '../lib/containerActions.js'
import { display as displayRequest, home, services } from '../lib/home.js'
import CardIcon from './CardIcon.vue'
import PlacePicker from './PlacePicker.vue'
import ServicePanel from './ServicePanel.vue'
import ServiceTile from './ServiceTile.vue'
import { UNGROUPED, buildView, cardColumns, columnsFor, emptyLayout, freeLines, mergeLayout, moveItem, packSections, pickUrl, shiftItem, shiftSection, toggleSection, updateItem } from './layout.js'
import { describeTile, tileWidth } from './tile.js'

const props = defineProps({ user: { type: Object, required: true } })

const ICON_SIZES = { s: 32, m: 40, l: 48 }
const SIZE_NAMES = { auto: '自动', s: '标准', w: '宽' }
const PANEL_SIZES = { auto: '大卡片', s: '标准' } // for services with a card of their own
const REFRESH_MS = 15000
const mobileQuery = window.matchMedia('(max-width: 760px)')

const device = ref(mobileQuery.matches ? 'mobile' : 'desktop')
const groups = ref([])
const cards = ref([])
const live = ref({})
const containers = ref({})
const nodes = ref({})
const others = ref([]) // containers without a tile of their own
const operations = ref({ allowed: false, nodes: [] })
const acting = reactive({}) // container id -> what is being done to it
const OTHERS_OPEN = 'qm.others.running'
const othersOpen = ref(window.localStorage.getItem(OTHERS_OPEN) === '1')
const otherById = computed(() => Object.fromEntries(others.value.map((item) => [`other:${item.node_id}:${item.id}`, item])))
const otherTiles = computed(() => Object.entries(otherById.value).map(([key, item]) => ({ key, item, card: { title: item.title, look: item.look }, stopped: !isRunning(item.state) })))
const stoppedTiles = computed(() => otherTiles.value.filter((tile) => tile.stopped))
const stoppedAbove = computed(() => services.stopped - stoppedTiles.value.length)
const quietTiles = computed(() => otherTiles.value.filter((tile) => !tile.stopped))
// What a tile knows about its container, with the action that runs on it right now.
const withActing = (entry) => (entry?.id && acting[entry.id] ? { ...entry, acting: acting[entry.id] } : entry)
const containerOf = (id) => withActing(containers.value[id] || otherById.value[id])
const canAct = (entry) => Boolean(entry?.id && operations.value.nodes.includes(entry.node_id || 'local'))
function toggleOthers() {
  othersOpen.value = !othersOpen.value
  window.localStorage.setItem(OTHERS_OPEN, othersOpen.value ? '1' : '0')
}
const unconnected = ref([]) // known services without an account
const HUSH = 'qm.connect.hidden'
const hushed = ref(readHushed())
const offers = computed(() => unconnected.value.filter((item) => !hushed.value.includes(item.provider_id)))
function readHushed() {
  try { return JSON.parse(window.localStorage.getItem(HUSH) || '[]') } catch { return [] }
}
function hush() {
  hushed.value = [...hushed.value, ...offers.value.map((item) => item.provider_id)]
  try { window.localStorage.setItem(HUSH, JSON.stringify(hushed.value)) } catch { /* private window */ }
}
const layout = ref(emptyLayout())
const savedAt = ref(null)
const loaded = ref(false)
const error = ref('')
const message = ref('')
const editing = homeEditing // the system side is arranged in the same go
editing.value = false
let kept = null
const snapshot = ref(null)
const selectedId = ref(null)
const saving = ref(false)
const drag = reactive({ id: null, x: 0, y: 0, title: '' })
const display = reactive({ on: false, index: 0, chrome: true, wakeNote: '', prompt: false })
const readOnly = computed(() => Boolean(props.user.display))
const isAdmin = computed(() => props.user.role === 'admin' && !props.user.display)
const menu = reactive({ open: false, x: 0, y: 0, itemId: null, section: null })
const viewer = reactive({ open: false, url: '', title: '' })
const quickAdd = reactive({ open: false, title: '', internal_url: '', external_url: '', group: '', text: '', color: TEXT_ICON_COLORS[0], busy: false, error: '' })

const cardById = computed(() => Object.fromEntries(cards.value.map((card) => [card.card_id, card])))
const view = computed(() => buildView(layout.value, groups.value, { includeEmpty: editing.value, cards: cards.value }))
const activeSection = ref('')
const showGroupBar = computed(() => home.group_bar && view.value.length > 1 && !editing.value && !display.on)
const grid = ref(null)
const gridWidth = ref(860)
const gap = computed(() => (appearance.design === 'grid' ? 1 : appearance.design === 'blocks' || appearance.design === 'type' ? 8 : 12))
const columns = computed(() => columnsFor(gridWidth.value, appearance.tileSize, gap.value))
const hiddenItems = computed(() => layout.value.items.filter((item) => item.hidden))
const selected = computed(() => layout.value.items.find((item) => item.id === selectedId.value) || null)
const shownSections = computed(() => {
  if (!display.on || !layout.value.carousel_seconds || view.value.length < 2) return view.value
  return [view.value[display.index % view.value.length]]
})
// A connected service with something to tell gets a large card, unless its tile was made small.
const hasPanel = (item) => Boolean(live.value[item.id]?.widget) && !nodes.value[item.id]
const isPanel = (item) => !editing.value && item.size !== 's' && hasPanel(item) && !isStopped(item)
// How many lines of tiles fit beside the large cards of each group. Cards grow and shrink all the time (a download
// more, a viewer less), so tiles only move when the group itself changes or the new height has lasted a while.
const cardRows = reactive({})
const free = ref({})
const lineHeight = ref(128)
const cardColumnsOf = (section, panels) => cardColumns(gridWidth.value, gap.value, panels.length, section.items.length - panels.length, columns.value)
const settling = {}
let fitTimer = null
let fitFrame = 0
function fitTiles() {
  fitFrame = 0
  const tile = grid.value?.querySelector('.svc-tiles .tile:not(.site)')
  const line = (tile?.offsetHeight || 116) + gap.value
  lineHeight.value = line
  const next = {}
  let waiting = false
  for (const section of shownSections.value) {
    const panels = section.items.filter(isPanel)
    if (!panels.length || section.collapsed || panels.some((item) => !cardRows[item.id])) continue
    const count = cardColumnsOf(section, panels)
    const lines = count > 1 ? freeLines(panels.map((item) => cardRows[item.id]), count, line) : [0]
    const key = [panels.map((item) => item.id).join(), count, columns.value, section.items.length, line].join('|')
    const known = settling[section.id]?.key === key ? settling[section.id] : (settling[section.id] = { key, since: Date.now(), changed: 0 })
    const shown = free.value[section.id]
    if (!shown || shown.length !== lines.length || Date.now() - known.since < 5000 || String(shown) === String(lines)) {
      known.changed = 0
      next[section.id] = lines
    } else {
      known.changed ||= Date.now()
      const lasted = Date.now() - known.changed >= 20000
      next[section.id] = lasted ? lines : shown
      if (lasted) known.changed = 0
      else waiting = true
    }
  }
  if (JSON.stringify(next) !== JSON.stringify(free.value)) free.value = next
  window.clearTimeout(fitTimer)
  if (waiting) fitTimer = window.setTimeout(fitTiles, 20500)
}
const scheduleFit = () => { if (!fitFrame) fitFrame = window.requestAnimationFrame(fitTiles) }
const packed = computed(() => packSections(shownSections.value.map((section) => { const panels = section.items.filter(isPanel); const count = panels.length ? cardColumnsOf(section, panels) : 1; const lines = panels.length ? free.value[section.id] : null; return { ...section, panels, cards: count, free: lines?.length === count ? lines : [] } }), columns.value, (item) => tileWidth(item, { live: live.value[item.id], node: nodes.value[item.id], card: cardById.value[item.id] })))
watch([packed, () => appearance.design, () => appearance.tileSize], scheduleFit, { flush: 'post' })
const groupOptions = computed(() => [
  ...[...groups.value].sort((a, b) => a.sort_order - b.sort_order).map((group) => ({ id: group.group_id, name: group.name })),
  { id: UNGROUPED, name: '未分组' },
])

// CPU of each container over the last minutes, for the small charts of 栅格.
const history = reactive({})
const tick = ref(0)
let refreshTimer = null
let carouselTimer = null
let chromeTimer = null
let autosaveTimer = null
let wakeLock = null
let lastDropKey = ''
let pendingTimer = null
let pendingTries = 0
let resizer = null

function urlFor(card) {
  return card ? pickUrl(card, window.location.hostname) : ''
}

// CPU and memory are sampled after the page first asks; look again shortly.
function scheduleFollowUp() {
  window.clearTimeout(pendingTimer)
  const waiting = Object.values(containers.value).some((entry) => entry.state === 'pending')
  if (!waiting) {
    pendingTries = 0
    return
  }
  if (pendingTries >= 4) return
  pendingTries += 1
  pendingTimer = window.setTimeout(() => load({ withLayout: false }), 4000)
}

function jumpTo(id) {
  activeSection.value = id
  document.querySelector(`.svc-group[data-section="${CSS.escape(id)}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function infoOf(item) {
  return describeTile({ container: containerOf(item.id), live: live.value[item.id], node: nodes.value[item.id] })
}
const isStopped = (item) => infoOf(item).stopped
// A stopped container has no page to open; its tile offers to start it instead.
const hrefOf = (item) => (isStopped(item) && canAct(containerOf(item.id)) ? '' : urlFor(cardById.value[item.id]))
function onOtherClick(event, tile) {
  openMenu(event.currentTarget, tile.key, event.clientX, event.clientY)
}
const isActive = (item) => infoOf(item).active

function handleFailure(failure) {
  if (failure instanceof ApiError && failure.status === 401) {
    return true
  }
  return false
}

async function load({ withLayout = true, fresh = false } = {}) {
  try {
    const requests = [apiGet(fresh ? '/api/desktop?fresh=true' : '/api/desktop')]
    if (withLayout) requests.push(apiGet(`/api/layouts/desktop?device=${device.value}`))
    const [data, saved] = await Promise.all(requests)
    groups.value = data.groups || []
    cards.value = data.cards || []
    live.value = data.live || {}
    containers.value = data.containers || {}
    nodes.value = data.nodes || {}
    others.value = data.others || []
    operations.value = data.operations || { allowed: false, nodes: [] }
    unconnected.value = data.unconnected || []
    remember()
    scheduleFollowUp()
    if (withLayout) {
      savedAt.value = saved?.updated_at ?? null
      layout.value = mergeLayout(saved?.layout, groups.value, cards.value)
    } else {
      layout.value = mergeLayout(layout.value, groups.value, cards.value)
    }
    error.value = ''
  } catch (failure) {
    if (!handleFailure(failure)) error.value = failure.message
  } finally {
    loaded.value = true
  }
}

function remember() {
  tick.value += 1
  let running = 0
  const stopped = []
  for (const card of cards.value) {
    const entry = containers.value[card.card_id]
    if (!entry) continue
    if (entry.state === 'running') running += 1
    else if (['exited', 'dead'].includes(entry.state)) stopped.push(card.title)
    const values = history[card.card_id] || []
    values.push(typeof entry.cpu_percent === 'number' ? entry.cpu_percent : entry.state === 'running' && values.length ? values[values.length - 1] : null)
    history[card.card_id] = values.slice(-24)
  }
  for (const item of others.value) {
    if (item.state === 'running') running += 1
    else if (['exited', 'dead'].includes(item.state)) stopped.push(item.title)
  }
  Object.assign(services, { cards: cards.value, running, stopped: stopped.length, stoppedNames: stopped, known: running + stopped.length > 0 })
}

async function save() {
  if (readOnly.value) return true
  saving.value = true
  try {
    const result = await apiRequest(`/api/layouts/desktop?device=${device.value}`, {
      method: 'PUT', body: { layout: layout.value, expected_updated_at: savedAt.value },
    })
    savedAt.value = result.updated_at
    return true
  } catch (failure) {
    if (handleFailure(failure)) return false
    message.value = failure.code === 'layout_conflict' || failure.status === 409
      ? '布局刚在另一台设备上被修改过，已载入最新的布局，请重新调整。'
      : `保存布局失败：${failure.message}`
    if (failure.status === 409) await load()
    return false
  } finally {
    saving.value = false
  }
}

// Collapsing sections and choosing a carousel interval save quietly.
function autosave() {
  if (readOnly.value) return
  window.clearTimeout(autosaveTimer)
  autosaveTimer = window.setTimeout(save, 800)
}

function startEditing() {
  snapshot.value = JSON.parse(JSON.stringify(layout.value))
  kept = keepArrangement()
  editing.value = true
  selectedId.value = null
  message.value = ''
}

async function finishEditing() {
  if (await save()) {
    editing.value = false
    selectedId.value = null
    message.value = '布局已保存，只对你在这类设备上生效。'
  }
}

function cancelEditing() {
  if (snapshot.value) layout.value = snapshot.value
  if (kept) restoreArrangement(kept)
  editing.value = false
  selectedId.value = null
}

async function resetLayout() {
  if (!(await confirmAction({ title: '恢复默认布局？', message: '你在这类设备上的排序、大小、分组和隐藏设置都会清除，系统窗口也一样。两边的位置不变。', confirmLabel: '恢复默认' }))) return
  try {
    await apiRequest(`/api/layouts/desktop?device=${device.value}`, { method: 'DELETE' })
    resetSystem()
    editing.value = false
    selectedId.value = null
    await load()
    message.value = '已恢复默认布局。'
  } catch (failure) {
    if (!handleFailure(failure)) message.value = `恢复失败：${failure.message}`
  }
}

// Plain left clicks follow the chosen open mode; modified clicks keep the browser's behaviour.
function openCard(event, item) {
  const url = urlFor(cardById.value[item.id])
  if (!url || appearance.openMode === 'tab' || appearance.openMode === 'same') return
  if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  if (appearance.openMode === 'window') {
    const width = Math.min(1280, Math.round(window.screen.availWidth * 0.8))
    const height = Math.min(860, Math.round(window.screen.availHeight * 0.82))
    const left = Math.round((window.screen.availWidth - width) / 2)
    const top = Math.round((window.screen.availHeight - height) / 2)
    const opened = window.open(url, `qm-card-${item.id}`, `popup,width=${width},height=${height},left=${left},top=${top}`)
    if (opened) opened.opener = null
    else window.open(url, '_blank', 'noopener,noreferrer')
    return
  }
  Object.assign(viewer, { open: true, url, title: cardById.value[item.id]?.title || '' })
}

function closeViewer() {
  viewer.open = false
  viewer.url = ''
}

function onTileClick(event, item) {
  if (!editing.value) {
    // Nothing answers at the address of a stopped container; starting it is what helps.
    if (isStopped(item) && canAct(containerOf(item.id))) {
      event.preventDefault()
      openMenu(event.currentTarget, item.id, event.clientX, event.clientY)
      return
    }
    openCard(event, item)
    return
  }
  event.preventDefault()
  selectedId.value = selectedId.value === item.id ? null : item.id
}

function setSize(size) {
  layout.value = updateItem(layout.value, selectedId.value, { size })
}

function setGroup(group) {
  layout.value = moveItem(layout.value, selectedId.value, group)
}

function shiftSelected(delta) {
  layout.value = shiftItem(layout.value, selectedId.value, delta)
}

function hideSelected() {
  layout.value = updateItem(layout.value, selectedId.value, { hidden: true })
  selectedId.value = null
}

function restore(item) {
  layout.value = updateItem(layout.value, item.id, { hidden: false })
}

function moveSection(id, delta) {
  layout.value = shiftSection(layout.value, id, delta)
}

function collapse(id) {
  layout.value = toggleSection(layout.value, id)
  if (!editing.value) autosave()
}

const menuCard = computed(() => (menu.itemId ? cardById.value[menu.itemId] || (otherById.value[menu.itemId] ? { title: otherById.value[menu.itemId].title } : null) : null))
const menuBox = computed(() => (menu.itemId ? containerOf(menu.itemId) : null))
const menuIsCard = computed(() => Boolean(cardById.value[menu.itemId]))

// Right-click (or long-press) on a card: open or copy its addresses. On empty
// space administrators can add a card; everyone else keeps the browser menu.
function onContextMenu(event) {
  if (editing.value || display.on || drag.id) return
  const tile = event.target.closest?.('[data-tile][data-id]')
  if (!tile && !isAdmin.value) return
  event.preventDefault()
  if (menu.open && held) return // a long press that this page already answered
  openMenu(event.target, tile?.dataset.id || null, event.clientX, event.clientY)
}

function openMenu(target, itemId, x, y) {
  const box = target.getBoundingClientRect()
  // The keyboard has no pointer position: use the tile itself.
  const left = x || box.left + 24
  const top = y || box.top + 24
  menuSince = performance.now()
  Object.assign(menu, { itemId, section: target.closest?.('[data-section]')?.dataset.section || null, x: left, y: top, open: true })
  nextTick(() => {
    const element = document.querySelector('.tile-menu')
    if (!element) return
    menu.x = Math.max(8, Math.min(left, window.innerWidth - element.offsetWidth - 8))
    menu.y = Math.max(8, Math.min(top, window.innerHeight - element.offsetHeight - 8))
    element.querySelector('button:not(:disabled), a')?.focus({ preventScroll: true })
  })
}

// Phones: iPhones have no context menu event, so a long press is timed here.
let held = false
let holdTimer = null
let holdFrom = null
function onHoldStart(event) {
  held = false
  window.clearTimeout(holdTimer)
  if (event.pointerType !== 'touch' || editing.value || display.on) return
  const tile = event.target.closest?.('[data-tile][data-id]')
  if (!tile) return
  holdFrom = [event.clientX, event.clientY]
  holdTimer = window.setTimeout(() => {
    held = true
    openMenu(tile, tile.dataset.id, ...holdFrom)
  }, 520)
}
function onHoldMove(event) {
  if (holdFrom && Math.hypot(event.clientX - holdFrom[0], event.clientY - holdFrom[1]) > 10) onHoldEnd()
}
// The finger that opened the menu is lifted: that is not a tap.
function swallowHeld(event) {
  if (!held) return
  held = false
  event.preventDefault()
  event.stopPropagation()
}
function onHoldEnd() {
  window.clearTimeout(holdTimer)
  holdFrom = null
}

async function actOnContainer(action) {
  const box = menuBox.value
  const title = menuCard.value?.title || box.name
  closeMenu()
  if (!(await confirmContainerAction(title, action))) return
  acting[box.id] = ACTING[action]
  try {
    await runContainerAction({ ...box, name: title }, action)
    await load({ withLayout: false, fresh: true })
  } finally {
    delete acting[box.id]
  }
}

function closeMenu() {
  menu.open = false
}

// The page moving away under the menu closes it; not the menu's own list, nor the last bit of a scroll before it.
let menuSince = 0
function onScroll(event) {
  if (menu.open && !event.target.closest?.('.tile-menu') && performance.now() - menuSince > 300) closeMenu()
}

function onOutsidePointer(event) {
  if (menu.open && !event.target.closest?.('.tile-menu')) closeMenu()
}

function onGlobalKey(event) {
  if (event.key !== 'Escape') return
  if (viewer.open) closeViewer()
  else if (menu.open) closeMenu()
  else if (quickAdd.open) quickAdd.open = false
}

function openAddress(url) {
  closeMenu()
  window.open(url, '_blank', 'noopener,noreferrer')
}

async function copyAddress(url) {
  closeMenu()
  message.value = (await copyText(url)) ? '地址已复制。' : '浏览器不允许复制，请长按或手动选择地址。'
}

function hideFromMenu() {
  layout.value = updateItem(layout.value, menu.itemId, { hidden: true })
  closeMenu()
  autosave()
  message.value = '已从你的首页隐藏，可以点“编辑”恢复。'
}

function startQuickAdd() {
  const group = menu.section && menu.section !== UNGROUPED ? menu.section : ''
  closeMenu()
  Object.assign(quickAdd, { open: true, title: '', internal_url: '', external_url: '', group, text: '', color: TEXT_ICON_COLORS[0], busy: false, error: '' })
  nextTick(() => document.querySelector('.quick-add input')?.focus())
}

async function submitQuickAdd() {
  const title = quickAdd.title.trim()
  const internal = quickAdd.internal_url.trim()
  const external = quickAdd.external_url.trim()
  const text = quickAdd.text.trim()
  if (!title) {
    quickAdd.error = '请填写名称。'
    return
  }
  if (!internal && !external) {
    quickAdd.error = '至少填写一个地址。'
    return
  }
  quickAdd.busy = true
  quickAdd.error = ''
  try {
    await apiRequest('/api/navigation/cards', {
      method: 'POST',
      body: {
        title, group_id: quickAdd.group || null, internal_url: internal || null, external_url: external || null,
        settings: text ? { text_icon: { text, color: quickAdd.color } } : {},
      },
    })
    quickAdd.open = false
    message.value = '卡片已添加。'
    await load({ withLayout: false })
  } catch (failure) {
    if (!handleFailure(failure)) quickAdd.error = failure.message
  } finally {
    quickAdd.busy = false
  }
}

// Pointer-based dragging works for mouse, pen and touch. Dragging starts from
// the grip, so touch scrolling elsewhere keeps working in edit mode.
function startDrag(event, item) {
  drag.id = item.id
  drag.title = cardById.value[item.id]?.title || ''
  drag.x = event.clientX
  drag.y = event.clientY
  selectedId.value = null
  lastDropKey = ''
  window.addEventListener('pointermove', onDragMove)
  window.addEventListener('pointerup', endDrag)
  window.addEventListener('pointercancel', endDrag)
}

function onDragMove(event) {
  drag.x = event.clientX
  drag.y = event.clientY
  const pane = grid.value?.closest('.pane')
  const scroller = pane && pane.scrollHeight > pane.clientHeight ? pane : window
  const edge = scroller === window ? { top: 60, bottom: window.innerHeight } : pane.getBoundingClientRect()
  const bottom = Math.min(edge.bottom, window.innerHeight - (device.value === 'mobile' ? 100 : 0))
  if (event.clientY < edge.top + 50) scroller.scrollBy(0, -14)
  else if (event.clientY > bottom - 60) scroller.scrollBy(0, 14)
  const under = document.elementFromPoint(event.clientX, event.clientY)
  const tile = under?.closest('[data-tile]')
  const section = under?.closest('[data-section]')?.dataset.section
  if (!section) return
  let before = null
  if (tile && tile.dataset.id !== drag.id) {
    const rect = tile.getBoundingClientRect()
    // Rows in list templates split top/bottom; square tiles split left/right.
    const row = rect.width > rect.height * 2.2
    if (row ? event.clientY < rect.top + rect.height / 2 : event.clientX < rect.left + rect.width / 2) {
      before = tile.dataset.id
    } else {
      const items = view.value.find((entry) => entry.id === section)?.items || []
      const index = items.findIndex((entry) => entry.id === tile.dataset.id)
      before = items[index + 1]?.id || null
      if (before === drag.id) before = items[index + 2]?.id || null
    }
  } else if (tile) {
    return
  }
  const key = `${section}:${before}`
  if (key === lastDropKey) return
  lastDropKey = key
  layout.value = moveItem(layout.value, drag.id, section, before)
}

function endDrag() {
  drag.id = null
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', endDrag)
  window.removeEventListener('pointercancel', endDrag)
}

function onTileKey(event, item) {
  if (!editing.value && ['Enter', ' '].includes(event.key) && !hrefOf(item) && containerOf(item.id)?.id) {
    event.preventDefault()
    openMenu(event.currentTarget, item.id)
    return
  }
  if (!editing.value) return
  const moves = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }
  if (moves[event.key] && event.altKey) {
    event.preventDefault()
    layout.value = shiftItem(layout.value, item.id, moves[event.key])
    nextTick(() => document.querySelector(`[data-tile][data-id="${item.id}"]`)?.focus())
  }
}

async function requestWakeLock() {
  if (!('wakeLock' in navigator)) {
    display.wakeNote = window.isSecureContext
      ? '这个浏览器不支持阻止息屏，请在设备设置里关闭自动锁屏。'
      : '通过 HTTP 访问时，浏览器不允许网页阻止息屏。请改用 HTTPS 地址打开，或在设备设置里关闭自动锁屏。'
    return
  }
  try {
    wakeLock = await navigator.wakeLock.request('screen')
    display.wakeNote = ''
  } catch {
    display.wakeNote = '无法阻止息屏（可能是省电模式），请在设备设置里关闭自动锁屏。'
  }
}

function restartCarousel() {
  window.clearInterval(carouselTimer)
  carouselTimer = null
  if (display.on && layout.value.carousel_seconds > 0) {
    carouselTimer = window.setInterval(() => { display.index += 1 }, layout.value.carousel_seconds * 1000)
  }
}

async function enterDisplay() {
  display.prompt = false
  display.on = true
  displayRequest.on = true
  display.index = 0
  editing.value = false
  document.documentElement.toggleAttribute('data-display', true)
  try {
    await document.documentElement.requestFullscreen?.()
  } catch {
    // Fullscreen can be refused; the display still works inside the window.
  }
  await requestWakeLock()
  restartCarousel()
  showChrome()
}

function exitDisplay() {
  display.on = false
  displayRequest.on = false
  document.documentElement.removeAttribute('data-display')
  restartCarousel()
  wakeLock?.release?.().catch(() => {})
  wakeLock = null
  if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {})
}

function showChrome() {
  display.chrome = true
  window.clearTimeout(chromeTimer)
  chromeTimer = window.setTimeout(() => { display.chrome = false }, 3000)
}

function onFullscreenChange() {
  if (display.on && !document.fullscreenElement && !readOnly.value) exitDisplay()
}

function onVisibility() {
  if (document.visibilityState !== 'visible') return
  if (display.on && !wakeLock) requestWakeLock()
  load({ withLayout: false })
}

function onDeviceChange(event) {
  const next = event.matches ? 'mobile' : 'desktop'
  if (next === device.value) return
  device.value = next
  if (!editing.value) load()
}

watch(() => layout.value.carousel_seconds, restartCarousel)

watch(() => displayRequest.request, () => enterDisplay())

onMounted(async () => {
  await load()
  if (new URLSearchParams(window.location.search).has('edit') && !readOnly.value) {
    window.history.replaceState(window.history.state, '', window.location.pathname)
    startEditing()
  }
  refreshTimer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && !drag.id) load({ withLayout: false })
  }, REFRESH_MS)
  document.addEventListener('visibilitychange', onVisibility)
  document.addEventListener('fullscreenchange', onFullscreenChange)
  document.addEventListener('pointerdown', onOutsidePointer)
  document.addEventListener('keydown', onGlobalKey)
  window.addEventListener('scroll', onScroll, true)
  mobileQuery.addEventListener('change', onDeviceChange)
  resizer = new ResizeObserver(([entry]) => { gridWidth.value = entry.contentRect.width })
  if (grid.value) resizer.observe(grid.value)
  // Wall screens: fullscreen and wake lock need one tap to start.
  if (readOnly.value) display.prompt = true
})

editActions.value = { start: startEditing, finish: finishEditing, cancel: cancelEditing }
onBeforeUnmount(() => {
  editing.value = false
  exitDisplay()
  onHoldEnd()
  endDrag()
  window.clearInterval(refreshTimer)
  window.clearTimeout(autosaveTimer)
  window.clearTimeout(chromeTimer)
  window.clearTimeout(pendingTimer)
  window.clearTimeout(fitTimer)
  window.cancelAnimationFrame(fitFrame)
  resizer?.disconnect()
  document.removeEventListener('pointerdown', onOutsidePointer)
  document.removeEventListener('keydown', onGlobalKey)
  window.removeEventListener('scroll', onScroll, true)
  document.removeEventListener('visibilitychange', onVisibility)
  document.removeEventListener('fullscreenchange', onFullscreenChange)
  mobileQuery.removeEventListener('change', onDeviceChange)
})
const setRows = (id, rows) => { if (cardRows[id] !== rows) { cardRows[id] = rows; scheduleFit() } }

function tileProps(cell, section) {
  const { item } = cell
  const href = editing.value ? '' : hrefOf(item)
  return {
    class: ['tile', { site: section.sites, wide: cell.w > 1, selected: selectedId.value === item.id, ghosted: drag.id === item.id, stopped: isStopped(item), active: isActive(item) }], style: { '--w': cell.w },
    href: href || undefined, target: href ? (appearance.openMode === 'same' ? '_self' : '_blank') : undefined, rel: href ? 'noopener noreferrer' : undefined, draggable: 'false',
    tabindex: href ? undefined : 0, role: href ? undefined : 'button', 'aria-pressed': editing.value ? selectedId.value === item.id : undefined,
    'data-tile': '', 'data-id': item.id, onClick: (event) => onTileClick(event, item), onKeydown: (event) => onTileKey(event, item),
  }
}
const faceProps = ({ item, w }, section) => ({ card: cardById.value[item.id], container: containerOf(item.id), live: live.value[item.id], node: nodes.value[item.id], site: section.sites, wide: w > 1, chart: appearance.design === 'grid', history: history[item.id], tick: tick.value, iconSize: ICON_SIZES[appearance.tileSize] })
</script>

<template>
  <section class="services" :class="{ editing, displaying: display.on, dragging: Boolean(drag.id) }" aria-label="网址与 Docker 项目" @pointermove="display.on && showChrome()">
    <div v-if="!display.on && !readOnly && loaded" class="svc-bar">
      <template v-if="editing">
        <p>按住 ⠿ 拖动。点一下容器格子可以改大小、分组或隐藏；系统窗口的宽窄和隐藏就在它上面。</p>
        <button type="button" class="ghost small" @click="resetLayout">恢复默认</button>
        <button type="button" class="ghost small" @click="cancelEditing">取消</button>
        <button type="button" class="primary small" :disabled="saving" @click="finishEditing">{{ saving ? '正在保存' : '完成' }}</button>
        <PlacePicker :kind="screenKind" />
      </template>
      <button v-else type="button" class="svc-edit" :class="{ 'icon-only': packed[0]?.span !== columns }" aria-label="编辑" title="调整位置、顺序和大小" @click="startEditing"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16zM13 7l4 4" /></svg><span>编辑</span></button>
    </div>
    <p v-if="message && !display.on" class="svc-message" role="status">{{ message }}</p>
    <p v-if="error" class="error-box">{{ error }}</p>
    <div v-if="offers.length && !editing && !display.on" class="svc-offer"><p><span translate="no">{{ offers.slice(0, 3).map((item) => item.name).join('、') }}</span> <span v-if="offers.length > 3">等 {{ offers.length }} 个服务</span> <span>可以在首页显示面板。</span></p><RouterLink class="button small" :to="offers.length === 1 ? { path: '/settings/integrations', query: { connect: offers[0].provider_id } } : '/settings/integrations'">去打开</RouterLink><button type="button" class="ghost small" @click="hush">不用了</button></div>
    <div v-if="loaded && !cards.length && !error" class="svc-empty">
      <p>还没有可以显示的服务。有端口映射的容器会在几分钟内自动出现在这里。</p>
      <RouterLink v-if="isAdmin" class="button" to="/settings/cards">添加网址</RouterLink>
    </div>

    <div ref="grid" class="svc-grid" :style="{ '--cols': columns }" @contextmenu="onContextMenu" @click.capture="swallowHeld" @pointerdown="onHoldStart" @pointermove="onHoldMove" @pointerup="onHoldEnd" @pointercancel="onHoldEnd">
      <section v-for="(section, index) in packed" :key="section.id" class="svc-group" :class="{ sites: section.sites }" :data-section="section.id" :data-tint="section.sites ? 7 : (index % 6) + 1" :style="{ '--span': section.span }">
        <header class="svc-head">
          <button type="button" class="svc-title" :aria-expanded="!section.collapsed" @click="collapse(section.id)"><h2>{{ section.name }}</h2><small class="num">{{ section.items.length }}</small><svg v-if="section.collapsed" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg></button>
          <span v-if="editing" class="svc-moves">
            <button type="button" class="ghost small" aria-label="分组上移" @click="moveSection(section.id, -1)">↑</button>
            <button type="button" class="ghost small" aria-label="分组下移" @click="moveSection(section.id, 1)">↓</button>
          </span>
        </header>
        <div v-if="section.panels.length" v-show="!section.collapsed || display.on" class="svc-panels" :style="{ '--cards': section.cards }"><ServicePanel v-for="item in section.panels" :key="item.id" data-tile :data-id="item.id" :card="cardById[item.id]" :live="live[item.id]" :acting="containerOf(item.id)?.acting" :url="urlFor(cardById[item.id])" :target="appearance.openMode === 'same' ? '_self' : '_blank'" @open="openCard($event, item)" @changed="load({ withLayout: false })" @sized="setRows(item.id, $event)" />
          <div v-for="fill in section.fills" :key="`fill-${fill.column}`" class="svc-tiles beside" :style="{ '--span': fill.span, '--rows': fill.lines * lineHeight, gridColumn: fill.column + 1 }"><component :is="hrefOf(cell.item) ? 'a' : 'div'" v-for="cell in fill.cells" :key="cell.item.id" v-bind="tileProps(cell, section)"><ServiceTile v-bind="faceProps(cell, section)" /></component></div>
        </div>
        <div v-show="!section.collapsed || display.on" class="svc-tiles">
          <component :is="!editing && hrefOf(cell.item) ? 'a' : 'div'" v-for="cell in section.cells" :key="cell.item.id" v-bind="tileProps(cell, section)">
            <ServiceTile v-bind="faceProps(cell, section)" />
            <button v-if="editing" type="button" class="tile-grip" :aria-label="`拖动 ${cardById[cell.item.id]?.title}`" @pointerdown.stop.prevent="startDrag($event, cell.item)" @click.stop.prevent>⠿</button>
          </component>
          <p v-if="editing && !section.items.length" class="tile-placeholder">把格子拖到这里</p>
        </div>
      </section>
      <section v-if="otherTiles.length && !editing && !display.on" class="svc-group svc-others" data-section="others" data-tint="7" :style="{ '--span': columns }">
        <header class="svc-head"><div class="svc-title"><h2>{{ !stoppedTiles.length ? '其他容器' : stoppedAbove > 0 ? '其他已停止的容器' : '已停止的容器' }}</h2></div>
          <button v-if="quietTiles.length" type="button" class="ghost small" :aria-expanded="othersOpen" @click="toggleOthers">{{ othersOpen ? '收起没有网页的容器' : `另有 ${quietTiles.length} 个没有网页的容器在运行` }}</button></header>
        <div v-if="stoppedTiles.length || othersOpen" class="svc-tiles">
          <div v-for="tile in othersOpen ? otherTiles : stoppedTiles" :key="tile.key" class="tile" :class="{ stopped: tile.stopped }" :style="{ '--w': 1 }" data-tile :data-id="tile.key" tabindex="0" role="button" @click="onOtherClick($event, tile)" @keydown.enter="onOtherClick($event, tile)">
            <ServiceTile :card="tile.card" :container="containerOf(tile.key)" :icon-size="ICON_SIZES[appearance.tileSize]" />
          </div>
        </div>
      </section>
    </div>

    <section v-if="editing && hiddenItems.length" class="svc-hidden">
      <h2>已隐藏</h2>
      <ul>
        <li v-for="item in hiddenItems" :key="item.id"><CardIcon :card="cardById[item.id]" :size="28" /><span translate="no">{{ cardById[item.id]?.title }}</span><button type="button" class="ghost small" @click="restore(item)">恢复</button></li>
      </ul>
      <p class="muted">隐藏只影响你自己的首页，不会停止数据采集和告警。</p>
    </section>

    <nav v-if="showGroupBar" class="group-bar" aria-label="分组">
      <button v-for="section in view" :key="section.id" type="button" :class="{ on: activeSection === section.id }" @click="jumpTo(section.id)">{{ section.name }}</button>
    </nav>

    <aside v-if="editing && selected" class="inspector" aria-label="格子设置">
      <strong translate="no">{{ cardById[selected.id]?.title }}</strong>
      <div class="inspector-row"><span>大小</span>
        <div class="segmented"><button v-for="(name, size) in hasPanel(selected) ? PANEL_SIZES : SIZE_NAMES" :key="size" type="button" :aria-pressed="selected.size === size || (hasPanel(selected) && size === 'auto' && selected.size !== 's')" @click="setSize(size)">{{ name }}</button></div>
      </div>
      <label class="inspector-row"><span>分组</span><select :value="selected.group" @change="setGroup($event.target.value)"><option v-for="option in groupOptions" :key="option.id" :value="option.id">{{ option.name }}</option></select></label>
      <div class="inspector-row">
        <button type="button" class="ghost small" @click="shiftSelected(-1)">前移</button>
        <button type="button" class="ghost small" @click="shiftSelected(1)">后移</button>
        <button type="button" class="ghost small" @click="hideSelected">隐藏</button>
        <button type="button" class="ghost small" @click="selectedId = null">关闭</button>
      </div>
    </aside>

    <Teleport to="body">
    <div v-if="menu.open" class="tile-menu" role="menu" @click.capture="swallowHeld" :style="{ left: `${menu.x}px`, top: `${menu.y}px` }">
      <template v-if="menuCard">
        <strong translate="no">{{ menuCard.title }}</strong>
        <template v-if="menuBox?.id && operations.allowed">
          <p class="tile-menu-state" :data-tone="runState(menuBox)?.tone">{{ runState(menuBox)?.label }}</p>
          <div v-if="canAct(menuBox)" class="tile-menu-acts">
            <button v-if="!isRunning(menuBox.state)" type="button" role="menuitem" :disabled="Boolean(menuBox.acting)" @click="actOnContainer('start')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l10.5-6.5z" /></svg><span>启动</span></button>
            <button v-else type="button" role="menuitem" class="danger" :disabled="Boolean(menuBox.acting)" @click="actOnContainer('stop')"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6.5" y="6.5" width="11" height="11" rx="1.5" /></svg><span>停止</span></button>
            <button type="button" role="menuitem" :disabled="Boolean(menuBox.acting) || !isRunning(menuBox.state)" @click="actOnContainer('restart')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12a7 7 0 1 1-2.2-5.1M19 4v4.4h-4.4" /></svg><span>重启</span></button>
          </div>
          <p v-else class="tile-menu-note">这个节点没有开启容器操作。</p>
          <template v-if="(menuBox.node_id || 'local') === 'local'">
            <RouterLink role="menuitem" :to="{ path: '/containers', query: { open: menuBox.id, view: 'logs' } }">查看日志</RouterLink>
            <RouterLink role="menuitem" :to="{ path: '/containers', query: { open: menuBox.id } }">容器详情、更新和编辑</RouterLink>
          </template>
          <RouterLink v-else role="menuitem" to="/nodes">在节点页查看</RouterLink>
          <hr v-if="menuIsCard" />
        </template>
        <button v-if="menuCard.internal_url" type="button" role="menuitem" @click="openAddress(menuCard.internal_url)">打开内网地址</button>
        <button v-if="menuCard.external_url" type="button" role="menuitem" @click="openAddress(menuCard.external_url)">打开外网地址</button>
        <button v-if="menuCard.internal_url" type="button" role="menuitem" @click="copyAddress(menuCard.internal_url)">复制内网地址</button>
        <button v-if="menuCard.external_url" type="button" role="menuitem" @click="copyAddress(menuCard.external_url)">复制外网地址</button>
        <button v-if="!readOnly && menuIsCard" type="button" role="menuitem" @click="hideFromMenu">从我的首页隐藏</button>
        <RouterLink v-if="isAdmin && menuIsCard" role="menuitem" to="/settings/cards">修改名称、图标和地址</RouterLink>
      </template>
      <button v-if="isAdmin && !menu.itemId" type="button" role="menuitem" @click="startQuickAdd">添加网址</button>
    </div>
    </Teleport>

    <div v-if="quickAdd.open" class="overlay" @pointerdown.self="quickAdd.open = false">
      <form class="quick-add" aria-label="添加网址" @submit.prevent="submitQuickAdd">
        <h2>添加网址</h2>
        <label>名称<input v-model="quickAdd.title" maxlength="120" autocomplete="off" /></label>
        <label>内网地址<input v-model="quickAdd.internal_url" type="url" inputmode="url" placeholder="http://192.168.1.10:8096" /></label>
        <label>外网地址<input v-model="quickAdd.external_url" type="url" inputmode="url" placeholder="https://media.example.com" /></label>
        <label>分组
          <select v-model="quickAdd.group"><option value="">网址</option><option v-for="option in groupOptions.filter((entry) => entry.id !== UNGROUPED)" :key="option.id" :value="option.id">{{ option.name }}</option></select>
        </label>
        <div class="quick-add-icon">
          <label>文字图标（可选，最多 4 个字）<input v-model="quickAdd.text" maxlength="4" placeholder="影视" /></label>
          <div class="swatches" role="group" aria-label="图标颜色"><button v-for="color in TEXT_ICON_COLORS" :key="color" type="button" :aria-pressed="quickAdd.color === color" :aria-label="`颜色 ${color}`" :style="{ background: color }" @click="quickAdd.color = color"></button></div>
        </div>
        <p v-if="quickAdd.error" class="error-box">{{ quickAdd.error }}</p>
        <div class="quick-add-actions"><button type="button" class="ghost" @click="quickAdd.open = false">取消</button><button type="submit" class="primary" :disabled="quickAdd.busy">{{ quickAdd.busy ? '正在添加' : '添加' }}</button></div>
      </form>
    </div>

    <div v-if="viewer.open" class="card-viewer" role="dialog" aria-modal="true" :aria-label="viewer.title">
      <header><strong translate="no">{{ viewer.title }}</strong><a class="ghost small" :href="viewer.url" target="_blank" rel="noopener noreferrer" @click="closeViewer">在新标签页打开</a><button type="button" class="ghost small" @click="closeViewer">关闭</button></header>
      <iframe :src="viewer.url" :title="viewer.title" referrerpolicy="no-referrer" sandbox="allow-forms allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads"></iframe>
      <p>如果这里一片空白，说明这个服务不允许被嵌入别的页面，请点“在新标签页打开”。面板通过 HTTPS 打开时，http:// 的服务也无法在这里显示。</p>
    </div>

    <div v-if="drag.id" class="drag-ghost" translate="no" :style="{ left: `${drag.x}px`, top: `${drag.y}px` }">{{ drag.title }}</div>

    <div v-if="display.on" class="display-chrome" :class="{ visible: display.chrome }">
      <span v-if="view.length > 1 && layout.carousel_seconds" class="num">{{ (display.index % view.length) + 1 }} / {{ view.length }}</span>
      <span v-if="display.wakeNote">{{ display.wakeNote }}</span>
      <button v-if="!readOnly" type="button" class="primary small" @click="exitDisplay">退出全屏</button>
    </div>
    <div v-if="display.prompt" class="overlay"><div class="gate"><p>浏览器要求点击一次才能进入全屏并保持屏幕常亮。</p><button type="button" class="primary" @click="enterDisplay">开始全屏展示</button></div></div>
  </section>
</template>
