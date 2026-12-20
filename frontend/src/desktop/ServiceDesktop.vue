<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ApiError, apiGet, apiRequest } from '../lib/api.js'
import { formatBytes, formatField, formatRelative } from '../lib/format.js'
import { iconUrl, onIconError } from '../lib/icons.js'
import { uiLocale } from '../i18n/index.js'
import { TEXT_ICON_COLORS, copyText, runState, textIcon, usageParts } from '../lib/cardExtras.js'
import { CAROUSEL_CHOICES, DESKTOP_TEMPLATES, UNGROUPED, buildView, effectiveSize, emptyLayout, mergeLayout, moveItem, pickUrl, shiftItem, shiftSection, templateFor, toggleSection, updateItem } from './layout.js'
import './desktop.css'
import './desktopTemplates.css'

const props = defineProps({ user: { type: Object, required: true }, home: { type: Object, default: () => ({}) }, openMode: { type: String, default: 'tab' } })
const emit = defineEmits(['signed-out'])

const SIZE_NAMES = { s: '小', m: '中', l: '大', w: '宽' }
const FIELD_COUNT = { s: 0, m: 1, l: 4, w: 4 }
const STATES = { online: ['ok', '在线'], degraded: ['warn', '部分异常'], offline: ['error', '离线'], unknown: ['muted', '未知'] }
const REFRESH_MS = 15000
const mobileQuery = window.matchMedia('(max-width: 760px)')

const device = ref(mobileQuery.matches ? 'mobile' : 'desktop')
const groups = ref([])
const cards = ref([])
const live = ref({})
const containers = ref({})
const nodes = ref({})
const layout = ref(emptyLayout())
const savedAt = ref(null)
const loaded = ref(false)
const error = ref('')
const message = ref('')
const editing = ref(false)
const snapshot = ref(null)
const selectedId = ref(null)
const saving = ref(false)
const drag = reactive({ id: null, x: 0, y: 0, title: '' })
const display = reactive({ on: false, index: 0, clock: '', chrome: true, wakeNote: '', prompt: false })
const readOnly = computed(() => Boolean(props.user.display))
const isAdmin = computed(() => props.user.role === 'admin' && !props.user.display)
const menu = reactive({ open: false, x: 0, y: 0, itemId: null, section: null })
const hero = computed(() => ({ slogan: true, time: true, date: true, seconds: false, search: true, ...(props.home?.hero || {}) }))
const engines = computed(() => (Array.isArray(props.home?.search_engines) ? props.home.search_engines : []))
const showHero = computed(() => hero.value.time || hero.value.date || (hero.value.search && engines.value.length && !display.on))
const showGroupBar = computed(() => Boolean(props.home?.group_bar) && view.value.length > 1 && !editing.value && !display.on)
const now = ref(new Date())
const search = reactive({ query: '', engine: '', open: false, active: -1 })
const activeSection = ref('')
const viewer = reactive({ open: false, url: '', title: '' })
const quickAdd = reactive({ open: false, title: '', internal_url: '', external_url: '', group: '', text: '', color: TEXT_ICON_COLORS[0], busy: false, error: '' })
const template = computed(() => templateFor(layout.value))

const cardById = computed(() => Object.fromEntries(cards.value.map((card) => [card.card_id, card])))
const view = computed(() => buildView(layout.value, groups.value, { includeEmpty: editing.value }))
const hiddenItems = computed(() => layout.value.items.filter((item) => item.hidden))
const selected = computed(() => layout.value.items.find((item) => item.id === selectedId.value) || null)
const shownSections = computed(() => {
  if (!display.on || !layout.value.carousel_seconds || view.value.length < 2) return view.value
  return [view.value[display.index % view.value.length]]
})
const groupOptions = computed(() => [
  ...[...groups.value].sort((a, b) => a.sort_order - b.sort_order).map((group) => ({ id: group.group_id, name: group.name })),
  { id: UNGROUPED, name: '未分组' },
])

let refreshTimer = null
let carouselTimer = null
let clockTimer = null
let chromeTimer = null
let autosaveTimer = null
let wakeLock = null
let lastDropKey = ''
let pendingTimer = null
let heroTimer = null
let pendingTries = 0

function urlFor(card) {
  return card ? pickUrl(card, window.location.hostname) : ''
}

