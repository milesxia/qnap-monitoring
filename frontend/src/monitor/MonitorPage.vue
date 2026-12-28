<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { apiGet } from '../lib/api.js'
import { formatBytes, formatDateTime } from '../lib/format.js'
import { niceRateMax } from '../lib/chart.js'
import { diskHealth, fanName, recent, series, summary, system, unwatchMetrics, watchMetrics } from '../lib/metrics.js'
import { useSession } from '../lib/session.js'
import { notify } from '../lib/toast.js'
import FlowChart from '../components/FlowChart.vue'
import LineChart from '../components/LineChart.vue'
import { rateParts, usedOfTotal } from '../home/figures.js'
import { useActiveInView } from '../shell/activeInView.js'
import { linkLabel, networkAggregateMembers, networkSummary } from './network.js'
import { PCIE_CHARTS, formatBitsRate, hasHardwareMetric, pcieDeviceInterfaces, pcieDeviceStats, pcieMetricTitle, pcieNoMetricMessage } from './pcie.js'

const RANGES = [['live', '实时'], ['1h', '1 小时'], ['6h', '6 小时'], ['24h', '24 小时'], ['7d', '7 天'], ['30d', '30 天']]
const route = useRoute()
const router = useRouter()
const bar = useActiveInView()
const { hasRole } = useSession()
const range = computed(() => (RANGES.some(([id]) => id === route.query.range) ? route.query.range : 'live'))
const live = computed(() => range.value === 'live')
const history = ref(null)
const loading = ref(false)
const tick = computed(() => Number(summary.value?.server_time || 0))
const data = computed(() => summary.value || {})
const rate = (value) => { const [number, unit] = rateParts(value); return `${number} ${unit}`.trim() }
const whole = (value) => (value === null || value === undefined ? '—' : Math.round(value))

const temps = computed(() => {
  const s = system.value
  return s.temp === null ? '—' : String(Math.round(s.temp))
})
const main = computed(() => [
  { key: 'cpu', title: 'CPU', value: whole(system.value.cpu), unit: '%', max: 100, values: series.cpu },
  { key: 'memory', title: '内存', value: system.value.memory === null ? '—' : system.value.memory.toFixed(1), unit: '%', max: 100, values: series.memory, note: usedOfTotal(system.value.memoryUsed, system.value.memoryTotal) },
  { key: 'network', title: '网络', value: rate(system.value.rx), unit: '', max: niceRateMax([...series.rx, ...series.tx]), values: series.rx, second: series.tx, rate: true },
  { key: 'temp', title: '温度', value: temps.value, unit: '°C', max: 100, values: series.temp, note: system.value.fan === null ? '' : `风扇 ${Math.round(system.value.fan)} 转/分` },
])
const axis = (item) => [1, 0.5, 0].map((part) => (item.rate ? rate(item.max * part) : Math.round(item.max * part)))

