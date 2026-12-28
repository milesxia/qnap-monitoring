<script setup>
import { computed } from 'vue'
import { useFigures } from '../figures.js'
import Dial from './Dial.vue'

const { s, f, time, date, state } = useFigures()
const TICKS = Array.from({ length: 41 }, (_, index) => `M${1 + index * 5} 26V${index % 10 === 0 ? 6 : index % 5 === 0 ? 12 : 17}`).join('')
const scales = computed(() => [
  { key: 'memory', label: '内存', value: f.value.memory, unit: '%', at: s.value.memory },
  { key: 'storage', label: '存储', value: f.value.storage, unit: '%', at: s.value.storage },
  ...(f.value.hasFan ? [{ key: 'fan', label: '风扇', value: f.value.fan, unit: '转/分', at: Math.min(100, s.value.fan / 30) }] : []),
])
// The reels turn with the traffic and stand still without it.
const reel = computed(() => { const total = (s.value.rx || 0) + (s.value.tx || 0); return total < 2000 ? '0s' : `${Math.max(1, 9 - Math.log10(total) * 1.1).toFixed(2)}s` })
</script>

<template>
  <section class="sys sys-keys" aria-label="系统运行数据">
    <header><h1 class="num">{{ time || f.cpu }}</h1><p><span v-if="date">{{ date }}</span><span v-if="state">{{ state }}</span></p></header>
    <div class="ks-dials"><Dial label="CPU" unit="%" :value="s.cpu" :text="f.cpu" /><Dial label="温度" unit="°C" :value="s.temp" :text="f.temp" /></div>
    <div class="ks-scales"><div v-for="row in scales" :key="row.key"><span>{{ row.label }}</span><div aria-hidden="true"><svg viewBox="0 0 202 26" preserveAspectRatio="none"><path :d="TICKS" vector-effect="non-scaling-stroke" /></svg><i v-if="row.at !== null" :style="{ left: `${row.at}%` }"></i></div><strong class="num">{{ row.value }} <small v-if="row.value !== '—'">{{ row.unit }}</small></strong></div></div>
    <div class="ks-tape"><svg class="ks-reel" viewBox="0 0 100 100" aria-hidden="true" :style="{ animationDuration: reel }"><circle cx="50" cy="50" r="48" /><circle class="rim" cx="50" cy="50" r="40" /><circle class="hole" cx="70.8" cy="62" r="8" /><circle class="hole" cx="29.2" cy="62" r="8" /><circle class="hole" cx="50" cy="26" r="8" /><circle class="hub" cx="50" cy="50" r="7" /></svg><p class="num"><span>网络</span><strong>↓ {{ f.down[0] }} <small>{{ f.down[1] }}</small></strong><strong>↑ {{ f.up[0] }} <small>{{ f.up[1] }}</small></strong></p><svg class="ks-reel" viewBox="0 0 100 100" aria-hidden="true" :style="{ animationDuration: reel }"><circle cx="50" cy="50" r="48" /><circle class="rim" cx="50" cy="50" r="40" /><circle class="hole" cx="70.8" cy="62" r="8" /><circle class="hole" cx="29.2" cy="62" r="8" /><circle class="hole" cx="50" cy="26" r="8" /><circle class="hub" cx="50" cy="50" r="7" /></svg></div>
    <p v-if="f.disks.length" class="ks-disks num"><span>硬盘</span><span v-for="disk in f.disks" :key="disk.id" :title="`硬盘 ${disk.id}：${disk.health.label}`"><i class="sys-lamp" :data-tone="disk.health.tone" :style="{ animationDelay: disk.delay }"></i>{{ disk.short }}</span></p>
  </section>
</template>

<style>
.sys-keys { --ks-soft: #c6caca; display: flex; flex-direction: column; justify-content: space-between; gap: 22px; min-height: 100%; padding: 22px; border-radius: 14px; background: var(--panel); color: #f0f1f1; box-shadow: 0 10px 26px rgba(0, 0, 0, .22); }
.sys-keys header { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 6px 16px; } .sys-keys h1 { font-size: clamp(40px, 13cqi, 54px); line-height: 1; font-weight: 500; } .sys-keys header p { display: grid; justify-items: end; font-size: 14px; color: var(--ks-soft); }
.sys-keys small { font-size: 13px; font-weight: 400; color: var(--ks-soft); }
.ks-dials { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.ks-scales { display: grid; gap: 20px; } .ks-scales > div { display: grid; grid-template-columns: 34px minmax(0, 1fr) 92px; align-items: center; gap: 14px; } .ks-scales > div > span, .ks-disks > span:first-child { font-size: 14px; color: var(--ks-soft); } .ks-scales > div > div { position: relative; height: 26px; } .ks-scales svg { width: 100%; height: 26px; stroke: #8f9596; fill: none; } .ks-scales i { position: absolute; top: 0; width: 3px; height: 26px; background: #ff8a3c; transition: left 1.6s cubic-bezier(.3, 1.6, .5, 1); } .ks-scales strong { text-align: right; font-size: 17px; font-weight: 500; white-space: nowrap; }
.ks-tape { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 16px; border-radius: 8px; background: #2b2f30; box-shadow: inset 0 2px 6px rgba(0, 0, 0, .45); } .ks-tape p { display: grid; gap: 4px; text-align: center; } .ks-tape p span { font-size: 14px; color: var(--ks-soft); } .ks-tape strong { font-size: 19px; font-weight: 500; white-space: nowrap; }
.ks-reel { flex: none; width: clamp(76px, 27cqi, 118px); fill: #0f1112; animation: turn 3s linear infinite; } .ks-reel .rim { fill: none; stroke: #3f4546; stroke-width: 10; } .ks-reel .hole { fill: #2b2f30; } .ks-reel .hub { fill: #d9dddd; }
.ks-disks { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px 20px; } .ks-disks > span:first-child { margin-right: auto; } .ks-disks > span { display: inline-flex; align-items: center; gap: 8px; } .sys-keys .sys-lamp { --lamp-color: #ff8a3c; box-shadow: 0 0 8px var(--lamp-color); }
</style>
