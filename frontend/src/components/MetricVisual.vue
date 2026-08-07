<script setup>
import { computed } from 'vue'

const props = defineProps({
  mode: { type: String, default: 'number' },
  label: { type: String, default: '' },
  value: { type: [Number, String], default: null },
  display: { type: String, default: '' },
  secondary: { type: String, default: '' },
  max: { type: Number, default: 100 },
})

const percentage = computed(() => {
  const value = Number(props.value)
  const max = Number(props.max)
  if (!Number.isFinite(value) || !Number.isFinite(max) || max <= 0) return 0
  return Math.max(0, Math.min(100, (value / max) * 100))
})

// ALPHA10_GAUGE_ALIGNMENT: line starts at the arc center and maps 0/50/100 to left/top/right.
const gaugeNeedle = computed(() => ({ transform: `rotate(${180 + percentage.value * 1.8}deg)` }))
const visualStyle = computed(() => ({
  '--metric-pct': percentage.value,
  '--metric-progress': `${percentage.value * 3.6}deg`,
  '--metric-width': `${percentage.value}%`,
  '--metric-half-progress': `${percentage.value * 1.8}deg`,
}))
const ledSegments = Array.from({ length: 10 }, (_, index) => index)
</script>

<template>
  <div class="metric-visual" :class="`metric-visual--${mode}`" :style="visualStyle">
    <div class="metric-visual__label">{{ label }}</div>

    <div v-if="mode === 'ring'" class="metric-ring">
      <div class="metric-ring__inner"><strong>{{ display }}</strong></div>
    </div>

    <div v-else-if="mode === 'gauge'" class="metric-gauge">
      <div class="metric-gauge__arc"></div>
      <div class="metric-gauge__needle" :style="gaugeNeedle"></div>
      <strong>{{ display }}</strong>
    </div>

    <div v-else-if="mode === 'bar'" class="metric-bar">
      <strong>{{ display }}</strong>
      <div class="metric-bar__track"><i></i></div>
    </div>

    <div v-else-if="mode === 'led'" class="metric-led">
      <strong>{{ display }}</strong>
      <div class="metric-led__segments">
        <i v-for="segment in ledSegments" :key="segment" :class="{ active: segment < Math.ceil(percentage / 10) }"></i>
      </div>
    </div>

    <div v-else-if="mode === 'lcd'" class="metric-lcd"><strong>{{ display }}</strong></div>

    <div v-else class="metric-number"><strong>{{ display }}</strong></div>

    <small v-if="secondary" class="metric-visual__secondary">{{ secondary }}</small>
  </div>
</template>
