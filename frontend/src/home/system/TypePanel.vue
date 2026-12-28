<script setup>
import { computed } from 'vue'
import FlowChart from '../../components/FlowChart.vue'
import { home, services } from '../../lib/home.js'
import { useFigures } from '../figures.js'

const { s, f, series, time, date, tick } = useFigures()
// Rates have no natural maximum; the bar shows them against the recent peak.
const share = (value, list) => `${Math.min(100, Math.max(0, ((value || 0) / Math.max(200000, ...list.filter(Boolean))) * 100))}%`
const rows = computed(() => [
  { key: 'memory', label: '内存', value: f.value.memory, unit: '%', width: `${s.value.memory || 0}%`, tone: 'line' },
  { key: 'temp', label: '温度', value: f.value.temp, unit: '°C', width: `${Math.min(100, s.value.temp || 0)}%`, tone: 'line-2' },
  { key: 'storage', label: '存储', value: f.value.storage, unit: '%', width: `${s.value.storage || 0}%`, tone: 'line' },
  { key: 'rx', label: '下载', value: f.value.down[0], unit: f.value.down[1], width: share(s.value.rx, series.rx), tone: 'ok' },
  { key: 'tx', label: '上传', value: f.value.up[0], unit: f.value.up[1], width: share(s.value.tx, series.tx), tone: 'ok' },
  ...(f.value.hasFan ? [{ key: 'fan', label: '风扇', value: f.value.fan, unit: '转/分', width: `${Math.min(100, (s.value.fan / 3000) * 100)}%`, tone: 'line' }] : []),
])
</script>

<template>
  <section class="sys sys-type" aria-label="系统运行数据">
    <header>
      <p><span translate="no">{{ home.page_title || s.device }}</span><span v-if="date || time" class="num">{{ date }} {{ time }}</span></p>
      <h1 v-if="services.known"><span><b class="num">{{ services.running }}</b> 个</span><span>在运行</span></h1><h1 v-else class="num">{{ time || s.device }}</h1>
      <p v-if="services.stopped" class="ty-stopped"><span v-if="services.stopped === 1">{{ services.stoppedNames[0] }} 已停止</span><span v-else>{{ services.stopped }} 个已停止</span><RouterLink to="/containers">去查看</RouterLink></p>
    </header>
    <div class="ty-card ty-cpu"><p><span>CPU</span><strong class="num">{{ f.cpu }}<small>%</small></strong></p><FlowChart :values="series.cpu" :max="100" :height="80" :width="5" stroke="var(--line)" fill="var(--area)" :tick="tick" /></div>
    <dl class="ty-card ty-rows">
      <div v-for="row in rows" :key="row.key"><dt>{{ row.label }}</dt><i aria-hidden="true"><b :style="{ width: row.width, background: `var(--${row.tone})` }"><u></u></b></i><dd class="num">{{ row.value }} <small v-if="row.value !== '—'">{{ row.unit }}</small></dd></div>
      <div v-if="f.disks.length" class="ty-disks"><dt>硬盘</dt><dd class="num"><span v-for="disk in f.disks" :key="disk.id" :title="`硬盘 ${disk.id}：${disk.health.label}`"><i class="sys-lamp" :data-tone="disk.health.tone" :style="{ animationDelay: disk.delay }"></i>{{ disk.short }}</span></dd></div>
    </dl>
  </section>
</template>

<style>
.sys-type { display: flex; flex-direction: column; gap: 18px; }
.sys-type header { padding: 6px 4px 0; } .sys-type header > p { display: flex; flex-wrap: wrap; gap: 2px 14px; font-size: 16px; color: var(--skin-muted); }
.sys-type h1 { margin-top: 24px; font-size: clamp(50px, 17cqi, 72px); line-height: 1.08; font-weight: 700; letter-spacing: -.02em; } .sys-type h1 span { display: block; } .sys-type h1 b { font-weight: inherit; }
:root:lang(en) .sys-type h1 { font-size: clamp(32px, 11cqi, 54px); } :root:lang(en) .sys-type h1 span + span { margin-left: .25em; }
.sys-type .ty-stopped { margin-top: 14px; font-size: 17px; color: var(--skin-text); } .ty-stopped a { color: var(--skin-accent); font-weight: 600; text-underline-offset: 4px; }
.ty-card { border-radius: 30px; background: var(--skin-surface); overflow: hidden; }
.ty-cpu p { display: flex; align-items: baseline; justify-content: space-between; padding: 20px 24px 4px; font-size: 17px; font-weight: 600; } .ty-cpu strong { font-size: 44px; line-height: 1; font-weight: 700; } .ty-cpu small { margin-left: 5px; font-size: 18px; font-weight: 600; }
.ty-rows { padding: 12px 24px; } .ty-rows > div { display: grid; grid-template-columns: 48px minmax(0, 1fr) 100px; align-items: center; gap: 12px; min-height: 46px; } .ty-rows dt { font-size: 16px; font-weight: 500; } .ty-rows dd { text-align: right; font-size: 18px; font-weight: 600; white-space: nowrap; } .ty-rows small { font-size: 13px; font-weight: 500; color: var(--skin-muted); }
.ty-rows > div > i { height: 14px; border-radius: 7px; background: var(--track); overflow: hidden; } .ty-rows > div > i b { display: block; height: 100%; min-width: 14px; border-radius: 7px; overflow: hidden; transition: width 1.8s ease; } .ty-rows u { display: block; width: 60px; height: 100%; background: linear-gradient(90deg, transparent, rgba(255, 255, 255, .7), transparent); animation: ty-sheen 2.8s ease-in-out infinite; }
@keyframes ty-sheen { from { transform: translateX(-60px); } to { transform: translateX(300px); } }
.ty-rows .ty-disks { grid-template-columns: 48px minmax(0, 1fr); } .ty-disks dd { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 4px 18px; font-size: 15px; font-weight: 500; } .ty-disks dd span { display: inline-flex; align-items: center; gap: 7px; }
</style>
