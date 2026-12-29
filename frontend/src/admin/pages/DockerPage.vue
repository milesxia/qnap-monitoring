<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { ACTIONS, confirmContainerAction } from '../../lib/containerActions.js'
import { formatBytes, formatDateTime, formatRelative, shortId } from '../../lib/format.js'
import { waitForDockerTask } from '../../lib/jobs.js'
import { usePref } from '../../lib/prefs.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'
import CardIcon from '../../home/CardIcon.vue'
import '../workbench.css'

// One page, three views of the local Docker engine (like Docker-Panel's workbench).
const props = defineProps({ section: { type: String, default: 'containers' } })

const STATES = { running: ['ok', '运行中'], restarting: ['warn', '重启中'], paused: ['warn', '已暂停'], exited: ['muted', '已停止'], created: ['muted', '已创建'], dead: ['error', '异常'], removing: ['muted', '删除中'] }
const TASK_NAMES = {
  'container.start': '启动容器', 'container.stop': '停止容器', 'container.restart': '重启容器', 'container.remove': '删除容器',
  'image.pull': '拉取镜像', 'image.remove': '删除镜像', 'image.prune': '清理镜像', 'compose.up': '部署 Compose 项目',
  'compose.restart': '重启 Compose 项目', 'compose.down': '停止并移除 Compose 项目', 'compose.takeover': '接管为 Compose 项目',
  'network.create': '新建网络', 'network.remove': '删除网络', 'volume.create': '新建数据卷', 'volume.remove': '删除数据卷',
}
const TASK_STATES = { queued: ['muted', '排队中'], running: ['warn', '进行中'], succeeded: ['ok', '完成'], failed: ['error', '失败'], cancelled: ['muted', '已取消'] }
const REFRESH_MS = 15000

const route = useRoute()
const router = useRouter()
const { hasRole } = useSession()
const canOperate = computed(() => hasRole('operator'))
const isAdmin = computed(() => hasRole('admin'))
const view = usePref('qm.admin.docker.view', 'grid')
const engine = ref(null)
const engineError = ref('')
const lists = ref({ containers: [], images: [], networks: [], volumes: [] })
const errors = ref({})
const loaded = ref({})
const refreshing = ref(false)
const query = ref('')
const stateFilter = ref(['running', 'stopped'].includes(route.query.state) ? route.query.state : 'all')
const imageFilter = ref('all')
const busy = ref({})
const tasks = ref([])
const tasksOpen = ref(false)
const policies = ref([])
const pullReference = ref('')
const pulling = ref(false)
const pruning = ref(false)
const selected = ref(null)
const selectedName = ref('')
const detail = ref(null)
const stats = ref(null)
const logs = ref(null)
const detailError = ref('')
const detailLoading = ref(false)
const takeover = ref({ open: false, loading: false, busy: false, item: null, plan: null, yaml: '', error: '' })
const newNetwork = ref({ name: '', internal: false })
const newVolume = ref('')
let timer = null

const mutationsEnabled = computed(() => Boolean(engine.value?.mutations_enabled))
const engineState = computed(() => {
  if (engineError.value) return { tone: 'error', label: '读取失败' }
  if (!engine.value) return { tone: 'pending', label: '读取中' }
  if (!engine.value.enabled) return { tone: 'muted', label: '未启用' }
  return engine.value.connected ? { tone: 'ok', label: '在线' } : { tone: 'warn', label: '未连接' }
})
const counts = computed(() => {
  const all = lists.value.containers
  return {
    total: all.length,
    running: all.filter((item) => item.state === 'running').length,
    stopped: all.filter((item) => item.state !== 'running').length,
    autoUpdate: policies.value.filter((item) => item.auto_update_enabled).length,
  }
})
const containers = computed(() => {
  const text = query.value.trim().toLowerCase()
  return lists.value.containers.filter((item) => {
    if (stateFilter.value === 'running' && item.state !== 'running') return false
    if (stateFilter.value === 'stopped' && item.state === 'running') return false
    if (!text) return true
    return [containerName(item), item.image, composeProject(item)].some((value) => String(value || '').toLowerCase().includes(text))
  })
})
const imageCounts = computed(() => {
  const all = lists.value.images
  return { all: all.length, used: all.filter((item) => item.containers > 0).length, unused: all.filter((item) => item.containers === 0).length }
})
const images = computed(() => {
  const text = query.value.trim().toLowerCase()
  return lists.value.images.filter((item) => {
    if (imageFilter.value === 'used' && !(item.containers > 0)) return false
    if (imageFilter.value === 'unused' && item.containers !== 0) return false
    if (!text) return true
    return [(item.tags || []).join(' '), item.id].some((value) => String(value || '').toLowerCase().includes(text))
  })
})
const sectionTasks = computed(() => {
  const prefix = props.section === 'images' ? ['image.'] : props.section === 'resources' ? ['network.', 'volume.'] : ['container.', 'compose.takeover']
  return tasks.value.filter((task) => prefix.some((item) => String(task.task_type).startsWith(item)))
})
const activeTasks = computed(() => sectionTasks.value.filter((task) => task.status === 'running' || task.status === 'queued').length)

