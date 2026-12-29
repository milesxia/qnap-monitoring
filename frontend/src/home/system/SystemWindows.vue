<script setup>
// The system side: the main figures of the design (the slot) and a window for each kind of reading. Every part is as
// high as its content and the next one moves up into the space left, so nothing is stretched to line up. While the
// home page is being edited each part can be dragged, made narrow or wide, or taken away.
// The windows' markup is the same for all six design
// languages; the styles below give each its own bars, corners and colours.
import { FAN } from '../../design/shapes.js'
import { formatBytes } from '../../lib/format.js'
import { system } from '../../lib/metrics.js'
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { appearance } from '../../lib/appearance.js'
import { FIGURE_NAMES, SIZES, figureShown, figuresOf, hiddenWindows, hideWindow, homeEditing, moveWindow, resizeWindow, screenKind, showWindow, shownWindows, toggleFigure, windowSize } from '../../lib/systemLayout.js'
import { packParts } from '../layout.js'
import { WINDOWS, useWindows } from './windows.js'

const { data, list, temps, fans, cards, volumes, shares, moreShares, network, processes, device } = useWindows()

const COLUMN = 300 // a part is about this wide, or half of it when narrow
const grid = ref(null)
const box = reactive({ width: 0, gap: 14 })
const rows = reactive({})
const nameOf = (id) => WINDOWS.find((item) => item[0] === id)?.[1] || id
const columns = computed(() => Math.max(1, Math.min(4, Math.floor((box.width + box.gap) / (COLUMN + box.gap)))))
const spread = computed(() => screenKind.value === 'wide' && appearance.homeDirection === 'column')
function spanOf(id) {
  const size = windowSize(id)
  if (size === 'wide' || (id === 'main' && size === 'auto' && spread.value)) return columns.value * 2
  return size === 'narrow' && id !== 'main' ? 1 : 2 // the main figures need a whole column
}
const sizesFor = (id) => { const found = SIZES.filter(([size]) => (size !== 'wide' || columns.value > 1) && (size !== 'narrow' || id !== 'main')); return found.length > 1 ? found : [] }
const packed = computed(() => packParts(list.value.map((win) => ({ span: spanOf(win.id), height: rows[win.id] || 0 })), columns.value, box.gap, !homeEditing.value))
const unit = computed(() => (box.width - box.gap * (columns.value * 2 - 1)) / (columns.value * 2))
function placed(index) {
  const { unit: at, width, top } = packed.value.places[index]
  return { width: `${unit.value * width + box.gap * (width - 1)}px`, transform: `translate(${at * (unit.value + box.gap)}px, ${top}px)` }
}
const settled = ref(false) // nothing flies in when the page opens
const pressed = (id, size) => windowSize(id) === size || (columns.value === 1 && size === 'auto' && windowSize(id) === 'wide')

let watcher = null
function measure() {
  if (!grid.value) return
  const style = getComputedStyle(grid.value)
  Object.assign(box, { width: grid.value.clientWidth, gap: parseFloat(style.getPropertyValue('--win-gap')) || 14 })
  for (const cell of grid.value.children) {
    const height = cell.firstElementChild?.offsetHeight
    if (cell.dataset.win && height) rows[cell.dataset.win] = height
  }
  if (!settled.value && list.value.every((win) => rows[win.id])) window.setTimeout(() => { settled.value = true }, 600)
}
function observe() {
  watcher?.disconnect()
  if (!grid.value) return
  watcher.observe(grid.value)
  for (const cell of grid.value.children) if (cell.firstElementChild) watcher.observe(cell.firstElementChild)
  measure()
}
onMounted(() => { watcher = new ResizeObserver(measure); observe() })
onBeforeUnmount(() => { watcher?.disconnect(); drop() })
watch([shownWindows, homeEditing, () => appearance.design], () => nextTick(observe), { flush: 'post' })

