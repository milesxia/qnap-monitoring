<script setup>
// A live curve that slides left, one step per measurement. The slide is a
// compositor animation on the whole drawing, so it costs next to nothing.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { motion } from '../lib/appearance.js'
import { INTERVAL_MS, POINTS } from '../lib/metrics.js'
import { niceMax, smoothPath, windowOf } from '../lib/chart.js'

const props = defineProps({
  values: { type: Array, required: true },
  max: { type: Number, default: 0 }, // 0: follow the data
  floor: { type: Number, default: 1 },
  height: { type: Number, default: 60 },
  stroke: { type: String, default: 'var(--line)' },
  width: { type: Number, default: 2 },
  fill: { type: String, default: '' },
  points: { type: Number, default: POINTS },
  interval: { type: Number, default: INTERVAL_MS },
  tick: { type: Number, default: 0 }, // changes with every measurement, even an identical one
})
const STEP = 10
const HEIGHT = 100
const svg = ref(null)
let animation = null

const shown = computed(() => windowOf(props.values, props.points))
const top = computed(() => props.max || niceMax(shown.value, props.floor))
// The last point waits just outside the right edge and slides in.
const span = computed(() => (props.points - 2) * STEP)
const total = computed(() => (props.points - 1) * STEP)
const line = computed(() => smoothPath(shown.value.map((value, index) => [index * STEP, value === null ? null : HEIGHT - 2 - (Math.max(0, Math.min(value, top.value)) / top.value) * (HEIGHT - 6)])))
const area = computed(() => line.value.split('M').filter(Boolean).map((part) => {
  const numbers = part.match(/-?[\d.]+/g) || []
  return `M${part}L${numbers[numbers.length - 2]} ${HEIGHT}L${numbers[0]} ${HEIGHT}Z`
}).join(''))

function slide() {
  animation?.cancel()
  animation = null
  if (!svg.value || motion.value === 'off' || !svg.value.animate) return
  animation = svg.value.animate([{ transform: 'translateX(0)' }, { transform: `translateX(${(-STEP / total.value) * 100}%)` }], { duration: props.interval, easing: 'linear', fill: 'forwards' })
}
watch([() => props.tick, () => props.values[props.values.length - 1], motion], () => nextTick(slide))
onMounted(slide)
onBeforeUnmount(() => animation?.cancel())
defineExpose({ top })
</script>

<template>
  <div class="flowchart" :style="{ height: `${height}px` }" aria-hidden="true">
    <svg ref="svg" :viewBox="`0 0 ${total} ${HEIGHT}`" preserveAspectRatio="none" :style="{ width: `${(total / span) * 100}%` }">
      <path v-if="fill" :d="area" :fill="fill" />
      <path :d="line" fill="none" :stroke="stroke" :stroke-width="width" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke" />
    </svg>
  </div>
</template>

<style>
.flowchart { overflow: hidden; }
.flowchart svg { height: 100%; max-width: none; will-change: transform; }
</style>