const toSeries = (rows) => (rows || []).filter((row) => row.points?.length).map((row) => ({ name: row.title, data: row.points.map((point) => [point.point_ts * 1000, point.avg_value]) }))
const charts = computed(() => {
  const groups = history.value?.groups || {}
  return [
    { key: 'cpu_memory', title: 'CPU 与内存', unit: '%', min: 0, max: 100 }, { key: 'network', title: '网络', unit: 'B/s', min: 0 },
    { key: 'temperatures', title: '温度', unit: '°C' }, { key: 'fans', title: '风扇转速', unit: 'RPM', min: 0 }, { key: 'storage', title: '存储使用率', unit: '%', min: 0, max: 100 },
    ...PCIE_CHARTS.map((item) => ({ key: item.history, title: item.title, unit: item.unit, max: item.max, optional: true })),
  ].map((item) => ({ ...item, series: toSeries(groups[item.key]) })).filter((item) => !item.optional || item.series.length)
})
const hasHistory = computed(() => charts.value.some((item) => item.series.length))
const livePcie = computed(() => PCIE_CHARTS.filter((item) => hasHardwareMetric(data.value, item.metrics)).map((item) => {
  const rows = new Map()
  for (const point of recent) {
    for (const [key, entry] of Object.entries(point.hardware || {})) {
      if (!item.metrics.includes(entry.metric) || entry.value === null) continue
      if (!rows.has(key)) rows.set(key, { name: pcieMetricTitle(entry), data: [] })
      rows.get(key).data.push([point.ts, entry.value])
    }
  }
  return { ...item, series: [...rows.values()] }
}))
const disks = computed(() => (data.value.disk_inventory?.length ? data.value.disk_inventory : data.value.disks || []).map((row, index) => {
  const heat = (data.value.disks || []).find((item) => String(item.disk_id) === String(row.disk_id))?.temperature
  return { id: row.disk_id || index + 1, model: row.disk_model || '—', capacity: row.capacity_bytes, temp: heat, health: diskHealth(row.status) }
}))
const adapters = computed(() => [
  ...(data.value.network_aggregates || []).map((row) => ({ key: `a-${row.interface}`, name: row.interface, kind: row.is_primary ? '主聚合通路' : '链路聚合', link: networkAggregateMembers(row), up: row.link_state || (row.link_up ? 'up' : 'down'), rx: row.rx_bps, tx: row.tx_bps })),
  ...(data.value.network_adapters || []).map((row, index) => ({ key: `n-${row.interface}`, name: row.adapter || `网卡 ${index + 1}`, kind: row.interface, link: row.speed_mbps ? `${Math.round(row.speed_mbps)} Mbps` : '—', up: row.link_state || (row.link_up ? 'up' : 'down'), rx: row.rx_bps, tx: row.tx_bps })),
])

async function loadHistory() {
  if (live.value) return
  loading.value = true
  try {
    history.value = await apiGet(`/api/history/dashboard?range=${range.value}`)
  } catch (error) {
    history.value = null
    notify(error.message, 'error')
  } finally {
    loading.value = false
  }
}

// One row per moment, one column per curve, for a spreadsheet.
function exportCsv() {
  const columns = []
  const rows = new Map()
  for (const chart of charts.value) {
    for (const item of chart.series) {
      const index = columns.push(`${item.name} (${chart.unit})`) - 1
      for (const [ts, value] of item.data) {
        if (!rows.has(ts)) rows.set(ts, [])
        rows.get(ts)[index] = value
      }
    }
  }
  const quote = (text) => `"${String(text).replaceAll('"', '""')}"`
  const lines = [['时间', ...columns].map(quote).join(',')]
  for (const [ts, values] of [...rows].sort((a, b) => a[0] - b[0])) lines.push([quote(formatDateTime(ts)), ...columns.map((_, index) => values[index] ?? '')].join(','))
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([`\ufeff${lines.join('\r\n')}`], { type: 'text/csv;charset=utf-8' }))
  link.download = `qnap-monitoring-${range.value}.csv`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 10000)
}

watch(range, loadHistory, { immediate: true })
onMounted(watchMetrics)
onBeforeUnmount(unwatchMetrics)
</script>