function containerName(item) { return (item?.names && item.names[0]) || item?.name || shortId(item?.id) }
function composeProject(item) { return item?.labels?.['com.docker.compose.project'] || '' }
function stateOf(value) {
  const [tone, label] = STATES[value] || ['muted', value || '未知']
  return { tone, label }
}
function taskState(value) {
  const [tone, label] = TASK_STATES[value] || ['muted', value || '']
  return { tone, label }
}
function formatPorts(ports) {
  const parts = []
  for (const port of ports || []) {
    const text = port.PublicPort ? `${port.PublicPort}→${port.PrivatePort}` : `${port.PrivatePort}`
    if (!parts.includes(text)) parts.push(text)
  }
  return parts.join('  ') || '无端口映射'
}
function isAnonymous(volume) {
  return Object.prototype.hasOwnProperty.call(volume?.labels || {}, 'com.docker.volume.anonymous') || /^[0-9a-f]{64}$/.test(volume?.name || '')
}
function describeNetwork(value) {
  if (!value || typeof value !== 'object') return String(value ?? '')
  const name = value.name || value.network || value.Name || ''
  const ip = value.ip_address || value.ipv4_address || value.IPAddress || value.ip || ''
  return ip ? `${name}  ${ip}` : name || JSON.stringify(value)
}
function describeMount(value) {
  if (!value || typeof value !== 'object') return String(value ?? '')
  const source = value.source || value.Source || value.name || value.Name || ''
  const target = value.destination || value.Destination || value.target || ''
  const readOnly = (value.rw ?? value.RW) === false
  return `${source} → ${target}${readOnly ? '（只读）' : ''}`
}
function restartPolicy(policy) {
  const name = policy?.Name || 'no'
  const names = { no: '不自动重启', always: '总是重启', 'unless-stopped': '除非手动停止', 'on-failure': '失败时重启' }
  const retries = name === 'on-failure' && policy?.MaximumRetryCount ? `（最多 ${policy.MaximumRetryCount} 次）` : ''
  return (names[name] || name) + retries
}
function healthText(health) {
  if (!health || health.available === false || !health.status) return '未配置'
  return ({ healthy: '健康', unhealthy: '不健康', starting: '启动中' })[health.status] || health.status
}
function builtinNetwork(network) { return ['bridge', 'host', 'none'].includes(network?.name) }

async function loadEngine() {
  try {
    const data = await apiGet('/api/docker/status')
    engine.value = data?.engine || null
    engineError.value = ''
  } catch (failure) {
    engine.value = null
    engineError.value = failure.message
  }
}

async function loadList(key) {
  const paths = { containers: '/api/docker/containers', images: '/api/docker/images', networks: '/api/docker/networks', volumes: '/api/docker/volumes' }
  try {
    const data = await apiGet(paths[key])
    lists.value = { ...lists.value, [key]: data?.items || [] }
    errors.value = { ...errors.value, [key]: '' }
  } catch (failure) {
    // Docker switched off is explained once by the banner above, not per list.
    const disabled = failure.code === 'docker_engine_disabled'
    if (disabled && engine.value) engine.value = { ...engine.value, enabled: false }
    errors.value = { ...errors.value, [key]: disabled ? '' : failure.message }
  } finally {
    loaded.value = { ...loaded.value, [key]: true }
  }
}
const dockerOff = computed(() => engine.value?.enabled === false)

async function loadTasks() {
  if (!canOperate.value) return
  try {
    const data = await apiGet('/api/docker/tasks?limit=30')
    tasks.value = data?.tasks || []
  } catch {
    tasks.value = []
  }
}

async function loadPolicies() {
  try {
    const data = await apiGet('/api/automation/update-policies')
    policies.value = data?.items || []
  } catch {
    policies.value = []
  }
}

function listsForSection() {
  if (props.section === 'images') return ['images']
  if (props.section === 'resources') return ['networks', 'volumes']
  return ['containers']
}

async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    const work = [loadEngine(), loadTasks(), ...listsForSection().map(loadList)]
    if (props.section === 'containers') work.push(loadPolicies())
    await Promise.all(work)
  } finally {
    refreshing.value = false
  }
}

async function runTask(key, label, request, after) {
  busy.value = { ...busy.value, [key]: label }
  try {
    const data = await request()
    const task = await waitForDockerTask(data?.task, { timeoutMs: 600000 })
    if (task.status === 'succeeded') notify(`${label}：完成`, 'ok')
    else notify(`${label}失败：${task.error_message || task.status}`, 'error')
    return task
  } catch (failure) {
    notify(`${label}失败：${failure.message}`, 'error')
    return null
  } finally {
    const next = { ...busy.value }
    delete next[key]
    busy.value = next
    await Promise.all([loadTasks(), ...(after || [])])
  }
}

function canAct(item, action) {
  if (!canOperate.value || !mutationsEnabled.value || busy.value[item.id]) return false
  if (action === 'start') return item.state !== 'running'
  if (action === 'stop' || action === 'restart') return item.state === 'running'
  return true
}

