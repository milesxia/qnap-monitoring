// Words for the network path the NAS is using.
const members = (value) => String(value || '').split(',').map((item) => item.trim()).filter(Boolean)
const LINK = { up: '已连接', down: '未连接' }

export const linkLabel = (state) => LINK[state] || '状态未知'

export function networkAggregateMembers(row) {
  return members(row?.members).join(' + ') || '—'
}

// "正在使用 Adapter 1（eth0），2500 Mbps"
export function networkSummary(network) {
  if (!network?.interface || network.interface === 'none') return '没有识别到连通的网络'
  if (network.is_aggregated || network.selection === 'link_aggregation' || network.interface_type === 'bond') {
    const list = members(network.members)
    return `正在使用链路聚合 ${network.interface}${list.length ? `（${list.join(' + ')}）` : ''}`
  }
  const name = network.adapter_name || network.alias || ''
  const label = name && name !== network.interface ? `${name}（${network.interface}）` : network.interface
  return `正在使用 ${label}${network.speed_mbps ? `，${Math.round(network.speed_mbps)} Mbps` : ''}`
}