<template>
  <div class="wrap monitor admin-root">
    <header class="page-head"><h1>监控</h1>
      <div ref="bar" class="page-tabs" role="group" aria-label="时间范围"><button v-for="[id, name] in RANGES" :key="id" type="button" :class="{ on: range === id }" :aria-pressed="range === id" @click="router.replace({ query: id === 'live' ? {} : { range: id } })">{{ name }}</button></div>
      <button v-if="!live" type="button" class="ghost small" :disabled="!hasHistory" @click="exportCsv">导出 CSV</button>
    </header>

    <template v-if="live">
      <div class="mo-charts">
        <section v-for="item in main" :key="item.key" class="panel mo-live">
          <header><h2>{{ item.title }}</h2><span v-if="item.second" class="num mo-two"><b>↓ {{ item.value }}</b><b class="up">↑ {{ rate(system.tx) }}</b></span><span v-else class="num"><small v-if="item.note">{{ item.note }}</small><b>{{ item.value }}<small>{{ item.unit }}</small></b></span></header>
          <div class="mo-plot" role="img" :aria-label="`${item.title}最近 5 分钟`"><ol class="num" aria-hidden="true"><li v-for="mark in axis(item)" :key="mark">{{ mark }}</li></ol>
            <div class="mo-area"><FlowChart :values="item.values" :max="item.max" :height="150" :width="2.25" fill="var(--area)" :tick="tick" /><FlowChart v-if="item.second" class="over" :values="item.second" :max="item.max" :height="150" :width="2.25" stroke="var(--line-2)" :tick="tick" /></div>
            <p aria-hidden="true"><span>5 分钟前</span><span>现在</span></p></div>
        </section>
      </div>

      <div class="mo-pair">
        <section class="panel"><div class="panel-title"><h2>硬盘</h2><span v-if="disks.length">{{ disks.length }} 块</span></div>
          <div v-if="disks.length" class="admin-table-wrap"><table class="admin-table mo-table"><thead><tr><th>盘位</th><th>型号</th><th class="num">容量</th><th class="num">温度</th><th>健康</th></tr></thead><tbody><tr v-for="disk in disks" :key="disk.id"><td data-label="盘位">{{ disk.id }}</td><td data-label="型号" translate="no">{{ disk.model }}</td><td data-label="容量" class="num">{{ disk.capacity ? formatBytes(disk.capacity) : '—' }}</td><td data-label="温度" class="num">{{ disk.temp ? `${Math.round(disk.temp)} °C` : '—' }}</td><td data-label="健康"><span class="tone-label" :data-tone="disk.health.tone === 'bad' ? 'error' : disk.health.tone">{{ disk.health.label }}</span></td></tr></tbody></table></div>
          <p v-else class="muted">没有读到硬盘。硬盘信息来自 SNMP，可以在<RouterLink v-if="hasRole('operator')" to="/settings/history">监控与历史</RouterLink><template v-else>设置</template>里检查。</p>
        </section>
        <section class="panel"><div class="panel-title"><h2>存储</h2><span v-if="data.storage?.scan_timestamp">统计于 {{ formatDateTime(data.storage.scan_timestamp) }}</span></div>
          <template v-if="system.storage !== null"><p class="mo-used"><span>已用 {{ Math.round(system.storage) }}%</span><span class="num">{{ usedOfTotal(system.storageUsed, system.storageTotal) }}</span></p><div class="mo-bar"><i :style="{ width: `${system.storage}%` }"></i></div></template><p v-else class="muted">正在统计存储空间，第一次需要几分钟。</p>
          <ul v-if="data.shared_folders?.length" class="mo-shares"><li v-for="row in data.shared_folders" :key="row.share" :title="row.path"><span translate="no">{{ row.share }}</span><i aria-hidden="true"><b :style="{ width: `${Math.max(1, row.percent_of_total || 0)}%` }"></b></i><span class="num">{{ formatBytes(row.size_bytes) }}</span></li></ul>
        </section>
      </div>

      <section class="panel"><div class="panel-title"><h2>网络接口</h2><span>{{ networkSummary(data.network) }}</span></div>
        <div v-if="adapters.length" class="admin-table-wrap"><table class="admin-table mo-table"><thead><tr><th>接口</th><th>类型</th><th>状态</th><th>链路</th><th class="num">下载</th><th class="num">上传</th></tr></thead><tbody><tr v-for="row in adapters" :key="row.key"><td data-label="接口" translate="no">{{ row.name }}</td><td data-label="类型">{{ row.kind }}</td><td data-label="状态"><span class="tone-label" :data-tone="row.up === 'up' ? 'ok' : 'muted'">{{ linkLabel(row.up) }}</span></td><td data-label="链路">{{ row.link }}</td><td data-label="下载" class="num">{{ rate(row.rx) }}</td><td data-label="上传" class="num">{{ rate(row.tx) }}</td></tr></tbody></table></div><p v-else class="muted">没有识别到可用的网络接口。</p>
      </section>

      <section v-if="data.fans?.length" class="panel"><div class="panel-title"><h2>风扇</h2></div><ul class="mo-fans"><li v-for="(fan, index) in data.fans" :key="fan.fan_uid || index"><span>{{ fanName(fan, index) }}</span><b class="num">{{ Math.round(fan.rpm) }}<small>转/分</small></b></li></ul></section>

      <section v-if="data.pcie_devices?.length" class="panel"><div class="panel-title"><h2>PCIe 扩展卡</h2><span>{{ data.pcie_devices.length }} 个</span></div>
        <div class="mo-cards"><article v-for="(device, index) in data.pcie_devices" :key="`${device.bdf}-${index}`"><header><strong translate="no">{{ device.model || '未知设备' }}</strong><span>{{ device.category || '扩展设备' }}</span></header><p>{{ [device.slot, device.driver, device.link, pcieDeviceInterfaces(data, device)].filter(Boolean).join(' · ') }}</p><dl v-if="pcieDeviceStats(data, device).length"><div v-for="stat in pcieDeviceStats(data, device)" :key="stat.key"><dt>{{ stat.label }}</dt><dd class="num">{{ stat.display }}</dd></div></dl><p v-else>{{ pcieNoMetricMessage(data, device) }}</p></article></div>
        <div v-if="livePcie.length" class="mo-charts inner"><section v-for="item in livePcie" :key="item.key"><h3>{{ item.title }}</h3><LineChart :series="item.series" :unit="item.unit" :max="item.max || null" :label="item.title" /></section></div>
      </section>

      <section v-if="data.processes?.length" class="panel"><div class="panel-title"><h2>占用最高的进程</h2><span>按 CPU 排序</span></div>
        <div class="admin-table-wrap"><table class="admin-table mo-table"><thead><tr><th>进程</th><th>用户</th><th class="num">CPU</th><th class="num">内存</th><th>命令</th></tr></thead><tbody><tr v-for="row in data.processes" :key="`${row.pid}-${row.process}`"><td data-label="进程" translate="no">{{ row.process }}<span class="cell-sub">PID {{ row.pid }}</span></td><td data-label="用户" translate="no">{{ row.user }}</td><td data-label="CPU" class="num">{{ Number(row.cpu_percent || 0).toFixed(1) }}%</td><td data-label="内存" class="num">{{ formatBytes(row.rss_bytes) }}</td><td data-label="命令" class="mono mo-command" translate="no" :title="row.command">{{ row.command }}</td></tr></tbody></table></div>
      </section>
    </template>

    <template v-else>
      <p v-if="history && !history.recording" class="mo-note">历史记录已关闭，下面只有关闭之前的数据。<RouterLink v-if="hasRole('operator')" to="/settings/history">重新打开</RouterLink></p>
      <div v-if="loading && !history" class="center-screen"><div class="spinner" role="status" aria-label="正在加载"></div></div>
      <p v-else-if="history && !hasHistory" class="panel muted">这段时间还没有历史数据。刚开始记录时，过几分钟再来看。</p>
      <div v-else class="mo-charts" :aria-busy="loading"><section v-for="item in charts" :key="item.key" class="panel"><div class="panel-title"><h2>{{ item.title }}</h2></div><LineChart :series="item.series" :unit="item.unit" :min="item.min ?? null" :max="item.max || null" :label="item.title" /></section></div>
    </template>
  </div>
