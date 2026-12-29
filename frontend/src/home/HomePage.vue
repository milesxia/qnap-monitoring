<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { DEFAULTS, SPLIT_MAX, SPLIT_MIN, clampSplit } from '../design/designs.js'
import { appearance } from '../lib/appearance.js'
import { loadError, unwatchMetrics, watchMetrics } from '../lib/metrics.js'
import { useSession } from '../lib/session.js'
import { editActions, homeEditing, phonePart, screenKind, showPart, swapSides, swapped } from '../lib/systemLayout.js'
import PhoneBar from './PhoneBar.vue'
import ServicesPane from './ServicesPane.vue'
import SystemWindows from './system/SystemWindows.vue'
import './home.css'

const PANELS = {
  glass: defineAsyncComponent(() => import('./system/GlassPanel.vue')),
  blocks: defineAsyncComponent(() => import('./system/BlocksPanel.vue')),
  type: defineAsyncComponent(() => import('./system/TypePanel.vue')),
  dots: defineAsyncComponent(() => import('./system/DotsPanel.vue')),
  grid: defineAsyncComponent(() => import('./system/GridPanel.vue')),
  keys: defineAsyncComponent(() => import('./system/KeysPanel.vue')),
}
const { user } = useSession()
const router = useRouter()
const panel = computed(() => PANELS[appearance.design])
const root = ref(null)
const dragging = ref(false)
const live = ref(null) // share while dragging, saved on release
const share = computed(() => live.value ?? appearance[key.value])
// Side by side (or stacked, by choice) on wide screens; phones and upright
// tablets always show one above the other and remember their own share.
const wideQuery = window.matchMedia('(min-width: 1000px) and (min-aspect-ratio: 11/10)')
const wide = ref(wideQuery.matches)
const onWide = (event) => { wide.value = event.matches; screenKind.value = event.matches ? 'wide' : 'phone' }
screenKind.value = wide.value ? 'wide' : 'phone'
const key = computed(() => (wide.value ? 'homeSplit' : 'phoneSplit'))
const horizontal = computed(() => wide.value && appearance.homeDirection === 'row')

function shareAt(event) {
  const box = root.value.getBoundingClientRect()
  let part = horizontal.value ? (event.clientX - box.left) / box.width : (event.clientY - box.top) / box.height
  if (swapped.value) part = 1 - part
  return Math.max(SPLIT_MIN, Math.min(SPLIT_MAX, part * 100))
}
function start(event) {
  event.preventDefault()
  event.currentTarget.setPointerCapture(event.pointerId)
  dragging.value = true
}
function move(event) {
  if (dragging.value) live.value = shareAt(event)
}
function stop() {
  if (!dragging.value) return
  dragging.value = false
  if (live.value !== null) appearance[key.value] = clampSplit(live.value)
  live.value = null
}
function onKey(event) {
  const grow = swapped.value ? -2 : 2
  const change = { ArrowRight: grow, ArrowDown: grow, ArrowLeft: -grow, ArrowUp: -grow }[event.key]
  if (!change) return
  event.preventDefault()
  appearance[key.value] = clampSplit(appearance[key.value] + change)
}

// Phones can show one part at a time: tabs above it, or a swipe to the side.
const single = computed(() => !wide.value && appearance.phoneView === 'single' && !user.value.display)
let touch = null
const scrollsSideways = (element) => { for (let node = element; node && node !== root.value; node = node.parentElement) if (node.scrollWidth > node.clientWidth + 4 && /auto|scroll/.test(getComputedStyle(node).overflowX)) return true; return false }
function onTouchStart(event) {
  const { clientX, clientY } = event.touches[0]
  // The outer edges belong to the browser's own back and forward gestures.
  const edge = clientX < 24 || clientX > window.innerWidth - 24
  touch = !single.value || homeEditing.value || event.touches.length > 1 || edge || scrollsSideways(event.target) ? null : { x: clientX, y: clientY, at: performance.now() }
}
function onTouchEnd(event) {
  if (!touch) return
  const { clientX, clientY } = event.changedTouches[0]
  const across = clientX - touch.x
  if (Math.abs(across) > 60 && Math.abs(across) > 2 * Math.abs(clientY - touch.y) && performance.now() - touch.at < 700) {
    const order = appearance.phoneSwap ? ['services', 'system'] : ['system', 'services']
    showPart(order[across < 0 ? 1 : 0])
  }
  touch = null
}
const off = (part) => (single.value && phonePart.value !== part) || undefined

// On a phone a tap on the figures opens the monitor page.
function openMonitor(event) {
  if (!single.value && !homeEditing.value && !user.value.display && window.matchMedia('(max-width: 760px)').matches && !event.target.closest('a, button')) router.push('/monitor')
}

onMounted(() => {
  watchMetrics()
  wideQuery.addEventListener('change', onWide)
})
onBeforeUnmount(() => {
  unwatchMetrics()
  wideQuery.removeEventListener('change', onWide)
})
</script>

<template>
  <div ref="root" class="split" :class="{ dragging, arranging: homeEditing }" :data-direction="appearance.homeDirection" :data-swap="swapped" :data-view="single ? 'single' : 'split'" :style="{ '--share': `${share}%` }" @touchstart.passive="onTouchStart" @touchend.passive="onTouchEnd" @touchcancel.passive="touch = null">
    <PhoneBar v-if="single" />
    <div id="part-system" class="pane pane-system" :data-off="off('system')" :inert="off('system')" :data-side="appearance.phoneSwap ? 'right' : 'left'" @click="openMonitor">
      <p v-if="loadError" class="error-box">读取系统数据失败：{{ loadError }}</p>
      <SystemWindows><component :is="panel" /></SystemWindows>
      <p v-if="single && !homeEditing" class="arrange-more"><button type="button" class="ghost" @click="editActions.start()">调整窗口</button></p>
    </div>
    <div v-if="!user.display && !single" class="divider" role="separator" tabindex="0" :aria-orientation="horizontal ? 'vertical' : 'horizontal'" aria-label="拖动调整两边的比例" :aria-valuenow="Math.round(share)" :aria-valuemin="SPLIT_MIN" :aria-valuemax="SPLIT_MAX" title="拖动调整两边的比例，双击恢复默认"
      @pointerdown="start" @pointermove="move" @pointerup="stop" @pointercancel="stop" @dblclick="appearance[key] = DEFAULTS[key]" @keydown="onKey"><i class="m-frame"><b></b></i><button v-if="!wide && !homeEditing" type="button" class="view-chip" title="一次只显示一部分" @pointerdown.stop @dblclick.stop @keydown.stop @click="appearance.phoneView = 'single'"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="3" width="14" height="18" rx="3" /></svg><span>单屏</span></button><button type="button" class="swap" :aria-label="horizontal ? '对调左右' : '对调上下'" :title="horizontal ? '对调左右' : '对调上下'" @pointerdown.stop @dblclick.stop @keydown.stop @click="swapSides"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h15l-4-4M20 15H5l4 4" /></svg></button></div>
    <div id="part-services" class="pane pane-services" :data-off="off('services')" :inert="off('services')" :data-side="appearance.phoneSwap ? 'left' : 'right'"><ServicesPane :user="user" /></div>
  </div>
</template>
