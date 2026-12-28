// PCIe cards: network adapters, GPUs, NVMe and AI accelerators. Only figures the
// NAS really reports are shown.
import { formatBytes } from '../lib/format.js'

const fixed = (value, digits = 1) => Number(value).toFixed(digits)
const rate = (value) => `${formatBytes(value)}/s`

export function pcieMetricTitle(item, index = 0) {
  const labels = item.labels || {}
  const prefix = labels.model || labels.interface || labels.device || ''
  const suffix = ({
    qnap_pcie_gpu_utilization_percent: 'GPU',
    qnap_pcie_accelerator_utilization_percent: 'AI',
    qnap_pcie_accelerator_memory_usage_percent: 'AI MEM',
    qnap_pcie_gpu_memory_usage_percent: '显存',
    qnap_pcie_gpu_encoder_percent: '编码器',
    qnap_pcie_gpu_decoder_percent: '解码器',
    qnap_pcie_gpu_temperature_celsius: '温度',
    qnap_pcie_sensor_temperature_celsius: '温度',
    qnap_pcie_gpu_fan_percent: '风扇',
    qnap_pcie_gpu_power_watts: '功耗',
    qnap_pcie_sensor_power_watts: '功耗',
    qnap_pcie_nic_receive_bits_per_second: '下载',
    qnap_pcie_nic_transmit_bits_per_second: '上传',
    qnap_pcie_storage_read_bytes_per_second: '读取',
    qnap_pcie_storage_write_bytes_per_second: '写入',
  })[item.metric] || item.metric || `指标 ${index + 1}`
  return prefix ? `${prefix} · ${suffix}` : suffix
}

function pcieMetricsForDevice(data, device, names) {
  const wanted = new Set(Array.isArray(names) ? names : [names])
  const bdf = String(device?.bdf || '').toLowerCase()
  return (data?.hardware || []).filter(item => {
    if (!wanted.has(item.metric)) return false
    if (!bdf) return true
    return String(item.labels?.bdf || '').toLowerCase() === bdf
  })
}

function pcieAggregate(data, device, names, mode = 'max') {
  const values = pcieMetricsForDevice(data, device, names)
    .map(item => Number(item.value))
    .filter(Number.isFinite)
  if (!values.length) return null
  if (mode === 'sum') return values.reduce((total, value) => total + value, 0)
  return Math.max(...values)
}

export function formatBitsRate(value) {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  const units = ['b/s', 'Kb/s', 'Mb/s', 'Gb/s', 'Tb/s']
  let current = Number(value), index = 0
  while (Math.abs(current) >= 1000 && index < units.length - 1) { current /= 1000; index++ }
  return `${current.toFixed(index && current < 100 ? 1 : 0)} ${units[index]}`
}

export function pcieDeviceInterfaces(data, device) {
  const values = pcieMetricsForDevice(data, device, [
    'qnap_pcie_nic_receive_bits_per_second',
    'qnap_pcie_nic_transmit_bits_per_second',
    'qnap_pcie_nic_speed_mbps',
  ]).map(item => item.labels?.interface).filter(Boolean)
  return [...new Set(values)].join(' + ')
}

export function pcieDeviceStats(data, device) {
  const stats = []
  const add = (key, label, value, display) => {
    if (value == null || !Number.isFinite(Number(value))) return
    stats.push({ key, label, display: display(value) })
  }
  add('gpu-util', 'GPU 负载', pcieAggregate(data, device, 'qnap_pcie_gpu_utilization_percent'), value => `${fixed(value)}%`)
  add('ai-util', 'AI', pcieAggregate(data, device, 'qnap_pcie_accelerator_utilization_percent'), value => `${fixed(value)}%`)
  add('ai-mem', 'AI MEM', pcieAggregate(data, device, 'qnap_pcie_accelerator_memory_usage_percent'), value => `${fixed(value)}%`)
  add('vram', '显存', pcieAggregate(data, device, 'qnap_pcie_gpu_memory_usage_percent'), value => `${fixed(value)}%`)
  add('encoder', '编码器', pcieAggregate(data, device, 'qnap_pcie_gpu_encoder_percent'), value => `${fixed(value)}%`)
  add('decoder', '解码器', pcieAggregate(data, device, 'qnap_pcie_gpu_decoder_percent'), value => `${fixed(value)}%`)
  const temperature = pcieAggregate(data, device, ['qnap_pcie_gpu_temperature_celsius', 'qnap_pcie_storage_temperature_celsius', 'qnap_pcie_sensor_temperature_celsius'])
  add('temperature', '温度', temperature, value => `${fixed(value)}°C`)
  const power = pcieAggregate(data, device, ['qnap_pcie_gpu_power_watts', 'qnap_pcie_sensor_power_watts'], 'sum')
  add('power', '功耗', power, value => `${fixed(value)} W`)
  add('gpu-fan', 'GPU 风扇', pcieAggregate(data, device, 'qnap_pcie_gpu_fan_percent'), value => `${fixed(value)}%`)
  add('sensor-fan', '风扇', pcieAggregate(data, device, 'qnap_pcie_sensor_fan_rpm'), value => `${fixed(value, 0)} RPM`)
  add('nic-rx', '下载', pcieAggregate(data, device, 'qnap_pcie_nic_receive_bits_per_second', 'sum'), formatBitsRate)
  add('nic-tx', '上传', pcieAggregate(data, device, 'qnap_pcie_nic_transmit_bits_per_second', 'sum'), formatBitsRate)
  add('nic-speed', '链路', pcieAggregate(data, device, 'qnap_pcie_nic_speed_mbps', 'sum'), value => (value >= 1000 ? `${Number((value / 1000).toFixed(1))} Gbps` : `${fixed(value, 0)} Mbps`))
  add('storage-read', '读取', pcieAggregate(data, device, 'qnap_pcie_storage_read_bytes_per_second', 'sum'), rate)
  add('storage-write', '写入', pcieAggregate(data, device, 'qnap_pcie_storage_write_bytes_per_second', 'sum'), rate)
  add('storage-capacity', '容量', pcieAggregate(data, device, 'qnap_pcie_storage_capacity_bytes', 'sum'), formatBytes)
  return stats.slice(0, 8)
}

