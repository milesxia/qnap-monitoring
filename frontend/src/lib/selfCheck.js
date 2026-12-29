// The self-check: every reading of the panel in one list, with what is missing and what to do about it.
// The copied text is meant to be shown to others, so it holds no address, host name, share or container name.
import { cardCategory, cardFigures, pcieNoMetricMessage } from '../monitor/pcie.js'
import { formatBytes } from './format.js'

// What each SNMP probe outcome means and what to do in QTS.
export const SNMP_HELP = {
  ok: 'NAS 正常响应 SNMP 查询，温度、风扇和硬盘数据可以正常采集。',
  not_configured: '没有设置 NAS_IP。请在部署文件的环境变量中填写这台 NAS 的局域网 IP，然后重新创建容器。',
  timeout: 'NAS 没有响应 SNMP 查询。最常见的原因是 SNMP 没有开启，或者团体名不一致：在 QTS 的“控制台 → 网络和文件服务 → SNMP”中勾选“启用 SNMP 服务”，选择 SNMP V1/V2，并确认团体名（Community）与部署文件中的 SNMP_COMMUNITY 完全一致。',
  refused: 'NAS 拒绝了 SNMP 请求，SNMP 服务很可能没有开启。请在 QTS 的“控制台 → 网络和文件服务 → SNMP”中启用 SNMP 服务（V1/V2）。',
  dns_failed: 'NAS_IP 无法解析，请改填 NAS 的局域网 IP 地址。',
  network_error: '无法访问 NAS_IP 所指的地址，请确认 IP 是否正确、容器能否访问这台 NAS。',
  invalid_response: '收到了无法识别的响应，请确认 NAS_IP 指向的是这台 NAS，并且 SNMP 端口为 161。',
  snmp_error: 'NAS 返回了 SNMP 错误，请在 QTS 中检查 SNMP 设置，确认使用 V1/V2。',
}
export const MOUNT_NAMES = { host_proc: 'CPU、内存与进程数据', host_sys: '硬件传感器与网卡数据', host_config: 'QTS 型号与配置信息', share: '共享文件夹与 Compose 项目扫描' }
export const COLLECTORS = { qnap: 'QNAP SNMP', host: '宿主机', realtime: '实时资源', process: '进程', pcie: 'PCIe', fan: '风扇' }
const MEMORY = { cache: '不算缓存', cache_slab: '不算缓存和系统可回收部分', kernel: 'Linux 估算', all: '连缓存一起算', reported: '直接用 QTS 报的数' }
// The same ways as rows of their own, so that the right one can be told from the copied text.
const MEMORY_ROWS = { cache: '内存，不算缓存', cache_slab: '内存，再减去可回收部分', kernel: '内存，Linux 估算', all: '内存，连缓存一起算' }
const CPU = { busy: '不算等硬盘的时间', busy_iowait: '算上等硬盘的时间' }

const known = (value) => value !== null && value !== undefined && Number.isFinite(Number(value))
const percent = (value) => (known(value) ? `${Number(value).toFixed(1)}%` : '—')
const degrees = (value) => `${Math.round(Number(value))}°C`