async function runAction(item, action) {
  const name = containerName(item)
  if (!(await confirmContainerAction(name, action))) return
  await runTask(item.id, `${ACTIONS[action]} ${name}`, () => apiPost(`/api/docker/containers/${item.id}/${action}`), [loadList('containers')])
  if (selected.value === item.id) openDetail(item)
}

async function removeContainer(item) {
  const name = containerName(item)
  const project = composeProject(item)
  const ok = await confirmAction({
    title: `删除容器 ${name}？`,
    message: `运行中的容器会先停止。数据卷和挂载的文件夹都会保留。${project ? `它属于 Compose 项目 ${project}，下次部署这个项目时会重新创建。` : ''}`,
    confirmLabel: '删除',
    danger: true,
  })
  if (!ok) return
  await runTask(item.id, `删除 ${name}`, () => apiPost(`/api/docker/containers/${item.id}/remove`, { confirm: true }), [loadList('containers')])
  if (selected.value === item.id) closeDetail()
}

async function updateContainer(item) {
  const name = containerName(item)
  busy.value = { ...busy.value, [item.id]: 'update' }
  let plan = null
  try {
    plan = await apiPost(`/api/automation/containers/${item.id}/update-preview`, {})
  } catch (failure) {
    notify(`检查 ${name} 的更新失败：${failure.message}`, 'error')
  } finally {
    const next = { ...busy.value }
    delete next[item.id]
    busy.value = next
  }
  if (!plan) return
  if (!plan.update_available) {
    notify(`${name} 已是最新镜像`, 'ok')
    return
  }
  const ok = await confirmAction({
    title: `更新 ${name}？`,
    message: '会拉取新镜像并用相同的配置重建容器；新容器启动失败时自动恢复原来的容器。数据卷和挂载的文件夹都会保留。',
    confirmLabel: '更新',
  })
  if (!ok) return
  await runTask(item.id, `更新 ${name}`, () => apiPost(`/api/automation/update-plans/${plan.plan_id}/apply`, { confirm: true }), [loadList('containers')])
}

async function editContainer(item) {
  const project = composeProject(item)
  if (project) {
    router.push({ path: '/containers/compose', query: { project, tab: 'yaml' } })
    return
  }
  takeover.value = { open: true, loading: true, busy: false, item, plan: null, yaml: '', error: '' }
  try {
    const plan = await apiGet(`/api/compose/takeover/${item.id}`)
    takeover.value = { ...takeover.value, loading: false, plan, yaml: plan.yaml }
  } catch (failure) {
    takeover.value = { ...takeover.value, loading: false, error: failure.message }
  }
}

async function confirmTakeover() {
  const { item, plan, yaml } = takeover.value
  takeover.value = { ...takeover.value, busy: true, error: '' }
  const task = await runTask(item.id, `接管 ${plan.container_name}`, () => apiPost(`/api/compose/takeover/${item.id}`, { confirm: true, yaml }), [loadList('containers')])
  takeover.value = { ...takeover.value, busy: false }
  if (task?.status === 'succeeded') {
    takeover.value = { ...takeover.value, open: false }
    router.push({ path: '/containers/compose', query: { project: plan.service, tab: 'yaml' } })
  } else {
    takeover.value = { ...takeover.value, error: task?.error_message || '接管没有完成，原来的容器已恢复。' }
  }
}

async function pullImage() {
  const reference = pullReference.value.trim()
  if (!reference) return
  pulling.value = true
  const task = await runTask('pull', `拉取 ${reference}`, () => apiPost('/api/docker/images/pull', { reference }), [loadList('images')])
  pulling.value = false
  if (task?.status === 'succeeded') pullReference.value = ''
}

async function removeImage(image) {
  const reference = (image.tags || [])[0] || image.id
  const ok = await confirmAction({ title: `删除镜像 ${reference}？`, message: '只能删除没有容器使用的镜像。', confirmLabel: '删除', danger: true })
  if (!ok) return
  await runTask(image.id, `删除 ${reference}`, () => apiPost('/api/docker/images/remove', { reference, confirm: true }), [loadList('images')])
}

async function pruneImages() {
  const ok = await confirmAction({
    title: `清理 ${imageCounts.value.unused} 个可回收镜像？`,
    message: '删除所有没有容器使用的镜像，正在使用的镜像不受影响。删除后需要时会重新拉取。',
    confirmLabel: '清理',
    danger: true,
  })
  if (!ok) return
  pruning.value = true
  const task = await runTask('prune', '清理可回收镜像', () => apiPost('/api/docker/images/prune', {}), [loadList('images')])
  pruning.value = false
  if (task?.status === 'succeeded' && task.result) notify(`已删除 ${task.result.images_deleted} 个镜像，释放 ${formatBytes(task.result.space_reclaimed_bytes)}`, 'ok')
}

async function createNetwork() {
  const name = newNetwork.value.name.trim()
  if (!name) return
  const task = await runTask('network-new', `新建网络 ${name}`, () => apiPost('/api/docker/networks/create', { name, internal: newNetwork.value.internal }), [loadList('networks')])
  if (task?.status === 'succeeded') newNetwork.value = { name: '', internal: false }
}

