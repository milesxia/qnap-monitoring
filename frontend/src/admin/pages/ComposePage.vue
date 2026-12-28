<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatBytes, formatDateTime } from '../../lib/format.js'
import { waitForDockerTask } from '../../lib/jobs.js'
import { usePref } from '../../lib/prefs.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'
import '../workbench.css'

const PROJECT_STATES = { running: ['ok', '运行中'], partial: ['warn', '部分运行'], stopped: ['muted', '已停止'], not_deployed: ['muted', '未部署'], unknown: ['pending', '状态未知'] }
const SERVICE_STATES = { running: ['ok', '运行中'], partial: ['warn', '部分运行'], stopped: ['muted', '已停止'], not_created: ['muted', '未创建'], unknown: ['pending', '状态未知'] }
const OPERATIONS = { up: '部署', restart: '重启', down: '停止并删除容器' }
const SERVICE_OPERATIONS = { start: '启动', stop: '停止', restart: '重启' }
const WARNINGS = {
  share_mount_unavailable: '没有挂载 /share，无法扫描 Compose 项目。请在部署文件中加入 /share:/share:ro 挂载。',
  compose_root_unavailable: 'Compose 目录不存在或没有挂载',
  compose_root_outside_share: 'Compose 目录不在 /share 下，已忽略',
  invalid_compose_root: 'Compose 目录格式不正确，已忽略',
  docker_engine_unavailable: 'Docker 引擎不可用，无法读取项目的运行状态，只能列出 Compose 文件。',
  project_directory_unavailable: '项目目录无法读取',
  directory_scan_failed: '目录扫描失败',
}
const ERRORS = {
  docker_engine_disabled: 'Docker 集成未启用。',
  confirmation_required: '这项操作需要确认。',
  compose_config_invalid: 'Compose 配置校验失败，请先检查 YAML。',
  compose_command_timeout: 'Compose 命令执行超时。',
  compose_cli_execution_failed: 'Compose 命令执行失败。',
  compose_cli_unavailable: '面板里没有 Docker Compose 程序，请更新到最新镜像。',
  compose_service_not_found: '服务不存在，可能 Compose 文件已经修改，请刷新。',
  project_path_changed: '项目目录已变化，请刷新后重试。',
  project_files_not_mounted: '这个项目的文件夹没有挂载进面板，请按“路径”页的提示添加挂载。',
  compose_file_changed: '文件在你编辑期间被其他人或程序修改过。请重新读取后再保存，否则会覆盖对方的修改。',
  compose_file_conflict: '文件在你编辑期间被修改过，请重新读取。',
  env_file_conflict: '.env 在你编辑期间被修改过，请重新读取。',
  invalid_yaml: 'YAML 语法错误',
  services_required: 'Compose 文件中至少需要一个服务。',
  invalid_service_definition: '服务定义不正确。',
  yaml_too_complex: 'YAML 过于复杂，无法安全解析。',
  compose_file_too_large: '文件超过 1 MB，无法编辑。',
  compose_backup_failed: '保存前备份原文件失败，已取消保存。',
  compose_save_failed: '保存失败。',
  compose_root_read_only: '这个文件夹没有以可写方式挂载进面板。',
  compose_mount_read_only: '这个文件夹没有以可写方式挂载进面板。',
  invalid_project_name: '项目名称只能用小写字母、数字、- 和 _。',
  project_exists: '已经有同名的文件夹了。',
  docker_tasks_unavailable: 'Docker 任务队列未就绪，请稍后再试。',
}
const TEMPLATE = 'services:\n  app:\n    image: nginx:alpine\n    container_name: app\n    restart: unless-stopped\n    ports:\n      - "8080:80"\n    volumes:\n      - ./data:/usr/share/nginx/html\n'
const PALETTE = ['#2563eb', '#0891b2', '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#0d9488', '#4f46e5']
const REFRESH_MS = 20000

const route = useRoute()
const router = useRouter()
const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const canOperate = computed(() => hasRole('operator'))
const viewMode = usePref('qm.admin.compose.view', 'grid')
const data = ref(null)
const listError = ref('')
const refreshing = ref(false)
const query = ref('')
const statusFilter = ref('all')
const current = ref(null)
const file = ref('')
const tab = ref('services')
const tasks = ref([])
const tasksOpen = ref(false)
const services = reactive({ items: [], loading: false, error: '', protectedProject: false })
const busy = ref({})
const plan = reactive({ open: false, kind: '', operation: '', service: '', pull: false, preview: null, loading: false, error: '', acknowledged: false })
const logs = reactive({ service: '', text: '', loading: false })
const editor = reactive({ loading: false, content: '', original: '', sha256: '', saveEnabled: false, error: '', validation: null, validating: false, saving: false })
const envFile = reactive({ loading: false, content: '', original: '', sha256: '', exists: false, error: '', saving: false })
const creator = reactive({ open: false, name: '', root: '', content: TEMPLATE, env: '', deploy: true, roots: [], busy: false, error: '' })
let timer = null