function readings(summary, figures, snmpOk) {
  const rows = []
  const add = (label, value, tone = 'ok', note = '') => rows.push({ label, value, tone, note })
  // How far the panel is from what QTS reports itself; both one-minute or slow figures.
  const against = (mine, theirs) => (!known(theirs) || !known(mine) ? ['ok', ''] : Math.abs(mine - theirs) <= 5 ? ['ok', '和 QTS 自己报的数一致'] : ['warn', '和 QTS 自己报的数相差超过 5%，可以在“监控 → 和 QTS 核对”里换一种算法'])

  const cpu = figures?.cpu
  const cpuNow = cpu?.rows?.find((row) => row.key === cpu.active)
  if (known(summary.cpu_percent)) {
    const [tone, note] = against(cpuNow?.average, cpu?.reported?.average)
    add('CPU（1 分钟平均）', [percent(cpuNow?.average ?? summary.cpu_average_percent), cpu?.reported && `QTS ${percent(cpu.reported.average)}`].filter(Boolean).join(' / '), tone, note)
    if (cpu) add('CPU 算法', CPU[cpu.active] || cpu.active, 'muted')
  } else add('CPU（1 分钟平均）', '没有读到', 'bad', '请确认容器挂载了 /proc。')

  const memory = figures?.memory
  if (known(summary.memory_percent)) {
    const [tone, note] = against(summary.memory_percent, memory?.reported?.percent)
    add('内存', [percent(summary.memory_percent), memory?.reported && `QTS ${percent(memory.reported.percent)}`].filter(Boolean).join(' / ') + `, ${formatBytes(summary.memory_used_bytes)} / ${formatBytes(summary.memory_total_bytes)}`, tone, note)
    if (memory) add('内存算法', MEMORY[memory.active] || memory.active, 'muted')
    for (const row of memory?.rows || []) if (row.key !== memory.active) add(MEMORY_ROWS[row.key] || row.key, percent(row.percent), 'muted')
  } else add('内存', '没有读到', 'bad', '请确认容器挂载了 /proc。')

  const viaSnmp = snmpOk ? 'NAS 没有报出这一项。' : '这一项主要靠 SNMP 读取，请看下面的 SNMP。'
  add('CPU 温度', known(summary.cpu_temperature) ? degrees(summary.cpu_temperature) : '没有读到', known(summary.cpu_temperature) ? 'ok' : 'warn', known(summary.cpu_temperature) ? '' : viaSnmp)
  add('系统温度', known(summary.system_temperature) ? degrees(summary.system_temperature) : '没有读到', known(summary.system_temperature) ? 'ok' : 'warn', known(summary.system_temperature) ? '' : viaSnmp)
  const disks = (summary.disks || []).filter((disk) => known(disk.temperature))
  add('硬盘温度', disks.length ? disks.map((disk) => `${disk.disk_id}: ${degrees(disk.temperature)}`).join(', ') : '没有读到', disks.length ? 'ok' : 'warn', disks.length ? '' : viaSnmp)
  const bays = (summary.disk_inventory || []).length
  if (bays) add('硬盘数量', String(bays))
  const fans = summary.fans || []
  add('风扇', fans.length ? fans.map((fan) => `${fan.fan_type || 'fan'} ${fan.channel || ''} ${Math.round(fan.rpm)} RPM (${fan.source || '?'})`.replace(/\s+/g, ' ')).join(', ') : '没有读到', fans.length ? 'ok' : 'warn', fans.length ? '' : viaSnmp)

  const volumes = summary.volumes || []
  if (volumes.length) volumes.forEach((volume, index) => add(`存储卷 ${index + 1}`, `${formatBytes(volume.used_bytes)} / ${formatBytes(volume.total_bytes)}, ${percent(volume.used_percent)}`))
  else add('存储卷', '没有读到', 'warn', '请确认容器挂载了 /share。')

  const cards = [...(summary.pcie_devices || []), ...(summary.pcie_other || [])]
  const graphics = cards.filter((card) => ['GPU', 'AI_Accelerator'].includes(card.category))
  for (const card of graphics) {
    const found = cardFigures(summary, card)
    const parts = [known(found.load) && percent(found.load), known(found.temperature) && degrees(found.temperature), known(found.memoryTotal) && formatBytes(found.memoryTotal)].filter(Boolean)
    add('显卡', [card.model, card.driver, ...parts].filter(Boolean).join(', '), parts.length ? 'ok' : 'warn', parts.length ? '' : pcieNoMetricMessage(summary, card))
  }
  if (!graphics.length) add('显卡', '没有发现', 'muted', '插着显卡却看不到时，请确认容器开启了特权模式并挂载了 /sys。')
  for (const card of (summary.pcie_devices || []).filter((entry) => !graphics.includes(entry))) add(cardCategory(card), [card.model, card.driver].filter(Boolean).join(', '))
  const network = summary.network
  if (network?.interface) add('网口', [network.interface, network.speed_mbps ? `${network.speed_mbps} Mbps` : ''].filter(Boolean).join(', '))
  return rows
}

