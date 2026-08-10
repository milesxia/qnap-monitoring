<script setup>
import { computed } from 'vue'

const props = defineProps({
  mode: { type: String, default: '' },
  variant: { type: String, default: '' },
  kind: { type: String, default: 'metric' },
  label: { type: String, default: '' },
  value: { type: [Number, String], default: null },
  display: { type: String, default: '' },
  max: { type: Number, default: 100 },
  direction: { type: String, default: 'down' },
})

const numericValue = computed(() => {
  const value = Number(props.value)
  return Number.isFinite(value) ? value : null
})

const percentage = computed(() => {
  if (numericValue.value == null) return 0
  const max = Number(props.max)
  if (!Number.isFinite(max) || max <= 0) return 0
  return Math.max(0, Math.min(100, (numericValue.value / max) * 100))
})

const visualMode = computed(() => {
  const supported = ['number', 'ring', 'gauge', 'bar', 'led', 'lcd']
  if (props.mode && supported.includes(props.mode)) return props.mode
  if (props.variant && supported.includes(props.variant)) return props.variant
  if (!props.mode && ['temperature', 'fan', 'network'].includes(props.variant)) return props.variant
  return 'number'
})

const active = computed(() => numericValue.value != null && numericValue.value > 0)

const displayParts = computed(() => {
  const text = String(props.display ?? '').trim() || '—'
  const match = text.match(/^([+-]?(?:\d[\d,]*)(?:\.\d+)?)(?:\s*)(.*)$/)
  if (!match) return { main: text, unit: '', length: text.length }
  return { main: match[1], unit: match[2] || '', length: text.length }
})

const valueSizeClass = computed(() => {
  const length = displayParts.value.length
  if (length <= 5) return 'metric-value--short'
  if (length <= 9) return 'metric-value--medium'
  if (length <= 13) return 'metric-value--long'
  return 'metric-value--xlong'
})

const visualStyle = computed(() => ({
  '--mobile-progress': `${percentage.value * 3.6}deg`,
  '--mobile-fill': `${percentage.value}%`,
  '--mobile-gauge-angle': `${180 + percentage.value * 1.8}deg`,
}))

const kindLabel = computed(() => ({
  cpu: 'CPU', memory: 'MEM', temperature: 'TEMP', fan: 'FAN', storage: 'DISK', network: props.direction === 'up' ? 'UP' : 'DOWN',
})[props.kind] || 'LIVE')
</script>

<template>
  <div
    class="mobile-performance-visual"
    :class="[`mobile-performance-visual--${visualMode}`, `mobile-performance-visual--kind-${kind}`, { active }]"
    :style="visualStyle"
    :aria-label="`${label} ${display}`"
  >
    <div class="mobile-performance-visual__head">
      <span>{{ label }}</span>
      <strong class="mobile-performance-visual__value" :class="valueSizeClass">
        <span class="mobile-performance-visual__value-main">{{ displayParts.main }}</span>
        <small v-if="displayParts.unit" class="mobile-performance-visual__value-unit">{{ displayParts.unit }}</small>
      </strong>
    </div>

    <div v-if="visualMode === 'ring'" class="mobile-ring" aria-hidden="true">
      <div class="mobile-ring__inner"><i></i></div>
    </div>

    <div v-else-if="visualMode === 'gauge'" class="mobile-gauge" aria-hidden="true">
      <div class="mobile-gauge__arc"></div>
      <i class="mobile-gauge__needle"></i>
      <b></b>
    </div>

    <div v-else-if="visualMode === 'bar'" class="mobile-bar" aria-hidden="true">
      <span>{{ kindLabel }}</span><div><i></i></div>
    </div>

    <div v-else-if="visualMode === 'led'" class="mobile-led" aria-hidden="true">
      <i v-for="n in 6" :key="n" :class="{ on: percentage >= n * (100/6) }"></i>
    </div>

    <div v-else-if="visualMode === 'lcd'" class="mobile-lcd" aria-hidden="true">
      <span>{{ kindLabel }}</span><i></i><i></i><i></i>
    </div>

    <div v-else-if="visualMode === 'number'" class="mobile-number-glyph" aria-hidden="true"><span>{{ kindLabel }}</span></div>

    <div v-else-if="visualMode === 'temperature'" class="mobile-temperature" aria-hidden="true">
      <div class="mobile-temperature__tube"><i></i></div><div class="mobile-temperature__bulb"></div>
    </div>

    <div v-else-if="visualMode === 'fan'" class="mobile-fan" aria-hidden="true">
      <span class="mobile-fan__rotor">+</span><i></i><i></i><i></i>
    </div>

    <div v-else-if="visualMode === 'network'" class="mobile-network" :class="`mobile-network--${direction}`" aria-hidden="true">
      <b>{{ direction === 'up' ? 'UP' : 'DOWN' }}</b><div class="mobile-network__flow"><i></i><i></i><i></i></div>
    </div>

    <div v-else class="mobile-number-glyph" aria-hidden="true"><span>{{ kindLabel }}</span></div>
  </div>
