<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatBytes, formatDateTime } from '../../lib/format.js'
import { waitForDockerTask } from '../../lib/jobs.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'

const PROJECT_STATES = { running: ['ok', '运行中'], partial: ['warn', '部分运行'], stopped: ['muted', '已停止'], not_deployed: ['muted', '未部署'], unknown: ['pending', '状态未知'] }
const SERVICE_STATES = { running: ['ok', '运行中'], partial: ['warn', '部分运行'], stopped: ['muted', '已停止'], not_created: ['muted', '未创建'], unknown: ['pending', '状态未知'] }
const OPERATIONS = { up: '启动或更新', restart: '重启', down: '停止并移除' }
const SERVICE_OPERATIONS = { start: '启动', stop: '停止', restart: '重启' }
const WARNINGS = {
  share_mount_unavailable: '没有挂载 /share，无法扫描 Compose 项目。请在部署文件中加入 /share:/share:ro 挂载。',
  compose_root_unavailable: '扫描目录不存在或无法读取',
  compose_root_outside_share: '扫描目录不在 /share 下，已忽略',
  invalid_compose_root: '扫描目录格式不正确，已忽略',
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
  compose_service_not_found: '服务不存在，可能 Compose 文件已经修改，请刷新。',
  project_path_changed: '项目目录已变化，请刷新后重试。',
  compose_file_changed: '文件在你编辑期间被其他人或程序修改过。请重新读取后再保存，否则会覆盖对方的修改。',
  compose_file_conflict: '文件在你编辑期间被修改过，请重新读取。',
  invalid_yaml: 'YAML 语法错误',
  services_required: 'Compose 文件中至少需要一个服务。',
  invalid_service_definition: '服务定义不正确。',
  yaml_too_complex: 'YAML 过于复杂，无法安全解析。',
  compose_file_too_large: '文件超过 1 MB，无法编辑。',
  compose_backup_failed: '保存前备份原文件失败，已取消保存。',
  compose_save_failed: '保存失败。',
  docker_tasks_unavailable: 'Docker 任务队列未就绪，请稍后再试。',
}
const REFRESH_MS = 20000

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const canOperate = computed(() => hasRole('operator'))
const data = ref(null)
const listError = ref('')
const refreshing = ref(false)
const current = ref(null)
const file = ref('')
const view = ref('services')
const services = reactive({ items: [], loading: false, error: '', protectedProject: false })
const busy = ref({})
const plan = reactive({ open: false, kind: '', operation: '', service: '', preview: null, loading: false, error: '', acknowledged: false })
const logs = reactive({ open: false, title: '', text: '', loading: false, service: '' })
const editor = reactive({ loading: false, content: '', original: '', sha256: '', saveEnabled: false, error: '', errorAt: null, validation: null, validating: false, saving: false })
let timer = null

const projects = computed(() => data.value?.projects || [])
const warnings = computed(() => data.value?.warnings || [])
const dirty = computed(() => editor.content !== editor.original)
const summary = computed(() => {
  if (!data.value) return '正在扫描 Compose 项目…'
  if (data.value.configured === false) return '还没有配置 Compose 项目的扫描目录。'
  const running = projects.value.filter((item) => item.status === 'running').length
  return `${projects.value.length} 个项目，${running} 个正在运行。`
})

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

function fileQuery() {
  return file.value ? `file=${encodeURIComponent(file.value)}` : ''
}

async function loadProjects(force = false) {
  refreshing.value = true
  try {
    data.value = await apiGet(force ? '/api/compose/projects?refresh=true' : '/api/compose/projects')
    listError.value = ''
    if (current.value) current.value = projects.value.find((item) => item.project_id === current.value.project_id) || null
  } catch (failure) {
    listError.value = failure.message
  } finally {
    refreshing.value = false
  }
}

async function openProject(item) {
  current.value = item
  file.value = item.compose_files?.[0]?.name || ''
  view.value = 'services'
  Object.assign(editor, { content: '', original: '', sha256: '', error: '', errorAt: null, validation: null })
  await loadServices()
}

async function closeProject() {
  if (dirty.value && !(await confirmAction({ title: '放弃未保存的修改？', message: 'Compose 文件的修改还没有保存，关闭后会丢失。', confirmLabel: '放弃修改', danger: true }))) return
  current.value = null
}

async function setView(key) {
  if (view.value === 'yaml' && key !== 'yaml' && dirty.value
    && !(await confirmAction({ title: '放弃未保存的修改？', message: 'Compose 文件的修改还没有保存，切换后会丢失。', confirmLabel: '放弃修改', danger: true }))) return
  view.value = key
  if (key === 'services') loadServices()
  if (key === 'yaml') loadYaml()
}

