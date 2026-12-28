<script setup>
// The panel's CPU and memory next to the NAS's own figures. "In use" can be counted
// in several ways; this shows all of them, which one applies, and lets an
// administrator pick the one that reads the same as the QTS page.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { apiGet, apiRequest } from '../lib/api.js'
import { formatBytes } from '../lib/format.js'
import { refresh } from '../lib/metrics.js'
import { useSession } from '../lib/session.js'
import { notify } from '../lib/toast.js'

const { hasRole } = useSession()
const canChoose = computed(() => hasRole('admin'))
const data = ref(null)
const busy = ref(false)
let timer = 0
const MEMORY = {
  cache: ['不算缓存', '总量减去空闲、缓冲和文件缓存，QTS 资源监控器通常这样算'], cache_slab: ['不算缓存和系统可回收部分', '再减去内核随时可以还回来的内存'],
  kernel: ['Linux 估算', '总量减去内核估计还能用的内存'], all: ['连缓存一起算', '总量减去完全空闲的内存，数字最大'], reported: ['直接用 QTS 报的数', '每 10 秒读一次'],
}
const CPU = { busy: ['不算等硬盘的时间', 'CPU 真正在计算的时间'], busy_iowait: ['算上等硬盘的时间', '硬盘忙的时候数字会更高'] }
const memoryRows = computed(() => {
  const memory = data.value?.memory
  if (!memory) return []
  const rows = memory.rows.map((row) => ({ ...row, name: MEMORY[row.key][0], note: MEMORY[row.key][1] }))
  if (memory.reported && memory.active === 'reported') rows.push({ key: 'reported', name: MEMORY.reported[0], note: MEMORY.reported[1], used_bytes: memory.reported.used_bytes, percent: memory.reported.percent })
  return rows
})
const cpuRows = computed(() => (data.value?.cpu.rows || []).map((row) => ({ ...row, name: CPU[row.key][0], note: CPU[row.key][1] })))
const parts = computed(() => {
  const memory = data.value?.memory
  if (!memory?.parts || !memory.total_bytes) return []
  const active = memoryRows.value.find((row) => row.key === memory.active)
  const used = active?.used_bytes || 0
  const share = (value) => `${(value / memory.total_bytes) * 100}%`
  const list = [['used', '已用', used], ['buffers', '缓冲', memory.parts.buffers], ['cached', '文件缓存', memory.parts.cached + memory.parts.arc_evictable], ['free', '空闲', memory.parts.free]]
  return memory.active === 'cache' ? list.map(([key, label, value]) => ({ key, label, value, width: share(value) })) : [list[0], ['free', '可用', memory.total_bytes - used]].map(([key, label, value]) => ({ key, label, value, width: share(value) }))
})
const percent = (value) => (value === null || value === undefined ? '—' : `${Number(value).toFixed(1)}%`)
const automatic = computed(() => data.value?.memory.choice === 'auto' && data.value?.cpu.choice === 'auto')
const status = computed(() => {
  if (!data.value) return ''
  if (!automatic.value) return '正在用你选的算法'
  return data.value.source ? '正在和 QTS 自动核对' : ''
})

