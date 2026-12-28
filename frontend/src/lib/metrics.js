// One shared source of system figures for the home page and the monitor page.
// Polling runs only while a page that shows them is open and visible.
import { computed, reactive, ref } from 'vue'
import { apiGet } from './api.js'

export const INTERVAL_MS = 5000
export const POINTS = 62 // five minutes, plus what is sliding in and out
export const summary = ref(null)
export const loadError = ref('')
// Series for the moving charts, oldest first; null where nothing was measured.
export const series = reactive({ cpu: [], memory: [], rx: [], tx: [], temp: [], fan: [] })
export const recent = reactive([]) // points with everything, for the monitor charts
const RECENT = 120
let users = 0
let timer = 0
let lastTs = 0
let seeding = null // one request, however many places ask for figures at once

const number = (value) => (value === null || value === undefined || !Number.isFinite(Number(value)) ? null : Number(value))

function push(point) {
  for (const key of Object.keys(series)) {
    series[key].push(point[key] ?? null)
    if (series[key].length > POINTS) series[key].splice(0, series[key].length - POINTS)
  }
}

export const diskKey = (row, index) => String(row.disk_id || row.disk_model || row.disk_description || index)
export const diskName = (row, index) => `硬盘 ${row.disk_id || index + 1}`

// The fan collector names fans in Chinese; writing the names here again puts
// them into the English catalogue, for the saved charts too.
export function fanName(row, index) {
  const name = String(row.fan_name || '')
  const system = /^系统风扇 (\d+)$/.exec(name)
  if (system) return `系统风扇 ${system[1]}`
  const cpu = /^CPU ?风扇 ?(\d*)$/.exec(name)
  if (cpu) return cpu[1] ? `CPU风扇 ${cpu[1]}` : 'CPU风扇'
  const card = /^(.+) · 风扇 (\d+)$/.exec(name)
  if (card) return `${card[1]} · 风扇 ${card[2]}`
  return name || `风扇 ${index + 1}`
}

// One temperature per card, although a graphics card reports it twice.
const CARD_TEMPERATURES = ['qnap_pcie_sensor_temperature_celsius', 'qnap_pcie_storage_temperature_celsius', 'qnap_pcie_gpu_temperature_celsius']
function cardTemperatures(data) {
  const cards = {}
  for (const name of CARD_TEMPERATURES) for (const item of data.hardware || []) if (item.metric === name && item.value > 0) cards[item.labels?.bdf || ''] = { name: item.labels?.model || '扩展卡', value: number(item.value) }
  return cards
}
const named = (rows) => Object.fromEntries(Object.entries(rows || {}).map(([id, [name, value]]) => [id, { name, value }]))

function pointFrom(data) {
  const temps = {}
  for (const [index, row] of (data.disks || []).entries()) temps[diskKey(row, index)] = { name: diskName(row, index), value: number(row.temperature) }
  const fans = {}
  for (const [index, row] of (data.fans || []).entries()) fans[String(row.fan_uid || index)] = { name: fanName(row, index), value: number(row.rpm) }
  const hardware = {}
  for (const [index, item] of (data.hardware || []).entries()) {
    const labels = item.labels || {}
    const key = [item.metric, labels.bdf, labels.slot, labels.model, labels.interface, labels.device, labels.channel, index].filter(Boolean).join('|')
    hardware[key] = { metric: item.metric, labels, value: number(item.value) }
  }
  const speeds = Object.values(fans).map((item) => item.value).filter((value) => value !== null)
  return {
    ts: Number(data.realtime_sample_timestamp || data.server_time) * 1000,
    cpu: number(data.cpu_percent), memory: number(data.memory?.percent),
    rx: number(data.network?.rx_bps), tx: number(data.network?.tx_bps),
    temp: number(data.cpu_temperature) ?? number(data.system_temperature),
    fan: speeds.length ? Math.max(...speeds) : null,
    cpuTemp: number(data.cpu_temperature), systemTemp: number(data.system_temperature), disks: temps, fans, hardware, cards: cardTemperatures(data),
  }
}

