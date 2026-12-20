<script setup>
// A small line chart drawn as SVG: no chart library needed for node history.
import { computed, ref } from 'vue'
import { uiLocale } from '../../i18n/index.js'

const props = defineProps({
  title: { type: String, required: true },
  times: { type: Array, required: true },
  series: { type: Array, required: true },
  max: { type: Number, default: null },
  format: { type: Function, default: (value) => String(value) },
})

const WIDTH = 320
const HEIGHT = 96
const hover = ref(null)

const top = computed(() => {
  if (props.max) return props.max
  const values = props.series.flatMap((line) => line.values).filter((value) => typeof value === 'number')
  const peak = Math.max(0, ...values)
  return peak > 0 ? peak * 1.15 : 1
})

function pathFor(values) {
  const count = values.length
  if (count < 2) return ''
  let path = ''
  let drawing = false
  values.forEach((value, index) => {
    if (typeof value !== 'number') {
      drawing = false
      return
    }
    const x = (index / (count - 1)) * WIDTH
    const y = HEIGHT - Math.min(1, Math.max(0, value / top.value)) * HEIGHT
    path += `${drawing ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)} `
    drawing = true
  })
  return path.trim()
}

const lines = computed(() => props.series.map((line) => ({ ...line, d: pathFor(line.values) })))
const hasData = computed(() => props.series.some((line) => line.values.some((value) => typeof value === 'number')))

function clock(seconds) {
  return seconds ? new Date(seconds * 1000).toLocaleTimeString(uiLocale(), { hour: '2-digit', minute: '2-digit', hour12: false }) : ''
}

function onMove(event) {
  const box = event.currentTarget.getBoundingClientRect()
  const count = props.times.length
  if (!count || !box.width) return
  const index = Math.round(((event.clientX - box.left) / box.width) * (count - 1))
  hover.value = Math.max(0, Math.min(count - 1, index))
}

const hoverText = computed(() => {
  if (hover.value === null) return ''
  const parts = props.series.map((line) => {
    const value = line.values[hover.value]
    return `${line.name} ${typeof value === 'number' ? props.format(value) : '—'}`
  })
  return `${clock(props.times[hover.value])} · ${parts.join(' · ')}`
})
</script>

<template>
  <figure class="mini-chart">
    <figcaption>
      <strong>{{ title }}</strong>
      <span class="mini-legend">
        <span v-for="line in series" :key="line.name"><i :style="{ background: line.color }"></i>{{ line.name }}</span>
      </span>
    </figcaption>
    <div class="mini-plot" @mousemove="onMove" @mouseleave="hover = null">
      <svg :viewBox="`0 0 ${WIDTH} ${HEIGHT}`" preserveAspectRatio="none" role="img" :aria-label="title">
        <line x1="0" :y1="HEIGHT / 2" :x2="WIDTH" :y2="HEIGHT / 2" class="mini-grid" />
        <path v-for="line in lines" :key="line.name" :d="line.d" :stroke="line.color" class="mini-line" vector-effect="non-scaling-stroke" />
        <line v-if="hover !== null && times.length > 1" :x1="(hover / (times.length - 1)) * WIDTH" y1="0" :x2="(hover / (times.length - 1)) * WIDTH" :y2="HEIGHT" class="mini-cursor" vector-effect="non-scaling-stroke" />
      </svg>
      <span class="mini-axis top" translate="no">{{ format(top) }}</span>
      <p v-if="!hasData" class="mini-empty">还没有数据</p>
    </div>
    <div class="mini-foot" translate="no">
      <span>{{ clock(times[0]) }}</span>
      <span v-if="hoverText" class="mini-hover">{{ hoverText }}</span>
      <span>{{ clock(times[times.length - 1]) }}</span>
    </div>
  </figure>
</template>

<style>
.mini-chart { display: grid; gap: 6px; min-width: 0; margin: 0; }
.mini-chart figcaption { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 4px 12px; font-size: 13px; }
.mini-legend { display: inline-flex; flex-wrap: wrap; gap: 10px; color: var(--skin-muted, #94a3b8); font-size: 12px; }
.mini-legend i { display: inline-block; width: 10px; height: 3px; margin-right: 4px; vertical-align: middle; border-radius: 2px; }
.mini-plot { position: relative; height: 96px; border: 1px solid var(--skin-border-soft, rgba(148, 163, 184, .25)); border-radius: 8px; overflow: hidden; }
.mini-plot svg { display: block; width: 100%; height: 100%; }
.mini-grid { stroke: rgba(148, 163, 184, .18); stroke-dasharray: 3 3; }
.mini-line { fill: none; stroke-width: 1.8; stroke-linejoin: round; stroke-linecap: round; }
.mini-cursor { stroke: rgba(148, 163, 184, .6); stroke-width: 1; }
.mini-axis { position: absolute; top: 4px; right: 6px; color: var(--skin-muted, #94a3b8); font-size: 11px; }
.mini-empty { position: absolute; inset: 0; display: grid; place-items: center; margin: 0; color: var(--skin-muted, #94a3b8); font-size: 12px; }
.mini-foot { display: flex; justify-content: space-between; gap: 8px; color: var(--skin-muted, #94a3b8); font-size: 11px; font-variant-numeric: tabular-nums; }
.mini-hover { overflow: hidden; color: var(--skin-text, inherit); text-overflow: ellipsis; white-space: nowrap; }
</style>