function sizeOf(item) {
  return effectiveSize(layout.value, item)
}

function fieldsFor(item) {
  const fields = live.value[item.id]?.fields || []
  return fields.slice(0, template.value.fields ?? FIELD_COUNT[sizeOf(item)] ?? 0)
}

function runOf(item) {
  const node = nodes.value[item.id]
  if (node) {
    if (node.missing) return { tone: 'muted', label: '节点已不存在' }
    return node.status === 'online' ? { tone: 'ok', label: '在线' } : { tone: 'error', label: '离线' }
  }
  return runState(containers.value[item.id])
}

// Node monitor cards: the newest figures, more of them on bigger cards.
function nodeFields(item) {
  const node = nodes.value[item.id]
  const latest = node?.latest
  if (!latest) return []
  const percent = (value) => (value === null || value === undefined ? '—' : `${Math.round(value)}%`)
  const fields = [
    { key: 'cpu', label: 'CPU', value: latest.cpu === null && latest.load1 !== null ? String(latest.load1) : percent(latest.cpu) },
    { key: 'memory', label: '内存', value: percent(latest.mem_percent) },
    { key: 'disk', label: '硬盘', value: percent(latest.disk_percent) },
    { key: 'network', label: '网络', value: latest.rx_rate === null ? '—' : `↓${formatBytes(latest.rx_rate)}/s ↑${formatBytes(latest.tx_rate)}/s` },
  ]
  const size = sizeOf(item)
  return size === 's' ? [] : size === 'm' ? fields.slice(0, 2) : fields
}

function sparkPath(values) {
  const count = values?.length || 0
  if (count < 2) return ''
  let path = ''
  let drawing = false
  values.forEach((value, index) => {
    if (typeof value !== 'number') {
      drawing = false
      return
    }
    path += `${drawing ? 'L' : 'M'}${((index / (count - 1)) * 100).toFixed(1)},${(24 - Math.min(100, Math.max(0, value)) * 0.24).toFixed(1)} `
    drawing = true
  })
  return path.trim()
}

function usageOf(item) {
  return sizeOf(item) === 's' ? [] : usageParts(containers.value[item.id])
}

