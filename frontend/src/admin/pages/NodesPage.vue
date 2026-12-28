<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatBytes, formatDateTime, formatRelative, shortId } from '../../lib/format.js'
import { waitForAgentJob } from '../../lib/jobs.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'
import MiniChart from '../components/MiniChart.vue'
import SshCredentialFields from '../components/SshCredentialFields.vue'
import StepUpDialog from '../components/StepUpDialog.vue'

// xterm.js is only downloaded when a terminal is actually opened.
const TerminalOverlay = defineAsyncComponent(() => import('../components/TerminalOverlay.vue'))

const ACTIONS = { start: '启动', stop: '停止', restart: '重启' }
const ACTION_NOTES = { start: '容器将被启动。', stop: '容器停止后，它提供的服务将无法访问。', restart: '容器会先停止再启动，期间服务短暂中断。' }
const KEY_FILES = { 'ssh-ed25519': 'ed25519', 'ecdsa-sha2-nistp256': 'ecdsa', 'ecdsa-sha2-nistp384': 'ecdsa', 'ecdsa-sha2-nistp521': 'ecdsa', 'ssh-rsa': 'rsa', 'rsa-sha2-256': 'rsa', 'rsa-sha2-512': 'rsa' }
const REFRESH_MS = 20000

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const canOperate = computed(() => hasRole('operator'))

const nodes = ref([])
const loaded = ref(false)
const listError = ref('')
const refreshing = ref(false)
const showRevoked = ref(false)
const current = ref(null)
const view = ref('monitor')
const remote = reactive({ loading: false, error: '', containers: [], compose: [], info: null })
const monitor = reactive({ hours: 6, points: [], latest: null, loading: false, error: '' })
const credentialDays = ref(365)
const CREDENTIAL_CHOICES = [{ days: 90, name: '90 天' }, { days: 180, name: '180 天' }, { days: 365, name: '365 天' }, { days: 0, name: '不提醒' }]
const busy = ref({})
const logView = reactive({ open: false, title: '', text: '', loading: false })
const addOpen = ref(false)
const addBusy = ref(false)
const addError = ref('')
const form = reactive(blankForm())
const verify = reactive({ open: false, node: null, probe: null, typed: '', busy: false, error: '', result: null })
const credEdit = reactive({ open: false, node: null, creds: blankCreds(), busy: false, error: '' })
const keysView = reactive({ open: false, items: [], loading: false, error: '' })
const rotation = reactive({ open: false, node: null, result: null })
const terminal = reactive({ node: null, pending: null, stepUp: false })
const diagnosis = reactive({ open: false, node: null, loading: false, result: null, error: '' })

// What each diagnosis outcome means, with QNAP-specific steps where they help.
const DIAGNOSIS_HELP = {
  ssh_ok: 'SSH 服务正常响应。如果仍然连不上，通常是用户名、密钥或密码不对，或者主机指纹需要重新核对。QNAP 默认只允许管理员组账号通过 SSH 登录。',
  not_ssh: '端口有响应，但不是 SSH 服务。请确认节点设置里的端口号；QNAP 默认的 SSH 端口是 22，也可能在 QTS 里被改过。',
  connection_refused: '主机拒绝了连接，通常是 SSH 服务没有开启，或者端口不对。如果是 QNAP：在 QTS 的“控制台 → 网络和文件服务 → Telnet/SSH”中勾选“允许 SSH 连接”，并确认端口号与这里一致。',
  timed_out: '连接超时，主机可能已关机、不在同一网络，或者被防火墙拦截。如果是 QNAP，请检查 QuFirewall 是否允许面板所在的网段访问 SSH 端口。',
  network_unreachable: '网络不可达，请检查运行面板的主机能否访问这个地址。',
  connection_failed: '无法建立连接，请检查地址和端口。',
  ssh_dns_failed: '主机名无法解析，请改用 IP 地址，或检查局域网 DNS 设置。',
  ssh_dns_empty: '主机名没有解析到任何地址，请改用 IP 地址。',
  ssh_address_rejected: '这个地址不允许连接：回环、链路本地等地址出于安全原因被禁止。',
  ssh_metadata_address_rejected: '这个地址属于云平台元数据服务，出于安全原因被禁止。',
}
const files = reactive({ path: '', root: '', items: [], preview: null, uploading: false })
const enroll = reactive({ open: false, name: '', ttl: 900, busy: false, error: '', result: null })
const panelUrl = window.location.origin
let timer = null

const visibleNodes = computed(() => nodes.value.filter((node) => showRevoked.value || !node.revoked_at))
const revokedCount = computed(() => nodes.value.filter((node) => node.revoked_at).length)
const summaryText = computed(() => {
  const active = nodes.value.filter((node) => !node.revoked_at)
  if (!loaded.value) return '正在读取远程节点…'
  if (!active.length) return '还没有接入远程主机。'
  const online = active.filter((node) => nodeState(node).tone === 'ok').length
  return `${active.length} 个节点，${online} 个在线。`
})
const typedMatches = computed(() => Boolean(verify.probe) && verify.typed.trim() === verify.probe.fingerprint)
const keyCommand = computed(() => `ssh-keygen -lf /etc/ssh/ssh_host_${KEY_FILES[verify.probe?.key_type] || 'ed25519'}_key.pub`)
const enrollCommand = computed(() => (enroll.result ? `python3 agent.py enroll --panel-url ${panelUrl} --token ${enroll.result.token}` : ''))
const httpPanel = window.location.protocol !== 'https:'

function blankForm() {
  return { name: '', host: '', port: 22, username: '', creds: blankCreds(), docker_binary: 'docker', mutations_enabled: false, roots: '/share/Container' }
}

function blankCreds() {
  return { mode: 'managed', key_id: '', private_key: '', passphrase: '', password: '' }
}

function credentialBody(creds) {
  if (creds.mode === 'managed') return { key_id: creds.key_id }
  if (creds.mode === 'key') return { auth_method: 'key', private_key: creds.private_key, ...(creds.passphrase ? { passphrase: creds.passphrase } : {}) }
  return { auth_method: 'password', password: creds.password }
}

