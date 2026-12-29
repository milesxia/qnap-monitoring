<script setup>
import FlowChart from '../../components/FlowChart.vue'
import { FAN, turnSeconds } from '../../design/shapes.js'
import ContainerCount from '../ContainerCount.vue'
import { useFigures } from '../figures.js'

const { s, f, series, time, date, state, tick, show, loose } = useFigures()
// Two waves that repeat every 240 units, so sliding by half loops without a seam.
const wave = (seed, depth) => {
  let path = ''
  for (let x = 0; x <= 480; x += 8) {
    const t = (x / 240) * Math.PI * 2
    path += `${x ? 'L' : 'M'}${x} ${(10 + depth * (Math.sin(t * 2 + seed) * 0.6 + Math.sin(t * 5 + seed * 2) * 0.3)).toFixed(1)}`
  }
  return `${path}L480 60L0 60Z`
}
</script>

<template>
  <section class="sys sys-glass" :class="{ loose }" aria-label="系统运行数据">
    <header v-if="show('time') && (time || date || state)"><h1 v-if="time" class="num" translate="no">{{ time }}</h1><p><span v-if="date">{{ date }}</span><ContainerCount v-if="state" :text="state" /></p></header>
    <div v-if="show('cpu')" class="gl-card gl-chart"><div class="gl-row"><span>CPU<small v-if="f.average" class="gl-note num">{{ f.average }}</small></span><strong class="num">{{ f.cpu }}<small>%</small></strong></div><FlowChart :values="series.cpu" :max="100" :floor="20" :height="86" :width="2.5" fill="var(--area)" :tick="tick" /></div>
    <div v-if="show('memory') || show('heat')" class="gl-pair" :class="{ single: !show('memory') || !show('heat') }">
      <div v-if="show('memory')" class="gl-card gl-water"><div class="gl-level" aria-hidden="true" :style="{ height: `${s.memory ?? 0}%` }"><svg class="slow" viewBox="0 0 480 60" preserveAspectRatio="none"><path :d="wave(0, 9)" /></svg><svg viewBox="0 0 480 60" preserveAspectRatio="none"><path :d="wave(3, 7)" /></svg></div><span>内存</span><strong class="num">{{ f.memory }}<small>%</small></strong><span class="gl-note num">{{ f.memoryText }}</span></div>
      <div v-if="show('heat')" class="gl-card gl-heat"><div><span>{{ f.heat }}</span><strong class="num">{{ f.temp }}<small>°C</small></strong><span class="gl-note num"><span v-for="part in f.heatLine" :key="part.label"><span>{{ part.label }}</span> {{ part.value }}°</span></span></div><svg v-if="f.hasFan" class="sys-fan" viewBox="0 0 24 24" aria-hidden="true" :style="{ animationDuration: `${turnSeconds(s.fan)}s` }"><path :d="FAN" /></svg></div>
    </div>
    <div v-if="show('network')" class="gl-card gl-chart"><div class="gl-row"><span>网络</span><span class="gl-net num"><b class="down">↓ {{ f.down[0] }}<small>{{ f.down[1] }}</small></b><b class="up">↑ {{ f.up[0] }}<small>{{ f.up[1] }}</small></b></span></div>
      <div class="gl-lines"><FlowChart :values="series.rx" :floor="200000" :height="62" :width="2.5" fill="var(--area)" :tick="tick" /><FlowChart :values="series.tx" :floor="200000" :height="62" :width="2.5" stroke="var(--line-2)" :tick="tick" /></div></div>
  </section>
</template>

<style>
.sys-glass { display: flex; flex-direction: column; gap: 14px; }
.sys-glass header { padding: 2px 4px 6px; }
.sys-glass h1 { font-size: clamp(56px, 24cqi, 84px); line-height: 1; font-weight: 600; letter-spacing: -.02em; }
.sys-glass header p { display: flex; flex-wrap: wrap; gap: 2px 16px; margin-top: 12px; font-size: 16px; }
.gl-card { position: relative; border-radius: 26px; background: var(--skin-surface); box-shadow: var(--skin-shadow); font-size: 15px; }
.gl-card strong { font-size: 32px; line-height: 1; font-weight: 600; }
.gl-card strong small, .gl-net small { margin-left: 4px; font-size: 14px; font-weight: 500; }
.gl-row > span:first-child { white-space: nowrap; }
.gl-row { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.gl-note { color: var(--skin-muted); font-size: 14px; }
.gl-chart { overflow: hidden; padding: 18px 0 0; }
.gl-chart .gl-row { padding: 0 20px; }
.gl-net { display: flex; gap: 20px; }
.gl-net b { font-size: 20px; font-weight: 600; white-space: nowrap; }
.gl-net .down { color: var(--line); } .gl-net .up { color: var(--line-2); }
.gl-lines { position: relative; margin-top: 8px; }
.gl-lines > :last-child { position: absolute; inset: 0; }
.gl-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.gl-pair.single { grid-template-columns: minmax(0, 1fr); } @container (max-width: 300px) { .gl-pair { grid-template-columns: minmax(0, 1fr); } }
.gl-water, .gl-heat { container-type: inline-size; } .gl-water strong, .gl-heat strong { white-space: nowrap; }
.gl-water strong.num, .gl-heat strong.num { font-size: min(32px, 29cqi); } @container (max-width: 118px) { .gl-water strong small { margin-left: 2px; font-size: 12px; } }
.gl-water, .gl-heat { min-height: 140px; padding: 18px 20px; overflow: hidden; }
.gl-water > span, .gl-water > strong { position: relative; display: block; }
.gl-water > strong, .gl-heat strong { display: block; margin-top: 8px; }
.gl-water .gl-note, .gl-heat .gl-note { display: block; margin-top: 16px; }
.gl-level { position: absolute; left: 0; right: 0; bottom: 0; transition: height 2s ease; }
.gl-level svg { position: absolute; left: 0; top: -12px; width: 200%; height: calc(100% + 12px); fill: var(--water-1, rgba(126, 196, 222, .34)); animation: sys-flow 14s linear infinite; }
.gl-level svg.slow { animation-duration: 23s; }
.gl-heat { display: flex; justify-content: space-between; }
.gl-heat .sys-fan { flex: none; width: 48px; height: 48px; fill: var(--skin-text); opacity: .9; } .gl-heat .gl-note > span { display: block; font-size: 13px; line-height: 1.4; } .gl-row > span > .gl-note { margin-left: 10px; font-size: 13px; }
</style>