function textIconOf(item) {
  return textIcon(cardById.value[item.id])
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

const heroTime = computed(() => now.value.toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit', ...(hero.value.seconds ? { second: '2-digit' } : {}), hour12: false }))
const heroDate = computed(() => now.value.toLocaleDateString(uiLocale(), { year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' }))

function restartHeroClock() {
  window.clearInterval(heroTimer)
  now.value = new Date()
  heroTimer = window.setInterval(() => { now.value = new Date() }, hero.value.seconds ? 1000 : 10000)
}

const chosenEngine = computed(() => engines.value.find((engine) => engine.id === search.engine)
  || engines.value.find((engine) => engine.id === props.home?.default_engine) || engines.value[0] || null)

function pickEngine(id) {
  search.engine = id
  try { localStorage.setItem('qm.search.engine', id) } catch {}
}

// Typing also finds cards by name; Enter searches the web unless a card is picked.
const cardMatches = computed(() => {
  const words = search.query.trim().toLowerCase()
  if (!words) return []
  const shown = new Set(view.value.flatMap((section) => section.items.map((item) => item.id)))
  return cards.value.filter((card) => shown.has(card.card_id) && String(card.title || '').toLowerCase().includes(words)).slice(0, 6)
})

function onSearchKey(event) {
  if (!cardMatches.value.length) return
  const count = cardMatches.value.length
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    search.open = true
    search.active = search.active + 1 >= count ? -1 : search.active + 1
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    search.open = true
    search.active = search.active - 1 < -1 ? count - 1 : search.active - 1
  } else if (event.key === 'Escape') {
    search.open = false
    search.active = -1
  }
}

function closeMatchesSoon() {
  // Let a click on a match land before the list goes away.
  window.setTimeout(() => { search.open = false }, 150)
}

function submitSearch() {
  const picked = search.open ? cardMatches.value[search.active] : null
  if (picked) {
    const url = urlFor(picked)
    if (url) window.open(url, '_blank', 'noopener,noreferrer')
    return
  }
  const words = search.query.trim()
  if (!words || !chosenEngine.value) return
  window.open(chosenEngine.value.url.replaceAll('{query}', encodeURIComponent(words)), '_blank', 'noopener,noreferrer')
}

function jumpTo(id) {
  activeSection.value = id
  document.querySelector(`.desktop-section[data-section="${CSS.escape(id)}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function stateOf(item) {
  const state = live.value[item.id]?.state
  if (!state) return null
  const [tone, label] = STATES[state] || ['muted', state]
  return { tone, label }
}

function handleFailure(failure) {
  if (failure instanceof ApiError && failure.status === 401) {
    emit('signed-out')
    return true
  }
  return false
}

async function load({ withLayout = true } = {}) {
  try {
    const requests = [apiGet('/api/desktop')]
    if (withLayout) requests.push(apiGet(`/api/layouts/desktop?device=${device.value}`))
    const [data, saved] = await Promise.all(requests)
    groups.value = data.groups || []
    cards.value = data.cards || []
    live.value = data.live || {}
    containers.value = data.containers || {}
    nodes.value = data.nodes || {}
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
  editing.value = false
  selectedId.value = null
}

async function resetLayout() {
  if (!window.confirm('恢复默认布局？你在这类设备上的排序、大小、分组和隐藏设置都会清除。')) return
  try {
    await apiRequest(`/api/layouts/desktop?device=${device.value}`, { method: 'DELETE' })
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
  if (!url || props.openMode === 'tab' || props.openMode === 'same') return
  if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  if (props.openMode === 'window') {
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

function setTemplate(id) {
  layout.value = { ...layout.value, template: id }
  autosave()
}

function setCarousel(seconds) {
  layout.value = { ...layout.value, carousel_seconds: Number(seconds) }
  autosave()
}

const menuCard = computed(() => (menu.itemId ? cardById.value[menu.itemId] || null : null))

// Right-click (or long-press) on a card: open or copy its addresses. On empty
// space administrators can add a card; everyone else keeps the browser menu.
function onContextMenu(event) {
  if (editing.value || display.on || drag.id) return
  const tile = event.target.closest?.('[data-tile]')
  if (!tile && !isAdmin.value) return
  event.preventDefault()
  const width = 230
  const height = tile ? 260 : 64
  menu.x = Math.max(8, Math.min(event.clientX, window.innerWidth - width - 8))
  menu.y = Math.max(8, Math.min(event.clientY, window.innerHeight - height - 8))
  menu.itemId = tile?.dataset.id || null
  menu.section = event.target.closest?.('[data-section]')?.dataset.section || null
  menu.open = true
  nextTick(() => document.querySelector('.tile-menu button, .tile-menu a')?.focus())
}

function closeMenu() {
  menu.open = false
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
  message.value = '已从你的桌面隐藏，可以在“编辑布局”里恢复。'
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
  if (event.clientY < 70) window.scrollBy(0, -14)
  else if (event.clientY > window.innerHeight - 70) window.scrollBy(0, 14)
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

function tick() {
  display.clock = new Date().toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit', hour12: false })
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
  display.index = 0
  editing.value = false
  document.body.classList.add('qm-display-mode')
  try {
    await document.documentElement.requestFullscreen?.()
  } catch {
    // Fullscreen can be refused; the display still works inside the window.
  }
  await requestWakeLock()
  tick()
  clockTimer = window.setInterval(tick, 10000)
  restartCarousel()
  showChrome()
}

function exitDisplay() {
  display.on = false
  document.body.classList.remove('qm-display-mode')
  window.clearInterval(clockTimer)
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

watch(() => hero.value.seconds, restartHeroClock)

onMounted(async () => {
  try { search.engine = localStorage.getItem('qm.search.engine') || '' } catch {}
  restartHeroClock()
  await load()
  refreshTimer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && !drag.id) load({ withLayout: false })
  }, REFRESH_MS)
  document.addEventListener('visibilitychange', onVisibility)
  document.addEventListener('fullscreenchange', onFullscreenChange)
  document.addEventListener('pointerdown', onOutsidePointer)
  document.addEventListener('keydown', onGlobalKey)
  window.addEventListener('scroll', closeMenu, true)
  mobileQuery.addEventListener('change', onDeviceChange)
  // Wall screens: fullscreen and wake lock need one tap to start.
  if (readOnly.value) display.prompt = true
})

onBeforeUnmount(() => {
  exitDisplay()
  endDrag()
  window.clearInterval(refreshTimer)
  window.clearTimeout(autosaveTimer)
  window.clearTimeout(chromeTimer)
  window.clearTimeout(pendingTimer)
  window.clearInterval(heroTimer)
  document.removeEventListener('pointerdown', onOutsidePointer)
  document.removeEventListener('keydown', onGlobalKey)
  window.removeEventListener('scroll', closeMenu, true)
  document.removeEventListener('visibilitychange', onVisibility)
  document.removeEventListener('fullscreenchange', onFullscreenChange)
  mobileQuery.removeEventListener('change', onDeviceChange)
})
</script>

<template>
  <div class="desktop" :class="{ editing, displaying: display.on, dragging: Boolean(drag.id) }" :data-template="template.id" @pointermove="display.on && showChrome()">
    <header v-if="!display.on" class="desktop-bar">
      <div class="desktop-title">
        <h2>服务桌面</h2>
        <span>{{ editing ? '拖动 ⠿ 调整顺序，可以拖到其他分组；点击卡片调整大小、分组或隐藏。' : `${cards.length} 个服务` }}</span>
      </div>
      <div class="desktop-actions">
        <template v-if="editing">
          <button type="button" class="ghost" @click="resetLayout">恢复默认</button>
          <button type="button" class="ghost" @click="cancelEditing">取消</button>
          <button type="button" class="primary" :disabled="saving" @click="finishEditing">{{ saving ? '正在保存' : '完成' }}</button>
        </template>
        <template v-else>
          <label v-if="!readOnly" class="desktop-template-pick" :title="template.description">模板
            <select :value="template.id" @change="setTemplate($event.target.value)">
              <option v-for="(choice, index) in DESKTOP_TEMPLATES" :key="choice.id" :value="choice.id">S{{ String(index + 1).padStart(2, '0') }} {{ choice.name }}</option>
            </select>
          </label>
          <label v-if="!readOnly" class="desktop-carousel">轮播
            <select :value="layout.carousel_seconds" @change="setCarousel($event.target.value)">
              <option v-for="seconds in CAROUSEL_CHOICES" :key="seconds" :value="seconds">{{ seconds ? `每 ${seconds} 秒` : '关闭' }}</option>
            </select>
          </label>
          <button type="button" class="ghost" @click="enterDisplay">展示模式</button>
          <button v-if="!readOnly && cards.length" type="button" class="ghost" @click="startEditing">编辑布局</button>
        </template>
      </div>
    </header>
    <section v-if="showHero" class="desktop-hero" :class="{ big: display.on }">
      <div v-if="hero.time || hero.date" class="hero-clock">
        <strong v-if="hero.time" translate="no">{{ heroTime }}</strong>
        <span v-if="hero.date" translate="no">{{ heroDate }}</span>
      </div>
      <form v-if="hero.search && engines.length && !display.on" class="hero-search" role="search" @submit.prevent="submitSearch">
        <select v-if="engines.length > 1" :value="chosenEngine?.id" aria-label="搜索引擎" translate="no" @change="pickEngine($event.target.value)">
          <option v-for="engine in engines" :key="engine.id" :value="engine.id">{{ engine.name }}</option>
        </select>
        <div class="hero-search-field">
          <input v-model="search.query" type="search" enterkeyhint="search" autocomplete="off" :placeholder="`搜索网页或卡片（${chosenEngine?.name || ''}）`" aria-label="搜索"
            @focus="search.open = true" @input="search.open = true; search.active = -1" @keydown="onSearchKey" @blur="closeMatchesSoon" />
          <ul v-if="search.open && cardMatches.length" class="hero-matches" role="listbox" aria-label="匹配的卡片">
            <li v-for="(match, index) in cardMatches" :key="match.card_id" role="option" :aria-selected="search.active === index">
              <a :href="urlFor(match) || undefined" target="_blank" rel="noopener noreferrer" :class="{ active: search.active === index }" @mousedown.prevent>
                <span v-if="textIcon(match)" class="hero-match-icon text-icon" translate="no" :data-len="textIcon(match).text.length" :style="{ '--text-icon': textIcon(match).color }">{{ textIcon(match).text }}</span>
                <img v-else class="hero-match-icon" :src="iconUrl(match.icon_ref)" alt="" @error="onIconError" />
                <span translate="no">{{ match.title }}</span>
              </a>
            </li>
          </ul>
        </div>
        <button type="submit" class="primary">搜索</button>
      </form>
    </section>

    <p v-if="message && !display.on" class="desktop-message" role="status">{{ message }}</p>
    <p v-if="error" class="error-box">{{ error }}</p>

    <div v-if="display.on" class="display-chrome" :class="{ visible: display.chrome }">
      <span class="display-clock">{{ display.clock }}</span>
      <span v-if="view.length > 1 && layout.carousel_seconds" class="display-page">{{ (display.index % view.length) + 1 }} / {{ view.length }}</span>
      <button v-if="!readOnly" type="button" class="ghost" @click="exitDisplay">退出展示</button>
    </div>
    <p v-if="display.on && display.wakeNote && display.chrome" class="display-note">{{ display.wakeNote }}</p>

    <p v-if="loaded && !cards.length && !error" class="desktop-empty">还没有可以显示的服务。管理员可以在管理后台的“导航卡片”里添加，或从容器一键生成。</p>

    <div class="desktop-sections" @contextmenu="onContextMenu">
    <section v-for="section in shownSections" :key="section.id" class="desktop-section" :data-section="section.id">
      <div class="desktop-section-head">
        <button type="button" class="section-toggle" :aria-expanded="!section.collapsed" @click="collapse(section.id)">
          <span aria-hidden="true">{{ section.collapsed ? '▸' : '▾' }}</span> {{ section.name }} <small>{{ section.items.length }}</small>
        </button>
        <div v-if="editing" class="section-moves">
          <button type="button" class="ghost small" aria-label="分组上移" @click="moveSection(section.id, -1)">↑</button>
          <button type="button" class="ghost small" aria-label="分组下移" @click="moveSection(section.id, 1)">↓</button>
        </div>
      </div>
      <div v-show="!section.collapsed || display.on" class="tile-grid">
        <component :is="!editing && urlFor(cardById[item.id]) ? 'a' : 'div'" v-for="item in section.items" :key="item.id"
          class="tile" :class="[`size-${sizeOf(item)}`, { selected: selectedId === item.id, ghosted: drag.id === item.id, gone: containers[item.id]?.state === 'removed' }]"
          :href="!editing ? urlFor(cardById[item.id]) || undefined : undefined" :target="openMode === 'same' ? '_self' : '_blank'" rel="noopener noreferrer"
          :tabindex="editing ? 0 : undefined" :role="editing ? 'button' : undefined" :aria-pressed="editing ? selectedId === item.id : undefined"
          data-tile :data-id="item.id" @click="onTileClick($event, item)" @keydown="onTileKey($event, item)">
          <span v-if="!template.textOnly" class="tile-icon-wrap">
            <span v-if="textIconOf(item)" class="tile-icon text-icon" translate="no" :data-len="textIconOf(item).text.length" :style="{ '--text-icon': textIconOf(item).color }">{{ textIconOf(item).text }}</span>
            <img v-else class="tile-icon" :src="iconUrl(cardById[item.id]?.icon_ref)" alt="" loading="lazy" draggable="false" @error="onIconError" />
            <i v-if="runOf(item)" class="tile-run" role="img" :data-tone="runOf(item).tone" :title="runOf(item).label" :aria-label="runOf(item).label"></i>
          </span>
          <div class="tile-text">
            <strong><i v-if="template.textOnly && runOf(item)" class="tile-run inline" role="img" :data-tone="runOf(item).tone" :title="runOf(item).label" :aria-label="runOf(item).label"></i>{{ cardById[item.id]?.title }}</strong>
            <span v-if="usageOf(item).length" class="tile-usage"><span v-for="part in usageOf(item)" :key="part.key"><span>{{ part.label }}</span> <b translate="no">{{ part.value }}</b></span></span>
            <span v-if="stateOf(item) && sizeOf(item) !== 's'" class="tile-state" :data-tone="stateOf(item).tone">{{ stateOf(item).label }}</span>
          </div>
          <i v-if="stateOf(item) && sizeOf(item) === 's'" class="tile-dot" :data-tone="stateOf(item).tone" :title="stateOf(item).label"></i>
          <template v-if="nodes[item.id]">
            <span v-if="nodes[item.id].missing" class="tile-state">节点已不存在</span>
            <dl v-else-if="nodeFields(item).length" class="tile-fields node-fields">
              <div v-for="field in nodeFields(item)" :key="field.key"><dt>{{ field.label }}</dt><dd translate="no">{{ field.value }}</dd></div>
            </dl>
            <svg v-if="!nodes[item.id].missing && ['l', 'w'].includes(sizeOf(item))" class="tile-spark" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true">
              <path class="cpu" :d="sparkPath(nodes[item.id].cpu)" vector-effect="non-scaling-stroke" />
              <path class="memory" :d="sparkPath(nodes[item.id].memory)" vector-effect="non-scaling-stroke" />
            </svg>
          </template>
          <dl v-if="fieldsFor(item).length" class="tile-fields">
            <div v-for="field in fieldsFor(item)" :key="field.key"><dt>{{ field.label }}</dt><dd>{{ formatField(field) }}</dd></div>
          </dl>
          <span v-if="sizeOf(item) === 'l' && live[item.id]?.observed_at" class="tile-updated">更新于 {{ formatRelative(live[item.id].observed_at) }}</span>
          <button v-if="editing" type="button" class="tile-grip" :aria-label="`拖动 ${cardById[item.id]?.title}`" @pointerdown.stop.prevent="startDrag($event, item)" @click.stop.prevent>⠿</button>
        </component>
        <p v-if="editing && !section.items.length" class="tile-placeholder">把卡片拖到这里</p>
      </div>
    </section>

    <section v-if="editing && hiddenItems.length" class="desktop-section desktop-hidden">
      <div class="desktop-section-head"><span class="section-toggle">已隐藏 <small>{{ hiddenItems.length }}</small></span></div>
      <ul class="hidden-list">
        <li v-for="item in hiddenItems" :key="item.id">
          <span v-if="textIconOf(item)" class="tile-icon text-icon" translate="no" :data-len="textIconOf(item).text.length" :style="{ '--text-icon': textIconOf(item).color }">{{ textIconOf(item).text }}</span>
          <img v-else class="tile-icon" :src="iconUrl(cardById[item.id]?.icon_ref)" alt="" @error="onIconError" />
          <span>{{ cardById[item.id]?.title }}</span>
          <button type="button" class="ghost small" @click="restore(item)">恢复</button>
        </li>
      </ul>
      <p class="desktop-hint">隐藏只影响你自己的桌面，不会停止数据采集和告警。</p>
    </section>
    </div>

    <nav v-if="showGroupBar" class="group-bar" aria-label="分组">
      <button v-for="section in view" :key="section.id" type="button" :class="{ active: activeSection === section.id }" @click="jumpTo(section.id)">{{ section.name }}</button>
    </nav>

    <aside v-if="editing && selected" class="tile-inspector" aria-label="卡片设置">
      <strong>{{ cardById[selected.id]?.title }}</strong>
      <p v-if="template.size" class="inspector-note">当前模板“{{ template.name }}”统一了卡片大小；换成“标准磁贴”或“大卡片”可以单独调整。</p>
      <div v-else class="inspector-row">
        <span>大小</span>
        <div class="segmented">
          <button v-for="(name, size) in SIZE_NAMES" :key="size" type="button" :aria-pressed="selected.size === size" @click="setSize(size)">{{ name }}</button>
        </div>
      </div>
      <label class="inspector-row"><span>分组</span>
        <select :value="selected.group" @change="setGroup($event.target.value)">
          <option v-for="option in groupOptions" :key="option.id" :value="option.id">{{ option.name }}</option>
        </select>
      </label>
      <div class="inspector-row">
        <button type="button" class="ghost small" @click="shiftSelected(-1)">前移</button>
        <button type="button" class="ghost small" @click="shiftSelected(1)">后移</button>
        <button type="button" class="ghost small" @click="hideSelected">隐藏</button>
        <button type="button" class="ghost small" @click="selectedId = null">关闭</button>
      </div>
    </aside>

    <div v-if="menu.open" class="tile-menu" role="menu" :style="{ left: `${menu.x}px`, top: `${menu.y}px` }">
      <template v-if="menuCard">
        <strong translate="no">{{ menuCard.title }}</strong>
        <button v-if="menuCard.internal_url" type="button" role="menuitem" @click="openAddress(menuCard.internal_url)">打开内网地址</button>
        <button v-if="menuCard.external_url" type="button" role="menuitem" @click="openAddress(menuCard.external_url)">打开外网地址</button>
        <button v-if="menuCard.internal_url" type="button" role="menuitem" @click="copyAddress(menuCard.internal_url)">复制内网地址</button>
        <button v-if="menuCard.external_url" type="button" role="menuitem" @click="copyAddress(menuCard.external_url)">复制外网地址</button>
        <button v-if="!readOnly" type="button" role="menuitem" @click="hideFromMenu">从我的桌面隐藏</button>
        <a v-if="isAdmin" role="menuitem" href="/admin/navigation" @click="closeMenu">在管理后台编辑</a>
      </template>
      <button v-if="isAdmin" type="button" role="menuitem" @click="startQuickAdd">添加卡片</button>
    </div>

    <div v-if="quickAdd.open" class="quick-add-backdrop" @click.self="quickAdd.open = false">
      <form class="quick-add" aria-label="添加卡片" @submit.prevent="submitQuickAdd">
        <h3>添加卡片</h3>
        <label>名称<input v-model="quickAdd.title" maxlength="120" autocomplete="off" /></label>
        <label>内网地址<input v-model="quickAdd.internal_url" type="url" inputmode="url" placeholder="http://192.168.1.10:8096" /></label>
        <label>外网地址<input v-model="quickAdd.external_url" type="url" inputmode="url" placeholder="https://media.example.com" /></label>
        <label>分组
          <select v-model="quickAdd.group">
            <option v-for="option in groupOptions" :key="option.id" :value="option.id === UNGROUPED ? '' : option.id">{{ option.name }}</option>
          </select>
        </label>
        <div class="quick-add-icon">
          <label>文字图标（可选，最多 4 个字）<input v-model="quickAdd.text" maxlength="4" placeholder="影视" /></label>
          <div class="swatches" role="group" aria-label="图标颜色">
            <button v-for="color in TEXT_ICON_COLORS" :key="color" type="button" :aria-pressed="quickAdd.color === color" :aria-label="`颜色 ${color}`" :style="{ background: color }" @click="quickAdd.color = color"></button>
          </div>
        </div>
        <p v-if="quickAdd.error" class="error-box">{{ quickAdd.error }}</p>
        <p class="desktop-hint">图标、可见范围和集成可以之后在管理后台的“导航卡片”里设置。</p>
        <div class="quick-add-actions">
          <button type="button" class="ghost" @click="quickAdd.open = false">取消</button>
          <button type="submit" class="primary" :disabled="quickAdd.busy">{{ quickAdd.busy ? '正在添加' : '添加' }}</button>
        </div>
      </form>
    </div>

    <div v-if="viewer.open" class="card-viewer" role="dialog" aria-modal="true" :aria-label="viewer.title">
      <header>
        <strong translate="no">{{ viewer.title }}</strong>
        <a class="ghost small" :href="viewer.url" target="_blank" rel="noopener noreferrer" @click="closeViewer">在新标签页打开</a>
        <button type="button" class="ghost small" @click="closeViewer">关闭</button>
      </header>
      <iframe :src="viewer.url" :title="viewer.title" referrerpolicy="no-referrer" sandbox="allow-forms allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads"></iframe>
      <p class="card-viewer-note">如果这里一片空白，说明这个服务不允许被嵌入别的页面，请点“在新标签页打开”。面板通过 HTTPS 打开时，http:// 的服务也无法在这里显示。</p>
    </div>

    <div v-if="drag.id" class="drag-ghost" :style="{ left: `${drag.x}px`, top: `${drag.y}px` }">{{ drag.title }}</div>

    <div v-if="display.prompt" class="display-prompt">
      <button type="button" class="primary" @click="enterDisplay">开始全屏展示</button>
      <p>浏览器要求点击一次才能进入全屏并保持屏幕常亮。</p>
    </div>
  </div>
</template>