async function seed() {
  try {
    const data = await apiGet('/api/dashboard/recent')
    for (const item of data?.points || []) {
      const point = { ts: item.ts * 1000, cpu: item.cpu, memory: item.memory, rx: item.rx, tx: item.tx, temp: item.cpu_temp ?? item.system_temp, fan: item.fan, cpuTemp: item.cpu_temp, systemTemp: item.system_temp, hardware: {}, cards: named(item.cards),
        disks: Object.fromEntries(Object.entries(item.disks || {}).map(([id, value]) => [id, { name: `硬盘 ${id}`, value }])),
        fans: Object.fromEntries(Object.entries(item.fans || {}).map(([id, [name, value]], index) => [id, { name: fanName({ fan_name: name }, index), value }])) }
      recent.push(point)
      push(point)
      lastTs = point.ts
    }
  } catch {
    seeding = null
  }
}

let running = null
export function refresh() {
  running ||= read().finally(() => { running = null })
  return running
}

async function read() {
  try {
    seeding ||= seed()
    await seeding
    const data = await apiGet('/api/dashboard/summary')
    summary.value = data
    loadError.value = ''
    const point = pointFrom(data)
    // The charts slide one step per request, so every answer adds one point.
    push(point)
    if (point.ts !== lastTs) {
      recent.push(point)
      if (recent.length > RECENT) recent.splice(0, recent.length - RECENT)
      lastTs = point.ts
    }
  } catch (error) {
    if (error.status !== 401) loadError.value = error.message
  }
}

function onVisible() {
  if (users && document.visibilityState === 'visible') refresh()
}

export function watchMetrics() {
  users += 1
  if (users === 1) {
    refresh()
    timer = window.setInterval(() => { if (document.visibilityState === 'visible') refresh() }, INTERVAL_MS)
    document.addEventListener('visibilitychange', onVisible)
  }
}

export function unwatchMetrics() {
  users = Math.max(0, users - 1)
  if (!users) {
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', onVisible)
  }
}

export function clearMetrics() {
  summary.value = null
  recent.splice(0)
  for (const key of Object.keys(series)) series[key].splice(0)
  lastTs = 0
  seeding = null
}

// What the six system panels show, ready to print.
export const system = computed(() => {
  const data = summary.value || {}
  const temp = number(data.cpu_temperature) ?? number(data.system_temperature)
  const fans = (data.fans || []).map((row) => number(row.rpm)).filter((value) => value !== null && value > 0)
  const inventory = data.disk_inventory?.length ? data.disk_inventory : data.disks || []
  const disks = inventory.slice(0, 8).map((row, index) => {
    const id = row.disk_id || index + 1
    const heat = (data.disks || []).find((item) => String(item.disk_id) === String(row.disk_id))
    return { id, temp: number(heat?.temperature ?? row.temperature), health: diskHealth(row.status) }
  })
  return {
    ready: Boolean(summary.value),
    cpu: number(data.cpu_percent), cpuAverage: number(data.cpu_average_percent), tempOf: number(data.cpu_temperature) !== null ? 'cpu' : 'system', memory: number(data.memory?.percent), memoryUsed: number(data.memory?.used_bytes), memoryTotal: number(data.memory?.total_bytes),
    temp, fan: fans.length ? Math.max(...fans) : null,
    rx: number(data.network?.rx_bps), tx: number(data.network?.tx_bps),
    disks,
    storage: data.storage?.ready ? number(data.storage.used_percent) : null,
    storageUsed: number(data.storage?.used_bytes), storageTotal: data.storage?.ready ? number(data.storage.total_bytes) : null,
    uptime: number(data.uptime_seconds),
    device: data.device_name || data.device?.hostname || 'QNAP NAS', model: data.device?.model || '',
    collectorsOk: data.core_collectors_ok !== false,
  }
})

// QTS reports health as a number, an English word or a Chinese word.
export function diskHealth(status) {
  const raw = String(status ?? '').trim()
  if (!raw) return { tone: 'muted', label: '无数据' }
  if (/^(0|good|normal|ready|ok|healthy|正常|良好)$/i.test(raw)) return { tone: 'ok', label: '良好' }
  if (/warning|degraded|rebuild|caution|警告|降级|重建/i.test(raw)) return { tone: 'warn', label: '警告' }
  if (/error|failed|failure|bad|critical|异常|错误|失败|-6|-9/i.test(raw)) return { tone: 'bad', label: '异常' }
  if (raw === '-5') return { tone: 'muted', label: '未安装' }
  if (raw === '-4') return { tone: 'muted', label: '状态未知' }
  return { tone: 'muted', label: raw }
}