function nodeState(node) {
  if (node.revoked_at) return { tone: 'muted', label: '已吊销' }
  if (node.transport === 'ssh') {
    if (!node.host_key_fingerprint) return { tone: 'warn', label: '待核对指纹' }
    if (node.last_error_code) return { tone: 'error', label: '连接异常' }
    return node.status === 'online' ? { tone: 'ok', label: '在线' } : { tone: 'muted', label: '已配置' }
  }
  return node.status === 'online' ? { tone: 'ok', label: '在线' } : { tone: 'warn', label: '离线' }
}

// Agent secrets: how long until the reminder period runs out.
function credentialNote(node) {
  if (node.transport !== 'agent' || node.revoked_at || node.credential_days_left === null || node.credential_days_left === undefined) return null
  const left = node.credential_days_left
  if (left <= 0) return { tone: 'error', label: `密钥已到期 ${-left} 天` }
  if (left <= 14) return { tone: 'warn', label: `密钥 ${left} 天后到期` }
  return { tone: 'muted', label: `密钥还有 ${left} 天到期` }
}

const chartTimes = computed(() => monitor.points.map((point) => point.at))
const percentOf = (used, total) => monitor.points.map((point) => (point[used] !== null && point[total] ? Math.round((point[used] / point[total]) * 1000) / 10 : null))
const cpuSeries = computed(() => [{ name: 'CPU', color: 'var(--line)', values: monitor.points.map((point) => point.cpu) }])
const memorySeries = computed(() => [{ name: '内存', color: 'var(--line)', values: percentOf('mem_used', 'mem_total') }, { name: '硬盘', color: 'var(--line-2)', values: percentOf('disk_used', 'disk_total') }])
const networkSeries = computed(() => [{ name: '下载', color: 'var(--line)', values: monitor.points.map((point) => point.rx_rate) }, { name: '上传', color: 'var(--line-2)', values: monitor.points.map((point) => point.tx_rate) }])
const percentText = (value) => `${Math.round(value)}%`
const rateText = (value) => `${formatBytes(value)}/s`

async function loadMonitor() {
  const node = current.value
  if (!node) return
  monitor.loading = true
  monitor.error = ''
  try {
    const data = await apiGet(`/api/nodes/${node.node_id}/metrics?hours=${monitor.hours}`)
    monitor.points = data?.points || []
    monitor.latest = data?.latest || null
  } catch (failure) {
    monitor.error = failure.message
  } finally {
    monitor.loading = false
  }
}

function setHours(hours) {
  monitor.hours = hours
  loadMonitor()
}

async function addMonitorCard(node) {
  try {
    await apiPost('/api/navigation/cards', { title: node.name, settings: { node_monitor: { node_id: node.node_id } } })
    notify(`已把“${node.name}”的监控卡片加到首页`)
  } catch (failure) {
    notify(`添加失败：${failure.message}`)
  }
}

async function loadNodeSettings() {
  try {
    credentialDays.value = (await apiGet('/api/node-settings'))?.credential_days ?? 365
  } catch {
    // Viewers cannot read it; the default applies.
  }
}

async function saveCredentialDays(days) {
  try {
    credentialDays.value = (await apiRequest('/api/node-settings', { method: 'PUT', body: { credential_days: Number(days) } })).credential_days
    notify(Number(days) ? `Agent 密钥用满 ${days} 天前会提醒` : '已关闭 Agent 密钥到期提醒')
    await loadNodes()
  } catch (failure) {
    notify(`保存失败：${failure.message}`)
  }
}

function nodeAddress(node) {
  if (node.transport === 'ssh') return `${node.username}@${node.host}:${node.port}`
  return [node.host, node.agent_platform, node.agent_arch].filter(Boolean).join('  ')
}

const nodeApi = {
  containers: (id) => apiGet(`/api/nodes/${id}/docker/containers`),
  summary: (id) => apiGet(`/api/nodes/${id}/docker/summary`),
  compose: (id) => apiGet(`/api/nodes/${id}/compose/projects`),
  logs: (id, container) => apiGet(`/api/nodes/${id}/docker/containers/${container}/logs?tail=200`),
  action: (id, container, action) => apiPost(`/api/nodes/${id}/docker/containers/${container}/actions/${action}`, { confirm: true }),
}

async function viaNode(node, request) {
  return waitForAgentJob(node.node_id, await request)
}

async function loadNodes() {
  refreshing.value = true
  try {
    const data = await apiGet('/api/nodes')
    nodes.value = data?.items || []
    listError.value = ''
    if (current.value) current.value = nodes.value.find((node) => node.node_id === current.value.node_id) || null
  } catch (failure) {
    listError.value = failure.message
  } finally {
    refreshing.value = false
    loaded.value = true
  }
}

function openNode(node) {
  current.value = node
  view.value = 'monitor'
  Object.assign(monitor, { points: [], latest: null, error: '' })
  Object.assign(remote, { containers: [], compose: [], info: null, error: '' })
  Object.assign(files, { path: '', root: '', items: [], preview: null, uploading: false })
  loadView()
}

async function loadView() {
  const node = current.value
  if (!node || node.revoked_at) return
  if (view.value === 'monitor') {
    await loadMonitor()
    return
  }
  if (node.transport === 'ssh' && !node.host_key_fingerprint) {
    remote.error = '先核对并信任这台主机的 SSH 指纹，才能读取它的数据。'
    return
  }
  remote.loading = true
  remote.error = ''
  try {
    if (view.value === 'containers') remote.containers = (await viaNode(node, nodeApi.containers(node.node_id)))?.items || []
    else if (view.value === 'compose') remote.compose = (await viaNode(node, nodeApi.compose(node.node_id)))?.items || []
    else if (view.value === 'files') await loadFiles(node, files.path || (node.file_roots || [])[0] || '/share/Container')
    else remote.info = (await viaNode(node, nodeApi.summary(node.node_id)))?.docker_info || null
  } catch (failure) {
    remote.error = failure.message
  } finally {
    remote.loading = false
  }
}

async function loadFiles(node, path) {
  const data = await apiGet(`/api/nodes/${node.node_id}/files?path=${encodeURIComponent(path)}`)
  files.path = data.path
  files.root = data.root
  files.items = data.items || []
}

function openDir(path) {
  files.path = path
  loadView()
}

function parentOf(path) {
  const trimmed = path.replace(/\/+$/, '')
  const index = trimmed.lastIndexOf('/')
  return index > 0 ? trimmed.slice(0, index) : '/'
}

