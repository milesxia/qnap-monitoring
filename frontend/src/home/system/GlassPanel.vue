<script setup>
import FlowChart from '../../components/FlowChart.vue'
import { FAN, turnSeconds } from '../../design/shapes.js'
import { useFigures } from '../figures.js'

const { s, f, series, time, date, state, tick } = useFigures()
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
  <section class="sys sys-glass" aria-label="系统运行数据">
    <header v-if="time || date || state"><h1 v-if="time" class="num" translate="no">{{ time }}</h1><p><span v-if="date">{{ date }}</span><span v-if="state">{{ state }}</span></p></header>
    <div class="gl-card gl-chart"><div class="gl-row"><span>CPU</span><strong class="num">{{ f.cpu }}<small>%</small></strong></div><FlowChart :values="series.cpu" :max="100" :floor="20" :height="86" :width="2.5" fill="var(--area)" :tick="tick" /></div>
    <div class="gl-pair">
      <div class="gl-card gl-water"><div class="gl-level" aria-hidden="true" :style="{ height: `${s.memory ?? 0}%` }"><svg class="slow" viewBox="0 0 480 60" preserveAspectRatio="none"><path :d="wave(0, 9)" /></svg><svg viewBox="0 0 480 60" preserveAspectRatio="none"><path :d="wave(3, 7)" /></svg></div><span>内存</span><strong class="num">{{ f.memory }}<small>%</small></strong><span class="gl-note num">{{ f.memoryText }}</span></div>
      <div class="gl-card gl-heat"><div><span>温度</span><strong class="num">{{ f.temp }}<small>°C</small></strong><span v-if="f.hasFan" class="gl-note num">{{ f.fan }} 转/分</span></div><svg v-if="f.hasFan" class="sys-fan" viewBox="0 0 24 24" aria-hidden="true" :style="{ animationDuration: `${turnSeconds(s.fan)}s` }"><path :d="FAN" /></svg></div>
    </div>
    <div class="gl-card gl-chart"><div class="gl-row"><span>网络</span><span class="gl-net num"><b class="down">↓ {{ f.down[0] }}<small>{{ f.down[1] }}</small></b><b class="up">↑ {{ f.up[0] }}<small>{{ f.up[1] }}</small></b></span></div>
      <div class="gl-lines"><FlowChart :values="series.rx" :floor="200000" :height="62" :width="2.5" fill="var(--area)" :tick="tick" /><FlowChart :values="series.tx" :floor="200000" :height="62" :width="2.5" stroke="var(--line-2)" :tick="tick" /></div></div>
    <div class="gl-card gl-store"><div class="gl-row"><span>硬盘与存储</span><span class="num gl-note">{{ f.storageText }}</span></div>
      <ul v-if="f.disks.length"><li v-for="disk in f.disks" :key="disk.id" class="num" :title="`硬盘 ${disk.id}：${disk.health.label}`"><span>{{ disk.text }}</span><i class="sys-lamp" :data-tone="disk.health.tone" :style="{ animationDelay: disk.delay }"></i></li></ul>
      <div v-if="s.storage !== null" class="gl-bar" role="img" :aria-label="`存储已用 ${f.storage}%`"><i :style="{ width: `${s.storage}%` }"><b class="m-frame"></b></i></div><p v-else class="gl-note">正在统计存储空间，第一次需要几分钟。</p></div>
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
.gl-water, .gl-heat { min-height: 140px; padding: 18px 20px; overflow: hidden; }
.gl-water > span, .gl-water > strong { position: relative; display: block; }
.gl-water > strong, .gl-heat strong { display: block; margin-top: 8px; }
.gl-water .gl-note, .gl-heat .gl-note { display: block; margin-top: 16px; }
.gl-level { position: absolute; left: 0; right: 0; bottom: 0; transition: height 2s ease; }
.gl-level svg { position: absolute; left: 0; top: -12px; width: 200%; height: calc(100% + 12px); fill: var(--water-1, rgba(126, 196, 222, .34)); animation: sys-flow 14s linear infinite; }
.gl-level svg.slow { animation-duration: 23s; }
.gl-heat { display: flex; justify-content: space-between; }
.gl-heat .sys-fan { width: 56px; height: 56px; fill: var(--skin-text); opacity: .9; }
.gl-store { padding: 18px 20px 20px; }
.gl-store ul { display: grid; grid-template-columns: repeat(auto-fit, minmax(84px, 1fr)); gap: 10px; margin: 14px 0; padding: 0; list-style: none; }
.gl-store li { display: flex; align-items: center; justify-content: space-between; min-height: 42px; padding: 0 12px; border-radius: 13px; background: var(--skin-nav-active); font-size: 14px; }
.gl-bar { height: 8px; border-radius: 4px; background: var(--track); overflow: hidden; }
.gl-bar i { display: block; height: 100%; border-radius: 4px; background: var(--skin-text); overflow: hidden; transition: width 1.8s ease; }
.gl-bar b { display: block; width: 34%; height: 100%; background: var(--line); animation: sys-sheen 3.6s ease-in-out infinite; }
:root[data-scheme="light"] .gl-bar i { background: var(--skin-accent); } :root[data-scheme="light"] .gl-bar b { background: rgba(255, 255, 255, .55); }
</style>
