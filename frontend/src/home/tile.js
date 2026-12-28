// What a service tile says, from the card, its container, its node and its live data.
import { formatBytes, formatField } from '../lib/format.js'
import { runState } from '../lib/cardExtras.js'

// Fields that read well as the one big figure, with their words around the number.
const LEAD = {
  active_sessions: (value) => `${value} 人在看`,
  download_speed: (value) => `${formatBytes(value)}/s`,
  downloading_count: (value) => `下载中 ${value}`,
  download_count: (value) => `下载 ${value}`,
  torrent_count: (value) => `${value} 个任务`,
  online_count: (value) => `${value} 台在线`,
}
// A tile is "at work" when one of these is above zero, or its container is busy.
const WORK = ['active_sessions', 'transcoding_sessions', 'download_speed', 'upload_speed', 'downloading_count', 'transfer_queue_count']
const BUSY_CPU = 5
const STATES = { online: ['ok', '在线'], degraded: ['warn', '部分异常'], offline: ['bad', '离线'] }
const tones = { ok: 'ok', warn: 'warn', error: 'bad', muted: 'muted' }

const percent = (value) => (typeof value === 'number' ? `${value < 10 ? value.toFixed(1) : Math.round(value)}%` : '')

export function describeTile({ container, live, node }) {
  const run = runState(container)
  const state = { tone: run ? tones[run.tone] : 'muted', label: run?.label || '' }
  const running = container?.state === 'running'
  const cpu = running ? percent(container.cpu_percent) : ''
  const memory = running && typeof container.memory_bytes === 'number' ? formatBytes(container.memory_bytes) : ''
  const base = { state, cpu, memory, lead: '', detail: [], active: running && Number(container.cpu_percent) >= BUSY_CPU, stopped: ['exited', 'dead', 'created', 'removed'].includes(container?.state), spark: null }

  if (node) {
    if (node.missing) return { ...base, state: { tone: 'muted', label: '节点已不存在' }, stopped: true }
    const latest = node.latest || {}
    const online = node.status === 'online'
    return {
      ...base, state: online ? { tone: 'ok', label: '在线' } : { tone: 'bad', label: '离线' }, stopped: !online,
      lead: percent(latest.cpu) ? `CPU ${percent(latest.cpu)}` : '', spark: node.cpu || null,
      detail: [percent(latest.mem_percent) && `内存 ${percent(latest.mem_percent)}`, percent(latest.disk_percent) && `硬盘 ${percent(latest.disk_percent)}`].filter(Boolean),
      active: online && Number(latest.cpu) >= 50,
    }
  }
  if (live && !base.stopped) {
    const fields = live.fields || []
    const valueOf = (key) => fields.find((field) => field.key === key)?.value
    const main = fields.find((field) => LEAD[field.key] && Number(field.value) > 0) || fields.find((field) => field.value_type !== 'text') || null
    if (main) base.lead = LEAD[main.key] && Number(main.value) > 0 ? LEAD[main.key](main.value) : formatField(main)
    base.detail = fields.filter((field) => field !== main && field.value_type !== 'text').slice(0, 2).map((field) => `${field.label} ${formatField(field)}`)
    if (WORK.some((key) => Number(valueOf(key)) > 0)) base.active = true
    if (!run && STATES[live.state]) base.state = { tone: STATES[live.state][0], label: STATES[live.state][1] }
    else if (STATES[live.state] && live.state !== 'online') base.state = { tone: STATES[live.state][0], label: STATES[live.state][1] }
  }
  return base
}

// Columns a tile asks for: one with figures of its own gets two.
export function tileWidth(item, { live, node, card }) {
  if (item.size === 's') return 1
  if (item.size === 'w') return 2
  return node || live?.fields?.length || card?.settings?.node_monitor?.node_id ? 2 : 1
}