function sources(summary, diagnostics) {
  const rows = []
  if (diagnostics) {
    const { snmp } = diagnostics
    rows.push({ label: 'SNMP', value: snmp.ok ? '正常' : snmp.code === 'not_configured' ? '未配置' : '无响应', tone: snmp.ok ? 'ok' : 'warn', note: snmp.ok ? '' : SNMP_HELP[snmp.code] || '' })
    for (const mount of diagnostics.mounts) rows.push({ label: MOUNT_NAMES[mount.key] || mount.key, value: mount.ok ? '已挂载' : '未挂载', tone: mount.ok ? 'ok' : 'warn', note: mount.ok ? '' : '请按部署文件里的挂载补上，然后重新创建容器。' })
    rows.push({ label: '特权模式', value: diagnostics.privileged ? '已开启' : '未开启', tone: diagnostics.privileged ? 'ok' : 'warn', note: diagnostics.privileged ? '' : '未开启时读不到显卡数据和硬件接口上的风扇读数，其他数据不受影响。' })
    if (diagnostics.host_network) rows.push({ label: '连接其他容器', value: diagnostics.host_network === 'off' ? '只能从面板自己的网络' : '从 NAS 本机', tone: diagnostics.host_network === 'off' ? 'warn' : 'ok', note: diagnostics.host_network === 'off' ? 'QTS 可能会拦住面板访问别的容器，集成会超时。请按部署文件加上特权模式和 /proc 的挂载，然后重新创建容器。' : '' })
    rows.push({ label: 'Docker 连接', value: diagnostics.docker_socket.ok ? '已挂载' : '未挂载', tone: diagnostics.docker_socket.ok ? 'ok' : 'warn', note: diagnostics.docker_socket.ok ? '' : '请按部署文件里的挂载补上，然后重新创建容器。' })
  }
  for (const [name, item] of Object.entries(summary.collectors || {})) rows.push({ label: COLLECTORS[name] || name, value: item.ok ? `${item.sample_count} 项数据` : '没有数据', tone: item.ok ? 'ok' : 'warn', note: item.ok ? '' : item.last_error || '等待第一次采集' })
  return rows
}

function containers(desktop) {
  if (!desktop) return []
  const boxes = Object.values(desktop.containers || {}).filter((box) => box && (box.node_id || 'local') === 'local')
  const others = (desktop.others || []).filter((box) => (box.node_id || 'local') === 'local')
  const running = (box) => ['running', 'paused', 'restarting'].includes(box.state)
  const all = [...boxes, ...others]
  return [
    { label: '有格子的容器', value: String(boxes.length), tone: boxes.length ? 'ok' : 'warn', note: boxes.length ? '' : '有网页的容器会在启动后几分钟内出现。' },
    { label: '没有格子的容器', value: String(others.length), tone: 'muted', note: '' },
    { label: '已停止', value: String(all.filter((box) => !running(box)).length), tone: 'muted', note: '' },
    { label: '在首页启动和停止', value: desktop.operations?.nodes?.includes('local') ? '可以' : '不可以', tone: desktop.operations?.nodes?.includes('local') ? 'ok' : 'warn', note: desktop.operations?.nodes?.includes('local') ? '' : '需要在部署文件里把 QNAP_DOCKER_ENABLED 和 QNAP_DOCKER_MUTATIONS_ENABLED 设为 true。' },
  ]
}

const services = (panels) => (panels || []).filter((row) => row.enabled).map((row) => ({
  label: row.provider_name || row.provider_id, value: row.state === 'online' ? '在线' : row.state === 'degraded' ? '部分数据没有读到' : row.state === 'offline' ? '连不上' : '正在连接',
  tone: row.state === 'online' ? 'ok' : row.state === 'unknown' ? 'muted' : 'warn', note: (typeof row.error === 'string' ? row.error : row.error?.message) || '',
}))

export function selfCheck({ summary, diagnostics, figures, desktop, panels }) {
  return [
    { title: '读数', rows: readings(summary, figures, Boolean(diagnostics?.snmp.ok)) },
    { title: '数据来源', rows: sources(summary, diagnostics) },
    { title: '容器', rows: containers(desktop) },
    { title: '服务面板', rows: services(panels) },
  ].filter((section) => section.rows.length)
}

export const troubles = (sections) => sections.flatMap((section) => section.rows).filter((row) => row.tone === 'warn' || row.tone === 'bad').length

// Addresses can hide in the messages of services; they are not part of the report.
const ADDRESS = /\b[a-z][a-z0-9+.-]*:\/\/\S+|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b/gi
export function reportText(heading, sections) {
  const mark = { ok: '[OK]', muted: '[--]', warn: '[!!]', bad: '[!!]' }
  const lines = [heading]
  for (const section of sections) {
    lines.push('', `## ${section.title}`)
    for (const row of section.rows) lines.push(`${mark[row.tone]} ${row.label}: ${row.value}${row.note ? ` (${row.note})` : ''}`)
  }
  return lines.join('\n').replace(ADDRESS, '***')
}
