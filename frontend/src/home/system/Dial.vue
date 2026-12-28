<script setup>
import { computed } from 'vue'

const props = defineProps({ label: { type: String, required: true }, unit: { type: String, default: '' }, value: { type: Number, default: null }, text: { type: String, default: '—' } })
// 0 to 100 over a 100 degree arc, the last fifth in orange.
const TICKS = Array.from({ length: 21 }, (_, index) => {
  const angle = ((-140 + index * 5) * Math.PI) / 180
  const long = index % 4 === 0
  const inner = long ? 74 : 81
  const at = (r) => `${(100 + Math.cos(angle) * r).toFixed(1)} ${(112 + Math.sin(angle) * r).toFixed(1)}`
  return { d: `M${at(inner)}L${at(88)}`, hot: index >= 16, long }
})
const angle = computed(() => `${-50 + Math.max(0, Math.min(100, props.value ?? 0))}deg`)
</script>

<template>
  <div class="dial">
    <svg viewBox="0 14 200 102" aria-hidden="true">
      <path v-for="(tick, index) in TICKS" :key="index" :d="tick.d" :stroke="tick.hot ? '#ff8a3c' : '#d9dddd'" :stroke-width="tick.long ? 2.4 : 1.2" />
      <g class="dial-needle" :style="{ transform: `rotate(${angle})` }"><g class="dial-shake"><path d="M100 112L100 30" stroke="#ff8a3c" stroke-width="2.6" stroke-linecap="round" /></g></g>
      <circle cx="100" cy="112" r="9" fill="#0f1112" />
    </svg>
    <p><span>{{ label }}</span><strong class="num">{{ text }} <small>{{ unit }}</small></strong></p>
  </div>
</template>

<style>
.dial { min-width: 0; padding: 12px 10px 10px; border-radius: 8px; background: #2b2f30; box-shadow: inset 0 2px 6px rgba(0, 0, 0, .45); }
.dial svg { width: 100%; }
.dial p span { min-width: 0; overflow-wrap: anywhere; } .dial p { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; padding: 8px 6px 0; } .dial p span { font-size: 14px; color: #c6caca; } .dial strong { white-space: nowrap; font-size: 21px; font-weight: 500; }
.dial-needle { transform-origin: 100px 112px; transition: transform 1.5s cubic-bezier(.25, 1.9, .45, 1); }
.dial-shake { transform-origin: 100px 112px; animation: dial-shake 1.7s ease-in-out infinite; }
@keyframes dial-shake { 25% { transform: rotate(1.4deg); } 60% { transform: rotate(-1.1deg); } 80% { transform: rotate(.6deg); } }
</style>