async function load() {
  try { data.value = await apiGet('/api/dashboard/figures') } catch { /* the next round tries again */ }
}
async function choose(kind, key) {
  if (busy.value) return
  busy.value = true
  try {
    data.value = await apiRequest('/api/dashboard/figures', { method: 'PUT', body: kind === 'auto' ? { memory: 'auto', cpu: 'auto' } : { [kind]: key } })
    refresh()
    notify(kind === 'auto' ? '已改回自动' : '已改用这种算法，首页、历史和提醒都会跟着变')
  } catch (error) {
    notify(`没有保存：${error.message}`, 'error')
  } finally {
    busy.value = false
  }
}
onMounted(() => { load(); timer = window.setInterval(() => { if (document.visibilityState === 'visible') load() }, 5000) })
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <section v-if="data" class="panel fg"><div class="panel-title"><h2>和 QTS 核对</h2><span>{{ status }}</span></div>
    <p class="fg-lead">CPU 每一秒都在变，QTS 和这里不会在同一瞬间取数，所以请比较 1 分钟平均值；内存变化慢，可以直接比较。<span v-if="canChoose">如果和 QTS 页面上的数字不一样，点一下和它一致的那一行。</span></p>
    <div class="fg-pair">
      <div><h3>内存</h3>
        <div v-if="parts.length" class="fg-parts"><div aria-hidden="true"><i v-for="part in parts" :key="part.key" :data-part="part.key" :style="{ width: part.width }"></i></div><ul><li v-for="part in parts" :key="part.key"><i :data-part="part.key" aria-hidden="true"></i>{{ part.label }} <b class="num">{{ formatBytes(part.value) }}</b></li></ul></div>
        <p v-if="data.memory.reported" class="fg-qts"><span>QTS 自己报的</span><strong class="num">{{ percent(data.memory.reported.percent) }}</strong><small class="num">{{ formatBytes(data.memory.reported.used_bytes) }}</small></p>
        <ul class="fg-rows"><li v-for="row in memoryRows" :key="row.key"><button type="button" :disabled="!canChoose || busy" :aria-pressed="data.memory.active === row.key" @click="choose('memory', row.key)"><span><b>{{ row.name }}</b><small>{{ row.note }}</small></span><strong class="num">{{ percent(row.percent) }}<small>{{ formatBytes(row.used_bytes) }}</small></strong></button></li></ul>
        <p v-if="!memoryRows.length" class="muted">读不到 NAS 的内存明细，请确认容器挂载了 /proc。</p>
      </div>
      <div><h3>CPU</h3>
        <p v-if="data.cpu.reported" class="fg-qts"><span>QTS 自己报的</span><strong class="num">{{ percent(data.cpu.reported.average) }}</strong><small class="num">此刻 {{ percent(data.cpu.reported.now) }}</small></p>
        <ul class="fg-rows"><li v-for="row in cpuRows" :key="row.key"><button type="button" :disabled="!canChoose || busy" :aria-pressed="data.cpu.active === row.key" @click="choose('cpu', row.key)"><span><b>{{ row.name }}</b><small>{{ row.note }}</small></span><strong class="num">{{ percent(row.average) }}<small>此刻 {{ percent(row.now) }}</small></strong></button></li></ul>
        <p v-if="!data.source" class="muted fg-hint">在 QTS 的“控制台 → 网络和文件服务 → SNMP”里开启 SNMP 后，这里会显示 QTS 自己报的数，并自动选好算法。</p>
        <button v-if="canChoose && !automatic" type="button" class="ghost small" :disabled="busy" @click="choose('auto')">改回自动</button>
      </div>
    </div>
  </section>
</template>

<style>
:root:lang(en) .fg-lead span { margin-left: .3em; } .fg h3 { margin-bottom: 10px; font-size: 15px; font-weight: 600; } .fg-lead { max-width: 76ch; margin-bottom: 20px !important; color: var(--skin-muted); }
.fg-pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(380px, 100%), 1fr)); gap: 24px 36px; } .fg-pair > div { min-width: 0; }
.fg-parts > div { display: flex; gap: 2px; height: 18px; border-radius: 9px; overflow: hidden; } .fg-parts i { display: block; min-width: 2px; background: var(--track); } .fg-parts [data-part="used"] { background: var(--line); } .fg-parts [data-part="buffers"] { background: var(--line-2); } .fg-parts [data-part="cached"] { background: color-mix(in srgb, var(--line) 42%, var(--track)); } .fg-parts ul { display: flex; flex-wrap: wrap; gap: 4px 18px; margin: 10px 0 14px; padding: 0; list-style: none; font-size: 13px; color: var(--skin-muted); } .fg-parts li { display: flex; align-items: center; gap: 6px; } .fg-parts li i { width: 10px; height: 10px; border-radius: 3px; } .fg-parts b { color: var(--skin-text); font-weight: 600; }
.fg-qts { display: flex; align-items: baseline; gap: 12px; margin-bottom: 10px; padding: 10px 14px; border-radius: min(var(--skin-radius), 14px); background: var(--skin-nav-active); } .fg-qts span { flex: 1; } .fg-qts strong { font-size: 18px; font-weight: 600; } .fg-qts small { min-width: 74px; text-align: right; color: var(--skin-muted); font-size: 13px; }
.fg-rows { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; } .fg-rows button { display: flex; align-items: center; justify-content: space-between; gap: 16px; width: 100%; min-height: 56px; padding: 8px 14px; border: 1.5px solid var(--skin-border-soft); border-radius: min(var(--skin-radius), 14px); background: none; color: inherit; text-align: left; opacity: 1; } .fg-rows button:not(:disabled):hover { background: var(--skin-nav-active); } .fg-rows button[aria-pressed="true"] { border-color: var(--skin-accent); box-shadow: inset 0 0 0 .5px var(--skin-accent); } .fg-rows button:disabled { cursor: default; }
.fg-rows b { font-weight: 600; } .fg-rows small { display: block; font-size: 13px; font-weight: 400; color: var(--skin-muted); } .fg-rows strong { flex: none; text-align: right; font-size: 17px; font-weight: 600; } .fg-hint { margin-top: 12px; font-size: 14px; } .fg-pair .ghost { margin-top: 12px; }
</style>