const dragged = ref('')
let last = { id: '', at: 0 }
let scroller = 0
function lift(event, id) {
  if (event.button) return
  event.currentTarget.setPointerCapture?.(event.pointerId)
  dragged.value = id
  last = { id: '', at: 0 }
}
function carry(event) {
  if (!dragged.value) return
  const pane = grid.value.closest('.pane')
  const edge = pane?.getBoundingClientRect()
  window.clearInterval(scroller)
  const step = !edge ? 0 : event.clientY < edge.top + 50 ? -14 : event.clientY > edge.bottom - 50 ? 14 : 0
  if (step) scroller = window.setInterval(() => { pane.scrollTop += step }, 16)
  const over = document.elementsFromPoint(event.clientX, event.clientY).map((item) => item.closest?.('.wins > [data-win]')).find(Boolean)?.dataset.win
  if (!over || over === dragged.value) { last.id = ''; return }
  // The parts move away under the pointer: one move per part it enters, and never two in a row at once.
  if (over === last.id || performance.now() - last.at < 180) return
  last = { id: over, at: performance.now() }
  moveWindow(dragged.value, shownWindows.value.indexOf(over))
}
function drop() {
  window.clearInterval(scroller)
  dragged.value = ''
}
function nudge(event, id) {
  const step = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[event.key]
  if (!step) return
  event.preventDefault()
  const grip = event.currentTarget
  moveWindow(id, shownWindows.value.indexOf(id) + step)
  nextTick(() => grip.focus())
}
</script>