const projects = computed(() => data.value?.projects || [])
const warnings = computed(() => data.value?.warnings || [])
const dirty = computed(() => editor.content !== editor.original)
const envDirty = computed(() => envFile.content !== envFile.original)
const counts = computed(() => ({
  total: projects.value.length,
  running: projects.value.filter((item) => item.status === 'running').length,
  stopped: projects.value.filter((item) => ['stopped', 'partial', 'not_deployed'].includes(item.status)).length,
  unmounted: projects.value.filter((item) => item.files_reachable === false).length,
}))
const visibleProjects = computed(() => {
  const text = query.value.trim().toLowerCase()
  return projects.value.filter((item) => {
    if (statusFilter.value === 'running' && item.status !== 'running') return false
    if (statusFilter.value === 'stopped' && !['stopped', 'partial', 'not_deployed'].includes(item.status)) return false
    if (statusFilter.value === 'unmounted' && item.files_reachable !== false) return false
    if (!text) return true
    return [item.project_name, item.directory, firstImage(item)].some((value) => String(value || '').toLowerCase().includes(text))
  })
})
const composeTasks = computed(() => tasks.value.filter((task) => String(task.task_type).startsWith('compose.')))
const activeTasks = computed(() => composeTasks.value.filter((task) => task.status === 'running' || task.status === 'queued').length)
const writableRoots = computed(() => creator.roots.filter((item) => item.writable))

function stateOf(map, value) {
  const [tone, label] = map[value] || ['muted', value || '未知']
  return { tone, label }
}
function explain(failure) {
  const base = ERRORS[failure.code] || failure.message
  const detail = failure.detail && typeof failure.detail === 'object' ? failure.detail : {}
  return detail.line ? `${base}（第 ${detail.line} 行，第 ${detail.column || 1} 列）` : base
}
function describeWarning(item) {
  const text = WARNINGS[item.code] || item.code
  return item.path && !['share_mount_unavailable', 'docker_engine_unavailable'].includes(item.code) ? `${text}：${item.path}` : text
}
function fileQuery() { return file.value ? `file=${encodeURIComponent(file.value)}` : '' }
function firstImage(item) { return item?.containers?.[0]?.image || '' }
function iconColor(name) {
  let hash = 0
  for (const char of String(name)) hash = (hash * 31 + char.charCodeAt(0)) >>> 0
  return PALETTE[hash % PALETTE.length]
}
function canManage(item) { return canOperate.value && item.files_reachable !== false }

async function loadProjects(force = false) {
  refreshing.value = true
  try {
    data.value = await apiGet(force ? '/api/compose/projects?refresh=true' : '/api/compose/projects')
    listError.value = ''
    if (current.value) current.value = projects.value.find((item) => item.project_id === current.value.project_id) || current.value
  } catch (failure) {
    listError.value = failure.message
  } finally {
    refreshing.value = false
  }
}

async function loadTasks() {
  try {
    const result = await apiGet('/api/docker/tasks?limit=30')
    tasks.value = result?.tasks || []
  } catch {
    tasks.value = []
  }
}

async function openProject(item, startTab = 'services') {
  current.value = item
  file.value = item.compose_files?.[0]?.name || ''
  Object.assign(editor, { content: '', original: '', sha256: '', error: '', validation: null })
  Object.assign(envFile, { content: '', original: '', sha256: '', exists: false, error: '' })
  Object.assign(logs, { service: '', text: '', loading: false })
  tab.value = item.files_reachable === false ? 'path' : startTab
  await showTab(tab.value, true)
}

async function closeProject() {
  if ((dirty.value || envDirty.value) && !(await confirmAction({ title: '放弃未保存的修改？', message: '修改还没有保存，关闭后会丢失。', confirmLabel: '放弃修改', danger: true }))) return
  current.value = null
  if (route.query.project) router.replace({ query: {} })
}

async function showTab(key, force = false) {
  if (!force && key === tab.value) return
  if (tab.value === 'yaml' && key !== 'yaml' && dirty.value
    && !(await confirmAction({ title: '放弃未保存的修改？', message: 'Compose 文件的修改还没有保存，切换后会丢失。', confirmLabel: '放弃修改', danger: true }))) return
  tab.value = key
  if (current.value?.files_reachable === false) return
  if (key === 'services' || key === 'logs') loadServices()
  if (key === 'yaml' && !editor.original) loadYaml()
  if (key === 'env' && !envFile.original && !envFile.exists) loadEnv()
}

async function loadServices() {
  if (!current.value) return
  services.loading = true
  services.error = ''
  try {
    const result = await apiGet(`/api/compose/projects/${current.value.project_id}/services?${fileQuery()}`)
    services.items = result.services || []
    services.protectedProject = Boolean(result.protected_project)
    if (!logs.service && services.items.length) logs.service = services.items[0].name
  } catch (failure) {
    services.items = []
    services.error = explain(failure)
  } finally {
    services.loading = false
  }
}