function decodeBase64(value) {
  return Uint8Array.from(atob(value || ''), (char) => char.charCodeAt(0))
}

async function previewFile(item) {
  files.preview = { name: item.name, path: item.path, size: item.size, loading: true, text: '', binary: false, base64: '', error: '' }
  try {
    const data = await apiGet(`/api/nodes/${current.value.node_id}/files/read?path=${encodeURIComponent(item.path)}`)
    let text = null
    try {
      text = new TextDecoder('utf-8', { fatal: true }).decode(decodeBase64(data.content_base64))
    } catch {
      text = null
    }
    const binary = text === null || text.includes('\u0000')
    Object.assign(files.preview, { loading: false, text: binary ? '' : text, binary, base64: data.content_base64, size: data.size })
  } catch (failure) {
    Object.assign(files.preview, { loading: false, error: failure.message })
  }
}

function downloadPreview() {
  const preview = files.preview
  const url = URL.createObjectURL(new Blob([decodeBase64(preview.base64)]))
  const link = document.createElement('a')
  link.href = url
  link.download = preview.name
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function uploadFile(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  if (file.size > 20 * 1024 * 1024) {
    notify('单个文件不能超过 20 MB。', 'error')
    return
  }
  files.uploading = true
  try {
    const base64 = await new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result).split(',')[1] || '')
      reader.onerror = () => reject(new Error('读取本地文件失败'))
      reader.readAsDataURL(file)
    })
    await apiPost(`/api/nodes/${current.value.node_id}/files/upload`, { path: `${files.path.replace(/\/+$/, '')}/${file.name}`, content_base64: base64 })
    notify(`已上传 ${file.name}`, 'ok')
    loadView()
  } catch (failure) {
    notify(`上传失败：${failure.message}`, 'error')
  } finally {
    files.uploading = false
  }
}

async function openTerminal(node) {
  try {
    const status = await apiGet('/api/auth/step-up')
    if (status?.elevated) {
      terminal.node = node
      return
    }
  } catch {
    // Fall through to the password prompt.
  }
  terminal.pending = node
  terminal.stepUp = true
}

function stepUpDone() {
  terminal.stepUp = false
  terminal.node = terminal.pending
  terminal.pending = null
}

function terminalNeedsStepUp() {
  terminal.pending = terminal.node
  terminal.node = null
  terminal.stepUp = true
}

async function diagnose(node) {
  Object.assign(diagnosis, { open: true, node, loading: true, result: null, error: '' })
  try {
    diagnosis.result = await apiPost(`/api/nodes/${node.node_id}/ssh/diagnose`)
  } catch (failure) {
    diagnosis.error = failure.message
  } finally {
    diagnosis.loading = false
  }
}

function setView(key) {
  view.value = key
  loadView()
}

async function remoteAction(item, action) {
  const node = current.value
  const name = item.Names || shortId(item.ID)
  const ok = await confirmAction({ title: `在 ${node.name} 上${ACTIONS[action]} ${name}？`, message: ACTION_NOTES[action], confirmLabel: ACTIONS[action], danger: action === 'stop' })
  if (!ok) return
  busy.value = { ...busy.value, [item.ID]: action }
  try {
    await viaNode(node, nodeApi.action(node.node_id, item.ID, action))
    notify(`已在 ${node.name} 上${ACTIONS[action]} ${name}`, 'ok')
  } catch (failure) {
    notify(`${ACTIONS[action]} ${name} 失败：${failure.message}`, 'error')
  } finally {
    const next = { ...busy.value }
    delete next[item.ID]
    busy.value = next
    loadView()
  }
}

async function openLogs(item) {
  const node = current.value
  Object.assign(logView, { open: true, title: `${item.Names} 的最近日志`, text: '', loading: true })
  try {
    const data = await viaNode(node, nodeApi.logs(node.node_id, item.ID))
    const text = typeof data?.logs === 'string' ? data.logs : (data?.lines || []).map((line) => line.text || line).join('\n')
    logView.text = text || '暂无日志输出。'
  } catch (failure) {
    logView.text = `读取日志失败：${failure.message}`
  } finally {
    logView.loading = false
  }
}

async function testNode(node) {
  try {
    const result = await apiPost(`/api/nodes/${node.node_id}/ssh/test`)
    if (result?.docker_available) notify(`${node.name} 连接正常，Docker 可用`, 'ok')
    else notify(`${node.name} 已连上，但没有找到可用的 Docker，请检查 Docker 命令路径。`, 'warn')
  } catch (failure) {
    notify(`${node.name} 连接失败：${failure.message}`, 'error')
  }
  await loadNodes()
}

async function toggleMutations(node) {
  const enable = !node.mutations_enabled
  if (enable) {
    const ok = await confirmAction({ title: `允许在 ${node.name} 上执行写操作？`, message: '开启后，运维和管理员可以在这台主机上启动、停止和重启容器。面板还需要设置 QNAP_REMOTE_MUTATIONS_ENABLED=true 才会真正生效。', confirmLabel: '允许写操作' })
    if (!ok) return
  }
  try {
    await apiRequest(`/api/nodes/${node.node_id}`, { method: 'PATCH', body: { mutations_enabled: enable } })
    notify(enable ? `已允许 ${node.name} 执行写操作` : `已关闭 ${node.name} 的写操作`, 'ok')
  } catch (failure) {
    notify(`修改失败：${failure.message}`, 'error')
  }
  await loadNodes()
}

