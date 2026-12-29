<script setup>
import { computed } from 'vue'
import FlowChart from '../../components/FlowChart.vue'
import { useFigures } from '../figures.js'

const { f, series, time, date, tick, show, loose } = useFigures()
const rows = computed(() => [
  { key: 'cpu', label: 'CPU', value: f.value.cpu, unit: '%', note: f.value.average, max: 100, floor: 1 },
  { key: 'memory', label: '内存', value: f.value.memory, unit: '%', note: f.value.memoryText, max: 100, floor: 1 },
  { key: 'rx', label: '下载', value: f.value.down[0], unit: f.value.down[1], max: 0, floor: 200000 },
  { key: 'tx', label: '上传', value: f.value.up[0], unit: f.value.up[1], max: 0, floor: 200000 },
  { key: 'temp', label: f.value.heat, value: f.value.temp, unit: '°C', parts: f.value.heatLine, max: 100, floor: 1 },
].filter((row) => show({ temp: 'heat', rx: 'network', tx: 'network' }[row.key] || row.key)))
</script>

<template>
  <section class="sys sys-grid" :class="{ loose }" aria-label="系统运行数据">
    <header v-if="show('time')"><h1>系统运行</h1><span class="num">{{ date }} {{ time }}</span></header>
    <div v-if="rows.length" class="gr-rows" :style="{ '--rows': rows.length }"><div v-for="row in rows" :key="row.key"><p><span>{{ row.label }}</span><strong class="num">{{ row.value }}<small v-if="row.value !== '—'">{{ row.unit }}</small></strong><small class="num">{{ row.note }}<span v-for="part in row.parts" :key="part.label"><span>{{ part.label }}</span> {{ part.value }}°</span></small></p><div class="gr-chart"><FlowChart :values="series[row.key]" :max="row.max" :floor="row.floor" :height="88" :width="1.75" fill="var(--area)" :tick="tick" /><i aria-hidden="true"></i></div></div></div>
  </section>
</template>

<style>
.sys-grid { display: flex; flex-direction: column; gap: 16px; font-size: 14px; }
.sys-grid header { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 16px; } .sys-grid h1 { font-size: 26px; line-height: 32px; font-weight: 400; } .sys-grid header span { font-size: 13px; color: var(--skin-muted); }
.gr-rows { border: 1px solid var(--skin-border); border-top: 2px solid var(--skin-text); background: var(--skin-surface); }
.gr-rows > div { display: grid; grid-template-columns: 138px minmax(0, 1fr); } .gr-rows > div + div { border-top: 1px solid var(--skin-border); }
.gr-rows p { padding: 10px 12px; border-right: 1px solid var(--skin-border); min-width: 0; } .gr-rows p span { color: var(--skin-muted); } .gr-rows strong { display: block; font-size: 24px; line-height: 32px; font-weight: 400; white-space: nowrap; } .gr-rows strong small { margin-left: 5px; font-size: 13px; } .gr-rows p > small { display: block; min-height: 18px; font-size: 12px; color: var(--skin-muted); }
.gr-rows p > small > span { margin-right: 8px; overflow-wrap: anywhere; }
.gr-chart { position: relative; display: flex; flex-direction: column; justify-content: flex-end; overflow: hidden; background-image: linear-gradient(var(--skin-border-soft) 1px, transparent 1px); background-size: 100% 22px; } .gr-chart > i { position: absolute; top: 0; bottom: 0; right: 0; width: 2px; background: var(--line); animation: dt-blink 1.6s steps(1) infinite; }
</style>