async function removeNetwork(network) {
  const ok = await confirmAction({ title: `删除网络 ${network.name}？`, message: '只能删除没有容器连接的网络。', confirmLabel: '删除', danger: true })
  if (!ok) return
  await runTask(network.id, `删除网络 ${network.name}`, () => apiPost('/api/docker/networks/remove', { reference: network.id, confirm: true }), [loadList('networks')])
}

async function createVolume() {
  const name = newVolume.value.trim()
  if (!name) return
  const task = await runTask('volume-new', `新建数据卷 ${name}`, () => apiPost('/api/docker/volumes/create', { name }), [loadList('volumes')])
  if (task?.status === 'succeeded') newVolume.value = ''
}

async function removeVolume(volume) {
  const ok = await confirmAction({ title: `删除数据卷 ${volume.name}？`, message: '数据卷里的数据会被永久删除，无法恢复。只能删除没有容器使用的数据卷。', confirmLabel: '永久删除', danger: true })
  if (!ok) return
  await runTask(volume.name, `删除数据卷 ${shortId(volume.name, 16)}`, () => apiPost('/api/docker/volumes/remove', { name: volume.name, confirm: true }), [loadList('volumes')])
}

const protectedNames = ref([])
const protecting = ref(false)

async function loadProtected() {
  if (!isAdmin.value) return
  try {
    protectedNames.value = (await apiGet('/api/docker/protected'))?.names || []
  } catch {
    protectedNames.value = []
  }
}

async function toggleProtected(name, on) {
  protecting.value = true
  const next = on ? [...new Set([...protectedNames.value, name])] : protectedNames.value.filter((item) => item !== name)
  try {
    protectedNames.value = (await apiRequest('/api/docker/protected', { method: 'PUT', body: { names: next } }))?.names || next
    notify(on ? `${name} 已设为受保护，只有管理员能看到` : `${name} 已取消保护`, 'ok')
    loadList('containers')
  } catch (failure) {
    notify(`设置失败：${failure.message}`, 'error')
  } finally {
    protecting.value = false
  }
}

async function openDetail(item) {
  const id = item.id
  if (selected.value !== id) {
    detail.value = null
    stats.value = null
    logs.value = null
  }
  selected.value = id
  selectedName.value = containerName(item)
  detailError.value = ''
  detailLoading.value = true
  const requests = [apiGet(`/api/docker/containers/${id}`), apiGet(`/api/docker/containers/${id}/stats`)]
  if (canOperate.value) requests.push(apiGet(`/api/docker/containers/${id}/logs?tail=200`))
  const [info, sample, tail] = await Promise.allSettled(requests)
  if (selected.value !== id) return
  detail.value = info.status === 'fulfilled' ? info.value : null
  detailError.value = info.status === 'rejected' ? info.reason.message : ''
  stats.value = sample.status === 'fulfilled' ? sample.value?.stats || null : null
  logs.value = tail && tail.status === 'fulfilled' ? tail.value : null
  detailLoading.value = false
}

async function reloadLogs() {
  if (!selected.value) return
  try {
    logs.value = await apiGet(`/api/docker/containers/${selected.value}/logs?tail=200`)
  } catch (failure) {
    notify(`读取日志失败：${failure.message}`, 'error')
  }
}

function closeDetail() {
  selected.value = null
  detail.value = null
  stats.value = null
  logs.value = null
}

function onKey(event) {
  if (event.key === 'Escape' && selected.value && !document.querySelector('dialog[open]')) closeDetail()
}

watch(() => props.section, () => {
  query.value = ''
  closeDetail()
  refresh()
})

// The home page sends people here for one container, and for its log.
async function openFromAddress() {
  const { open, view: part } = route.query
  if (!open) return
  const item = lists.value.containers.find((entry) => entry.id === open)
  router.replace({ query: {} })
  if (!item) return
  await openDetail(item)
  if (part === 'logs') nextTick(() => document.querySelector('.log-view')?.scrollIntoView({ block: 'center' }))
}

