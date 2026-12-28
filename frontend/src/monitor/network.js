// Words for the network path the NAS is using.
const members = (value) => String(value || '').split(',').map((item) => item.trim()).filter(Boolean)
const LINK = { up: '已连接', down: '未连接' }

export const linkSpeed = (mbps) => (mbps >= 1000 ? `${Number((mbps / 1000).toFixed(1))} Gbps` : `${Math.round(mbps)} Mbps`)
export const linkLabel = (state) => LINK[state] || '状态未知'

// "Adapter 1" in the collector is the socket marked 1 on the back of the NAS.
export function portName(row, index = 0) {
  const number = /(\d+)\s*$/.exec(String(row?.adapter || row?.adapter_name || ''))
  return number ? `网口 ${number[1]}` : row?.interface || `网口 ${index + 1}`
}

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
  const label = network.adapter_name ? `${portName(network)}（${network.interface}）` : network.interface
  return `正在使用 ${label}${network.speed_mbps ? `，${linkSpeed(network.speed_mbps)}` : ''}`
}