async function openPlan(kind, operation, service = '', pull = false, project = current.value) {
  if (project !== current.value) {
    current.value = project
    file.value = project.compose_files?.[0]?.name || ''
  }
  Object.assign(plan, { open: true, kind, operation, service, pull, preview: null, loading: true, error: '', acknowledged: false })
  const id = project.project_id
  const name = encodeURIComponent(service)
  const path = kind === 'project'
    ? `/api/compose/projects/${id}/operations/preview?operation=${operation}&${fileQuery()}`
    : `/api/compose/projects/${id}/services/${name}/operations/preview?operation=${operation}&${fileQuery()}`
  try {
    plan.preview = await apiGet(path)
  } catch (failure) {
    plan.error = explain(failure)
  } finally {
    plan.loading = false
  }
}

const planTitle = computed(() => {
  if (!current.value) return ''
  if (plan.kind === 'project' && plan.pull) return `更新项目 ${current.value.project_name}`
  const verb = plan.kind === 'project' ? OPERATIONS[plan.operation] : SERVICE_OPERATIONS[plan.operation]
  return plan.kind === 'project' ? `${verb}：${current.value.project_name}` : `${verb}服务 ${plan.service}`
})

const planNotes = computed(() => {
  const preview = plan.preview
  if (!preview) return []
  const notes = []
  if (plan.kind === 'project') {
    if (plan.operation === 'up' && plan.pull) notes.push('先拉取所有服务的最新镜像，再按 Compose 文件重建有变化的容器。数据卷保留。')
    else if (plan.operation === 'up') notes.push('按 Compose 文件创建或更新容器。配置有变化的容器会被重新创建，数据卷保留。')
    if (plan.operation === 'restart') notes.push('依次重启项目现有的容器，不会重新创建，也不会应用 Compose 文件的新修改。')
    if (plan.operation === 'down') notes.push('停止并删除项目的容器和默认网络。数据卷、镜像、Compose 文件和 .env 都会保留，之后可以重新部署。')
    if ((preview.files || []).length > 1) notes.push(`会一起使用这些文件：${preview.files.join('、')}。`)
  } else {
    notes.push('只操作这一个服务，不会连带启动它依赖的服务，也不会停止依赖它的服务。')
    if (plan.operation === 'start' && preview.dependencies_not_running?.length) notes.push(`它依赖的服务还没有运行：${preview.dependencies_not_running.join('、')}，启动后可能无法正常工作。`)
    if (plan.operation !== 'start' && preview.required_by?.length) notes.push(`这些服务依赖它，可能会受影响：${preview.required_by.join('、')}。`)
  }
  return notes
})

const planNeedsAck = computed(() => plan.kind === 'project' ? plan.operation === 'down' : Boolean(plan.preview?.confirmation_required))

async function runPlan() {
  const project = current.value
  const { kind, operation, service, pull } = plan
  const key = kind === 'project' ? `${project.project_id}:${operation}` : `service:${service}`
  plan.open = false
  const body = { file: file.value || null, timeout: pull ? 600 : 180, pull }
  if (planNeedsAck.value) body.confirm = true
  const label = kind === 'project' ? (pull ? `更新 ${project.project_name}` : `${OPERATIONS[operation]} ${project.project_name}`) : `${SERVICE_OPERATIONS[operation]} ${service}`
  const path = kind === 'project' ? `/api/compose/projects/${project.project_id}/${operation}` : `/api/compose/projects/${project.project_id}/services/${encodeURIComponent(service)}/${operation}`
  await runTask(key, label, () => apiPost(path, body))
  if (current.value?.project_id === project.project_id && ['services', 'logs'].includes(tab.value)) loadServices()
}

async function runTask(key, label, request) {
  busy.value = { ...busy.value, [key]: true }
  try {
    const result = await request()
    loadTasks()
    const task = await waitForDockerTask(result?.task, { timeoutMs: 660000 })
    if (task.status === 'succeeded') notify(`已完成：${label}`, 'ok')
    else notify(`${label} 失败：${task.error_message || task.status}`, 'error')
    return task
  } catch (failure) {
    notify(`${label} 失败：${explain(failure)}`, 'error')
    return null
  } finally {
    const next = { ...busy.value }
    delete next[key]
    busy.value = next
    await Promise.all([loadProjects(true), loadTasks()])
  }
}

async function loadLogs() {
  if (!logs.service) return
  logs.loading = true
  try {
    const result = await apiGet(`/api/compose/projects/${current.value.project_id}/services/${encodeURIComponent(logs.service)}/logs?tail=300&${fileQuery()}`)
    logs.text = result.logs || '暂无日志输出。'
  } catch (failure) {
    logs.text = `读取日志失败：${explain(failure)}`
  } finally {
    logs.loading = false
  }
}

async function loadYaml() {
  editor.loading = true
  editor.error = ''
  editor.validation = null
  try {
    const result = await apiGet(`/api/compose/projects/${current.value.project_id}/yaml?${fileQuery()}`)
    Object.assign(editor, { content: result.content, original: result.content, sha256: result.sha256, saveEnabled: Boolean(result.save_enabled) })
  } catch (failure) {
    editor.error = explain(failure)
  } finally {
    editor.loading = false
  }
}