onMounted(() => {
  refresh().then(openFromAddress)
  loadProtected()
  timer = window.setInterval(() => {
    if (document.visibilityState !== 'visible') return
    if (props.section === 'containers') loadList('containers')
    if (activeTasks.value) loadTasks()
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
    <section class="wb-head">
      <span class="wb-node">本机 Docker <span class="tone-label" :data-tone="engineState.tone">{{ engineState.label }}</span></span>
      <span v-if="engine && engine.enabled" class="cell-sub">Docker {{ engine.engine_version || '—' }} · API {{ engine.api_version || '—' }} · 写操作{{ mutationsEnabled ? '已开启' : '已关闭' }}</span>
      <span class="grow"></span>
      <RouterLink class="admin-button" to="/nodes">远程节点</RouterLink>
      <button v-if="section === 'images' && isAdmin" type="button" class="admin-button" :disabled="!mutationsEnabled || pruning || !imageCounts.unused" @click="pruneImages">{{ pruning ? '正在清理' : '清理可回收镜像' }}</button>
      <button type="button" class="admin-button" :disabled="refreshing" @click="refresh">{{ refreshing ? '正在刷新' : '刷新' }}</button>
    </section>
    <p v-if="engineError" class="admin-error">{{ engineError }}</p>
    <p v-else-if="engine && !engine.enabled" class="admin-hint">Docker 集成未启用。设置 QNAP_DOCKER_ENABLED=true 并把 Docker socket 挂载进容器后重启面板。</p>
    <p v-else-if="engine && !mutationsEnabled" class="admin-hint">写操作已关闭，只能查看。在面板环境变量中设置 QNAP_DOCKER_MUTATIONS_ENABLED=true 并重启后开启。</p>
    <p v-else-if="engine && !canOperate" class="admin-hint">当前角色只能查看，操作需要运维或管理员权限。</p>

    <template v-if="section === 'containers'">
      <div class="wb-stats" role="group" aria-label="按状态筛选">
        <button type="button" class="wb-stat" :aria-pressed="stateFilter === 'all'" @click="stateFilter = 'all'"><span>总容器</span><strong>{{ counts.total }}</strong></button>
        <button type="button" class="wb-stat" :aria-pressed="stateFilter === 'running'" @click="stateFilter = 'running'"><span>运行中</span><strong>{{ counts.running }}</strong></button>
        <button type="button" class="wb-stat" :aria-pressed="stateFilter === 'stopped'" @click="stateFilter = 'stopped'"><span>已停止</span><strong>{{ counts.stopped }}</strong></button>
        <RouterLink class="wb-stat" to="/settings/updates"><span>自动更新</span><strong>{{ counts.autoUpdate }}</strong></RouterLink>
      </div>
    </template>

    <template v-if="section === 'images'">
      <div v-if="canOperate" class="wb-pull">
        <input v-model="pullReference" class="admin-input mono" type="text" placeholder="例如 nginx:alpine" aria-label="镜像名称" @keydown.enter="pullImage" />
        <button type="button" class="admin-button primary" :disabled="!mutationsEnabled || pulling || !pullReference.trim()" @click="pullImage">{{ pulling ? '正在拉取' : '拉取镜像' }}</button>
      </div>
    </template>

    <section v-if="canOperate" class="wb-tasks">
      <button type="button" :aria-expanded="tasksOpen" @click="tasksOpen = !tasksOpen; loadTasks()">
        <span class="grow"><strong>{{ section === 'images' ? '镜像任务' : section === 'resources' ? '网络与数据卷任务' : '容器任务' }}</strong><span class="cell-sub">{{ activeTasks ? `${activeTasks} 个正在进行` : sectionTasks.length ? `最近 ${sectionTasks.length} 个任务` : '暂无任务' }}</span></span>
        <span aria-hidden="true">{{ tasksOpen ? '▾' : '▸' }}</span>
      </button>
      <ul v-if="tasksOpen">
        <li v-for="task in sectionTasks.slice(0, 10)" :key="task.id">
          <span class="tone-label" :data-tone="taskState(task.status).tone">{{ taskState(task.status).label }}</span>
          <span>{{ TASK_NAMES[task.task_type] || task.task_type }}</span>
          <span class="cell-sub">{{ formatDateTime(task.created_at) }}</span>
          <span v-if="task.error_message" class="cell-sub">{{ task.error_message }}</span>
        </li>
        <li v-if="!sectionTasks.length" class="cell-sub">暂无任务</li>
      </ul>
    </section>

    <div class="wb-toolbar">
      <input v-if="section !== 'resources'" v-model="query" class="admin-input" type="search" :placeholder="section === 'images' ? '搜索镜像名称或 ID' : '搜索容器名称、镜像或项目'" aria-label="搜索" />
      <div v-if="section === 'images'" class="admin-segmented" role="group" aria-label="按使用情况筛选">
        <button type="button" :aria-pressed="imageFilter === 'all'" @click="imageFilter = 'all'">全部<span class="seg-count">{{ imageCounts.all }}</span></button>
        <button type="button" :aria-pressed="imageFilter === 'used'" @click="imageFilter = 'used'">使用中<span class="seg-count">{{ imageCounts.used }}</span></button>
        <button type="button" :aria-pressed="imageFilter === 'unused'" @click="imageFilter = 'unused'">可回收<span class="seg-count">{{ imageCounts.unused }}</span></button>
      </div>
      <div v-if="section === 'containers'" class="admin-segmented" role="group" aria-label="显示方式">
        <button type="button" :aria-pressed="view === 'grid'" @click="view = 'grid'">卡片</button>
        <button type="button" :aria-pressed="view === 'list'" @click="view = 'list'">列表</button>
      </div>
    </div>
    <p v-for="key in listsForSection()" v-show="errors[key]" :key="key" class="admin-error">{{ errors[key] }}</p>

    <template v-if="section === 'containers'">
      <div v-if="view === 'grid'" class="wb-grid">
        <article v-for="item in containers" :key="item.id" class="wb-card selectable" :aria-selected="selected === item.id" @click="openDetail(item)">
          <div class="wb-card-head">
            <CardIcon :card="item" :size="38" />
            <span class="wb-card-title"><strong>{{ containerName(item) }}<span v-if="item.protected" class="wb-lock" title="受保护：只有管理员能看到">🔒</span></strong><span class="mono">{{ item.image }}</span></span>
            <span class="tone-label" :data-tone="stateOf(item.state).tone">{{ busy[item.id] ? '处理中' : stateOf(item.state).label }}</span>
          </div>
          <div class="wb-card-meta">
            <span>{{ item.status }}</span>
            <span class="mono">端口：{{ formatPorts(item.ports) }}</span>
            <span v-if="composeProject(item)">Compose 项目：{{ composeProject(item) }}</span>
          </div>
          <div v-if="canOperate" class="wb-actions" @click.stop>
            <button v-if="item.state !== 'running'" type="button" :disabled="!canAct(item, 'start')" @click="runAction(item, 'start')">启动</button>
            <button v-else type="button" :disabled="!canAct(item, 'stop')" @click="runAction(item, 'stop')">停止</button>
            <button type="button" :disabled="!canAct(item, 'restart')" @click="runAction(item, 'restart')">重启</button>
            <button type="button" title="检查并更新镜像" :disabled="!canAct(item, 'update')" @click="updateContainer(item)">更新</button>
            <button v-if="isAdmin" type="button" :title="composeProject(item) ? '编辑所属 Compose 项目' : '生成 Compose 文件并接管'" :disabled="!canAct(item, 'edit')" @click="editContainer(item)">编辑</button>
            <button type="button" class="danger" title="删除容器（保留数据卷）" :disabled="!canAct(item, 'remove')" @click="removeContainer(item)">删除</button>
          </div>
        </article>
        <p v-if="loaded.containers && !containers.length && !dockerOff" class="admin-empty">{{ lists.containers.length ? '没有符合筛选条件的容器。' : '这台主机上还没有容器。' }}</p>
      </div>
      <div v-else class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>名称</th><th>状态</th><th class="hide-narrow">镜像</th><th class="hide-narrow">端口</th><th class="hide-narrow">创建</th><th><span class="sr-only">操作</span></th></tr></thead>
          <tbody>
            <tr v-for="item in containers" :key="item.id" class="selectable" :aria-selected="selected === item.id" @click="openDetail(item)">
              <td><strong>{{ containerName(item) }}</strong><span v-if="composeProject(item)" class="cell-sub">Compose 项目 {{ composeProject(item) }}</span></td>
              <td><span class="tone-label" :data-tone="stateOf(item.state).tone">{{ stateOf(item.state).label }}</span><span class="cell-sub">{{ item.status }}</span></td>
              <td class="hide-narrow mono">{{ item.image }}</td>
              <td class="hide-narrow mono">{{ formatPorts(item.ports) }}</td>
              <td class="hide-narrow">{{ formatRelative(item.created) }}</td>
              <td class="cell-actions" @click.stop>
                <div class="row-actions">
                  <button v-if="item.state !== 'running'" type="button" class="admin-button small" :disabled="!canAct(item, 'start')" @click="runAction(item, 'start')">启动</button>
                  <button v-else type="button" class="admin-button small" :disabled="!canAct(item, 'restart')" @click="runAction(item, 'restart')">重启</button>
                  <button v-if="item.state === 'running'" type="button" class="admin-button small" :disabled="!canAct(item, 'stop')" @click="runAction(item, 'stop')">停止</button>
                  <button type="button" class="admin-button small" :disabled="!canAct(item, 'update')" @click="updateContainer(item)">更新</button>
                  <button v-if="isAdmin" type="button" class="admin-button small" :disabled="!canAct(item, 'edit')" @click="editContainer(item)">编辑</button>
                  <button type="button" class="admin-button small danger" :disabled="!canAct(item, 'remove')" @click="removeContainer(item)">删除</button>
                </div>
              </td>
            </tr>
            <tr v-if="loaded.containers && !containers.length && !dockerOff"><td colspan="6" class="admin-empty">{{ lists.containers.length ? '没有符合筛选条件的容器。' : '这台主机上还没有容器。' }}</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <div v-else-if="section === 'images'" class="admin-table-wrap">
      <table class="admin-table">
        <thead><tr><th>镜像</th><th class="num">大小</th><th class="hide-narrow">创建</th><th>使用情况</th><th><span class="sr-only">操作</span></th></tr></thead>
        <tbody>
          <tr v-for="image in images" :key="image.id">
            <td><span class="mono">{{ (image.tags || []).join(', ') || '无标签' }}</span><span class="cell-sub mono">{{ shortId(image.id) }}</span></td>
            <td class="num">{{ formatBytes(image.size_bytes) }}</td>
            <td class="hide-narrow">{{ formatDateTime(image.created) }}</td>
            <td><span class="tone-label" :data-tone="image.containers > 0 ? 'ok' : 'muted'">{{ image.containers > 0 ? `使用中 ${image.containers}` : image.containers === 0 ? '可回收' : '—' }}</span></td>
            <td class="cell-actions"><button v-if="isAdmin" type="button" class="admin-button small danger" :disabled="!mutationsEnabled || image.containers !== 0 || Boolean(busy[image.id])" @click="removeImage(image)">删除</button></td>
          </tr>
          <tr v-if="loaded.images && !images.length && !dockerOff"><td colspan="5" class="admin-empty">{{ lists.images.length ? '没有符合筛选条件的镜像。' : '没有本地镜像。' }}</td></tr>
        </tbody>
      </table>
    </div>

    <template v-else>
      <section class="admin-panel">
        <h2>网络</h2>
        <div v-if="canOperate" class="wb-pull">
          <input v-model="newNetwork.name" class="admin-input mono" type="text" placeholder="新网络名称" aria-label="新网络名称" @keydown.enter="createNetwork" />
          <label class="form-check wb-check"><input v-model="newNetwork.internal" type="checkbox" /> 内部网络（不能访问外网）</label>
          <button type="button" class="admin-button primary" :disabled="!mutationsEnabled || !newNetwork.name.trim() || Boolean(busy['network-new'])" @click="createNetwork">新建网络</button>
        </div>
        <div class="admin-table-wrap">
          <table class="admin-table">
            <thead><tr><th>名称</th><th>驱动</th><th class="hide-narrow">范围</th><th class="num">容器</th><th class="hide-narrow">属性</th><th><span class="sr-only">操作</span></th></tr></thead>
            <tbody>
              <tr v-for="network in lists.networks" :key="network.id">
                <td>{{ network.name }}</td>
                <td>{{ network.driver }}</td>
                <td class="hide-narrow">{{ network.scope }}</td>
                <td class="num">{{ network.container_count ?? '—' }}</td>
                <td class="hide-narrow"><div class="chip-row"><span v-if="builtinNetwork(network)" class="chip">系统自带</span><span v-if="network.internal" class="chip">内部网络</span><span v-if="network.attachable" class="chip">可附加</span></div></td>
                <td class="cell-actions"><button v-if="isAdmin" type="button" class="admin-button small danger" :disabled="!mutationsEnabled || builtinNetwork(network) || network.container_count > 0 || Boolean(busy[network.id])" @click="removeNetwork(network)">删除</button></td>
              </tr>
              <tr v-if="loaded.networks && !lists.networks.length && !dockerOff"><td colspan="6" class="admin-empty">没有网络。</td></tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="admin-panel">
        <h2>数据卷</h2>
        <div v-if="canOperate" class="wb-pull">
          <input v-model="newVolume" class="admin-input mono" type="text" placeholder="新数据卷名称" aria-label="新数据卷名称" @keydown.enter="createVolume" />
          <button type="button" class="admin-button primary" :disabled="!mutationsEnabled || !newVolume.trim() || Boolean(busy['volume-new'])" @click="createVolume">新建数据卷</button>
        </div>
        <div class="admin-table-wrap">
          <table class="admin-table">
            <thead><tr><th>名称</th><th>驱动</th><th class="hide-narrow">创建</th><th><span class="sr-only">操作</span></th></tr></thead>
            <tbody>
              <tr v-for="volume in lists.volumes" :key="volume.name">
                <td><span class="mono">{{ isAnonymous(volume) ? shortId(volume.name, 16) : volume.name }}</span> <span v-if="isAnonymous(volume)" class="chip">匿名</span></td>
                <td>{{ volume.driver }}</td>
                <td class="hide-narrow">{{ formatDateTime(volume.created_at) }}</td>
                <td class="cell-actions"><button v-if="isAdmin" type="button" class="admin-button small danger" :disabled="!mutationsEnabled || Boolean(busy[volume.name])" @click="removeVolume(volume)">删除</button></td>
              </tr>
              <tr v-if="loaded.volumes && !lists.volumes.length && !dockerOff"><td colspan="4" class="admin-empty">没有数据卷。</td></tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <AdminDialog :open="takeover.open" title="生成 Compose 文件并接管" xwide @close="takeover.open = false">
      <p v-if="takeover.loading" class="admin-empty">正在根据容器当前的配置生成 Compose 文件…</p>
      <p v-if="takeover.error" class="admin-error">{{ takeover.error }}</p>
      <template v-if="takeover.plan">
        <p>容器 <strong>{{ takeover.plan.container_name }}</strong> 不是用 Compose 创建的，没有可以编辑的文件。接管后它会变成 Compose 项目，以后在 Compose 页面修改端口、环境变量、挂载后重建即可。</p>
        <ul class="plain-list">
          <li>文件保存到 <span class="mono">{{ takeover.plan.directory }}/docker-compose.yml</span></li>
          <li>接管时容器会重建一次，服务中断几秒；数据卷和挂载的文件夹原样沿用。</li>
          <li>新容器启动失败时自动恢复原来的容器。</li>
        </ul>
        <p v-if="takeover.plan.warnings?.length" class="admin-hint">这些挂载无法写进文件，接管后不会保留：{{ takeover.plan.warnings.join('，') }}</p>
        <label class="wb-form"><span>可以先检查或修改生成的文件：</span><textarea v-model="takeover.yaml" class="wb-code" spellcheck="false" aria-label="Compose 文件"></textarea></label>
      </template>
      <div class="admin-actions">
        <button type="button" class="admin-button" @click="takeover.open = false">取消</button>
        <button type="button" class="admin-button primary" :disabled="!takeover.plan || takeover.busy" @click="confirmTakeover">{{ takeover.busy ? '正在接管' : '接管' }}</button>
      </div>
    </AdminDialog>

    <aside v-if="selected" class="admin-drawer" role="dialog" :aria-label="`容器 ${detail?.name || selectedName} 的详情`">
      <header>
        <div class="grow">
          <h2>{{ detail?.name || selectedName }}</h2>
          <span v-if="detail" class="tone-label" :data-tone="stateOf(detail.state?.Status).tone">{{ stateOf(detail.state?.Status).label }}</span>
        </div>
        <label v-if="isAdmin && detail" class="form-check" title="受保护的容器只有管理员能看到：运维、只读用户和展示屏都看不到它和它的导航卡片">
          <input type="checkbox" :checked="protectedNames.includes(detail.name)" :disabled="protecting" @change="toggleProtected(detail.name, $event.target.checked)" /> 受保护
        </label>
        <button type="button" class="admin-button small" @click="closeDetail">关闭</button>
      </header>
      <div class="drawer-body">
        <p v-if="detailLoading && !detail" class="admin-empty">正在读取容器详情…</p>
        <p v-if="detailError" class="admin-error">{{ detailError }}</p>
        <template v-if="detail">
          <section class="drawer-section">
            <h3>基本信息</h3>
            <dl class="kv">
              <dt>ID</dt><dd class="mono">{{ shortId(detail.id) }}</dd>
              <dt>镜像</dt><dd class="mono">{{ detail.image }}</dd>
              <dt>创建于</dt><dd>{{ formatDateTime(detail.created) }}</dd>
              <dt>启动于</dt><dd>{{ formatDateTime(detail.state?.StartedAt) }}</dd>
              <dt>重启策略</dt><dd>{{ restartPolicy(detail.restart_policy) }}</dd>
              <dt>重启次数</dt><dd>{{ detail.restart_count ?? 0 }}</dd>
              <dt>健康检查</dt><dd>{{ healthText(detail.health) }}</dd>
              <dt>特权模式</dt><dd>{{ detail.privileged ? '是' : '否' }}</dd>
            </dl>
          </section>
          <section v-if="stats" class="drawer-section">
            <h3>资源占用 <small>采样于 {{ formatDateTime(stats.sampled_at) }}</small></h3>
            <dl class="kv">
              <dt>CPU</dt><dd>{{ stats.cpu?.available ? `${stats.cpu.percent}%，${stats.cpu.online_cpus} 核可用` : '—' }}</dd>
              <dt>内存</dt><dd>{{ stats.memory?.available ? `${formatBytes(stats.memory.usage_bytes)} / ${formatBytes(stats.memory.limit_bytes)}（${stats.memory.percent}%）` : '—' }}</dd>
              <dt>网络</dt><dd>{{ stats.network?.available ? `接收 ${formatBytes(stats.network.rx_bytes)}，发送 ${formatBytes(stats.network.tx_bytes)}` : '—' }}</dd>
              <dt>磁盘</dt><dd>{{ stats.block_io?.available ? `读取 ${formatBytes(stats.block_io.read_bytes)}，写入 ${formatBytes(stats.block_io.write_bytes)}` : '—' }}</dd>
              <dt>进程</dt><dd>{{ stats.pids?.available ? stats.pids.current : '—' }}</dd>
            </dl>
          </section>
          <section v-if="(detail.networks || []).length" class="drawer-section">
            <h3>网络</h3>
            <ul class="plain-list"><li v-for="(network, index) in detail.networks" :key="index" class="mono">{{ describeNetwork(network) }}</li></ul>
          </section>
          <section v-if="(detail.mounts || []).length" class="drawer-section">
            <h3>挂载</h3>
            <ul class="plain-list"><li v-for="(mount, index) in detail.mounts" :key="index" class="mono">{{ describeMount(mount) }}</li></ul>
          </section>
          <section v-if="(detail.environment_keys || []).length" class="drawer-section">
            <h3>环境变量 <small>只显示变量名</small></h3>
            <div class="chip-row"><span v-for="key in detail.environment_keys" :key="key" class="chip mono">{{ key }}</span></div>
          </section>
          <section v-if="canOperate" class="drawer-section">
            <h3>最近日志 <button type="button" class="admin-button small" @click="reloadLogs">刷新日志</button></h3>
            <div class="log-view">
              <template v-if="logs && logs.lines && logs.lines.length"><span v-for="(line, index) in logs.lines" :key="index" class="log-line" :class="line.stream">{{ line.text }}</span></template>
              <span v-else class="log-line">暂无日志输出。</span>
            </div>
          </section>
        </template>
      </div>
    </aside>
  </div>
</template>
