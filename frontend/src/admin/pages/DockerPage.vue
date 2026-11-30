<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { apiGet, apiPost } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatBytes, formatDateTime, formatRelative, shortId } from '../../lib/format.js'
import { waitForDockerTask } from '../../lib/jobs.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'

const TABS = [['containers', '容器'], ['images', '镜像'], ['networks', '网络'], ['volumes', '数据卷']]
const LIST_PATHS = { containers: '/api/docker/containers', images: '/api/docker/images', networks: '/api/docker/networks', volumes: '/api/docker/volumes' }
const STATES = { running: ['ok', '运行中'], restarting: ['warn', '重启中'], paused: ['warn', '已暂停'], exited: ['muted', '已停止'], created: ['muted', '已创建'], dead: ['error', '异常'], removing: ['muted', '删除中'] }
const ACTIONS = { start: '启动', stop: '停止', restart: '重启' }
const ACTION_NOTES = { stop: '容器停止后，它提供的服务将无法访问。', restart: '容器会先停止再启动，期间服务短暂中断。' }
const REFRESH_MS = 15000

const { hasRole } = useSession()
const canOperate = computed(() => hasRole('operator'))
const tab = ref('containers')
const engine = ref(null)
const engineError = ref('')
const lists = ref({ containers: [], images: [], networks: [], volumes: [] })
const errors = ref({})
const loaded = ref({})
const refreshing = ref(false)
const query = ref('')
const stateFilter = ref('all')
const busy = ref({})
const selected = ref(null)
const selectedName = ref('')
const detail = ref(null)
const stats = ref(null)
const logs = ref(null)
const detailError = ref('')
const detailLoading = ref(false)
let timer = null

const mutationsEnabled = computed(() => Boolean(engine.value?.mutations_enabled))
const engineState = computed(() => {
  if (engineError.value) return { tone: 'error', label: '读取失败' }
  if (!engine.value) return { tone: 'pending', label: '读取中' }
  if (!engine.value.enabled) return { tone: 'muted', label: '未启用' }
  return engine.value.connected ? { tone: 'ok', label: '已连接' } : { tone: 'warn', label: '未连接' }
})
const runningCount = computed(() => lists.value.containers.filter((item) => item.state === 'running').length)
const containers = computed(() => {
  const text = query.value.trim().toLowerCase()
  return lists.value.containers.filter((item) => {
    if (stateFilter.value === 'running' && item.state !== 'running') return false
    if (stateFilter.value === 'stopped' && item.state === 'running') return false
    if (!text) return true
    return [containerName(item), item.image, composeProject(item)].some((value) => String(value || '').toLowerCase().includes(text))
  })
})

function containerName(item) { return (item?.names && item.names[0]) || item?.name || shortId(item?.id) }
function composeProject(item) { return item?.labels?.['com.docker.compose.project'] || '' }
function stateOf(value) {
  const [tone, label] = STATES[value] || ['muted', value || '未知']
  return { tone, label }
}
function formatPorts(ports) {
  const parts = []
  for (const port of ports || []) {
    const text = port.PublicPort ? `${port.PublicPort}→${port.PrivatePort}/${port.Type}` : `${port.PrivatePort}/${port.Type}`
    if (!parts.includes(text)) parts.push(text)
  }
  return parts.join('  ') || '—'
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
  try {
    const data = await apiGet(LIST_PATHS[key])
    lists.value = { ...lists.value, [key]: data?.items || [] }
    errors.value = { ...errors.value, [key]: '' }
  } catch (failure) {
    errors.value = { ...errors.value, [key]: failure.message }
  } finally {
    loaded.value = { ...loaded.value, [key]: true }
  }
}

async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await Promise.all([loadEngine(), loadList(tab.value)])
  } finally {
    refreshing.value = false
  }
}

function canAct(item, action) {
  if (!canOperate.value || !mutationsEnabled.value || busy.value[item.id]) return false
  return action === 'start' ? item.state !== 'running' : item.state === 'running'
}