async function validateYaml() {
  editor.validating = true
  editor.error = ''
  try {
    editor.validation = await apiPost(`/api/compose/projects/${current.value.project_id}/validate`, { file: file.value || null, content: editor.content })
  } catch (failure) {
    editor.validation = null
    editor.error = explain(failure)
  } finally {
    editor.validating = false
  }
}

async function saveYaml(rebuild) {
  editor.saving = true
  editor.error = ''
  try {
    const result = await apiRequest(`/api/compose/projects/${current.value.project_id}/yaml`, {
      method: 'PUT',
      body: { file: file.value || null, content: editor.content, expected_sha256: editor.sha256 },
    })
    editor.sha256 = result.sha256
    editor.original = editor.content
    editor.validation = null
  } catch (failure) {
    editor.error = explain(failure)
    return
  } finally {
    editor.saving = false
  }
  if (rebuild) {
    await runTask(`${current.value.project_id}:up`, `保存并重建 ${current.value.project_name}`, () => apiPost(`/api/compose/projects/${current.value.project_id}/up`, { file: file.value || null, timeout: 300 }))
  } else {
    notify('已保存。点“部署”后修改才会生效。', 'ok')
  }
}

async function loadEnv() {
  envFile.loading = true
  envFile.error = ''
  try {
    const result = await apiGet(`/api/compose/projects/${current.value.project_id}/env`)
    Object.assign(envFile, { content: result.content, original: result.content, sha256: result.sha256, exists: result.exists })
  } catch (failure) {
    envFile.error = explain(failure)
  } finally {
    envFile.loading = false
  }
}

async function saveEnv() {
  envFile.saving = true
  envFile.error = ''
  try {
    const result = await apiRequest(`/api/compose/projects/${current.value.project_id}/env`, { method: 'PUT', body: { content: envFile.content, expected_sha256: envFile.sha256 } })
    Object.assign(envFile, { sha256: result.sha256, original: envFile.content, exists: true })
    notify('已保存 .env。点“部署”后新的值才会生效。', 'ok')
  } catch (failure) {
    envFile.error = explain(failure)
  } finally {
    envFile.saving = false
  }
}

function onEditorKey(event, target) {
  if (event.key !== 'Tab' || event.shiftKey) return
  event.preventDefault()
  const area = event.target
  const start = area.selectionStart
  target.content = target.content.slice(0, start) + '  ' + target.content.slice(area.selectionEnd)
  requestAnimationFrame(() => { area.selectionStart = area.selectionEnd = start + 2 })
}

async function openCreator() {
  Object.assign(creator, { open: true, name: '', content: TEMPLATE, env: '', deploy: true, busy: false, error: '' })
  try {
    const result = await apiGet('/api/compose/roots')
    creator.roots = result.roots || []
    creator.root = writableRoots.value[0]?.path || ''
  } catch (failure) {
    creator.error = explain(failure)
  }
}

async function createProject() {
  creator.busy = true
  creator.error = ''
  try {
    const result = await apiPost('/api/compose/projects', { name: creator.name.trim(), content: creator.content, env: creator.env, root: creator.root || null })
    creator.open = false
    notify(`已创建项目 ${result.project_name}`, 'ok')
    await loadProjects(true)
    if (creator.deploy) await runTask(`${result.project_id}:up`, `部署 ${result.project_name}`, () => apiPost(`/api/compose/projects/${result.project_id}/up`, { timeout: 600, pull: true }))
    const created = projects.value.find((item) => item.project_id === result.project_id)
    if (created) openProject(created)
  } catch (failure) {
    creator.error = explain(failure)
  } finally {
    creator.busy = false
  }
}

function openFromQuery() {
  const name = route.query.project
  if (!name || !data.value) return
  const match = projects.value.find((item) => item.project_name === name)
  if (match && current.value?.project_id !== match.project_id) openProject(match, String(route.query.tab || 'services'))
}

function beforeUnload(event) {
  if (dirty.value || envDirty.value) event.preventDefault()
}

function onKey(event) {
  if (event.key === 'Escape' && current.value && !document.querySelector('dialog[open]')) closeProject()
}

watch(() => route.query.project, openFromQuery)

onMounted(async () => {
  if (!canOperate.value) return
  await Promise.all([loadProjects(), loadTasks()])
  openFromQuery()
  timer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && !Object.keys(busy.value).length) loadProjects()
  }, REFRESH_MS)
  window.addEventListener('keydown', onKey)
  window.addEventListener('beforeunload', beforeUnload)
})

onBeforeUnmount(() => {
  window.clearInterval(timer)
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('beforeunload', beforeUnload)
})
</script>