<template>
  <div ref="grid" class="wins" :class="{ editing: homeEditing, settled }" :style="{ height: `${packed.height}px` }">
   <div v-for="(win, index) in list" :key="win.id" class="cell" :class="{ lifted: dragged === win.id, waiting: !rows[win.id] }" :data-win="win.id" :data-tint="(index - (shownWindows[0] === 'main' ? 1 : 0) + 4) % 4 + 1" :style="placed(index)"><div class="cell-in">
    <div v-if="homeEditing" class="cell-bar"><button type="button" class="cell-grip" :aria-label="`移动${nameOf(win.id)}`" title="按住拖动，也可以用方向键" @pointerdown.prevent="lift($event, win.id)" @pointermove="carry" @pointerup="drop" @pointercancel="drop" @keydown="nudge($event, win.id)">⠿</button><strong>{{ nameOf(win.id) }}</strong>
      <span v-if="sizesFor(win.id).length" class="segmented" role="group" :aria-label="`${nameOf(win.id)}的宽度`"><button v-for="[size, name] in sizesFor(win.id)" :key="size" type="button" :title="size === 'narrow' ? '两个窄窗口会并排' : undefined" :aria-pressed="pressed(win.id, size)" @click="resizeWindow(win.id, size)">{{ name }}</button></span><button type="button" class="ghost small" :aria-label="`隐藏${nameOf(win.id)}`" @click="hideWindow(win.id)">隐藏</button>
      <span v-if="win.id === 'main'" class="cell-figures"><button v-for="id in figuresOf(appearance.design)" :key="id" type="button" :aria-pressed="figureShown(id)" @click="toggleFigure(id)">{{ FIGURE_NAMES[id] }}</button></span></div>
    <slot v-if="win.id === 'main'" />
    <section v-else class="win">
      <header><h2>{{ win.title }}</h2>
        <span v-if="win.id === 'storage' && system.storage !== null" class="num">已用 {{ Math.round(system.storage) }}%</span>
        <span v-else-if="win.id === 'network'">{{ network.path }}</span><span v-else-if="win.id === 'fans' && fans.length" class="num">{{ fans.length }} 个</span><span v-else-if="win.id === 'cards' && cards.length" class="num">{{ cards.length }} 张</span>
      </header>

      <template v-if="win.id === 'temps'">
        <ul v-if="temps.length" class="wn-rows"><li v-for="row in temps" :key="row.key" :title="row.detail || undefined"><span class="wn-name"><i v-if="row.health" class="sys-lamp" :data-tone="row.health.tone" role="img" :aria-label="`健康：${row.health.label}`"></i>{{ row.label }}<small v-if="row.detail && !row.health" translate="no">{{ row.detail }}</small></span><i class="wn-bar" aria-hidden="true" :class="{ warm: row.warm }"><b :style="{ width: `${row.width}%` }"></b></i><strong class="num">{{ Math.round(row.value) }}<small>°C</small></strong></li></ul>
        <p v-else class="wn-none">还没有读到温度。</p>
      </template>

      <template v-else-if="win.id === 'fans'">
        <ul v-if="fans.length" class="wn-fans"><li v-for="fan in fans" :key="fan.key"><svg class="sys-fan" viewBox="0 0 24 24" aria-hidden="true" :style="{ animationDuration: fan.turn }"><path :d="FAN" /></svg><span>{{ fan.name }}</span><strong class="num">{{ fan.rpm }}<small>转/分</small></strong></li></ul>
        <p v-else class="wn-none">还没有读到风扇转速。</p>
      </template>

      <template v-else-if="win.id === 'cards'">
        <article v-for="card in cards" :key="card.key" class="wn-card"><p class="wn-title"><strong translate="no">{{ card.name }}</strong><span><span>{{ card.kind }}</span><template v-for="part in card.detail" :key="part"> · <span>{{ part }}</span></template></span></p>
          <ul v-if="card.bars.length" class="wn-rows two"><li v-for="bar in card.bars" :key="bar.key"><span class="wn-name">{{ bar.label }}</span><i class="wn-bar" aria-hidden="true"><b :style="{ width: `${bar.width}%` }"></b></i><strong class="num">{{ bar.text }}</strong></li></ul>
          <dl v-if="card.stats.length" class="wn-stats"><div v-for="stat in card.stats" :key="stat.key"><dt>{{ stat.label }}</dt><dd class="num">{{ stat.display }}</dd></div></dl>
          <p v-if="card.message" class="wn-none">{{ card.message }}</p></article>
        <p v-if="!cards.length" class="wn-none"><template v-if="data.pcie_other?.length">没有识别出扩展卡。另有 {{ data.pcie_other.length }} 个机内设备，可以在<RouterLink to="/monitor">监控页</RouterLink>里查看和指定。</template><template v-else>没有插扩展卡。</template></p>
      </template>

      <template v-else-if="win.id === 'storage'">
        <ul v-if="volumes.length" class="wn-volumes"><li v-for="row in volumes" :key="row.key"><p><span translate="no">{{ row.name }}</span><strong class="num">{{ row.text }}</strong></p><i class="wn-bar" role="img" :aria-label="`${row.name} 已用 ${Math.round(row.percent)}%`" :class="{ warm: row.percent >= 90 }"><b :style="{ width: `${row.percent}%` }"></b></i><p class="wn-sub num"><span>已用 {{ row.percent.toFixed(1) }}%</span><span>剩余 {{ formatBytes(row.free) }}</span></p></li></ul>
        <template v-if="shares.length"><h3>共享文件夹</h3><ul class="wn-rows thin"><li v-for="row in shares" :key="row.key"><span class="wn-name" translate="no">{{ row.name }}</span><i class="wn-bar" aria-hidden="true"><b :style="{ width: `${row.width}%` }"></b></i><strong v-if="row.failed" class="bad">统计失败</strong><strong v-else class="num">{{ formatBytes(row.size) }}</strong></li></ul><RouterLink v-if="moreShares" class="wn-more" to="/monitor">另有 {{ moreShares }} 个，在监控页查看</RouterLink></template>
        <p v-else-if="!volumes.length" class="wn-none">还没有读到数据卷。</p>
      </template>

      <ul v-else-if="win.id === 'network'" class="wn-net"><li v-for="row in network.rows" :key="row.key" :class="{ off: !row.up }"><span class="wn-name">{{ row.name }}<small translate="no">{{ row.detail }}</small></span><span class="wn-link">{{ row.state }}</span><span class="num">↓ {{ row.down }}</span><span class="num">↑ {{ row.upload }}</span></li></ul>

      <template v-else-if="win.id === 'processes'">
        <ul v-if="processes.length" class="wn-rows thin"><li v-for="row in processes" :key="row.key"><span class="wn-name" translate="no">{{ row.name }}</span><span class="wn-side num">{{ formatBytes(row.memory) }}</span><strong class="num">{{ row.cpu.toFixed(1) }}<small>%</small></strong></li></ul>
        <p v-else class="wn-none">第一次统计需要一分钟。</p>
      </template>

      <dl v-else-if="win.id === 'device'" class="wn-info"><div v-for="row in device" :key="row.key"><dt>{{ row.label }}</dt><dd class="num" :data-tone="row.tone">{{ row.value }}</dd></div></dl>
    </section></div></div>
  </div>
  <div v-if="homeEditing && hiddenWindows.length" class="cell-hidden"><span>没有显示的</span><button v-for="id in hiddenWindows" :key="id" type="button" class="ghost small" @click="showWindow(id)">+ {{ nameOf(id) }}</button></div>