async function runAction(item, action) {
  const name = containerName(item)
  if (action !== 'start') {
    const ok = await confirmAction({ title: `${ACTIONS[action]}容器 ${name}？`, message: ACTION_NOTES[action], confirmLabel: ACTIONS[action], danger: action === 'stop' })
    if (!ok) return
  }
  busy.value = { ...busy.value, [item.id]: action }
  try {
    const data = await apiPost(`/api/docker/containers/${item.id}/${action}`)
    const task = await waitForDockerTask(data?.task)
    if (task.status === 'succeeded') notify(`已${ACTIONS[action]} ${name}`, 'ok')
    else notify(`${ACTIONS[action]} ${name} 失败：${task.error_message || task.status}`, 'error')
  } catch (failure) {
    notify(`${ACTIONS[action]} ${name} 失败：${failure.message}`, 'error')
  } finally {
    const next = { ...busy.value }
    delete next[item.id]
    busy.value = next
    await loadList('containers')
    if (selected.value === item.id) openDetail(item)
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

watch(tab, (key) => {
  if (!loaded.value[key]) loadList(key)
})

onMounted(() => {
  refresh()
  timer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && tab.value === 'containers') loadList('containers')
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
      <span class="tone-label" :data-tone="engineState.tone">Docker 引擎{{ engineState.label }}</span>
      <dl v-if="engine && engine.enabled" class="ledger-facts">
        <div><dt>版本</dt><dd>{{ engine.engine_version || '—' }}</dd></div>
        <div><dt>API</dt><dd>{{ engine.api_version || '—' }}</dd></div>
        <div><dt>访问方式</dt><dd>{{ engine.read_only_client ? '只读' : '读写' }}</dd></div>
        <div><dt>写操作</dt><dd>{{ mutationsEnabled ? '已开启' : '已关闭' }}</dd></div>
      </dl>
      <span v-else class="grow"></span>
      <button type="button" class="admin-button" :disabled="refreshing" @click="refresh">{{ refreshing ? '正在刷新' : '刷新' }}</button>
    </section>
    <p v-if="engineError" class="admin-error">{{ engineError }}</p>
    <p v-else-if="engine && !engine.enabled" class="admin-hint">Docker 集成未启用。设置 QNAP_DOCKER_ENABLED=true 并把 Docker socket 挂载进容器后重启面板。</p>
    <p v-else-if="engine && !mutationsEnabled" class="admin-hint">写操作已关闭，启动、停止和重启按钮暂不可用。在面板环境变量中设置 QNAP_DOCKER_MUTATIONS_ENABLED=true 并重启后开启。</p>
    <p v-else-if="engine && !canOperate" class="admin-hint">当前角色只能查看，启动、停止和重启需要运维或管理员权限。</p>

    <div class="admin-toolbar">
      <div class="admin-segmented" role="tablist" aria-label="Docker 资源">
        <button v-for="[key, label] in TABS" :key="key" type="button" role="tab" :aria-selected="tab === key" @click="tab = key">{{ label }}<span v-if="loaded[key]" class="seg-count">{{ lists[key].length }}</span></button>
      </div>
      <template v-if="tab === 'containers'">
        <input v-model="query" class="admin-input" type="search" placeholder="按名称、镜像或项目筛选" aria-label="筛选容器" />
        <div class="admin-segmented" role="group" aria-label="按状态筛选">
          <button type="button" :aria-pressed="stateFilter === 'all'" @click="stateFilter = 'all'">全部</button>
          <button type="button" :aria-pressed="stateFilter === 'running'" @click="stateFilter = 'running'">运行中<span class="seg-count">{{ runningCount }}</span></button>
          <button type="button" :aria-pressed="stateFilter === 'stopped'" @click="stateFilter = 'stopped'">未运行</button>
        </div>
      </template>
    </div>
    <p v-if="errors[tab]" class="admin-error">{{ errors[tab] }}</p>

    <div v-if="tab === 'containers'" class="admin-table-wrap">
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
                <template v-if="item.state === 'running'">
                  <button type="button" class="admin-button small" :disabled="!canAct(item, 'restart')" @click="runAction(item, 'restart')">{{ busy[item.id] === 'restart' ? '正在重启' : '重启' }}</button>
                  <button type="button" class="admin-button small" :disabled="!canAct(item, 'stop')" @click="runAction(item, 'stop')">{{ busy[item.id] === 'stop' ? '正在停止' : '停止' }}</button>
                </template>
                <button v-else type="button" class="admin-button small" :disabled="!canAct(item, 'start')" @click="runAction(item, 'start')">{{ busy[item.id] === 'start' ? '正在启动' : '启动' }}</button>
              </div>
            </td>
          </tr>
          <tr v-if="loaded.containers && !containers.length"><td colspan="6" class="admin-empty">{{ lists.containers.length ? '没有符合筛选条件的容器。' : '这台主机上还没有容器。' }}</td></tr>
        </tbody>
      </table>
    </div>

    <div v-else-if="tab === 'images'" class="admin-table-wrap">
      <table class="admin-table">
        <thead><tr><th>标签</th><th class="hide-narrow">ID</th><th class="num">大小</th><th class="hide-narrow">创建</th><th class="num">使用中的容器</th></tr></thead>
        <tbody>
          <tr v-for="image in lists.images" :key="image.id">
            <td class="mono">{{ (image.tags || []).join(', ') || '无标签' }}</td>
            <td class="hide-narrow mono">{{ shortId(image.id) }}</td>
            <td class="num">{{ formatBytes(image.size_bytes) }}</td>
            <td class="hide-narrow">{{ formatRelative(image.created) }}</td>
            <td class="num">{{ image.containers >= 0 ? image.containers : '—' }}</td>
          </tr>
          <tr v-if="loaded.images && !lists.images.length"><td colspan="5" class="admin-empty">没有本地镜像。</td></tr>
        </tbody>
      </table>
    </div>

    <div v-else-if="tab === 'networks'" class="admin-table-wrap">
      <table class="admin-table">
        <thead><tr><th>名称</th><th>驱动</th><th class="hide-narrow">范围</th><th class="num">容器</th><th class="hide-narrow">属性</th></tr></thead>
        <tbody>
          <tr v-for="network in lists.networks" :key="network.id">
            <td>{{ network.name }}</td>
            <td>{{ network.driver }}</td>
            <td class="hide-narrow">{{ network.scope }}</td>
            <td class="num">{{ network.container_count ?? '—' }}</td>
            <td class="hide-narrow"><div class="chip-row"><span v-if="network.internal" class="chip">内部网络</span><span v-if="network.attachable" class="chip">可附加</span></div></td>
          </tr>
          <tr v-if="loaded.networks && !lists.networks.length"><td colspan="5" class="admin-empty">没有网络。</td></tr>
        </tbody>
      </table>
    </div>

    <div v-else class="admin-table-wrap">
      <table class="admin-table">
        <thead><tr><th>名称</th><th>驱动</th><th class="hide-narrow">创建</th></tr></thead>
        <tbody>
          <tr v-for="volume in lists.volumes" :key="volume.name">
            <td><span class="mono">{{ isAnonymous(volume) ? shortId(volume.name, 16) : volume.name }}</span> <span v-if="isAnonymous(volume)" class="chip">匿名</span></td>
            <td>{{ volume.driver }}</td>
            <td class="hide-narrow">{{ formatDateTime(volume.created_at) }}</td>
          </tr>
          <tr v-if="loaded.volumes && !lists.volumes.length"><td colspan="3" class="admin-empty">没有数据卷。</td></tr>
        </tbody>
      </table>
    </div>

    <aside v-if="selected" class="admin-drawer" role="dialog" :aria-label="`容器 ${detail?.name || selectedName} 的详情`">
      <header>
        <div class="grow">
          <h2>{{ detail?.name || selectedName }}</h2>
          <span v-if="detail" class="tone-label" :data-tone="stateOf(detail.state?.Status).tone">{{ stateOf(detail.state?.Status).label }}</span>
        </div>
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