<template>
  <div class="module-page">
    <section class="wb-head">
      <span class="wb-node">Compose 项目</span>
      <span v-if="data?.roots?.length" class="cell-sub mono">{{ data.roots.join('  ·  ') }}</span>
      <span class="grow"></span>
      <button v-if="isAdmin" type="button" class="admin-button primary" @click="openCreator">新建项目</button>
      <button v-if="canOperate" type="button" class="admin-button" :disabled="refreshing" @click="loadProjects(true)">{{ refreshing ? '正在扫描' : '重新扫描' }}</button>
    </section>
    <p v-if="!canOperate" class="admin-hint">只有运维和管理员可以查看和操作 Compose 项目。</p>
    <template v-else>
      <p v-if="listError" class="admin-error">{{ listError }}</p>
      <ul v-if="warnings.length" class="plain-list">
        <li v-for="(item, index) in warnings" :key="index" class="admin-hint">{{ describeWarning(item) }}</li>
      </ul>

      <div class="wb-stats" role="group" aria-label="按状态筛选">
        <button type="button" class="wb-stat" :aria-pressed="statusFilter === 'all'" @click="statusFilter = 'all'"><span>总项目</span><strong>{{ counts.total }}</strong></button>
        <button type="button" class="wb-stat" :aria-pressed="statusFilter === 'running'" @click="statusFilter = 'running'"><span>运行中</span><strong>{{ counts.running }}</strong></button>
        <button type="button" class="wb-stat" :aria-pressed="statusFilter === 'stopped'" @click="statusFilter = 'stopped'"><span>未运行</span><strong>{{ counts.stopped }}</strong></button>
        <button type="button" class="wb-stat" :aria-pressed="statusFilter === 'unmounted'" @click="statusFilter = 'unmounted'"><span>文件未挂载</span><strong>{{ counts.unmounted }}</strong></button>
      </div>

      <section class="wb-tasks">
        <button type="button" :aria-expanded="tasksOpen" @click="tasksOpen = !tasksOpen; loadTasks()">
          <span class="grow"><strong>Compose 任务</strong><span class="cell-sub">{{ activeTasks ? `${activeTasks} 个正在进行` : composeTasks.length ? `最近 ${composeTasks.length} 个任务` : '暂无任务' }}</span></span>
          <span aria-hidden="true">{{ tasksOpen ? '▾' : '▸' }}</span>
        </button>
        <ul v-if="tasksOpen">
          <li v-for="task in composeTasks.slice(0, 10)" :key="task.id">
            <span class="tone-label" :data-tone="task.status === 'succeeded' ? 'ok' : task.status === 'failed' ? 'error' : 'warn'">{{ ({ queued: '排队中', running: '进行中', succeeded: '完成', failed: '失败', cancelled: '已取消' })[task.status] || task.status }}</span>
            <span>{{ ({ 'compose.up': '部署', 'compose.restart': '重启', 'compose.down': '停止并删除容器', 'compose.takeover': '接管容器', 'compose.service.start': '启动服务', 'compose.service.stop': '停止服务', 'compose.service.restart': '重启服务' })[task.task_type] || task.task_type }}</span>
            <span class="cell-sub">{{ formatDateTime(task.created_at) }}</span>
            <span v-if="task.error_message" class="cell-sub">{{ task.error_message }}</span>
          </li>
          <li v-if="!composeTasks.length" class="cell-sub">暂无任务</li>
        </ul>
      </section>

      <div class="wb-toolbar">
        <input v-model="query" class="admin-input" type="search" placeholder="搜索项目名称、镜像或目录" aria-label="搜索项目" />
        <div class="admin-segmented" role="group" aria-label="显示方式">
          <button type="button" :aria-pressed="viewMode === 'grid'" @click="viewMode = 'grid'">卡片</button>
          <button type="button" :aria-pressed="viewMode === 'list'" @click="viewMode = 'list'">列表</button>
        </div>
      </div>

      <div v-if="viewMode === 'grid'" class="wb-grid">
        <article v-for="item in visibleProjects" :key="item.project_id" class="wb-card selectable" :aria-selected="current?.project_id === item.project_id" @click="openProject(item)">
          <div class="wb-card-head">
            <span class="wb-icon" :style="{ '--wb-icon': iconColor(item.project_name) }" aria-hidden="true">{{ item.project_name.slice(0, 1) }}</span>
            <span class="wb-card-title"><strong>{{ item.project_name }}</strong><span class="mono">{{ firstImage(item) || '—' }}</span></span>
            <span class="tone-label" :data-tone="item.files_reachable === false ? 'warn' : stateOf(PROJECT_STATES, item.status).tone">{{ item.files_reachable === false ? '未挂载' : stateOf(PROJECT_STATES, item.status).label }}</span>
          </div>
          <div class="wb-card-meta">
            <span>运行：{{ item.running_count }} / {{ item.container_count }}</span>
            <span class="mono" :title="item.directory">目录：{{ item.directory }}</span>
          </div>
          <div class="wb-actions" @click.stop>
            <button type="button" title="按 Compose 文件部署" :disabled="!canManage(item) || busy[`${item.project_id}:up`]" @click="openPlan('project', 'up', '', false, item)">部署</button>
            <button type="button" title="重启所有容器" :disabled="!canManage(item) || !item.running_count || busy[`${item.project_id}:restart`]" @click="openPlan('project', 'restart', '', false, item)">重启</button>
            <button type="button" title="拉取最新镜像并重建" :disabled="!canManage(item) || busy[`${item.project_id}:up`]" @click="openPlan('project', 'up', '', true, item)">更新</button>
            <button v-if="isAdmin" type="button" title="编辑 Compose 文件" :disabled="item.files_reachable === false" @click="openProject(item, 'yaml')">编辑</button>
            <button v-if="isAdmin" type="button" class="danger" title="停止并删除容器，保留文件和数据" :disabled="!canManage(item) || !item.container_count || busy[`${item.project_id}:down`]" @click="openPlan('project', 'down', '', false, item)">删除</button>
          </div>
        </article>
        <p v-if="data && !visibleProjects.length && !listError" class="admin-empty">{{ projects.length ? '没有符合筛选条件的项目。' : '没有找到 Compose 项目。' }}</p>
      </div>
      <div v-else class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>项目</th><th>状态</th><th class="hide-narrow">容器</th><th class="hide-narrow">目录</th><th class="hide-narrow">修改于</th></tr></thead>
          <tbody>
            <tr v-for="item in visibleProjects" :key="item.project_id" class="selectable" :aria-selected="current?.project_id === item.project_id" @click="openProject(item)">
              <td><strong>{{ item.project_name }}</strong><span class="cell-sub mono">{{ firstImage(item) }}</span></td>
              <td><span class="tone-label" :data-tone="item.files_reachable === false ? 'warn' : stateOf(PROJECT_STATES, item.status).tone">{{ item.files_reachable === false ? '未挂载' : stateOf(PROJECT_STATES, item.status).label }}</span></td>
              <td class="hide-narrow">{{ item.running_count }} / {{ item.container_count }} 运行中</td>
              <td class="hide-narrow mono">{{ item.directory }}</td>
              <td class="hide-narrow">{{ formatDateTime(item.compose_files?.[0]?.modified_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <AdminDialog :open="Boolean(current)" :title="current ? `项目 ${current.project_name}` : ''" xwide @close="closeProject">
      <template v-if="current">
        <div class="wb-head">
          <span class="tone-label" :data-tone="current.files_reachable === false ? 'warn' : stateOf(PROJECT_STATES, current.status).tone">{{ current.files_reachable === false ? '文件未挂载' : stateOf(PROJECT_STATES, current.status).label }}</span>
          <span class="cell-sub">运行 {{ current.running_count }} / {{ current.container_count }}</span>
          <span class="grow"></span>
          <template v-if="canManage(current) && !services.protectedProject">
            <button type="button" class="admin-button small primary" :disabled="Boolean(busy[`${current.project_id}:up`])" @click="openPlan('project', 'up')">部署</button>
            <button type="button" class="admin-button small" :disabled="Boolean(busy[`${current.project_id}:up`])" @click="openPlan('project', 'up', '', true)">更新</button>
            <button type="button" class="admin-button small" :disabled="!current.running_count || Boolean(busy[`${current.project_id}:restart`])" @click="openPlan('project', 'restart')">重启</button>
            <button v-if="isAdmin" type="button" class="admin-button small danger" :disabled="!current.container_count || Boolean(busy[`${current.project_id}:down`])" @click="openPlan('project', 'down')">删除</button>
          </template>
          <button type="button" class="admin-button small" @click="closeProject">关闭</button>
        </div>
        <p v-if="services.protectedProject" class="admin-hint">这是面板自己所在的项目，为防止面板把自己停掉，不能在这里操作它。</p>
        <div class="wb-tabs" role="tablist" aria-label="项目内容">
          <button type="button" role="tab" :aria-selected="tab === 'services'" :disabled="current.files_reachable === false" @click="showTab('services')">容器</button>
          <button type="button" role="tab" :aria-selected="tab === 'logs'" :disabled="current.files_reachable === false" @click="showTab('logs')">日志</button>
          <button v-if="isAdmin" type="button" role="tab" :aria-selected="tab === 'yaml'" :disabled="current.files_reachable === false" @click="showTab('yaml')">YAML 配置</button>
          <button v-if="isAdmin" type="button" role="tab" :aria-selected="tab === 'env'" :disabled="current.files_reachable === false" @click="showTab('env')">环境变量</button>
          <button type="button" role="tab" :aria-selected="tab === 'path'" @click="showTab('path')">项目路径</button>
        </div>

        <div v-if="tab === 'services'">
          <p v-if="services.loading" class="admin-empty">正在读取服务…</p>
          <p v-else-if="services.error" class="admin-error">{{ services.error }}</p>
          <ul v-else class="remote-list">
            <li v-for="service in services.items" :key="service.name">
              <div class="grow">
                <strong>{{ service.name }}</strong> <span class="tone-label" :data-tone="stateOf(SERVICE_STATES, service.status).tone">{{ stateOf(SERVICE_STATES, service.status).label }}</span>
                <span class="cell-sub">{{ service.running_count }} / {{ service.container_count }} 个容器运行中{{ service.depends_on.length ? `，依赖 ${service.depends_on.join('、')}` : '' }}</span>
              </div>
              <div v-if="!services.protectedProject" class="row-actions">
                <button v-if="service.status !== 'running'" type="button" class="admin-button small" :disabled="Boolean(busy[`service:${service.name}`])" @click="openPlan('service', 'start', service.name)">启动</button>
                <template v-if="service.running_count > 0">
                  <button type="button" class="admin-button small" :disabled="Boolean(busy[`service:${service.name}`])" @click="openPlan('service', 'restart', service.name)">重启</button>
                  <button type="button" class="admin-button small" :disabled="Boolean(busy[`service:${service.name}`])" @click="openPlan('service', 'stop', service.name)">停止</button>
                </template>
                <button type="button" class="admin-button small" @click="logs.service = service.name; showTab('logs'); loadLogs()">日志</button>
              </div>
            </li>
            <li v-if="!services.items.length" class="admin-empty">Compose 文件中没有服务。</li>
          </ul>
        </div>

        <div v-else-if="tab === 'logs'">
          <div class="wb-toolbar">
            <select v-model="logs.service" class="admin-select" aria-label="选择服务" @change="loadLogs">
              <option v-for="service in services.items" :key="service.name" :value="service.name">{{ service.name }}</option>
            </select>
            <button type="button" class="admin-button small" :disabled="logs.loading || !logs.service" @click="loadLogs">{{ logs.text ? '刷新' : '读取日志' }}</button>
          </div>
          <pre class="log-view">{{ logs.loading ? '正在读取…' : logs.text || '选择服务后读取最近 300 行日志。' }}</pre>
          <p class="admin-hint">日志中常见的密码、令牌会被尽量隐去，但不能保证完全过滤。</p>
        </div>

        <div v-else-if="tab === 'yaml'">
          <p v-if="editor.loading" class="admin-empty">正在读取 Compose 文件…</p>
          <template v-else>
            <label v-if="(current.compose_files || []).length > 1" class="wb-form">Compose 文件
              <select v-model="file" class="admin-select" @change="loadYaml">
                <option v-for="entry in current.compose_files" :key="entry.name" :value="entry.name">{{ entry.name }}（{{ formatBytes(entry.size_bytes) }}）</option>
              </select>
            </label>
            <p v-if="!editor.saveEnabled && !editor.error" class="admin-hint">这个文件夹没有以可写方式挂载进面板，只能查看和校验。按“项目路径”页的提示把它按原路径可写挂载后即可保存。</p>
            <textarea v-model="editor.content" class="wb-code" spellcheck="false" autocomplete="off" aria-label="Compose 文件内容" @keydown="onEditorKey($event, editor)"></textarea>
            <p v-if="editor.error" class="admin-error">{{ editor.error }}</p>
            <p v-else-if="editor.validation" class="admin-hint">
              <span class="tone-label" data-tone="ok">校验通过</span>
              共 {{ editor.validation.service_count }} 个服务：{{ editor.validation.services.join('、') }}。{{ editor.validation.compose_cli?.status === 'passed' ? '已通过 docker compose config 检查。' : '只检查了 YAML 结构。' }}
            </p>
            <div class="admin-actions">
              <button type="button" class="admin-button small" :disabled="editor.validating" @click="validateYaml">{{ editor.validating ? '正在校验' : '校验' }}</button>
              <button v-if="editor.saveEnabled" type="button" class="admin-button small" :disabled="!dirty || editor.saving" @click="saveYaml(false)">只保存</button>
              <button v-if="editor.saveEnabled && !services.protectedProject" type="button" class="admin-button small primary" :disabled="!dirty || editor.saving" @click="saveYaml(true)">{{ editor.saving ? '正在保存' : '保存并重建' }}</button>
              <button type="button" class="admin-button small" :disabled="!dirty" @click="editor.content = editor.original; editor.validation = null; editor.error = ''">撤销修改</button>
              <button type="button" class="admin-button small" @click="loadYaml">重新读取</button>
            </div>
            <p class="admin-hint">改端口、环境变量、挂载或镜像版本后“保存并重建”，容器就会按新配置运行。保存前会自动校验并备份原文件；数据卷不受影响。</p>
          </template>
        </div>

        <div v-else-if="tab === 'env'">
          <p v-if="envFile.loading" class="admin-empty">正在读取 .env…</p>
          <template v-else>
            <p class="admin-hint">项目文件夹里的 .env，Compose 文件里的 ${变量} 会从这里取值。这里通常存放密码，只有管理员可以查看。{{ envFile.exists ? '' : '这个项目还没有 .env，保存后会新建。' }}</p>
            <textarea v-model="envFile.content" class="wb-code short" spellcheck="false" autocomplete="off" aria-label=".env 内容" placeholder="变量名=值，每行一个" @keydown="onEditorKey($event, envFile)"></textarea>
            <p v-if="envFile.error" class="admin-error">{{ envFile.error }}</p>
            <div class="admin-actions">
              <button type="button" class="admin-button small primary" :disabled="!envDirty || envFile.saving" @click="saveEnv">{{ envFile.saving ? '正在保存' : '保存' }}</button>
              <button type="button" class="admin-button small" :disabled="!envDirty" @click="envFile.content = envFile.original">撤销修改</button>
            </div>
          </template>
        </div>

        <div v-else>
          <dl class="kv">
            <dt>目录</dt><dd class="mono">{{ current.directory }}</dd>
            <dt>Compose 文件</dt><dd class="mono">{{ (current.compose_files || []).map((entry) => entry.name).join('、') || (current.recorded_files || []).join('、') || '—' }}</dd>
            <dt>部署时使用</dt><dd class="mono">{{ [...new Set((current.containers || []).flatMap((item) => (item.config_files || '').split(',').map((name) => name.trim().split('/').pop()).filter(Boolean)))].join('、') || '—' }}</dd>
            <dt>.env</dt><dd>{{ current.env_file?.present ? `有（${formatBytes(current.env_file.size_bytes)}）` : '没有' }}</dd>
          </dl>
          <template v-if="current.files_reachable === false">
            <p class="admin-hint">Docker 记录这个项目在上面的目录里，但这个目录没有挂载进面板，所以无法读取和编辑它的文件。在面板的 docker-compose.yml 的 volumes 下加上这一行，再重新部署面板：</p>
            <div class="wb-hint-line">{{ current.mount_hint }}</div>
            <p class="admin-hint">“设置 → 容器与更新 → 挂载检查”里能看到所有项目的检查结果。</p>
          </template>
        </div>
      </template>
    </AdminDialog>

    <AdminDialog :open="plan.open" :title="planTitle" wide @close="plan.open = false">
      <p v-if="plan.loading" class="admin-empty">正在计算影响范围…</p>
      <p v-else-if="plan.error" class="admin-error">{{ plan.error }}</p>
      <template v-else-if="plan.preview">
        <p v-if="!plan.preview.operation_allowed" class="admin-error">这是面板自己所在的项目，不能在这里操作。</p>
        <template v-else>
          <p v-for="(note, index) in planNotes" :key="index">{{ note }}</p>
          <dl class="kv">
            <template v-if="plan.kind === 'project'"><dt>服务</dt><dd>{{ (plan.preview.services || []).join('、') || '—' }}</dd></template>
            <dt>涉及容器</dt><dd>{{ plan.preview.container_count }} 个{{ (plan.preview.containers || []).length ? `：${plan.preview.containers.map((item) => item.name).join('、')}` : '' }}</dd>
          </dl>
          <label v-if="planNeedsAck" class="form-check"><input v-model="plan.acknowledged" type="checkbox" /> 我已了解这项操作的影响</label>
        </template>
      </template>
      <div class="admin-actions admin-dialog-actions">
        <button type="button" class="admin-button" @click="plan.open = false">取消</button>
        <button type="button" class="admin-button" :class="plan.operation === 'down' || plan.operation === 'stop' ? 'danger' : 'primary'"
          :disabled="!plan.preview || !plan.preview.operation_allowed || (planNeedsAck && !plan.acknowledged)" @click="runPlan">确认执行</button>
      </div>
    </AdminDialog>

    <AdminDialog :open="creator.open" title="新建 Compose 项目" xwide @close="creator.open = false">
      <div class="wb-form">
        <label>项目名称<input v-model="creator.name" class="admin-input mono" type="text" placeholder="例如 jellyfin（小写字母、数字、- 和 _）" /></label>
        <label>保存到
          <select v-model="creator.root" class="admin-select">
            <option v-for="item in creator.roots" :key="item.path" :value="item.path" :disabled="!item.writable">{{ item.path }}{{ item.writable ? '' : '（没有可写挂载）' }}</option>
          </select>
        </label>
        <span v-if="creator.root && creator.name" class="cell-sub mono">{{ creator.root }}/{{ creator.name }}/docker-compose.yml</span>
        <label>docker-compose.yml<textarea v-model="creator.content" class="wb-code" spellcheck="false" autocomplete="off" @keydown="onEditorKey($event, creator)"></textarea></label>
        <label>.env（可选）<textarea v-model="creator.env" class="wb-code short" spellcheck="false" autocomplete="off" placeholder="变量名=值，每行一个"></textarea></label>
        <label class="form-check"><input v-model="creator.deploy" type="checkbox" /> 创建后立即部署（会拉取镜像）</label>
      </div>
      <p v-if="creator.error" class="admin-error">{{ creator.error }}</p>
      <p v-if="creator.roots.length && !writableRoots.length" class="admin-hint">没有可写的 Compose 文件夹。请按“挂载检查”页的提示把 /share/Container 可写挂载进面板。</p>
      <div class="admin-actions admin-dialog-actions">
        <button type="button" class="admin-button" @click="creator.open = false">取消</button>
        <button type="button" class="admin-button primary" :disabled="creator.busy || !creator.name.trim() || !creator.root || !creator.content.trim()" @click="createProject">{{ creator.busy ? '正在创建' : creator.deploy ? '创建并部署' : '创建' }}</button>
      </div>
    </AdminDialog>
  </div>
</template>