</template>

<style>
.wins { --win-gap: 14px; --bar: 8px; position: relative; }
.cell { position: absolute; left: 0; top: 0; } .settled > .cell { transition: transform .42s cubic-bezier(.2, .8, .2, 1), width .3s ease; } :root[data-motion="off"] .settled > .cell, .dragging .settled > .cell { transition: none; } .cell.waiting { visibility: hidden; } .cell-in { container-type: inline-size; min-width: 0; }
.cell-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin-bottom: 8px; padding: 6px 8px; border-radius: min(var(--skin-radius), 16px); background: var(--skin-surface-strong); color: var(--skin-text); box-shadow: 0 0 0 1px var(--skin-border-soft); font-size: 14px; } .cell-bar strong { flex: 1 1 60px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.cell-grip { width: 40px; height: 40px; border: 0; border-radius: 12px; background: var(--skin-nav-active); color: inherit; font-size: 17px; cursor: grab; touch-action: none; } .cell-bar .segmented button { min-height: 32px; padding: 0 11px; font-size: 13px; }
.cell.lifted { z-index: 3; } .cell.lifted > .cell-in { opacity: .75; outline: 3px solid var(--skin-accent); outline-offset: 4px; border-radius: 26px; } .cell.lifted .cell-grip { cursor: grabbing; } .wins.editing .cell-in > :not(.cell-bar) { pointer-events: none; }
.cell-figures { flex: 1 1 100%; display: flex; flex-wrap: wrap; gap: 6px; } .cell-figures button { min-height: 32px; padding: 0 12px; border: 0; border-radius: 16px; background: var(--skin-nav-active); color: var(--skin-muted); font: inherit; font-size: 13px; text-decoration: line-through; cursor: pointer; } .cell-figures button[aria-pressed="true"] { background: var(--skin-accent); color: var(--on-accent); text-decoration: none; }
.cell-hidden { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 4px 0 20px; font-size: 14px; color: var(--skin-muted); }
@media (pointer: coarse) { .cell-grip { width: 44px; height: 44px; } .cell-bar .segmented button, .cell-figures button { min-height: 40px; } }
.win { min-width: 0; padding: 18px 20px 20px; border-radius: 26px; background: var(--skin-surface); font-size: 15px; }
.win > header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 12px; } .win h2 { min-width: 0; overflow-wrap: anywhere; font-size: 15px; font-weight: 600; } .win > header span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--win-muted, var(--skin-muted)); font-size: 13px; }
.win h3 { margin: 18px 0 8px; font-size: 13px; font-weight: 500; color: var(--win-muted, var(--skin-muted)); }
.win small { margin-left: 3px; font-size: 12px; font-weight: 400; color: var(--win-muted, var(--skin-muted)); }
.win ul { margin: 0; padding: 0; list-style: none; }
.wn-rows { display: grid; gap: 11px; } .wn-rows li { display: grid; grid-template-columns: 112px minmax(0, 1fr) auto; align-items: center; gap: 12px; min-height: 22px; } .wn-rows.two li { grid-template-columns: var(--two, 40px) minmax(0, 1fr) auto; } .wn-rows.thin li { grid-template-columns: minmax(80px, 38%) minmax(0, 1fr) auto; } .wn-rows.thin { gap: 7px; font-size: 14px; }
.wn-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .wn-name small { display: block; margin: 0; overflow: hidden; text-overflow: ellipsis; line-height: 1.35; }
/* a lamp beside the disk's name */ .wn-name .sys-lamp { display: inline-block; margin-right: 7px; } .wn-rows strong { min-width: 44px; text-align: right; font-weight: 600; white-space: nowrap; } .wn-rows strong.bad { color: var(--bad); } .wn-more { display: inline-flex; align-items: center; min-height: 32px; margin-top: 4px; font-size: 13px; color: inherit; text-decoration: underline; text-underline-offset: 3px; } .wn-side { text-align: right; color: var(--win-muted, var(--skin-muted)); }
.wn-bar { display: block; height: var(--bar); border-radius: calc(var(--bar) / 2); background: var(--win-track, var(--track)); overflow: hidden; } .wn-bar b { display: block; height: 100%; min-width: var(--bar); border-radius: inherit; background: var(--win-line, var(--line)); transition: width 1.6s ease; } .wn-bar.warm b { background: var(--bad); }
.wn-fans { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(150px, 100%), 1fr)); gap: 12px 16px; } .wn-fans li { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 0 11px; align-items: center; } .wn-fans svg { grid-row: span 2; width: 34px; height: 34px; fill: var(--win-line, var(--line)); } .wn-fans span { font-size: 13px; line-height: 1.35; color: var(--win-muted, var(--skin-muted)); } .wn-fans strong { font-size: 18px; line-height: 1.25; font-weight: 600; }
.wn-card + .wn-card { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--win-rule, var(--skin-border-soft)); } .wn-title { margin-bottom: 10px; line-height: 1.4; } .wn-title strong { display: block; font-weight: 600; } .wn-title span { font-size: 13px; color: var(--win-muted, var(--skin-muted)); }
.wn-stats { display: grid; grid-template-columns: repeat(auto-fill, minmax(76px, 1fr)); gap: 10px 8px; margin-top: 14px; } .wn-stats dt { font-size: 12px; color: var(--win-muted, var(--skin-muted)); } .wn-stats dd { font-size: 14px; font-weight: 600; white-space: nowrap; }
.wn-volumes { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; } .wn-volumes p { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 12px; } .wn-volumes strong { font-weight: 600; white-space: nowrap; } .wn-volumes .wn-bar { --bar: 12px; margin: 7px 0 5px; } .wn-sub { font-size: 13px; color: var(--win-muted, var(--skin-muted)); }
.wn-net { display: grid; gap: 10px; } .wn-net li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0 12px; } .wn-net li > span { font-size: 13px; } .wn-net .wn-name { grid-row: span 2; font-size: 15px; } .wn-net li > .num { grid-column: 2; display: none; } .wn-net li:not(.off) { grid-template-columns: minmax(0, 1fr) auto auto; } .wn-net li:not(.off) .wn-link { grid-column: 2 / -1; text-align: right; } .wn-net li:not(.off) > .num { display: block; grid-column: auto; } .wn-link { color: var(--win-muted, var(--skin-muted)); } .wn-net .off { opacity: .6; } .wn-net .off .wn-name { grid-area: 1 / 1 / span 2 / auto; } .wn-net .off .wn-link { grid-area: 1 / 2; }
.wn-info { display: grid; gap: 8px; font-size: 14px; } .wn-info div { display: flex; justify-content: space-between; gap: 16px; } .wn-info dt { flex: none; color: var(--win-muted, var(--skin-muted)); } .wn-info dd { text-align: right; } .wn-info dd[data-tone="bad"] { color: var(--bad); }
.wn-none { font-size: 14px; color: var(--win-muted, var(--skin-muted)); } .wn-none a { margin: 0 3px; }

