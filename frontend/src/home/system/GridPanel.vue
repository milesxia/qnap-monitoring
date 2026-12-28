<script setup>
import { computed } from 'vue'
import FlowChart from '../../components/FlowChart.vue'
import { useFigures } from '../figures.js'

const { s, f, series, time, date, tick } = useFigures()
const uptime = computed(() => { const seconds = s.value.uptime; if (!seconds) return ''; const days = Math.floor(seconds / 86400); return days ? `已运行 ${days} 天` : `已运行 ${Math.floor(seconds / 3600)} 小时` })
const rows = computed(() => [
  { key: 'cpu', label: 'CPU', value: f.value.cpu, unit: '%', note: uptime.value, max: 100, floor: 1 },
  { key: 'memory', label: '内存', value: f.value.memory, unit: '%', note: f.value.memoryText, max: 100, floor: 1 },
  { key: 'rx', label: '下载', value: f.value.down[0], unit: f.value.down[1], max: 0, floor: 200000 },
  { key: 'tx', label: '上传', value: f.value.up[0], unit: f.value.up[1], max: 0, floor: 200000 },
  { key: 'temp', label: '温度', value: f.value.temp, unit: '°C', note: f.value.hasFan ? `风扇 ${f.value.fan} 转/分` : '', max: 100, floor: 1 },
])
</script>

<template>
  <section class="sys sys-grid" aria-label="系统运行数据">
    <header><h1>系统运行</h1><span class="num">{{ date }} {{ time }}</span></header>
    <div class="gr-rows"><div v-for="row in rows" :key="row.key"><p><span>{{ row.label }}</span><strong class="num">{{ row.value }}<small v-if="row.value !== '—'">{{ row.unit }}</small></strong><small class="num">{{ row.note }}</small></p><div class="gr-chart"><FlowChart :values="series[row.key]" :max="row.max" :floor="row.floor" :height="88" :width="1.75" fill="var(--area)" :tick="tick" /><i aria-hidden="true"></i></div></div></div>
    <div class="gr-disks">
      <ul v-if="f.disks.length"><li v-for="disk in f.disks" :key="disk.id"><span>硬盘 {{ disk.id }}</span><strong class="num">{{ disk.text }}</strong><small :data-tone="disk.health.tone">{{ disk.health.label }}</small></li></ul>
      <div class="gr-pool"><p><span>存储</span><span class="num">{{ f.storageText }}</span></p><div v-if="s.storage !== null" role="img" :aria-label="`存储已用 ${f.storage}%`"><i class="gr-hatch" :style="{ width: `${s.storage}%` }"></i></div><p v-else class="muted">正在统计，第一次需要几分钟</p></div>
    </div>
  </section>
</template>

<style>
.sys-grid { display: flex; flex-direction: column; gap: 16px; font-size: 14px; }
.sys-grid header { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 16px; } .sys-grid h1 { font-size: 26px; line-height: 32px; font-weight: 400; } .sys-grid header span { font-size: 13px; color: var(--skin-muted); }
.gr-rows { border: 1px solid var(--skin-border); border-top: 2px solid var(--skin-text); background: var(--skin-surface); }
.gr-rows > div { display: grid; grid-template-columns: 138px minmax(0, 1fr); } .gr-rows > div + div { border-top: 1px solid var(--skin-border); }
.gr-rows p { padding: 10px 12px; border-right: 1px solid var(--skin-border); min-width: 0; } .gr-rows p span { color: var(--skin-muted); } .gr-rows strong { display: block; font-size: 24px; line-height: 32px; font-weight: 400; white-space: nowrap; } .gr-rows strong small { margin-left: 5px; font-size: 13px; } .gr-rows p > small { display: block; min-height: 18px; font-size: 12px; color: var(--skin-muted); }
.gr-chart { position: relative; display: flex; flex-direction: column; justify-content: flex-end; overflow: hidden; background-image: linear-gradient(var(--skin-border-soft) 1px, transparent 1px); background-size: 100% 22px; } .gr-chart > i { position: absolute; top: 0; bottom: 0; right: 0; width: 2px; background: var(--line); animation: dt-blink 1.6s steps(1) infinite; }
.gr-disks { border: 1px solid var(--skin-border); background: var(--skin-surface); } .gr-disks ul { display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); padding: 0; list-style: none; border-bottom: 1px solid var(--skin-border); } .gr-disks li { padding: 10px 12px; box-shadow: 1px 0 0 var(--skin-border); overflow: hidden; } .gr-disks li span { color: var(--skin-muted); } .gr-disks li strong { display: block; font-size: 17px; line-height: 24px; font-weight: 400; } .gr-disks li small { font-size: 13px; color: var(--ok); } .gr-disks li small[data-tone="muted"] { color: var(--skin-muted); } .gr-disks li small[data-tone="warn"], .gr-disks li small[data-tone="bad"] { color: var(--bad); }
.gr-pool { padding: 10px 12px 12px; } .gr-pool p { display: flex; justify-content: space-between; } .gr-pool > div { height: 10px; margin-top: 8px; background: var(--track); }
.gr-hatch { display: block; height: 100%; background: repeating-linear-gradient(115deg, rgba(255, 255, 255, .34) 0 6px, transparent 6px 16px) var(--line); background-size: 200% 100%; animation: gr-hatch 12s linear infinite; transition: width 1.8s ease; } @keyframes gr-hatch { to { background-position: -100% 0; } }
</style>
