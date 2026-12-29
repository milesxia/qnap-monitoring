// What the monitoring windows under the main figures show. Every reading says
// what it belongs to: a temperature without a name helps nobody.
import { computed } from 'vue'
import { turnSeconds } from '../../design/shapes.js'
import { formatUptime } from '../../lib/format.js'
import { diskHealth, fanName, summary } from '../../lib/metrics.js'
import { linkLabel, linkSpeed, networkSummary, portName } from '../../monitor/network.js'
import { shownWindows } from '../../lib/systemLayout.js'
import { cardCategory, cardFigures, pcieDeviceInterfaces, pcieDeviceStats, pcieNoMetricMessage } from '../../monitor/pcie.js'
import { rateParts, usedOfTotal } from '../figures.js'

export const WINDOWS = [
  ['main', '主要数据', '时间、CPU、内存、温度和网络'],
  ['temps', '温度', 'CPU、系统、显卡和每块硬盘'], ['fans', '风扇', '每一个风扇的转速'], ['cards', '显卡与扩展卡', '负载、显存、温度和功耗'], ['storage', '存储', '每个数据卷和共享文件夹的实际用量'],
  ['network', '网络接口', '每个网口的状态和速度'], ['processes', '占用最高的进程', '按 CPU 排序'], ['device', '设备', '型号、运行时间、负载和采集状态'],
]
const number = (value) => (value === null || value === undefined || !Number.isFinite(Number(value)) ? null : Number(value))
const rate = (value) => rateParts(value).join(' ').trim()

export function volumeName(row, index) {
  if (row.name) return row.name
  const found = /(\d+)_DATA$/.exec(row.volume || '')
  return `数据卷 ${found ? found[1] : index + 1}`
}

// Every temperature the NAS reports, each with its name.
export function temperatures(data) {
  const rows = []
  const add = (key, label, value, detail = '', hot = 80, health = null) => { if (number(value) > 0) rows.push({ key, label, detail, health, value: number(value), width: Math.min(100, (number(value) / hot) * 85), warm: number(value) >= hot }) }
  add('cpu', 'CPU', data.cpu_temperature, '', 85)
  add('system', '系统', data.system_temperature, '', 65)
  for (const device of data.pcie_devices || []) {
    const figures = cardFigures(data, device)
    add(`card-${device.bdf}`, cardCategory(device), figures.temperature, device.model, 85)
  }
  const inventory = data.disk_inventory || []
  for (const [index, disk] of (data.disks || []).entries()) {
    const id = disk.disk_id || index + 1
    const known = inventory.find((row) => String(row.disk_id) === String(id)) || {}
    add(`disk-${id}`, `硬盘 ${id}`, disk.temperature, known.disk_model || disk.disk_model || '', 55, diskHealth(known.status ?? disk.status))
  }
  return rows
}

export function useWindows() {
  const data = computed(() => summary.value || {})
  const temps = computed(() => temperatures(data.value))
  const fans = computed(() => (data.value.fans || []).map((row, index) => ({ key: row.fan_uid || index, name: fanName(row, index), rpm: Math.round(row.rpm), turn: `${turnSeconds(row.rpm)}s` })))
  const cards = computed(() => (data.value.pcie_devices || []).map((device) => {
    const figures = cardFigures(data.value, device)
    const bars = [
      figures.load !== null && { key: 'load', label: '负载', text: `${Math.round(figures.load)}%`, width: figures.load },
      figures.memory !== null && { key: 'memory', label: '显存', text: figures.memoryTotal ? usedOfTotal(figures.memoryUsed, figures.memoryTotal) : `${Math.round(figures.memory)}%`, width: figures.memory },
    ].filter(Boolean)
    const stats = pcieDeviceStats(data.value, device).filter((item) => !['gpu-util', 'vram', 'ai-util', 'ai-mem'].includes(item.key))
    return { key: device.bdf, name: device.model || '未知设备', kind: cardCategory(device), detail: [device.slot && device.slot !== '未标记' ? `插槽 ${device.slot}` : '', pcieDeviceInterfaces(data.value, device)].filter(Boolean), bars, stats, message: bars.length || stats.length ? '' : pcieNoMetricMessage(data.value, device) }
  }))
  const volumes = computed(() => (data.value.volumes || []).map((row, index) => ({ key: row.volume, name: volumeName(row, index), text: usedOfTotal(row.used_bytes, row.total_bytes), free: row.free_bytes, percent: row.used_percent })))
  const shares = computed(() => {
    const rows = (data.value.shared_folders || []).slice(0, 6)
    const top = Math.max(1, ...rows.map((row) => row.size_bytes || 0))
    return rows.map((row) => ({ key: row.share, name: row.share, size: row.size_bytes, failed: Boolean(row.scan_state) && row.scan_state !== 'normal', width: ((row.size_bytes || 0) / top) * 100 }))
  })
  const moreShares = computed(() => Math.max(0, (data.value.shared_folders || []).length - shares.value.length))
  const network = computed(() => ({
    path: networkSummary(data.value.network),
    rows: (data.value.network_adapters || []).map((row, index) => {
      const up = (row.link_state || (row.link_up ? 'up' : 'down')) === 'up'
      return { key: row.interface, name: portName(row, index), detail: row.interface, up, state: up && row.speed_mbps ? linkSpeed(row.speed_mbps) : linkLabel(up ? 'up' : 'down'), down: rate(row.rx_bps), upload: rate(row.tx_bps) }
    }),
  }))
  const processes = computed(() => (data.value.processes || []).slice(0, 6).map((row) => ({ key: row.pid, name: row.process, cpu: number(row.cpu_percent) ?? 0, memory: row.rss_bytes })))
  const device = computed(() => {
    const bad = Object.values(data.value.collectors || {}).filter((item) => !item.ok).length
    const memory = data.value.memory || {}
    return [
      { key: 'model', label: '型号', value: data.value.device?.model || '—' }, { key: 'uptime', label: '已运行', value: formatUptime(data.value.uptime_seconds) },
      { key: 'load', label: '平均负载', value: [data.value.load1, data.value.load5, data.value.load15].map((value) => (number(value) === null ? '—' : number(value).toFixed(2))).join(' / ') },
      { key: 'memory', label: '可用内存', value: usedOfTotal(memory.available_bytes, memory.total_bytes) },
      { key: 'collectors', label: '数据采集', value: bad ? `${bad} 项异常` : '正常', tone: bad ? 'bad' : 'ok' },
    ]
  })
  const list = computed(() => shownWindows.value.map((id) => WINDOWS.find((item) => item[0] === id)).filter(Boolean).map(([id, title]) => ({ id, title })))
  return { data, list, temps, fans, cards, volumes, shares, moreShares, network, processes, device }
}