:root:lang(en) .wins { --two: 88px; }
:root[data-design="glass"] .win { box-shadow: var(--skin-shadow); }
:root[data-design="blocks"] .wins { --win-gap: 12px; --bar: 14px; } :root[data-design="blocks"] .win { --win-muted: color-mix(in srgb, var(--skin-text) 78%, transparent); --win-line: var(--d2); --win-track: color-mix(in srgb, var(--d2) 24%, transparent); --win-rule: color-mix(in srgb, var(--d2) 26%, transparent); padding: 22px 24px 24px; border-radius: 40px; background: var(--t2); font-weight: 500; } :root[data-design="blocks"] .win h2, :root[data-design="blocks"] .win strong { font-weight: 700; } :root[data-design="blocks"] .win h2 { font-size: 17px; }
:root[data-design="blocks"] [data-tint="1"] .win { --win-line: var(--d3); --win-track: color-mix(in srgb, var(--d3) 24%, transparent); background: var(--t3); border-radius: 40px 14px 40px 40px; } :root[data-design="blocks"] [data-tint="2"] .win { --win-line: var(--d5); --win-track: color-mix(in srgb, var(--d5) 24%, transparent); background: var(--t5); } :root[data-design="blocks"] [data-tint="3"] .win { --win-line: var(--d1); --win-track: color-mix(in srgb, var(--d1) 24%, transparent); background: var(--t1); border-radius: 40px 40px 14px 40px; } :root[data-design="blocks"] [data-tint="4"] .win { --win-line: var(--d7); --win-track: color-mix(in srgb, var(--d7) 24%, transparent); background: var(--t7); }
:root[data-design="type"] .wins { --win-gap: 18px; --bar: 14px; } :root[data-design="type"] .win { padding: 20px 24px 24px; border-radius: 30px; } :root[data-design="type"] .win h2 { font-size: 20px; font-weight: 700; } :root[data-design="type"] .win strong { font-weight: 700; }
:root[data-design="dots"] .wins { --win-gap: 12px; --bar: 8px; } :root[data-design="dots"] .win { padding: 20px 24px 22px; border-radius: 28px; } :root[data-design="dots"] .win h2, :root[data-design="dots"] .win strong { font-weight: 500; } :root[data-design="dots"] .wn-bar, :root[data-design="dots"] .wn-volumes .wn-bar { --bar: 8px; border-radius: 0; background: radial-gradient(circle, var(--dot-off) 0 3px, transparent 3.4px) 0 0 / 10px 8px; } :root[data-design="dots"] .wn-bar b { border-radius: 0; background: radial-gradient(circle, var(--skin-text) 0 3px, transparent 3.4px) 0 0 / 10px 8px; } :root[data-design="dots"] .wn-bar.warm b { background: radial-gradient(circle, var(--bad) 0 3px, transparent 3.4px) 0 0 / 10px 8px; } :root[data-design="dots"] .wn-fans svg { fill: var(--skin-text); }
:root[data-design="grid"] .wins { --win-gap: 16px; --bar: 10px; } :root[data-design="grid"] .win { padding: 0; border: 1px solid var(--skin-border); border-top: 2px solid var(--skin-text); border-radius: 0; font-size: 14px; } :root[data-design="grid"] .win > header { margin: 0; padding: 10px 12px; border-bottom: 1px solid var(--skin-border); } :root[data-design="grid"] .win h2 { font-size: 14px; } :root[data-design="grid"] .win > :not(header) { padding: 12px; } :root[data-design="grid"] .win h3 { margin: 0; padding: 10px 12px 0 !important; border-top: 1px solid var(--skin-border); } :root[data-design="grid"] .win strong { font-weight: 500; } :root[data-design="grid"] .wn-bar, :root[data-design="grid"] .wn-bar b { border-radius: 0; } :root[data-design="grid"] .wn-bar b { background: repeating-linear-gradient(115deg, rgba(255, 255, 255, .34) 0 6px, transparent 6px 16px) var(--line); } :root[data-design="grid"] .wn-bar.warm b { background: var(--bad); } :root[data-design="grid"] .wn-card + .wn-card { margin: 0; border-color: var(--skin-border); }
:root[data-design="keys"] .wins { --win-gap: 16px; --bar: 6px; } :root[data-design="keys"] .win { --win-muted: #c6caca; --win-line: #ff8a3c; --win-track: #191c1d; --win-rule: #565c5d; --bad: #ff6a5c; border-radius: 14px; background: var(--panel); color: #f0f1f1; box-shadow: 0 10px 26px rgba(0, 0, 0, .22); } :root[data-design="keys"] .win h2, :root[data-design="keys"] .win strong { font-weight: 500; } :root[data-design="keys"] .wn-bar { border-radius: 3px; box-shadow: inset 0 1px 2px rgba(0, 0, 0, .6); } :root[data-design="keys"] .wn-volumes .wn-bar { --bar: 9px; }
@container (max-width: 236px) { .cell-bar strong { flex-basis: calc(100% - 60px); } .win { padding: 14px 14px 16px !important; } .wn-rows li, .wn-rows.thin li { grid-template-columns: minmax(0, 1fr) auto !important; gap: 4px 8px !important; } .wn-rows .wn-bar { grid-column: 1 / -1; order: 3; } .wn-info div { display: block; } .wn-info dd { text-align: left; } }
@container (max-width: 330px) { .wn-rows.two li { grid-template-columns: minmax(0, 1fr) auto; } .wn-rows.two .wn-bar { grid-column: 1 / -1; order: 3; } .wn-rows li { grid-template-columns: 76px minmax(0, 1fr) auto; gap: 8px; } }
</style>