async function revokeNode(node) {
  const message = node.transport === 'agent'
    ? '吊销后，这个 Agent 的密钥立即失效，排队中的任务会被取消。需要重新注册才能再次接入。'
    : '吊销后，保存的 SSH 凭据会被清除，节点无法再连接。需要重新添加才能再次接入。'
  const ok = await confirmAction({ title: `吊销节点 ${node.name}？`, message, confirmLabel: '吊销', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/nodes/${node.node_id}`, { method: 'DELETE' })
    notify(`已吊销 ${node.name}`, 'ok')
    current.value = null
  } catch (failure) {
    notify(`吊销失败：${failure.message}`, 'error')
  }
  await loadNodes()
}

function openAdd() {
  Object.assign(form, blankForm())
  addError.value = ''
  addOpen.value = true
}

function closeAdd() {
  addOpen.value = false
  Object.assign(form, blankForm())
}

async function submitAdd() {
  addBusy.value = true
  addError.value = ''
  const roots = form.roots.split(',').map((value) => value.trim()).filter(Boolean)
  if (form.creds.mode === 'managed' && !form.creds.key_id) {
    addError.value = '请选择一把密钥，或先生成新密钥。'
    addBusy.value = false
    return
  }
  const body = { name: form.name.trim(), host: form.host.trim(), port: Number(form.port) || 22, username: form.username.trim(), docker_binary: form.docker_binary.trim() || 'docker', mutations_enabled: form.mutations_enabled, file_roots: roots, compose_roots: roots, ...credentialBody(form.creds) }
  try {
    const node = await apiPost('/api/nodes', body)
    closeAdd()
    await loadNodes()
    startVerify(node)
  } catch (failure) {
    addError.value = failure.message
  } finally {
    addBusy.value = false
  }
}

async function startVerify(node) {
  Object.assign(verify, { open: true, node, probe: null, typed: '', busy: true, error: '', result: null })
  try {
    verify.probe = await apiPost(`/api/nodes/${node.node_id}/ssh/host-key/probe`)
  } catch (failure) {
    verify.error = failure.message
  } finally {
    verify.busy = false
  }
}

async function trustKey() {
  verify.busy = true
  verify.error = ''
  try {
    await apiPost(`/api/nodes/${verify.node.node_id}/ssh/host-key/trust`, { fingerprint: verify.typed.trim() })
    verify.result = await apiPost(`/api/nodes/${verify.node.node_id}/ssh/test`)
    await loadNodes()
    if (current.value?.node_id === verify.node.node_id) loadView()
  } catch (failure) {
    verify.error = failure.message
  } finally {
    verify.busy = false
  }
}

function openCredentials(node) {
  Object.assign(credEdit, { open: true, node, creds: blankCreds(), busy: false, error: '' })
}

async function submitCredentials() {
  if (credEdit.creds.mode === 'managed' && !credEdit.creds.key_id) {
    credEdit.error = '请选择一把密钥，或先生成新密钥。'
    return
  }
  credEdit.busy = true
  credEdit.error = ''
  try {
    await apiRequest(`/api/nodes/${credEdit.node.node_id}`, { method: 'PATCH', body: credentialBody(credEdit.creds) })
    notify(`已更新 ${credEdit.node.name} 的登录凭据，建议测试一次连接`, 'ok')
    credEdit.open = false
    credEdit.creds = blankCreds()
    await loadNodes()
  } catch (failure) {
    credEdit.error = failure.message
  } finally {
    credEdit.busy = false
  }
}

async function openKeys() {
  keysView.open = true
  await loadKeys()
}

async function loadKeys() {
  keysView.loading = true
  keysView.error = ''
  try {
    keysView.items = (await apiGet('/api/ssh-keys'))?.items || []
  } catch (failure) {
    keysView.error = failure.message
  } finally {
    keysView.loading = false
  }
}

async function deleteKey(key) {
  const ok = await confirmAction({ title: `删除密钥 ${key.name}？`, message: '已经在使用这把密钥的节点不受影响。要彻底停用它，还需要从目标主机的 ~/.ssh/authorized_keys 中删除对应的公钥行。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/ssh-keys/${key.key_id}`, { method: 'DELETE' })
    notify(`已删除密钥 ${key.name}`, 'ok')
    await loadKeys()
  } catch (failure) {
    notify(`删除失败：${failure.message}`, 'error')
  }
}

async function rotateSecret(node) {
  const ok = await confirmAction({ title: `轮换 ${node.name} 的 Agent 密钥？`, message: '面板会生成新密钥并只显示一次。你需要在 Agent 主机上更新配置并重启 Agent；新密钥第一次被使用时生效，旧密钥随即失效。', confirmLabel: '生成新密钥' })
  if (!ok) return
  try {
    rotation.result = await apiPost(`/api/nodes/${node.node_id}/agent/rotate-secret`)
    rotation.node = node
    rotation.open = true
  } catch (failure) {
    notify(`轮换失败：${failure.message}`, 'error')
  }
}

function closeRotation() {
  rotation.open = false
  rotation.result = null
}

function openEnroll() {
  Object.assign(enroll, { open: true, name: '', ttl: 900, busy: false, error: '', result: null })
}

async function submitEnroll() {
  enroll.busy = true
  enroll.error = ''
  try {
    enroll.result = await apiPost('/api/agents/enrollments', { node_name: enroll.name.trim(), ttl_seconds: Number(enroll.ttl) })
  } catch (failure) {
    enroll.error = failure.message
  } finally {
    enroll.busy = false
  }
}

function closeEnroll() {
  enroll.open = false
  enroll.result = null
  loadNodes()
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    notify('已复制到剪贴板', 'ok')
  } catch {
    notify('无法自动复制，请手动选中命令复制。', 'warn')
  }
}

function onKey(event) {
  if (event.key === 'Escape' && current.value && !terminal.node && !document.querySelector('dialog[open]')) current.value = null
}

onMounted(() => {
  loadNodes()
  if (isAdmin.value) loadNodeSettings()
  timer = window.setInterval(() => {
    if (document.visibilityState !== 'visible') return
    loadNodes()
    if (current.value && view.value === 'monitor') loadMonitor()
  }, REFRESH_MS)
  window.addEventListener('keydown', onKey)
})

