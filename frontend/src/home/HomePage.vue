<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { DEFAULTS, SPLIT_MAX, SPLIT_MIN, clampSplit } from '../design/designs.js'
import { appearance } from '../lib/appearance.js'
import { loadError, unwatchMetrics, watchMetrics } from '../lib/metrics.js'
import { useSession } from '../lib/session.js'
import { homeEditing, screenKind, swapSides, swapped } from '../lib/systemLayout.js'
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

// On a phone a tap on the figures opens the monitor page.
function openMonitor(event) {
  if (!homeEditing.value && !user.value.display && window.matchMedia('(max-width: 760px)').matches && !event.target.closest('a, button')) router.push('/monitor')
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
  <div ref="root" class="split" :class="{ dragging, arranging: homeEditing }" :data-direction="appearance.homeDirection" :data-swap="swapped" :style="{ '--share': `${share}%` }">
    <div class="pane pane-system" @click="openMonitor">
      <p v-if="loadError" class="error-box">读取系统数据失败：{{ loadError }}</p>
      <SystemWindows><component :is="panel" /></SystemWindows>
    </div>
    <div v-if="!user.display" class="divider" role="separator" tabindex="0" :aria-orientation="horizontal ? 'vertical' : 'horizontal'" aria-label="拖动调整两边的比例" :aria-valuenow="Math.round(share)" :aria-valuemin="SPLIT_MIN" :aria-valuemax="SPLIT_MAX" title="拖动调整两边的比例，双击恢复默认"
      @pointerdown="start" @pointermove="move" @pointerup="stop" @pointercancel="stop" @dblclick="appearance[key] = DEFAULTS[key]" @keydown="onKey"><i class="m-frame"><b></b></i><button type="button" class="swap" :aria-label="horizontal ? '对调左右' : '对调上下'" :title="horizontal ? '对调左右' : '对调上下'" @pointerdown.stop @dblclick.stop @keydown.stop @click="swapSides"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h15l-4-4M20 15H5l4 4" /></svg></button></div>
    <div class="pane pane-services"><ServicesPane :user="user" /></div>
  </div>
</template>