</template>

<style scoped>
.mobile-performance-visual {
  container-type: inline-size;
  min-width: 0;
  min-height: 132px;
  padding: 14px;
  border: 1px solid var(--skin-border-soft);
  border-radius: 15px;
  background: color-mix(in srgb, var(--skin-input) 78%, transparent);
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(54px, .75fr);
  align-items: center;
  gap: 10px;
  overflow: visible;
}
.mobile-performance-visual__head { min-width: 0; display: grid; gap: 8px; align-content: center; }
.mobile-performance-visual__head > span { color: var(--skin-muted-2); font-size: 13px; font-weight: 850; letter-spacing: .05em; }
.mobile-performance-visual__value {
  min-width: 0;
  max-width: 100%;
  color: var(--skin-text);
  font-variant-numeric: tabular-nums;
  line-height: 1;
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  column-gap: .18em;
  row-gap: 2px;
  overflow: visible;
  white-space: normal;
  text-overflow: clip;
}
.mobile-performance-visual__value-main { min-width: 0; overflow-wrap: normal; word-break: normal; }
.mobile-performance-visual__value-unit { color: var(--skin-muted); font-size: .48em; font-weight: 850; line-height: 1.15; white-space: nowrap; }
.metric-value--short { font-size: clamp(26px, 7.6vw, 34px); }
.metric-value--medium { font-size: clamp(24px, 6.8vw, 31px); }
.metric-value--long { font-size: clamp(21px, 6vw, 28px); }
.metric-value--xlong { font-size: clamp(18px, 5.2vw, 24px); }
.mobile-ring { width: min(72px, 22cqi); aspect-ratio: 1; padding: 7px; justify-self: end; border-radius: 50%; background: conic-gradient(var(--skin-accent) var(--mobile-progress), var(--skin-border-soft) 0); }
.mobile-ring__inner { position: relative; width: 100%; height: 100%; border-radius: 50%; background: var(--skin-surface-strong); }
.mobile-ring__inner i { position: absolute; inset: 8px; border-radius: 50%; border: 1px solid color-mix(in srgb, var(--skin-accent) 24%, transparent); }
.mobile-performance-visual.active .mobile-ring__inner i { animation: mobile-pulse 1.8s ease-in-out infinite; }
.mobile-gauge { width: min(78px, 24cqi); height: 48px; justify-self: end; position: relative; overflow: hidden; }
.mobile-gauge__arc { position: absolute; inset: 4px 0 auto; height: 68px; border-radius: 50% 50% 0 0; border: 8px solid var(--skin-border-soft); border-bottom: 0; box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--skin-accent) 10%, transparent); }
.mobile-gauge__needle { position: absolute; left: 50%; bottom: 6px; width: 31px; height: 3px; border-radius: 999px; background: var(--skin-accent); transform-origin: 0 50%; transform: rotate(var(--mobile-gauge-angle)); transition: transform .28s ease; }
.mobile-gauge > b { position: absolute; left: calc(50% - 4px); bottom: 2px; width: 8px; height: 8px; border-radius: 50%; background: var(--skin-accent); }
.mobile-bar { min-width: 62px; justify-self: stretch; display: grid; gap: 7px; }
.mobile-bar > span, .mobile-lcd > span { color: var(--skin-muted-2); font-size: 10px; font-weight: 850; }
.mobile-bar > div { height: 12px; border-radius: 999px; overflow: hidden; background: var(--skin-border-soft); }
.mobile-bar > div > i { display: block; width: var(--mobile-fill); height: 100%; border-radius: inherit; background: var(--skin-accent); transition: width .3s ease; }
.mobile-led { justify-self: end; display: grid; grid-template-columns: repeat(3, 12px); gap: 7px; }
.mobile-led i { width: 12px; height: 12px; border-radius: 4px; background: var(--skin-border); box-shadow: inset 0 0 0 1px var(--skin-border-soft); }
.mobile-led i.on { background: var(--skin-accent); box-shadow: 0 0 10px color-mix(in srgb, var(--skin-accent) 35%, transparent); }
.mobile-lcd { min-width: 68px; min-height: 54px; justify-self: end; padding: 9px; border: 1px solid var(--skin-border); border-radius: 10px; background: color-mix(in srgb, var(--skin-accent) 8%, var(--skin-surface-strong)); display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px; align-items: end; }
.mobile-lcd > span { grid-column: 1 / -1; color: var(--skin-accent); }
.mobile-lcd i { height: 17px; border-radius: 3px; background: var(--skin-accent); opacity: .35; }
.mobile-lcd i:nth-of-type(2) { height: 27px; opacity: .65; }
.mobile-lcd i:nth-of-type(3) { height: 36px; opacity: 1; }
.mobile-number-glyph { width: min(62px, 20cqi); aspect-ratio: 1; justify-self: end; display: grid; place-items: center; border: 1px solid var(--skin-border-soft); border-radius: 16px; color: var(--skin-accent); background: color-mix(in srgb, var(--skin-accent) 7%, var(--skin-surface-strong)); }
.mobile-number-glyph span { font-size: 10px; font-weight: 900; letter-spacing: .04em; }
.mobile-temperature { position: relative; width: 42px; height: 78px; justify-self: end; margin-right: 8px; }
.mobile-temperature__tube { position: absolute; left: 14px; top: 2px; width: 13px; height: 61px; overflow: hidden; border: 2px solid var(--skin-border); border-radius: 999px 999px 4px 4px; background: var(--skin-surface-strong); }
.mobile-temperature__tube i { position: absolute; left: 2px; right: 2px; bottom: 2px; height: var(--mobile-fill); max-height: calc(100% - 4px); border-radius: inherit; background: var(--skin-accent); transition: height .3s ease; }
.mobile-temperature__bulb { position: absolute; left: 8px; bottom: 0; width: 24px; height: 24px; border: 3px solid var(--skin-border); border-radius: 50%; background: var(--skin-accent); }
.mobile-performance-visual.active .mobile-temperature__bulb { animation: mobile-pulse 1.5s ease-in-out infinite; }
.mobile-fan { position: relative; width: 72px; height: 72px; justify-self: end; display: grid; place-items: center; border: 1px solid var(--skin-border-soft); border-radius: 50%; }
.mobile-fan__rotor { color: var(--skin-accent); font-size: 46px; font-weight: 300; line-height: 1; transform-origin: center; }
.mobile-performance-visual.active .mobile-fan__rotor { animation: mobile-fan-spin 1s linear infinite; }
.mobile-fan i { position: absolute; width: 4px; height: 4px; border-radius: 50%; background: var(--skin-muted-2); }
.mobile-fan i:nth-of-type(1) { top: 7px; }.mobile-fan i:nth-of-type(2) { left: 7px; bottom: 15px; }.mobile-fan i:nth-of-type(3) { right: 7px; bottom: 15px; }
.mobile-network { width: 76px; min-height: 66px; justify-self: end; display: grid; place-items: center; gap: 5px; padding: 8px; border: 1px solid var(--skin-border-soft); border-radius: 13px; background: color-mix(in srgb, var(--skin-accent) 5%, var(--skin-surface-strong)); }
.mobile-network > b { color: var(--skin-accent); font-size: 10px; letter-spacing: .08em; }
.mobile-network__flow { height: 30px; display: flex; align-items: center; gap: 5px; }
.mobile-network__flow i { display: block; width: 5px; height: 18px; border-radius: 999px; background: var(--skin-accent); opacity: .28; }
.mobile-performance-visual.active .mobile-network__flow i { animation: mobile-network-flow 1.1s ease-in-out infinite; }
.mobile-performance-visual.active .mobile-network__flow i:nth-child(2) { animation-delay: .16s; }.mobile-performance-visual.active .mobile-network__flow i:nth-child(3) { animation-delay: .32s; }
.mobile-network--up .mobile-network__flow { transform: rotate(180deg); }
@container (max-width: 190px) {
  .mobile-performance-visual { min-height: 126px; padding: 12px; grid-template-columns: minmax(0, 1fr) minmax(46px, 58px); gap: 6px; }
  .metric-value--short { font-size: clamp(25px, 15cqi, 31px); }
  .metric-value--medium { font-size: clamp(22px, 13cqi, 28px); }
  .metric-value--long { font-size: clamp(19px, 11.5cqi, 25px); }
  .metric-value--xlong { font-size: clamp(17px, 10cqi, 22px); }
  .mobile-ring, .mobile-fan, .mobile-number-glyph { width: 54px; height: 54px; }
  .mobile-network { width: 56px; min-height: 56px; padding: 5px; }
  .mobile-temperature { transform: scale(.82); transform-origin: right center; margin-right: 0; }
  .mobile-gauge { width: 58px; }
}
@keyframes mobile-pulse { 50% { transform: scale(.82); opacity: .45; } }
@keyframes mobile-fan-spin { to { transform: rotate(360deg); } }
@keyframes mobile-network-flow { 0%,100% { transform: translateY(5px) scaleY(.7); opacity: .25; } 50% { transform: translateY(-5px) scaleY(1.15); opacity: 1; } }
@media (prefers-reduced-motion: reduce) {
  .mobile-performance-visual *, .mobile-performance-visual *::before, .mobile-performance-visual *::after { animation: none !important; transition: none !important; }
}
</style>
