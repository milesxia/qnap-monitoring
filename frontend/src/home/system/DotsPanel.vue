<script setup>
import { computed } from 'vue'
import { useFigures } from '../figures.js'
import { DIGITS, ringDots } from './dots.js'

const { s, f, series, time, date, state } = useFigures()
const clock = computed(() => {
  const dots = []
  let left = 5
  for (const char of time.value) {
    const rows = DIGITS[char]
    if (!rows) continue
    rows.forEach((row, y) => [...row].forEach((bit, x) => {
      if (char !== ':' || bit === '1') dots.push({ x: left + x * 10, y: 5 + y * 10, on: bit === '1', blink: char === ':' })
    }))
    left += (rows[0].length + 1) * 10
  }
  return { dots, width: Math.max(10, left - 10) }
})
// CPU of the last 32 measurements as columns of seven dots.
const columns = computed(() => {
  const values = [...Array(Math.max(0, 32 - series.cpu.length)).fill(null), ...series.cpu.slice(-32)]
  let on = ''
  let off = ''
  values.forEach((value, x) => {
    const lit = value === null ? 0 : Math.max(1, Math.round((value / 100) * 7))
    for (let y = 0; y < 7; y += 1) {
      const dot = `M${5 + x * 10} ${65 - y * 10}h.01`
      if (y < lit) on += dot
      else off += dot
    }
  })
  return { on, off }
})
const rings = computed(() => [
  { key: 'memory', label: '内存 %', value: f.value.memory, dots: ringDots(s.value.memory) },
  { key: 'temp', label: '温度 °C', value: f.value.temp, dots: ringDots(s.value.temp) },
  f.value.hasFan ? { key: 'fan', label: '风扇 转/分', value: f.value.fan, dots: ringDots(18), spin: true } : { key: 'storage', label: '存储 %', value: f.value.storage, dots: ringDots(s.value.storage) },
])
// Faster traffic, faster dots; none, no movement.
const pace = (value) => (value > 1000 ? `${Math.max(0.5, 4 - Math.log10(value / 1000)).toFixed(2)}s` : '0s')
</script>

<template>
  <section class="sys sys-dots" aria-label="系统运行数据">
    <header class="dt"><h1 v-if="clock.dots.length"><svg role="img" :aria-label="time" :viewBox="`0 0 ${clock.width} 70`"><circle v-for="(dot, index) in clock.dots" :key="index" :cx="dot.x" :cy="dot.y" r="4" :class="{ on: dot.on, blink: dot.blink }" /></svg></h1><p><span v-if="date">{{ date }}</span><span v-if="state">{{ state }}</span></p></header>
    <div class="dt"><p class="dt-row"><span>CPU</span><strong class="num">{{ f.cpu }}<small>%</small></strong></p><svg class="dt-cols" viewBox="0 0 320 70" aria-hidden="true"><path class="off" :d="columns.off" /><path class="on" :d="columns.on" /></svg></div>
    <div class="dt-rings"><div v-for="ring in rings" :key="ring.key" class="dt"><div><svg viewBox="0 0 116 116" aria-hidden="true" :class="{ spin: ring.spin }"><circle v-for="(dot, index) in ring.dots" :key="index" :cx="dot.x" :cy="dot.y" r="3.4" :class="{ on: dot.on }" /></svg><strong class="num">{{ ring.value }}</strong></div><span>{{ ring.label }}</span></div></div>
    <div class="dt"><p class="dt-row"><span>网络</span><span class="dt-net num"><b>↓ {{ f.down[0] }} <small>{{ f.down[1] }}</small></b><b class="up">↑ {{ f.up[0] }} <small>{{ f.up[1] }}</small></b></span></p><svg class="dt-lines" viewBox="0 0 400 54" aria-hidden="true"><path d="M0 26C50 -6 80 50 130 24S210 -4 260 22S340 46 400 12" :style="{ animationDuration: pace(s.rx) }" /><path class="up" d="M0 46C60 36 110 52 170 44S290 36 400 46" :style="{ animationDuration: pace(s.tx) }" /></svg></div>
    <div v-if="f.disks.length || s.storage !== null" class="dt dt-disks num"><span>硬盘</span><span v-for="disk in f.disks" :key="disk.id" :title="`硬盘 ${disk.id}：${disk.health.label}`"><i class="sys-lamp" :data-tone="disk.health.tone" :style="{ animationDelay: disk.delay }"></i>{{ disk.short }}</span><span v-if="s.storage !== null" :title="f.storageText">已用 {{ f.storage }}%</span></div>
  </section>
</template>

<style>
.sys-dots { display: flex; flex-direction: column; gap: 12px; }
.dt { min-width: 0; padding: 20px 24px; border-radius: 28px; background: var(--skin-surface); }
.dt circle { fill: var(--dot-off); } .dt circle.on { fill: var(--skin-text); } .dt circle.blink { animation: dt-blink 2s steps(1) infinite; } @keyframes dt-blink { 50% { opacity: .15; } }
.sys-dots header h1 { line-height: 0; margin-bottom: 16px; } .sys-dots header svg { width: 100%; max-height: 110px; } .sys-dots header p { display: flex; flex-wrap: wrap; gap: 2px 16px; color: var(--skin-muted); }
.dt-row { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; color: var(--skin-muted); } .dt-row strong { color: var(--skin-text); font-size: 32px; line-height: 1; font-weight: 500; } .dt-row small { margin-left: 4px; font-size: 14px; font-weight: 400; }
.dt-cols { width: 100%; margin-top: 14px; } .dt-cols path { fill: none; stroke-width: 6.4; stroke-linecap: round; } .dt-cols .on { stroke: var(--skin-text); } .dt-cols .off { stroke: var(--dot-off); }
.dt-rings { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; } .dt-rings .dt { display: grid; justify-items: center; gap: 8px; padding: 16px 8px 14px; font-size: 14px; color: var(--skin-muted); } .dt-rings .dt > div { position: relative; width: min(108px, 100%); } .dt-rings strong { position: absolute; inset: 0; display: grid; place-items: center; color: var(--skin-text); font-size: 23px; font-weight: 500; } .dt-rings circle { fill: var(--ring-off); } .dt-rings .spin { animation: turn 3.2s steps(28) infinite; }
.dt-row:has(.dt-net) { flex-wrap: wrap; gap: 2px 12px; }
.dt-net { display: flex; gap: 18px; } .dt-net b { color: var(--skin-text); font-size: 18px; font-weight: 500; white-space: nowrap; } .dt-net .up { color: var(--line-2); }
.dt-lines { width: 100%; margin-top: 10px; overflow: visible; } .dt-lines path { fill: none; stroke: var(--skin-text); stroke-width: 5; stroke-linecap: round; stroke-dasharray: 0 10; animation: dt-run 2s linear infinite; } .dt-lines .up { stroke: var(--line-2); } @keyframes dt-run { from { stroke-dashoffset: 40; } }
.dt-disks { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px 20px; padding: 16px 24px; } .dt-disks > span { display: inline-flex; align-items: center; gap: 8px; } .dt-disks > span:first-child { margin-right: auto; color: var(--skin-muted); }
</style>