onBeforeUnmount(() => {
  window.clearInterval(timer)
  window.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <p class="page-lead">{{ summaryText }}</p>
      <div class="admin-actions">
        <button v-if="isAdmin" type="button" class="admin-button primary" @click="openAdd">添加 SSH 节点</button>
        <button v-if="isAdmin" type="button" class="admin-button" @click="openEnroll">注册 Agent</button>
        <button v-if="isAdmin" type="button" class="admin-button" @click="openKeys">SSH 密钥</button>
        <button type="button" class="admin-button" :disabled="refreshing" @click="loadNodes">刷新</button>
      </div>
    </section>
    <section v-if="isAdmin && nodes.some((node) => node.transport === 'agent' && !node.revoked_at)" class="page-strip credential-strip">
      <label class="form-field inline">Agent 密钥使用多久后提醒轮换
        <select class="admin-select" :value="credentialDays" @change="saveCredentialDays($event.target.value)">
          <option v-for="choice in CREDENTIAL_CHOICES" :key="choice.days" :value="choice.days">{{ choice.name }}</option>
        </select>
      </label>
      <span class="admin-hint">到期前 14 天起每天通过消息通知提醒一次（需要在“消息通知”里为“Agent 凭据即将过期”选好渠道）；到期后 Agent 仍能连接。</span>
    </section>
    <p v-if="listError" class="admin-error">{{ listError }}</p>

    <div class="admin-table-wrap">
      <table class="admin-table">
        <thead><tr><th>名称</th><th>状态</th><th>接入方式</th><th class="hide-narrow">地址</th><th class="hide-narrow">最近在线</th><th class="hide-narrow">写操作</th></tr></thead>
        <tbody>
          <tr v-for="node in visibleNodes" :key="node.node_id" class="selectable" :aria-selected="current?.node_id === node.node_id" @click="openNode(node)">
            <td><strong>{{ node.name }}</strong></td>
            <td><span class="tone-label" :data-tone="nodeState(node).tone">{{ nodeState(node).label }}</span><span v-if="node.last_error_code && !node.revoked_at" class="cell-sub">{{ node.last_error_code }}</span><span v-if="credentialNote(node) && credentialNote(node).tone !== 'muted'" class="tone-label credential-chip" :data-tone="credentialNote(node).tone">{{ credentialNote(node).label }}</span></td>
            <td>{{ node.transport === 'ssh' ? 'SSH' : 'Agent' }}</td>
            <td class="hide-narrow mono">{{ nodeAddress(node) }}</td>
            <td class="hide-narrow">{{ formatRelative(node.last_seen_at) }}</td>
            <td class="hide-narrow">{{ node.mutations_enabled ? '已允许' : '已关闭' }}</td>
          </tr>
          <tr v-if="loaded && !visibleNodes.length"><td colspan="6" class="admin-empty">还没有接入远程主机。{{ isAdmin ? '可以添加 SSH 节点，或为 NAT 后面的主机注册 Agent。' : '请联系管理员添加。' }}</td></tr>
        </tbody>
      </table>
    </div>
    <label v-if="revokedCount" class="form-check revoked-toggle"><input v-model="showRevoked" type="checkbox" /> 显示已吊销的节点（{{ revokedCount }}）</label>

    <aside v-if="current" class="admin-drawer" role="dialog" :aria-label="`节点 ${current.name}`">
      <header>
        <div class="grow">
          <h2>{{ current.name }}</h2>
          <span class="tone-label" :data-tone="nodeState(current).tone">{{ nodeState(current).label }}</span>
          <span class="cell-sub mono">{{ nodeAddress(current) }}</span>
        </div>
        <button type="button" class="admin-button small" @click="current = null">关闭</button>
      </header>
      <div class="drawer-body">
        <div v-if="!current.revoked_at" class="admin-actions drawer-actions">
          <button v-if="isAdmin && current.transport === 'ssh'" type="button" class="admin-button small" @click="startVerify(current)">{{ current.host_key_fingerprint ? '重新核对指纹' : '核对主机指纹' }}</button>
          <button v-if="isAdmin && current.transport === 'ssh' && current.host_key_fingerprint" type="button" class="admin-button small" @click="openTerminal(current)">打开终端</button>
          <button v-if="canOperate && current.transport === 'ssh' && current.host_key_fingerprint" type="button" class="admin-button small" @click="testNode(current)">测试连接</button>
          <button v-if="canOperate && current.transport === 'ssh'" type="button" class="admin-button small" @click="diagnose(current)">诊断连接</button>
          <button v-if="isAdmin && current.transport === 'ssh'" type="button" class="admin-button small" @click="openCredentials(current)">更新凭据</button>
          <button v-if="isAdmin && current.transport === 'agent'" type="button" class="admin-button small" @click="rotateSecret(current)">轮换 Agent 密钥</button>
          <button v-if="isAdmin" type="button" class="admin-button small" @click="addMonitorCard(current)">加到首页</button>
          <button v-if="isAdmin" type="button" class="admin-button small" @click="toggleMutations(current)">{{ current.mutations_enabled ? '关闭写操作' : '允许写操作' }}</button>
          <button v-if="isAdmin" type="button" class="admin-button small danger" @click="revokeNode(current)">吊销节点</button>
        </div>
        <dl class="kv">
          <dt>接入方式</dt><dd>{{ current.transport === 'ssh' ? 'SSH' : `Agent ${current.agent_version || ''}` }}</dd>
          <template v-if="current.transport === 'ssh'"><dt>主机指纹</dt><dd class="mono">{{ current.host_key_fingerprint || '尚未信任' }}</dd></template>
          <template v-if="current.transport === 'agent'"><dt>Agent 密钥</dt><dd>已使用 {{ current.credential_age_days ?? 0 }} 天<span v-if="credentialNote(current)">，<span class="tone-label" :data-tone="credentialNote(current).tone">{{ credentialNote(current).label }}</span></span></dd></template>
          <dt>允许目录</dt><dd class="mono">{{ (current.file_roots || []).join(', ') || '—' }}</dd>
          <dt>添加于</dt><dd>{{ formatDateTime(current.created_at) }}</dd>
          <template v-if="current.revoked_at"><dt>吊销于</dt><dd>{{ formatDateTime(current.revoked_at) }}</dd></template>
        </dl>
        <template v-if="!current.revoked_at">
          <div class="admin-segmented drawer-section" role="tablist" aria-label="节点数据">
            <button type="button" role="tab" :aria-selected="view === 'monitor'" @click="setView('monitor')">监控</button>
            <button type="button" role="tab" :aria-selected="view === 'containers'" @click="setView('containers')">容器</button>
            <button type="button" role="tab" :aria-selected="view === 'compose'" @click="setView('compose')">Compose</button>
            <button type="button" role="tab" :aria-selected="view === 'info'" @click="setView('info')">主机信息</button>
            <button v-if="current.transport === 'ssh'" type="button" role="tab" :aria-selected="view === 'files'" @click="setView('files')">文件</button>
          </div>
          <div class="drawer-section">
            <template v-if="view === 'monitor'">
              <div class="admin-segmented monitor-range" role="group" aria-label="时间范围">
                <button v-for="hours in [1, 6, 24]" :key="hours" type="button" :aria-pressed="monitor.hours === hours" @click="setHours(hours)">{{ hours }} 小时</button>
              </div>
              <p v-if="monitor.error" class="admin-error">{{ monitor.error }}</p>
              <dl v-if="monitor.latest" class="kv monitor-latest">
                <dt>CPU</dt><dd>{{ monitor.latest.cpu === null ? (monitor.latest.load1 !== null ? `负载 ${monitor.latest.load1}` : '—') : `${monitor.latest.cpu}%` }}</dd>
                <dt>内存</dt><dd>{{ monitor.latest.mem_percent === null ? '—' : `${monitor.latest.mem_percent}%（共 ${formatBytes(monitor.latest.mem_total)}）` }}</dd>
                <dt>硬盘</dt><dd>{{ monitor.latest.disk_percent === null ? '—' : `${monitor.latest.disk_percent}%（共 ${formatBytes(monitor.latest.disk_total)}）` }}</dd>
                <dt>网络</dt><dd>{{ monitor.latest.rx_rate === null ? '—' : `↓ ${rateText(monitor.latest.rx_rate)}  ↑ ${rateText(monitor.latest.tx_rate)}` }}</dd>
              </dl>
              <div class="monitor-charts">
                <MiniChart title="CPU" :times="chartTimes" :series="cpuSeries" :max="100" :format="percentText" />
                <MiniChart title="内存和硬盘" :times="chartTimes" :series="memorySeries" :max="100" :format="percentText" />
                <MiniChart title="网络" :times="chartTimes" :series="networkSeries" :format="rateText" />
              </div>
              <p class="admin-hint">{{ current.transport === 'agent' ? 'Agent 每 30 秒报告一次，保留 48 小时。Agent 1.1.0 起才有 CPU 使用率，旧版只显示负载。' : 'SSH 节点只在有人看这里或首页上它的卡片时读取（每 30 秒一次），因为 QTS 会把每次 SSH 登录记进系统日志。' }}</p>
            </template>
            <p v-else-if="remote.loading" class="admin-empty">{{ current.transport === 'agent' ? '已向 Agent 发出请求，等待它取回任务…' : '正在通过 SSH 读取…' }}</p>
            <p v-else-if="remote.error" class="admin-error">{{ remote.error }}</p>
            <template v-else-if="view === 'containers'">
              <ul class="remote-list">
                <li v-for="item in remote.containers" :key="item.ID">
                  <div class="grow"><strong>{{ item.Names }}</strong><span class="cell-sub mono">{{ item.Image }}</span><span class="cell-sub">{{ item.Status }}</span></div>
                  <div class="row-actions">
                    <button v-if="canOperate" type="button" class="admin-button small" @click="openLogs(item)">日志</button>
                    <template v-if="canOperate && current.mutations_enabled">
                      <template v-if="item.State === 'running'">
                        <button type="button" class="admin-button small" :disabled="Boolean(busy[item.ID])" @click="remoteAction(item, 'restart')">{{ busy[item.ID] === 'restart' ? '正在重启' : '重启' }}</button>
                        <button type="button" class="admin-button small" :disabled="Boolean(busy[item.ID])" @click="remoteAction(item, 'stop')">{{ busy[item.ID] === 'stop' ? '正在停止' : '停止' }}</button>
                      </template>
                      <button v-else type="button" class="admin-button small" :disabled="Boolean(busy[item.ID])" @click="remoteAction(item, 'start')">{{ busy[item.ID] === 'start' ? '正在启动' : '启动' }}</button>
                    </template>
                  </div>
                </li>
                <li v-if="!remote.containers.length" class="admin-empty">没有读取到容器。</li>
              </ul>
              <p v-if="canOperate && !current.mutations_enabled" class="admin-hint drawer-section">这个节点没有允许写操作，因此不显示启动、停止和重启。</p>
            </template>
            <ul v-else-if="view === 'compose'" class="remote-list">
              <li v-for="project in remote.compose" :key="project.Name"><div class="grow"><strong>{{ project.Name }}</strong><span class="cell-sub mono">{{ project.ConfigFiles }}</span></div><span class="chip">{{ project.Status }}</span></li>
              <li v-if="!remote.compose.length" class="admin-empty">没有正在运行的 Compose 项目。</li>
            </ul>
            <template v-else-if="view === 'files'">
              <div class="files-bar">
                <button type="button" class="admin-button small" :disabled="files.path === files.root" @click="openDir(parentOf(files.path))">上一级</button>
                <span class="mono grow">{{ files.path }}</span>
                <label v-if="isAdmin" class="admin-button small">{{ files.uploading ? '正在上传' : '上传文件' }}<input type="file" class="sr-only" :disabled="files.uploading" @change="uploadFile" /></label>
              </div>
              <ul class="remote-list">
                <li v-for="item in files.items" :key="item.path">
                  <div class="grow">
                    <button v-if="item.kind === 'directory'" type="button" class="link-button" @click="openDir(item.path)">{{ item.name }}/</button>
                    <button v-else-if="item.kind === 'file'" type="button" class="link-button" @click="previewFile(item)">{{ item.name }}</button>
                    <span v-else>{{ item.name }} <span class="chip">{{ item.kind === 'symlink' ? '链接' : '其他' }}</span></span>
                    <span class="cell-sub">{{ item.kind === 'directory' ? '文件夹' : formatBytes(item.size) }}，修改于 {{ formatDateTime(item.modified_at) }}</span>
                  </div>
                </li>
                <li v-if="!files.items.length" class="admin-empty">这个文件夹是空的。</li>
              </ul>
              <p class="admin-hint drawer-section">只能浏览节点设置中允许的目录。上传不会覆盖已有文件，单个文件最大 20 MB。</p>
            </template>
            <dl v-else-if="remote.info" class="kv">
              <dt>Docker 版本</dt><dd>{{ remote.info.ServerVersion || '—' }}</dd>
              <dt>操作系统</dt><dd>{{ remote.info.OperatingSystem || '—' }}</dd>
              <dt>内核</dt><dd>{{ remote.info.KernelVersion || '—' }}</dd>
              <dt>CPU</dt><dd>{{ remote.info.NCPU ? `${remote.info.NCPU} 核` : '—' }}</dd>
              <dt>内存</dt><dd>{{ formatBytes(remote.info.MemTotal) }}</dd>
              <dt>容器</dt><dd>{{ remote.info.ContainersRunning ?? '—' }} 个运行中，共 {{ remote.info.Containers ?? '—' }} 个</dd>
              <dt>镜像</dt><dd>{{ remote.info.Images ?? '—' }}</dd>
            </dl>
          </div>
        </template>
      </div>
    </aside>

    <AdminDialog :open="logView.open" :title="logView.title" wide @close="logView.open = false">
      <pre class="log-view">{{ logView.loading ? '正在读取…' : logView.text }}</pre>
      <div class="admin-actions admin-dialog-actions"><button type="button" class="admin-button" @click="logView.open = false">关闭</button></div>
    </AdminDialog>

    <AdminDialog :open="addOpen" title="添加 SSH 节点" wide @close="closeAdd">
      <p>面板会主动通过 SSH 连接这台主机。添加后需要核对主机指纹，确认无误才会建立连接。</p>
      <form class="form-grid" @submit.prevent="submitAdd">
        <label class="form-field">名称<input v-model="form.name" class="admin-input" required maxlength="100" placeholder="例如：书房 NAS" /></label>
        <label class="form-field">主机地址<input v-model="form.host" class="admin-input" required placeholder="192.168.1.20 或 nas.lan" /></label>
        <label class="form-field">端口<input v-model.number="form.port" class="admin-input" type="number" min="1" max="65535" required /></label>
        <label class="form-field">用户名<input v-model="form.username" class="admin-input" required autocomplete="off" /></label>
        <label class="form-field">Docker 命令<input v-model="form.docker_binary" class="admin-input" placeholder="docker" /></label>
        <SshCredentialFields v-if="addOpen" v-model="form.creds" :suggested-name="form.name" />
        <label class="form-field">允许访问的目录<input v-model="form.roots" class="admin-input" placeholder="/share/Container" /></label>
        <label class="form-check wide"><input v-model="form.mutations_enabled" type="checkbox" /> 允许在这台主机上启动、停止和重启容器</label>
        <p v-if="addError" class="admin-error wide">{{ addError }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="closeAdd">取消</button>
          <button type="submit" class="admin-button primary" :disabled="addBusy">{{ addBusy ? '正在添加' : '添加并核对指纹' }}</button>
        </div>
      </form>
    </AdminDialog>

    <AdminDialog :open="verify.open" title="核对主机指纹" wide @close="verify.open = false">
      <template v-if="verify.result">
        <p>已信任 {{ verify.node?.name }} 的主机指纹。{{ verify.result.docker_available ? '连接测试通过，Docker 可用。' : '已经连上，但没有找到可用的 Docker，请检查 Docker 命令路径。' }}</p>
        <div class="admin-actions admin-dialog-actions"><button type="button" class="admin-button primary" @click="verify.open = false">完成</button></div>
      </template>
      <template v-else>
        <p>为防止连到冒充的主机，请在 {{ verify.node?.name }} 的本地控制台运行下面的命令，把输出里以 SHA256: 开头的指纹粘贴到输入框。只有与面板探测到的一致时才能信任。</p>
        <p v-if="verify.busy && !verify.probe" class="admin-empty">正在探测主机指纹…</p>
        <template v-if="verify.probe">
          <dl class="kv">
            <dt>密钥类型</dt><dd class="mono">{{ verify.probe.key_type }}</dd>
            <dt>面板探测到</dt><dd class="mono no-copy">{{ verify.probe.fingerprint }}</dd>
          </dl>
          <pre class="log-view command">{{ keyCommand }}</pre>
          <label class="form-field">你在主机上看到的指纹<input v-model="verify.typed" class="admin-input mono" spellcheck="false" autocomplete="off" placeholder="SHA256:" /></label>
          <p v-if="verify.typed && !typedMatches" class="admin-hint drawer-section">与面板探测到的指纹不一致。如果确认输入无误，说明连接可能被拦截，请不要信任。</p>
        </template>
        <p v-if="verify.error" class="admin-error drawer-section">{{ verify.error }}</p>
        <div class="admin-actions admin-dialog-actions">
          <button type="button" class="admin-button" @click="verify.open = false">稍后再说</button>
          <button type="button" class="admin-button primary" :disabled="!typedMatches || verify.busy" @click="trustKey">{{ verify.busy && verify.probe ? '正在验证' : '信任并测试连接' }}</button>
        </div>
      </template>
    </AdminDialog>

    <AdminDialog :open="enroll.open" title="注册 Agent" wide @close="closeEnroll">
      <template v-if="!enroll.result">
        <p>Agent 适合在 NAT 后面、无法直接 SSH 的主机上使用。它只向面板发起出站连接，不开放任何端口。先生成一次性注册令牌，再在目标主机上运行注册命令。</p>
        <form class="form-grid" @submit.prevent="submitEnroll">
          <label class="form-field">节点名称<input v-model="enroll.name" class="admin-input" required maxlength="100" placeholder="例如：机房 Ubuntu" /></label>
          <label class="form-field">令牌有效期<select v-model.number="enroll.ttl" class="admin-select"><option :value="300">5 分钟</option><option :value="900">15 分钟</option><option :value="1800">30 分钟</option><option :value="3600">1 小时</option></select></label>
          <p v-if="enroll.error" class="admin-error wide">{{ enroll.error }}</p>
          <div class="admin-actions admin-dialog-actions wide">
            <button type="button" class="admin-button" @click="closeEnroll">取消</button>
            <button type="submit" class="admin-button primary" :disabled="enroll.busy">{{ enroll.busy ? '正在生成' : '生成注册令牌' }}</button>
          </div>
        </form>
      </template>
      <template v-else>
        <p>令牌只显示这一次，在 {{ formatDateTime(enroll.result.expires_at) }} 前有效，只能使用一次。把 remote-agent/agent.py 复制到目标主机后运行：</p>
        <pre class="log-view command">{{ enrollCommand }}</pre>
        <p v-if="httpPanel" class="admin-hint drawer-section">当前面板地址不是 HTTPS。Agent 默认只接受 HTTPS；如果面板位于局域网私有地址，可以在命令末尾加上 --allow-http-private。</p>
        <p class="admin-hint drawer-section">注册成功后，用 python3 agent.py run 启动它，节点会在第一次心跳后显示为在线。</p>
        <div class="admin-actions admin-dialog-actions">
          <button type="button" class="admin-button" @click="copyText(enrollCommand)">复制命令</button>
          <button type="button" class="admin-button primary" @click="closeEnroll">完成</button>
        </div>
      </template>
    </AdminDialog>

    <AdminDialog :open="Boolean(files.preview)" :title="files.preview?.name || ''" wide @close="files.preview = null">
      <template v-if="files.preview">
        <p v-if="files.preview.loading" class="admin-empty">正在读取…</p>
        <p v-else-if="files.preview.error" class="admin-error">{{ files.preview.error }}</p>
        <template v-else>
          <pre v-if="!files.preview.binary" class="log-view">{{ files.preview.text || '（空文件）' }}</pre>
          <p v-else>这是二进制文件，无法预览，可以下载后查看。</p>
          <p class="admin-hint drawer-section">{{ files.preview.path }}，{{ formatBytes(files.preview.size) }}。超过 2 MB 的文件不能预览。</p>
        </template>
        <div class="admin-actions admin-dialog-actions">
          <button v-if="files.preview.base64" type="button" class="admin-button" @click="downloadPreview">下载</button>
          <button type="button" class="admin-button primary" @click="files.preview = null">关闭</button>
        </div>
      </template>
    </AdminDialog>

    <AdminDialog :open="diagnosis.open" :title="`诊断 ${diagnosis.node?.name || ''} 的连接`" wide @close="diagnosis.open = false">
      <p v-if="diagnosis.loading" class="admin-empty">正在检测 {{ diagnosis.node?.host }}:{{ diagnosis.node?.port }}…</p>
      <p v-else-if="diagnosis.error" class="admin-error">{{ diagnosis.error }}</p>
      <template v-else-if="diagnosis.result">
        <p><span class="tone-label" :data-tone="diagnosis.result.code === 'ssh_ok' ? 'ok' : 'warn'">{{ diagnosis.result.code === 'ssh_ok' ? 'SSH 服务可达' : 'SSH 服务不可达' }}</span></p>
        <p>{{ DIAGNOSIS_HELP[diagnosis.result.code] || `检测结果：${diagnosis.result.code}` }}</p>
        <dl class="kv">
          <dt>地址</dt><dd class="mono">{{ diagnosis.result.host }}:{{ diagnosis.result.port }}</dd>
          <template v-if="diagnosis.result.banner"><dt>服务标识</dt><dd class="mono">{{ diagnosis.result.banner }}</dd></template>
        </dl>
        <p class="admin-hint drawer-section">诊断只检测网络连通和服务类型，不会尝试登录。面板不会修改 QTS 的任何设置。</p>
      </template>
      <div class="admin-actions admin-dialog-actions"><button type="button" class="admin-button primary" @click="diagnosis.open = false">关闭</button></div>
    </AdminDialog>

    <StepUpDialog :open="terminal.stepUp" reason="打开终端前需要确认是你本人。验证通过后 10 分钟内不用再次输入。" @close="terminal.stepUp = false; terminal.pending = null" @done="stepUpDone" />
    <TerminalOverlay v-if="terminal.node" :node="terminal.node" @close="terminal.node = null" @need-step-up="terminalNeedsStepUp" />

    <AdminDialog :open="credEdit.open" title="更新登录凭据" wide @close="credEdit.open = false">
      <p>新凭据保存后立即生效。使用面板生成的密钥时，请先在目标主机上运行安装命令，否则连接会失败。</p>
      <form class="form-grid" @submit.prevent="submitCredentials">
        <SshCredentialFields v-if="credEdit.open" v-model="credEdit.creds" :suggested-name="credEdit.node?.name || ''" />
        <p v-if="credEdit.error" class="admin-error wide">{{ credEdit.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="credEdit.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="credEdit.busy">{{ credEdit.busy ? '正在保存' : '保存凭据' }}</button>
        </div>
      </form>
    </AdminDialog>

    <AdminDialog :open="keysView.open" title="SSH 密钥" wide @close="keysView.open = false">
      <p>这些密钥由面板生成，私钥只保存在面板服务端。添加 SSH 节点或更新凭据时可以直接选用。</p>
      <p v-if="keysView.error" class="admin-error">{{ keysView.error }}</p>
      <ul class="remote-list">
        <li v-for="key in keysView.items" :key="key.key_id">
          <div class="grow"><strong>{{ key.name }}</strong><span class="cell-sub mono">{{ key.fingerprint }}</span><span class="cell-sub">{{ formatDateTime(key.created_at) }}，由 {{ key.created_by || '—' }} 生成</span></div>
          <div class="row-actions">
            <button type="button" class="admin-button small" @click="copyText(key.install_command)">复制安装命令</button>
            <button type="button" class="admin-button small danger" @click="deleteKey(key)">删除</button>
          </div>
        </li>
        <li v-if="!keysView.loading && !keysView.items.length" class="admin-empty">还没有生成过密钥。添加 SSH 节点时选择“面板生成的密钥”即可创建。</li>
      </ul>
      <div class="admin-actions admin-dialog-actions"><button type="button" class="admin-button" @click="keysView.open = false">关闭</button></div>
    </AdminDialog>

    <AdminDialog :open="rotation.open" title="新的 Agent 密钥" wide @close="closeRotation">
      <template v-if="rotation.result">
        <p>密钥只显示这一次。在 {{ rotation.node?.name }} 上编辑 Agent 配置文件（默认 /etc/qnap-monitoring-agent/agent.json），把 agent_secret 改为下面的值，然后重启 Agent。请在 {{ formatDateTime(rotation.result.expires_at) }} 前完成，逾期新密钥作废，旧密钥继续有效。</p>
        <pre class="log-view command">{{ rotation.result.new_secret }}</pre>
        <div class="admin-actions admin-dialog-actions">
          <button type="button" class="admin-button" @click="copyText(rotation.result.new_secret)">复制密钥</button>
          <button type="button" class="admin-button primary" @click="closeRotation">完成</button>
        </div>
      </template>
    </AdminDialog>
  </div>
</template>

<style>
.credential-strip { align-items: center; gap: 8px 16px; }
.credential-strip .form-field.inline { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.credential-chip { margin-left: 6px; }
.monitor-range { margin-bottom: 12px; }
.monitor-latest { margin-bottom: 12px; }
.monitor-charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; margin-bottom: 10px; }
</style>