async function loadServices() {
  if (!current.value) return
  services.loading = true
  services.error = ''
  try {
    const result = await apiGet(`/api/compose/projects/${current.value.project_id}/services?${fileQuery()}`)
    services.items = result.services || []
    services.protectedProject = Boolean(result.protected_project)
  } catch (failure) {
    services.items = []
    services.error = explain(failure)
  } finally {
    services.loading = false
  }
}

async function openPlan(kind, operation, service = '') {
  Object.assign(plan, { open: true, kind, operation, service, preview: null, loading: true, error: '', acknowledged: false })
  const id = current.value.project_id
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
  const verb = plan.kind === 'project' ? OPERATIONS[plan.operation] : SERVICE_OPERATIONS[plan.operation]
  return plan.kind === 'project' ? `${verb}项目 ${current.value.project_name}` : `${verb}服务 ${plan.service}`
})

const planNotes = computed(() => {
  const preview = plan.preview
  if (!preview) return []
  const notes = []
  if (plan.kind === 'project') {
    if (plan.operation === 'up') notes.push('按 Compose 文件创建或更新容器。配置有变化的容器会被重新创建，数据卷保留。')
    if (plan.operation === 'restart') notes.push('依次重启项目现有的容器，不会重新创建，也不会应用 Compose 文件的新修改。')
    if (plan.operation === 'down') notes.push('停止并删除项目的容器和默认网络。数据卷、镜像和 Compose 文件都会保留，之后可以重新启动。')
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
  const { kind, operation, service } = plan
  const key = kind === 'project' ? `project:${operation}` : `service:${service}`
  plan.open = false
  busy.value = { ...busy.value, [key]: operation }
  const id = project.project_id
  const body = { file: file.value || null, timeout: 180 }
  if (planNeedsAck.value) body.confirm = true
  const label = kind === 'project' ? `${OPERATIONS[operation]} ${project.project_name}` : `${SERVICE_OPERATIONS[operation]} ${service}`
  try {
    const name = encodeURIComponent(service)
    const path = kind === 'project' ? `/api/compose/projects/${id}/${operation}` : `/api/compose/projects/${id}/services/${name}/${operation}`
    const result = await apiPost(path, body)
    const task = await waitForDockerTask(result?.task, { timeoutMs: 240000 })
    if (task.status === 'succeeded') notify(`已完成：${label}`, 'ok')
    else notify(`${label} 失败：${task.error_message || task.status}`, 'error')
  } catch (failure) {
    notify(`${label} 失败：${explain(failure)}`, 'error')
  } finally {
    const next = { ...busy.value }
    delete next[key]
    busy.value = next
    await loadProjects(true)
    if (current.value?.project_id === project.project_id && view.value === 'services') loadServices()
  }
}

async function openLogs(service) {
  Object.assign(logs, { open: true, title: `${service} 的最近日志`, text: '', loading: true, service })
  try {
    const result = await apiGet(`/api/compose/projects/${current.value.project_id}/services/${encodeURIComponent(service)}/logs?tail=300&${fileQuery()}`)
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
    Object.assign(editor, { content: result.content, original: result.content, sha256: result.sha256, saveEnabled: Boolean(result.save_enabled), errorAt: null })
  } catch (failure) {
    editor.error = explain(failure)
  } finally {
    editor.loading = false
  }
}

async function validateYaml() {
  editor.validating = true
  editor.error = ''
  editor.errorAt = null
  try {
    editor.validation = await apiPost(`/api/compose/projects/${current.value.project_id}/validate`, { file: file.value || null, content: editor.content })
  } catch (failure) {
    editor.validation = null
    editor.error = explain(failure)
    editor.errorAt = failure.detail?.line ? failure.detail : null
  } finally {
    editor.validating = false
  }
}

async function saveYaml() {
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
    notify('已保存 Compose 文件。需要“启动或更新”项目，修改才会生效。', 'ok')
  } catch (failure) {
    editor.error = explain(failure)
    editor.errorAt = failure.detail?.line ? failure.detail : null
  } finally {
    editor.saving = false
  }
}

function onEditorKey(event) {
  if (event.key !== 'Tab' || event.shiftKey) return
  event.preventDefault()
  const area = event.target
  const start = area.selectionStart
  editor.content = editor.content.slice(0, start) + '  ' + editor.content.slice(area.selectionEnd)
  requestAnimationFrame(() => { area.selectionStart = area.selectionEnd = start + 2 })
}

function beforeUnload(event) {
  if (dirty.value) event.preventDefault()
}

function onKey(event) {
  if (event.key === 'Escape' && current.value && !document.querySelector('dialog[open]')) closeProject()
}

onMounted(() => {
  if (!canOperate.value) return
  loadProjects()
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
    <section class="page-strip">
      <p class="page-lead">{{ canOperate ? summary : 'Compose 项目' }}</p>
      <button v-if="canOperate" type="button" class="admin-button" :disabled="refreshing" @click="loadProjects(true)">{{ refreshing ? '正在扫描' : '重新扫描' }}</button>
    </section>
    <p v-if="!canOperate" class="admin-hint">只有运维和管理员可以查看和操作 Compose 项目。</p>
    <template v-else>
      <p v-if="listError" class="admin-error">{{ listError }}</p>
      <ul v-if="warnings.length" class="compose-warnings">
        <li v-for="(item, index) in warnings" :key="index" class="admin-hint">{{ describeWarning(item) }}</li>
      </ul>
      <p v-if="data && data.roots?.length" class="admin-hint">扫描目录：<span class="mono">{{ data.roots.join('，') }}</span>。每个项目放在扫描目录下单独的文件夹里，文件名为 compose.yaml 或 docker-compose.yml。</p>

      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>项目</th><th>状态</th><th class="hide-narrow">容器</th><th class="hide-narrow">Compose 文件</th><th class="hide-narrow">修改于</th></tr></thead>
          <tbody>
            <tr v-for="item in projects" :key="item.project_id" class="selectable" :aria-selected="current?.project_id === item.project_id" @click="openProject(item)">
              <td><strong>{{ item.project_name }}</strong><span class="cell-sub mono">{{ item.relative_directory || item.directory }}</span></td>
              <td><span class="tone-label" :data-tone="stateOf(PROJECT_STATES, item.status).tone">{{ stateOf(PROJECT_STATES, item.status).label }}</span></td>
              <td class="hide-narrow">{{ item.running_count }} / {{ item.container_count }} 运行中</td>
              <td class="hide-narrow mono">{{ (item.compose_files || []).map((entry) => entry.name).join('、') || '—' }}</td>
              <td class="hide-narrow">{{ formatDateTime(item.compose_files?.[0]?.modified_at) }}</td>
            </tr>
            <tr v-if="data && !projects.length && !listError"><td colspan="5" class="admin-empty">没有找到 Compose 项目。</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <aside v-if="current" class="admin-drawer compose-drawer" role="dialog" :aria-label="`项目 ${current.project_name}`">
      <header>
        <div class="grow">
          <h2>{{ current.project_name }}</h2>
          <span class="tone-label" :data-tone="stateOf(PROJECT_STATES, current.status).tone">{{ stateOf(PROJECT_STATES, current.status).label }}</span>
          <span class="cell-sub mono">{{ current.directory }}</span>
        </div>
        <button type="button" class="admin-button small" @click="closeProject">关闭</button>
      </header>
      <div class="drawer-body">
        <p v-if="services.protectedProject" class="admin-hint">这是面板自己所在的项目，为防止面板把自己停掉，不能在这里操作它。</p>
        <div v-else class="admin-actions drawer-actions">
          <button type="button" class="admin-button small primary" :disabled="Boolean(busy['project:up'])" @click="openPlan('project', 'up')">{{ busy['project:up'] ? '正在执行' : '启动或更新' }}</button>
          <button type="button" class="admin-button small" :disabled="Boolean(busy['project:restart'])" @click="openPlan('project', 'restart')">{{ busy['project:restart'] ? '正在重启' : '重启' }}</button>
          <button v-if="isAdmin" type="button" class="admin-button small danger" :disabled="Boolean(busy['project:down'])" @click="openPlan('project', 'down')">{{ busy['project:down'] ? '正在停止' : '停止并移除' }}</button>
        </div>
        <label v-if="(current.compose_files || []).length > 1" class="form-field drawer-section">Compose 文件
          <select v-model="file" class="admin-select" @change="view === 'yaml' ? loadYaml() : loadServices()">
            <option v-for="entry in current.compose_files" :key="entry.name" :value="entry.name">{{ entry.name }}（{{ formatBytes(entry.size_bytes) }}）</option>
          </select>
        </label>
        <div class="admin-segmented drawer-section" role="tablist" aria-label="项目内容">
          <button type="button" role="tab" :aria-selected="view === 'services'" @click="setView('services')">服务</button>
          <button v-if="isAdmin" type="button" role="tab" :aria-selected="view === 'yaml'" @click="setView('yaml')">编辑 Compose 文件</button>
        </div>

        <div v-if="view === 'services'" class="drawer-section">
          <p v-if="services.loading" class="admin-empty">正在读取服务…</p>
          <p v-else-if="services.error" class="admin-error">{{ services.error }}</p>
          <ul v-else class="remote-list">
            <li v-for="service in services.items" :key="service.name">
              <div class="grow">
                <strong>{{ service.name }}</strong> <span class="tone-label" :data-tone="stateOf(SERVICE_STATES, service.status).tone">{{ stateOf(SERVICE_STATES, service.status).label }}</span>
                <span class="cell-sub">{{ service.running_count }} / {{ service.container_count }} 个容器运行中{{ service.depends_on.length ? `，依赖 ${service.depends_on.join('、')}` : '' }}</span>
              </div>
              <div class="row-actions">
                <button type="button" class="admin-button small" @click="openLogs(service.name)">日志</button>
                <template v-if="!services.protectedProject">
                  <button v-if="service.status !== 'running'" type="button" class="admin-button small" :disabled="Boolean(busy[`service:${service.name}`])" @click="openPlan('service', 'start', service.name)">启动</button>
                  <template v-if="service.running_count > 0">
                    <button type="button" class="admin-button small" :disabled="Boolean(busy[`service:${service.name}`])" @click="openPlan('service', 'restart', service.name)">重启</button>
                    <button type="button" class="admin-button small" :disabled="Boolean(busy[`service:${service.name}`])" @click="openPlan('service', 'stop', service.name)">停止</button>
                  </template>
                </template>
              </div>
            </li>
            <li v-if="!services.items.length" class="admin-empty">Compose 文件中没有服务。</li>
          </ul>
        </div>

        <div v-else class="drawer-section">
          <p v-if="editor.loading" class="admin-empty">正在读取 Compose 文件…</p>
          <template v-else>
            <p v-if="!editor.saveEnabled" class="admin-hint">这个目录没有被允许写入，现在只能查看和校验。要在面板里保存修改，请在部署文件中设置环境变量 QNAP_COMPOSE_WRITABLE_ROOTS（例如 /share/Container），并把 /share 改为可写挂载。</p>
            <textarea v-model="editor.content" class="admin-textarea compose-editor" spellcheck="false" autocomplete="off" aria-label="Compose 文件内容" @keydown="onEditorKey"></textarea>
            <p v-if="editor.error" class="admin-error drawer-section">{{ editor.error }}</p>
            <p v-else-if="editor.validation" class="admin-hint drawer-section">
              <span class="tone-label" data-tone="ok">校验通过</span>
              共 {{ editor.validation.service_count }} 个服务：{{ editor.validation.services.join('、') }}。{{ editor.validation.compose_cli?.status === 'passed' ? '已通过 docker compose config 检查。' : '只检查了 YAML 结构，没有运行 docker compose config。' }}
            </p>
            <div class="admin-actions drawer-section">
              <button type="button" class="admin-button small" :disabled="editor.validating" @click="validateYaml">{{ editor.validating ? '正在校验' : '校验' }}</button>
              <button v-if="editor.saveEnabled" type="button" class="admin-button small primary" :disabled="!dirty || editor.saving" @click="saveYaml">{{ editor.saving ? '正在保存' : '保存' }}</button>
              <button type="button" class="admin-button small" :disabled="!dirty" @click="editor.content = editor.original; editor.validation = null; editor.error = ''">撤销修改</button>
              <button type="button" class="admin-button small" @click="loadYaml">重新读取</button>
            </div>
            <p class="admin-hint">保存前会自动校验并备份原文件。保存后需要“启动或更新”项目，修改才会生效。.env 文件的内容不会显示也不会修改。</p>
          </template>
        </div>
      </div>
    </aside>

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
          <label v-if="planNeedsAck" class="form-check drawer-section"><input v-model="plan.acknowledged" type="checkbox" /> 我已了解这项操作的影响</label>
        </template>
      </template>
      <div class="admin-actions admin-dialog-actions">
        <button type="button" class="admin-button" @click="plan.open = false">取消</button>
        <button type="button" class="admin-button" :class="plan.operation === 'down' || plan.operation === 'stop' ? 'danger' : 'primary'"
          :disabled="!plan.preview || !plan.preview.operation_allowed || (planNeedsAck && !plan.acknowledged)" @click="runPlan">确认执行</button>
      </div>
    </AdminDialog>

    <AdminDialog :open="logs.open" :title="logs.title" wide @close="logs.open = false">
      <pre class="log-view">{{ logs.loading ? '正在读取…' : logs.text }}</pre>
      <p class="admin-hint drawer-section">日志中常见的密码、令牌会被尽量隐去，但不能保证完全过滤。</p>
      <div class="admin-actions admin-dialog-actions">
        <button type="button" class="admin-button" :disabled="logs.loading" @click="openLogs(logs.service)">刷新</button>
        <button type="button" class="admin-button primary" @click="logs.open = false">关闭</button>
      </div>
    </AdminDialog>
  </div>
</template>

<style scoped>
.compose-warnings { margin: 0 0 12px; padding: 0; list-style: none; }
.compose-warnings li { margin: 0 0 4px; }
.compose-drawer { width: min(100%, 720px); }
.compose-editor { width: 100%; min-height: 360px; line-height: 1.55; tab-size: 2; white-space: pre; overflow: auto; }
</style>
