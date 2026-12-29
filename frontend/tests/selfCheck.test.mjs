import assert from 'node:assert/strict'
import { test } from 'node:test'
import { reportText, selfCheck, troubles } from '../src/lib/selfCheck.js'

const summary = {
  cpu_percent: 20, cpu_average_percent: 18, memory_percent: 40, memory_used_bytes: 4e9, memory_total_bytes: 1e10, cpu_temperature: 52, system_temperature: 38,
  disks: [{ disk_id: '1', temperature: 36 }], disk_inventory: [{ disk_id: '1' }], fans: [{ fan_type: 'cpu', channel: '1', rpm: 1240.4, source: 'snmp' }],
  volumes: [{ volume: 'CACHEDEV1_DATA', name: '家庭照片', used_bytes: 1e12, total_bytes: 2e12, used_percent: 50 }],
  pcie_devices: [{ bdf: '0000:03:00.0', category: 'GPU', vendor: 'NVIDIA', model: 'NVIDIA T400 4GB', driver: 'nvidia' }], pcie_other: [],
  hardware: [{ metric: 'qnap_pcie_gpu_utilization_percent', labels: { bdf: '0000:03:00.0' }, value: 37 }],
  collectors: { qnap: { ok: true, sample_count: 6 } }, network: { interface: 'eth0', speed_mbps: 2500 },
}
const diagnostics = { snmp: { ok: true, code: 'ok', host: '192.168.1.5' }, mounts: [{ key: 'host_proc', ok: true }], privileged: true, docker_socket: { ok: true } }
const figures = { cpu: { active: 'busy', rows: [{ key: 'busy', average: 18 }], reported: { average: 19 } }, memory: { active: 'cache', rows: [{ key: 'cache', percent: 40 }, { key: 'all', percent: 90 }], reported: { percent: 41 } } }
const desktop = { containers: { a: { state: 'running' }, b: { state: 'exited' } }, others: [{ state: 'exited', name: 'secret-name' }], operations: { nodes: ['local'] } }

test('a healthy NAS has nothing to look at', () => {
  const sections = selfCheck({ summary, diagnostics, figures, desktop, panels: [{ provider_name: 'Emby', enabled: true, state: 'online' }, { provider_name: 'Plex', enabled: false }] })
  assert.equal(troubles(sections), 0)
  const text = reportText('QNAP Monitoring', sections)
  assert.match(text, /显卡: NVIDIA T400 4GB, nvidia, 37\.0%/)
  assert.match(text, /已停止: 2/)
  assert.match(text, /Emby: 在线/)
  assert.doesNotMatch(text, /Plex|192\.168|家庭照片|secret-name|CACHEDEV/)
})

test('what is missing comes with what to do, and messages lose their addresses', () => {
  const sections = selfCheck({
    summary: { ...summary, cpu_temperature: null, fans: [], disks: [], hardware: [{ metric: 'qnap_pcie_nvidia_telemetry_available', value: 0, labels: { status: 'package_missing' } }] },
    diagnostics: { ...diagnostics, snmp: { ok: false, code: 'refused' }, privileged: false },
    figures: { ...figures, memory: { ...figures.memory, reported: { percent: 60 } } }, desktop: { ...desktop, operations: { nodes: [] } },
    panels: [{ provider_name: 'Emby', enabled: true, state: 'offline', error: 'http://192.168.1.5:8096 没有回答' }],
  })
  assert.equal(troubles(sections), 9)
  const text = reportText('x', sections)
  assert.match(text, /CPU 温度: 没有读到 \(这一项主要靠 SNMP 读取/)
  assert.match(text, /NVIDIA GPU Driver 应用/)
  assert.match(text, /相差超过 5%/)
  assert.doesNotMatch(text, /192\.168/)
})

test('older or partial answers do not break it', () => {
  assert.ok(selfCheck({ summary: {} }).length)
})
