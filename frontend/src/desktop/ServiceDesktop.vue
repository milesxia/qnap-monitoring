<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ApiError, apiGet, apiRequest } from '../lib/api.js'
import { formatField, formatRelative } from '../lib/format.js'
import { iconUrl, onIconError } from '../lib/icons.js'
import { uiLocale } from '../i18n/index.js'
import { CAROUSEL_CHOICES, DESKTOP_TEMPLATES, UNGROUPED, buildView, effectiveSize, emptyLayout, mergeLayout, moveItem, pickUrl, shiftItem, shiftSection, templateFor, toggleSection, updateItem } from './layout.js'
import './desktop.css'
import './desktopTemplates.css'

const props = defineProps({ user: { type: Object, required: true } })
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

function onTileClick(event, item) {
  if (!editing.value) return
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

onMounted(async () => {
  await load()
  refreshTimer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && !drag.id) load({ withLayout: false })
  }, REFRESH_MS)
  document.addEventListener('visibilitychange', onVisibility)
  document.addEventListener('fullscreenchange', onFullscreenChange)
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
    <p v-if="message && !display.on" class="desktop-message" role="status">{{ message }}</p>
    <p v-if="error" class="error-box">{{ error }}</p>

    <div v-if="display.on" class="display-chrome" :class="{ visible: display.chrome }">
      <span class="display-clock">{{ display.clock }}</span>
      <span v-if="view.length > 1 && layout.carousel_seconds" class="display-page">{{ (display.index % view.length) + 1 }} / {{ view.length }}</span>
      <button v-if="!readOnly" type="button" class="ghost" @click="exitDisplay">退出展示</button>
    </div>
    <p v-if="display.on && display.wakeNote && display.chrome" class="display-note">{{ display.wakeNote }}</p>

    <p v-if="loaded && !cards.length && !error" class="desktop-empty">还没有可以显示的服务。管理员可以在管理后台的“导航卡片”里添加，或从容器一键生成。</p>

    <div class="desktop-sections">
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
          class="tile" :class="[`size-${sizeOf(item)}`, { selected: selectedId === item.id, ghosted: drag.id === item.id }]"
          :href="!editing ? urlFor(cardById[item.id]) || undefined : undefined" target="_blank" rel="noopener noreferrer"
          :tabindex="editing ? 0 : undefined" :role="editing ? 'button' : undefined" :aria-pressed="editing ? selectedId === item.id : undefined"
          data-tile :data-id="item.id" @click="onTileClick($event, item)" @keydown="onTileKey($event, item)">
          <img v-if="!template.textOnly" class="tile-icon" :src="iconUrl(cardById[item.id]?.icon_ref)" alt="" loading="lazy" draggable="false" @error="onIconError" />
          <div class="tile-text">
            <strong>{{ cardById[item.id]?.title }}</strong>
            <span v-if="stateOf(item) && sizeOf(item) !== 's'" class="tile-state" :data-tone="stateOf(item).tone">{{ stateOf(item).label }}</span>
          </div>
          <i v-if="stateOf(item) && sizeOf(item) === 's'" class="tile-dot" :data-tone="stateOf(item).tone" :title="stateOf(item).label"></i>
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
          <img class="tile-icon" :src="iconUrl(cardById[item.id]?.icon_ref)" alt="" @error="onIconError" />
          <span>{{ cardById[item.id]?.title }}</span>
          <button type="button" class="ghost small" @click="restore(item)">恢复</button>
        </li>
      </ul>
      <p class="desktop-hint">隐藏只影响你自己的桌面，不会停止数据采集和告警。</p>
    </section>
    </div>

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

    <div v-if="drag.id" class="drag-ghost" :style="{ left: `${drag.x}px`, top: `${drag.y}px` }">{{ drag.title }}</div>

    <div v-if="display.prompt" class="display-prompt">
      <button type="button" class="primary" @click="enterDisplay">开始全屏展示</button>
      <p>浏览器要求点击一次才能进入全屏并保持屏幕常亮。</p>
    </div>
  </div>
</template>