</template>

<style>
.page-tabs button { min-height: 40px; padding: 0 18px; border: 0; border-radius: 22px; background: none; color: inherit; font-size: 15px; white-space: nowrap; }
.page-tabs button.on { background: var(--skin-surface-strong); font-weight: 600; } :root[data-scheme="dark"] .page-tabs button.on { background: var(--skin-accent); color: var(--on-accent); } :root[data-design="grid"] .page-tabs button { border-radius: 0; } :root[data-design="keys"] .page-tabs button { border-radius: 6px; } :root[data-design="keys"] .page-tabs button.on { background: var(--nav-on); color: var(--nav-on-text); box-shadow: 0 1px 2px rgba(0, 0, 0, .35); }
.monitor .panel + .panel { margin-top: 0; } .monitor { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; } .monitor .page-head { margin-bottom: 6px; }
.mo-charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(460px, 100%), 1fr)); gap: 16px; } .mo-charts.inner { margin-top: 18px; } .mo-charts h3 { margin-bottom: 6px; font-size: 15px; font-weight: 600; } .mo-charts .panel { min-width: 0; }
.mo-live header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; } .mo-live header b { font-size: 26px; line-height: 1.2; font-weight: 600; } .mo-live header b small { margin-left: 4px; font-size: 14px; font-weight: 400; } .mo-live header > span > small { margin-right: 14px; color: var(--skin-muted); font-size: 14px; } .mo-two { display: flex; gap: 18px; } .mo-live .mo-two b { font-size: 19px; white-space: nowrap; } .mo-two .up { color: var(--line-2); }
.mo-plot { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 10px; margin-top: 16px; font-size: 12px; color: var(--skin-muted); } .mo-plot ol { display: flex; flex-direction: column; justify-content: space-between; margin: -9px 0; padding: 0; list-style: none; text-align: right; } .mo-plot > p { grid-column: 2; display: flex; justify-content: space-between; }
.mo-area { position: relative; border-bottom: 1px solid var(--skin-border-soft); background: linear-gradient(var(--skin-border-soft) 1px, transparent 1px) 0 0 / 100% 50%; } .mo-area .over { position: absolute; inset: 0; }
.mo-pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(460px, 100%), 1fr)); gap: 16px; } .mo-pair .panel { min-width: 0; }
.mo-used { display: flex; justify-content: space-between; } .mo-bar { height: 12px; margin: 8px 0 18px; border-radius: 6px; background: var(--track); overflow: hidden; } .mo-bar i { display: block; height: 100%; border-radius: 6px; background: var(--line); transition: width 1.6s ease; } :root[data-design="grid"] .mo-bar, :root[data-design="grid"] .mo-bar i { border-radius: 0; }
.mo-shares { display: grid; gap: 8px; max-height: 320px; margin: 0; padding: 0; overflow-y: auto; list-style: none; font-size: 14px; } .mo-shares li { display: grid; grid-template-columns: minmax(80px, 30%) minmax(0, 1fr) 82px; align-items: center; gap: 12px; } .mo-shares li > span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .mo-shares li > span:last-child { text-align: right; } .mo-shares i { height: 6px; border-radius: 3px; background: var(--track); overflow: hidden; } .mo-shares b { display: block; height: 100%; border-radius: 3px; background: var(--line); }
.mo-fans { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 12px 24px; margin: 0; padding: 0; list-style: none; } .mo-fans span { display: block; color: var(--skin-muted); font-size: 14px; } .mo-fans b { font-size: 22px; font-weight: 600; } .mo-fans small { margin-left: 5px; font-size: 13px; font-weight: 400; }
.mo-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr)); gap: 12px; } .mo-cards article { padding: 16px; border-radius: min(var(--skin-radius), 18px); background: var(--skin-nav-active); } .mo-cards header { display: flex; justify-content: space-between; gap: 12px; } .mo-cards p, .mo-cards header span { color: var(--skin-muted); font-size: 14px; } .mo-cards dl { display: grid; grid-template-columns: repeat(auto-fill, minmax(100px, 1fr)); gap: 10px; margin-top: 12px; } .mo-cards dt { color: var(--skin-muted); font-size: 13px; } .mo-cards dd { font-weight: 600; }
.mo-command { max-width: 420px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .mo-note { padding: 12px 18px; border-radius: min(var(--skin-radius), 18px); background: var(--skin-surface); } .mo-note a { margin-left: 8px; color: var(--skin-accent); font-weight: 600; }
.monitor .muted a { margin: 0 4px; color: var(--skin-accent); }
@media (max-width: 860px) { .mo-table td[data-label] { grid-column: 1 / -1; display: flex; justify-content: space-between; gap: 16px; text-align: right; } .mo-table td[data-label]::before { content: attr(data-label); flex: none; color: var(--skin-muted); font-family: var(--font); } .mo-table td .cell-sub { margin: 0 0 0 8px; } .mo-command { max-width: none; } }
</style>