// What kind of card it is, in plain words. The collector's own codes stay out of sight.
const CATEGORIES = { GPU: '显卡', 'NVMe/QM2': 'NVMe 硬盘', 'SATA/HBA': 'SATA 扩展卡', 'SAS/HBA': 'SAS 扩展卡', Ethernet_NIC: '网卡', Other_Network: '网卡', Network_Controller: '网卡', 'USB/Thunderbolt': 'USB/雷电卡', Fibre_Channel: '光纤通道卡', InfiniBand: 'InfiniBand 卡', 'Wi-Fi': '无线网卡', Wireless_Controller: '无线网卡', AI_Accelerator: 'AI 加速卡', Storage_Controller: '存储控制器', Multimedia_Device: '多媒体设备', Serial_Bus_Controller: '总线控制器', Encryption_Device: '加密卡', Instrumentation_Device: '信号处理设备' }
export function cardCategory(device) {
  const category = String(device?.category || '')
  return CATEGORIES[category] || (/[\u4e00-\u9fff]/.test(category) ? category : '扩展设备')
}

// The figures a card shows as bars or among the temperatures; null where it reports none.
export function cardFigures(data, device) {
  const read = (names, mode) => pcieAggregate(data, device, names, mode)
  return {
    load: read(['qnap_pcie_gpu_utilization_percent', 'qnap_pcie_accelerator_utilization_percent']),
    memory: read(['qnap_pcie_gpu_memory_usage_percent', 'qnap_pcie_accelerator_memory_usage_percent']),
    memoryUsed: read(['qnap_pcie_gpu_memory_used_bytes', 'qnap_pcie_accelerator_memory_used_bytes']), memoryTotal: read(['qnap_pcie_gpu_memory_total_bytes', 'qnap_pcie_accelerator_memory_total_bytes']),
    temperature: read(['qnap_pcie_gpu_temperature_celsius', 'qnap_pcie_storage_temperature_celsius', 'qnap_pcie_sensor_temperature_celsius']),
  }
}

export function hasHardwareMetric(data, names) {
  const wanted = new Set(Array.isArray(names) ? names : [names])
  return (data?.hardware || []).some(item => wanted.has(item.metric))
}

export function pcieNoMetricMessage(data, device) {
  if (String(device?.vendor || '').toUpperCase() !== 'NVIDIA') {
    return '已识别这张卡，驱动没有提供可以读取的数据。'
  }
  const telemetry = (data?.hardware || []).find(item => item.metric === 'qnap_pcie_nvidia_telemetry_available')
  if (!telemetry) return '已识别显卡，正在等待第一次读取。'
  if (Number(telemetry.value) > 0) return '已连接显卡驱动，正在等待数据。'
  const status = String(telemetry.labels?.status || '')
  const labels = {
    package_missing: '没有找到 QTS 的 NVIDIA GPU Driver 应用，请在 App Center 安装',
    binary_missing: '驱动里没有找到 nvidia-smi',
    execution_failed: 'nvidia-smi 运行失败，请确认容器开启了特权模式',
    empty_output: 'nvidia-smi 没有返回数据',
    parse_failed: '读不懂 nvidia-smi 返回的数据',
  }
  return `已识别 NVIDIA GPU，但${labels[status] || '暂时读不到数据'}。`
}

// Live and saved charts share one list. `history` is the group name of
// /api/history/dashboard; `metrics` are the live names behind it.
export const PCIE_CHARTS = [
  { key: 'gpu', history: 'pcie_gpu', title: '显卡／加速器负载与显存', unit: '%', max: 100, metrics: ['qnap_pcie_gpu_utilization_percent', 'qnap_pcie_gpu_memory_usage_percent', 'qnap_pcie_accelerator_utilization_percent', 'qnap_pcie_accelerator_memory_usage_percent', 'qnap_pcie_gpu_encoder_percent', 'qnap_pcie_gpu_decoder_percent'] },
  { key: 'temperature', history: 'pcie_temperature', title: 'PCIe 设备温度', unit: '°C', metrics: ['qnap_pcie_gpu_temperature_celsius', 'qnap_pcie_sensor_temperature_celsius'] },
  { key: 'fan', history: 'pcie_fan_percent', title: 'GPU 风扇百分比', unit: '%', max: 100, metrics: ['qnap_pcie_gpu_fan_percent'] },
  { key: 'power', history: 'pcie_power', title: 'PCIe 设备功耗', unit: 'W', metrics: ['qnap_pcie_gpu_power_watts', 'qnap_pcie_sensor_power_watts'] },
  { key: 'nic', history: 'pcie_nic', title: 'PCIe 网卡上传与下载', unit: 'bit/s', metrics: ['qnap_pcie_nic_receive_bits_per_second', 'qnap_pcie_nic_transmit_bits_per_second'] },
  { key: 'storage', history: 'pcie_storage', title: 'PCIe NVMe／存储设备读写', unit: 'B/s', metrics: ['qnap_pcie_storage_read_bytes_per_second', 'qnap_pcie_storage_write_bytes_per_second'] },
]
