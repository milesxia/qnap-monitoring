<script setup>
import { computed } from 'vue'

const props = defineProps({
  variant: { type: String, default: 'ring' },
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

const active = computed(() => numericValue.value != null && numericValue.value > 0)
const visualStyle = computed(() => ({
  '--mobile-progress': `${percentage.value * 3.6}deg`,
  '--mobile-fill': `${percentage.value}%`,
}))
</script>

<template>
  <div class="mobile-performance-visual" :class="[`mobile-performance-visual--${variant}`, { active }]" :style="visualStyle">
    <div class="mobile-performance-visual__head">
      <span>{{ label }}</span>
      <strong>{{ display }}</strong>
    </div>

    <div v-if="variant === 'temperature'" class="mobile-temperature" aria-hidden="true">
      <div class="mobile-temperature__tube"><i></i></div>
      <div class="mobile-temperature__bulb"></div>
    </div>

    <div v-else-if="variant === 'fan'" class="mobile-fan" aria-hidden="true">
      <span class="mobile-fan__rotor">+</span>
      <i></i><i></i><i></i>
    </div>

    <div v-else-if="variant === 'network'" class="mobile-network" :class="`mobile-network--${direction}`" aria-hidden="true">
      <b>{{ direction === 'up' ? 'UP' : 'DOWN' }}</b>
      <div class="mobile-network__flow"><i></i><i></i><i></i></div>
    </div>

    <div v-else class="mobile-ring" aria-hidden="true">
      <div class="mobile-ring__inner"><i></i></div>
    </div>
  </div>
</template>

<style scoped>
.mobile-performance-visual {
  min-width: 0;
  min-height: 108px;
  padding: 12px;
  border: 1px solid var(--skin-border-soft);
  border-radius: 14px;
  background: color-mix(in srgb, var(--skin-input) 76%, transparent);
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  overflow: hidden;
}
.mobile-performance-visual__head { min-width: 0; display: grid; gap: 7px; }
.mobile-performance-visual__head span {
  color: var(--skin-muted-2);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: .09em;
}
.mobile-performance-visual__head strong {
  min-width: 0;
  color: var(--skin-text);
  font-size: clamp(20px, 7vw, 28px);
  font-variant-numeric: tabular-nums;
  line-height: 1.05;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mobile-ring {
  width: 68px;
  height: 68px;
  padding: 7px;
  border-radius: 50%;
  background: conic-gradient(var(--skin-accent) var(--mobile-progress), var(--skin-border-soft) 0);
  transition: background .3s ease;
}
.mobile-ring__inner {
  position: relative;
  width: 100%;
  height: 100%;
  border-radius: 50%;
  background: var(--skin-surface-strong);
}
.mobile-ring__inner i {
  position: absolute;
  inset: 8px;
  border-radius: 50%;
  border: 1px solid color-mix(in srgb, var(--skin-accent) 22%, transparent);
}
.mobile-performance-visual.active .mobile-ring__inner i { animation: mobile-pulse 1.8s ease-in-out infinite; }
.mobile-temperature {
  position: relative;
  width: 38px;
  height: 72px;
  margin-right: 12px;
}
.mobile-temperature__tube {
  position: absolute;
  left: 13px;
  top: 2px;
  width: 12px;
  height: 57px;
  overflow: hidden;
  border: 2px solid var(--skin-border);
  border-radius: 999px 999px 4px 4px;
  background: var(--skin-surface-strong);
}
.mobile-temperature__tube i {
  position: absolute;
  left: 2px;
  right: 2px;
  bottom: 2px;
  height: var(--mobile-fill);
  max-height: calc(100% - 4px);
  border-radius: inherit;
  background: var(--skin-accent);
  transition: height .3s ease;
}
.mobile-temperature__bulb {
  position: absolute;
  left: 8px;
  bottom: 0;
  width: 22px;
  height: 22px;
  border: 3px solid var(--skin-border);
  border-radius: 50%;
  background: var(--skin-accent);
}
.mobile-performance-visual.active .mobile-temperature__bulb { animation: mobile-pulse 1.5s ease-in-out infinite; }
.mobile-fan {
  position: relative;
  width: 66px;
  height: 66px;
  display: grid;
  place-items: center;
  border: 1px solid var(--skin-border-soft);
  border-radius: 50%;
}
.mobile-fan__rotor {
  color: var(--skin-accent);
  font-size: 42px;
  font-weight: 300;
  line-height: 1;
  transform-origin: center;
}
.mobile-performance-visual.active .mobile-fan__rotor { animation: mobile-fan-spin 1s linear infinite; }
.mobile-fan i { position: absolute; width: 4px; height: 4px; border-radius: 50%; background: var(--skin-muted-2); }
.mobile-fan i:nth-of-type(1) { top: 7px; }
.mobile-fan i:nth-of-type(2) { left: 7px; bottom: 15px; }
.mobile-fan i:nth-of-type(3) { right: 7px; bottom: 15px; }
.mobile-network {
  width: 78px;
  min-height: 68px;
  display: grid;
  place-items: center;
  gap: 5px;
  padding: 8px;
  border: 1px solid var(--skin-border-soft);
  border-radius: 13px;
  background: color-mix(in srgb, var(--skin-accent) 5%, var(--skin-surface-strong));
}
.mobile-network > b { color: var(--skin-accent); font-size: 9px; letter-spacing: .08em; }
.mobile-network__flow { height: 32px; display: flex; align-items: center; gap: 5px; }
.mobile-network__flow i {
  display: block;
  width: 5px;
  height: 18px;
  border-radius: 999px;
  background: var(--skin-accent);
  opacity: .28;
}
.mobile-performance-visual.active .mobile-network__flow i { animation: mobile-network-flow 1.1s ease-in-out infinite; }
.mobile-performance-visual.active .mobile-network__flow i:nth-child(2) { animation-delay: .16s; }
.mobile-performance-visual.active .mobile-network__flow i:nth-child(3) { animation-delay: .32s; }
.mobile-network--up .mobile-network__flow { transform: rotate(180deg); }
@keyframes mobile-pulse { 50% { transform: scale(.82); opacity: .45; } }
@keyframes mobile-fan-spin { to { transform: rotate(360deg); } }
@keyframes mobile-network-flow {
  0%, 100% { transform: translateY(5px) scaleY(.7); opacity: .25; }
  50% { transform: translateY(-5px) scaleY(1.15); opacity: 1; }
}
@media (prefers-reduced-motion: reduce) {
  .mobile-performance-visual *,
  .mobile-performance-visual *::before,
  .mobile-performance-visual *::after {
    animation: none !important;
    transition: none !important;
  }
}


/* ALPHA10_MOBILE_UX_V3: readable monitoring tiles for phone viewing. */
@media (max-width: 768px) {
  .mobile-performance-visual {
    min-height: 132px;
    padding: 14px;
    gap: 12px;
    border-radius: 15px;
  }
  .mobile-performance-visual__head { gap: 9px; }
  .mobile-performance-visual__head span { font-size: 13px; letter-spacing: .05em; }
  .mobile-performance-visual__head strong {
    font-size: clamp(26px, 7.6vw, 34px);
    line-height: 1.05;
  }
  .mobile-ring { width: 76px; height: 76px; padding: 7px; }
  .mobile-temperature { width: 42px; height: 78px; margin-right: 10px; }
  .mobile-temperature__tube { left: 14px; width: 13px; height: 61px; }
  .mobile-temperature__bulb { width: 24px; height: 24px; }
  .mobile-fan { width: 72px; height: 72px; }
  .mobile-fan__rotor { font-size: 46px; }
  .mobile-network { width: 82px; min-height: 72px; }
  .mobile-network > b { font-size: 11px; }
}
@media (max-width: 390px) {
  .mobile-performance-visual { min-height: 124px; padding: 12px; }
  .mobile-performance-visual__head strong { font-size: clamp(24px, 7.2vw, 30px); }
  .mobile-ring { width: 70px; height: 70px; }
  .mobile-fan { width: 68px; height: 68px; }
  .mobile-network { width: 76px; }
}
</style>
