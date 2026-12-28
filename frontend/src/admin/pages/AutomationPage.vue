<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatDateTime, formatRelative, shortId } from '../../lib/format.js'
import { waitForDockerTask } from '../../lib/jobs.js'
import { useSession } from '../../lib/session.js'
import { automationError } from '../../lib/auditNames.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const RUN_STATES = { succeeded: ['ok', '成功'], success: ['ok', '成功'], completed: ['ok', '完成'], failed: ['error', '失败'], partial: ['warn', '部分失败'], skipped: ['muted', '已跳过'], running: ['pending', '执行中'], rolled_back: ['warn', '已回滚'] }
const MANAGER_STATES = { running: ['ok', '运行中'], degraded: ['warn', '部分可用'], read_only: ['warn', '只读'], disabled: ['muted', '未启用'], recovery_blocked: ['error', '需要处理'], stopped: ['muted', '已停止'] }
const ERRORS = {
  docker_mutations_disabled: '面板的 Docker 写操作没有开启（QNAP_DOCKER_MUTATIONS_ENABLED）。',
  docker_engine_disabled: 'Docker 集成未启用。',
  management_container_protected: '面板自己的容器不能被选中，避免面板把自己重启或替换。',
  container_not_found: '所选容器已经不存在，请刷新后重新选择。',
  ambiguous_container_id: '容器编号不唯一，请刷新后重新选择。',
  invalid_schedule_targets: '请选择 1 到 10 个容器。',
  invalid_weekdays: '请至少选择一天。',
  invalid_interval: '间隔天数需要在 1 到 365 之间。',
  invalid_timezone: '时区不正确。',
  plan_expired: '更新计划已过期，请重新检查更新。',
  update_not_available: '没有可用的更新。',
  confirmation_required: '需要确认后才能执行。',
}

// One page behind three admin entries: 定时重启, Docker 设置 (updates and their
// history) and 代理与镜像源 (mirrors).
const props = defineProps({ section: { type: String, default: 'schedules' } })
const SECTION_TABS = { schedules: ['schedules'], updates: ['updates', 'runs'], mirrors: ['mirrors'] }
const TAB_NAMES = { schedules: '定时重启', updates: '更新检查、自动升级与自动恢复', mirrors: '镜像加速', runs: '更新记录' }
const SCOPE_NAMES = { telegram: 'Telegram 通知', update_check: '面板新版本检查', mirror_probe: '加速源测速' }
const MIRROR_MODES = [
  ['native', '仅原生', '直接从镜像仓库拉取。容器单独选了加速源时才用加速源。'],
  ['fallback', '失败兜底', '先直接拉取，失败后自动改用默认加速源再试一次。'],
  ['force', '强制使用', 'Docker Hub 的镜像一律通过默认加速源拉取。'],
]
const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const sectionTabs = computed(() => SECTION_TABS[props.section] || SECTION_TABS.schedules)
const tab = ref((SECTION_TABS[props.section] || SECTION_TABS.schedules)[0])
const health = ref(null)
const containers = ref([])
const schedules = reactive({ items: [], loaded: false, error: '' })
const scheduleForm = reactive({ open: false, item: null, name: '', type: 'daily', time: '04:00', weekdays: [6], interval: 3, anchor: '', timezone: '', containers: [], missed: 'skip', stagger: 10, busy: false, error: '' })
const history = reactive({ open: false, title: '', runs: [], loading: false })
const updates = reactive({ policies: [], loaded: false, error: '', busy: {} })
const preview = reactive({ open: false, container: null, plan: null, loading: false, error: '', acknowledged: false, applying: false })
const policyForm = reactive({ open: false, container: null, values: {}, busy: false, error: '' })
const mirrors = reactive({ items: [], loaded: false, probes: {}, form: { name: '', url: '' }, error: '' })
const network = reactive({ loaded: false, proxyUrl: '', configured: false, editing: false, scopes: [], mode: 'native', defaultMirror: '', saving: false, testing: false, test: null, error: '' })
const runs = reactive({ items: [], loaded: false, error: '' })
const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'

const selectable = computed(() => containers.value.filter((item) => !isManagement(item)))
const containerName = computed(() => Object.fromEntries(containers.value.map((item) => [item.id, nameOf(item)])))
const policyFor = computed(() => {
  const map = {}
  for (const policy of updates.policies) map[policy.container_id] = policy
  return (id) => map[id] || Object.entries(map).find(([key]) => key.startsWith(id) || id.startsWith(key))?.[1] || null
})

function nameOf(item) {
  return (item.names && item.names[0]) || item.name || shortId(item.id)
}

function isManagement(item) {
  return nameOf(item) === 'qnap-monitoring'
}

function explain(failure) {
  return ERRORS[failure.code] || failure.message
}

function nameFor(id) {
  return containerName.value[id] || Object.entries(containerName.value).find(([key]) => key.startsWith(id) || id.startsWith(key))?.[1] || shortId(id)
}

function describeSchedule(item) {
  const time = item.schedule?.time || '02:00'
  if (item.schedule_type === 'weekly') return `每${(item.schedule?.weekdays || []).map((day) => WEEKDAYS[day]).join('、')} ${time}`
  if (item.schedule_type === 'every_n_days') return `每 ${item.schedule?.interval_days} 天 ${time}`
  return `每天 ${time}`
}

function runState(status) {
  const [tone, label] = RUN_STATES[status] || ['muted', status || '—']
  return { tone, label }
}

async function loadContainers() {
  try {
    containers.value = (await apiGet('/api/docker/containers'))?.items || []
  } catch {
    containers.value = []
  }
}

async function loadSchedules() {
  try {
    schedules.items = (await apiGet('/api/automation/schedules'))?.schedules || []
    schedules.error = ''
  } catch (failure) {
    schedules.error = explain(failure)
  } finally {
    schedules.loaded = true
  }
}

async function loadHealth() {
  try {
    health.value = await apiGet('/api/automation/update-manager/health')
  } catch {
    health.value = null
  }
}

function openSchedule(item = null) {
  const spec = item?.schedule || {}
  Object.assign(scheduleForm, {
    open: true, item, busy: false, error: '',
    name: item?.name || '',
    type: item?.schedule_type || 'daily',
    time: spec.time || '04:00',
    weekdays: spec.weekdays ? [...spec.weekdays] : [6],
    interval: spec.interval_days || 3,
    anchor: spec.anchor_date || new Date().toISOString().slice(0, 10),
    timezone: item?.timezone || browserZone,
    containers: item ? [...(item.target?.container_ids || [])] : [],
    missed: item?.missed_policy || 'skip',
    stagger: item?.stagger_seconds ?? 10,
  })
}

function toggleIn(list, value) {
  const index = list.indexOf(value)
  if (index >= 0) list.splice(index, 1)
  else list.push(value)
}

async function submitSchedule() {
  scheduleForm.busy = true
  scheduleForm.error = ''
  const schedule = { time: scheduleForm.time }
  if (scheduleForm.type === 'weekly') schedule.weekdays = [...scheduleForm.weekdays].sort()
  if (scheduleForm.type === 'every_n_days') Object.assign(schedule, { interval_days: Number(scheduleForm.interval), anchor_date: scheduleForm.anchor })
  const body = {
    name: scheduleForm.name.trim(), schedule_type: scheduleForm.type, schedule, timezone: scheduleForm.timezone,
    target: { kind: 'container_restart', container_ids: scheduleForm.containers },
    missed_policy: scheduleForm.missed, stagger_seconds: Number(scheduleForm.stagger) || 0,
  }
  try {
    if (scheduleForm.item) await apiRequest(`/api/automation/schedules/${scheduleForm.item.schedule_id}`, { method: 'PATCH', body })
    else await apiPost('/api/automation/schedules', body)
    notify(`已保存 ${body.name}`, 'ok')
    scheduleForm.open = false
    await loadSchedules()
  } catch (failure) {
    scheduleForm.error = explain(failure)
  } finally {
    scheduleForm.busy = false
  }
}

async function toggleSchedule(item) {
  try {
    await apiRequest(`/api/automation/schedules/${item.schedule_id}`, { method: 'PATCH', body: { enabled: !item.enabled } })
  } catch (failure) {
    notify(`修改失败：${explain(failure)}`, 'error')
  }
  await loadSchedules()
}

async function deleteSchedule(item) {
  const ok = await confirmAction({ title: `删除定时任务 ${item.name}？`, message: '只删除任务本身，不影响容器。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/automation/schedules/${item.schedule_id}`, { method: 'DELETE' })
    notify(`已删除 ${item.name}`, 'ok')
  } catch (failure) {
    notify(`删除失败：${explain(failure)}`, 'error')
  }
  await loadSchedules()
}

async function openHistory(item) {
  Object.assign(history, { open: true, title: `${item.name} 的执行记录`, runs: [], loading: true })
  try {
    history.runs = (await apiGet(`/api/automation/schedules/${item.schedule_id}/runs?limit=50`))?.runs || []
  } catch (failure) {
    notify(`读取记录失败：${explain(failure)}`, 'error')
  } finally {
    history.loading = false
  }
}

async function loadUpdates() {
  try {
    updates.policies = (await apiGet('/api/automation/update-policies'))?.items || []
    updates.error = ''
  } catch (failure) {
    updates.error = explain(failure)
  } finally {
    updates.loaded = true
  }
}

async function checkUpdate(item) {
  Object.assign(preview, { open: true, container: item, plan: null, loading: true, error: '', acknowledged: false, applying: false })
  try {
    const policy = policyFor.value(item.id)
    preview.plan = await apiPost(`/api/automation/containers/${item.id}/update-preview`, policy?.mirror_id ? { mirror_id: policy.mirror_id } : {})
  } catch (failure) {
    preview.error = explain(failure)
  } finally {
    preview.loading = false
  }
}

async function applyUpdate() {
  const item = preview.container
  const plan = preview.plan
  preview.applying = true
  preview.open = false
  updates.busy = { ...updates.busy, [item.id]: true }
  try {
    const result = await apiPost(`/api/automation/update-plans/${plan.plan_id}/apply`, { confirm: true })
    const task = await waitForDockerTask(result?.task, { timeoutMs: 600000 })
    if (task.status === 'succeeded') notify(`已更新 ${nameOf(item)}`, 'ok')
    else notify(`更新 ${nameOf(item)} 失败：${task.error_message || task.status}。原容器会自动恢复。`, 'error')
  } catch (failure) {
    notify(`更新 ${nameOf(item)} 失败：${explain(failure)}`, 'error')
  } finally {
    const next = { ...updates.busy }
    delete next[item.id]
    updates.busy = next
    await Promise.all([loadContainers(), loadUpdates()])
  }
}

const POLICY_DEFAULTS = {
  auto_update_enabled: false, check_interval_seconds: 21600, cleanup_old_image: false, mirror_id: null,
  recovery_enabled: false, recover_on_unhealthy: true, recover_on_abnormal_exit: true, recover_on_normal_exit: false, recover_on_daemon_restart: false,
  cpu_threshold_percent: null, memory_threshold_percent: null, threshold_consecutive_samples: 3, recovery_cooldown_seconds: 300, max_recovery_attempts: 3,
}

function openPolicy(item) {
  const policy = policyFor.value(item.id) || {}
  const values = {}
  for (const [key, fallback] of Object.entries(POLICY_DEFAULTS)) {
    const value = policy[key]
    values[key] = value === undefined || value === null ? fallback : typeof fallback === 'boolean' ? Boolean(value) : value
  }
  values.check_hours = Math.round(values.check_interval_seconds / 3600)
  Object.assign(policyForm, { open: true, container: item, values, busy: false, error: '' })
  if (!mirrors.loaded) loadMirrors()
}

async function submitPolicy() {
  policyForm.busy = true
  policyForm.error = ''
  const { check_hours, ...values } = policyForm.values
  values.check_interval_seconds = Math.max(1, Number(check_hours) || 6) * 3600
  for (const key of ['cpu_threshold_percent', 'memory_threshold_percent']) values[key] = values[key] === '' || values[key] === null ? null : Number(values[key])
  values.mirror_id = values.mirror_id || null
  try {
    await apiRequest(`/api/automation/update-policies/${policyForm.container.id}`, { method: 'PUT', body: values })
    notify(`已保存 ${nameOf(policyForm.container)} 的自动化设置`, 'ok')
    policyForm.open = false
    await loadUpdates()
  } catch (failure) {
    policyForm.error = explain(failure)
  } finally {
    policyForm.busy = false
  }
}

async function resetCircuit(item) {
  try {
    await apiPost(`/api/automation/update-policies/${item.id}/reset-circuit`)
    notify(`已恢复 ${nameOf(item)} 的自动处理`, 'ok')
  } catch (failure) {
    notify(`操作失败：${explain(failure)}`, 'error')
  }
  await loadUpdates()
}

async function loadNetwork() {
  if (!isAdmin.value) return
  try {
    const result = await apiGet('/api/system/network')
    Object.assign(network, { loaded: true, proxyUrl: result.proxy_url, configured: result.proxy_configured, editing: !result.proxy_configured, scopes: result.scopes, mode: result.mirror_mode, defaultMirror: result.default_mirror_id, error: '' })
  } catch (failure) {
    network.error = explain(failure)
  }
}

async function saveNetwork() {
  network.saving = true
  network.error = ''
  try {
    const keep = network.configured && !network.editing
    const result = await apiRequest('/api/system/network', { method: 'PUT', body: { proxy_url: keep ? null : network.proxyUrl.trim(), keep_proxy: keep, scopes: network.scopes, mirror_mode: network.mode, default_mirror_id: network.defaultMirror } })
    Object.assign(network, { proxyUrl: result.proxy_url, configured: result.proxy_configured, editing: !result.proxy_configured, test: null })
    notify('已保存网络设置', 'ok')
  } catch (failure) {
    network.error = explain(failure)
  } finally {
    network.saving = false
  }
}

async function testProxy() {
  network.testing = true
  network.test = null
  try {
    network.test = await apiPost('/api/system/network/test', { proxy_url: network.editing ? network.proxyUrl.trim() : null })
  } catch (failure) {
    network.test = { ok: false, error: explain(failure) }
  } finally {
    network.testing = false
  }
}

async function loadMirrors() {
  try {
    mirrors.items = (await apiGet('/api/automation/registry-mirrors'))?.items || []
    mirrors.error = ''
  } catch (failure) {
    mirrors.error = explain(failure)
  } finally {
    mirrors.loaded = true
  }
}

async function probeMirror(item) {
  mirrors.probes = { ...mirrors.probes, [item.id]: { loading: true } }
  try {
    mirrors.probes = { ...mirrors.probes, [item.id]: await apiPost(`/api/automation/registry-mirrors/${item.id}/probe`) }
  } catch (failure) {
    mirrors.probes = { ...mirrors.probes, [item.id]: { reachable: false, state: explain(failure) } }
  }
}

function probeText(result) {
  if (!result) return ''
  if (result.loading) return '正在测速…'
  if (result.reachable) return `${result.state === 'restricted' ? '可达，但需要认证' : '可用'}，${result.latency_ms} 毫秒`
  return `不可用${result.latency_ms ? `（${result.latency_ms} 毫秒后失败）` : ''}`
}

async function addMirror() {
  mirrors.error = ''
  try {
    await apiPost('/api/automation/registry-mirrors/custom', { name: mirrors.form.name.trim(), url: mirrors.form.url.trim() })
    mirrors.form = { name: '', url: '' }
    await loadMirrors()
  } catch (failure) {
    mirrors.error = explain(failure)
  }
}

async function deleteMirror(item) {
  const ok = await confirmAction({ title: `删除加速源 ${item.name}？`, message: '使用它的自动更新设置会改回直接从官方仓库拉取。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/automation/registry-mirrors/custom/${item.id}`, { method: 'DELETE' })
  } catch (failure) {
    notify(`删除失败：${explain(failure)}`, 'error')
  }
  await loadMirrors()
}

async function loadRuns() {
  try {
    runs.items = (await apiGet('/api/automation/update-runs'))?.items || []
    runs.error = ''
  } catch (failure) {
    runs.error = explain(failure)
  } finally {
    runs.loaded = true
  }
}

function showTab(key) {
  tab.value = key
  if (key === 'schedules') loadSchedules()
  if (key === 'updates' && !updates.loaded) loadUpdates()
  if (key === 'mirrors' && !mirrors.loaded) loadMirrors()
  if (key === 'mirrors' && !network.loaded) loadNetwork()
  if (key === 'runs') loadRuns()
}

function refresh() {
  loadHealth()
  loadContainers()
  if (tab.value === 'schedules') loadSchedules()
  if (tab.value === 'updates') loadUpdates()
  if (tab.value === 'mirrors') { loadMirrors(); loadNetwork() }
  if (tab.value === 'runs') loadRuns()
}

watch(() => props.section, () => showTab(sectionTabs.value[0]))

onMounted(() => {
  loadHealth()
  loadContainers()
  if (props.section === 'schedules') loadSchedules()
  showTab(tab.value)
})
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <span v-if="health" class="tone-label" :data-tone="(MANAGER_STATES[health.state] || ['muted'])[0]">自动化服务{{ (MANAGER_STATES[health.state] || [null, health.state])[1] }}</span>
      <p class="page-lead">{{ schedules.items.length }} 个定时任务，{{ updates.policies.filter((item) => item.auto_update_enabled).length }} 个容器开启自动更新</p>
      <div class="admin-actions">
        <button v-if="isAdmin && tab === 'schedules'" type="button" class="admin-button primary" @click="openSchedule()">新建定时任务</button>
        <button type="button" class="admin-button" @click="refresh">刷新</button>
      </div>
    </section>
    <p v-if="health && health.state === 'read_only'" class="admin-hint">面板的 Docker 写操作没有开启，定时重启和镜像更新都不会执行。在部署文件中设置 QNAP_DOCKER_MUTATIONS_ENABLED=true 后重启面板即可开启。</p>
    <p v-else-if="health && health.state === 'disabled'" class="admin-hint">Docker 集成未启用，自动化功能不可用。</p>
    <p v-if="health?.last_error" class="admin-error">{{ automationError(health.last_error) }}</p>

    <div class="admin-toolbar">
      <div v-if="sectionTabs.length > 1" class="admin-segmented" role="tablist" :aria-label="TAB_NAMES[sectionTabs[0]]">
        <button v-for="key in sectionTabs" :key="key" type="button" role="tab" :aria-selected="tab === key" @click="showTab(key)">{{ TAB_NAMES[key] }}</button>
      </div>
    </div>

    <template v-if="tab === 'schedules'">
      <p class="admin-hint">在固定时间重启容器，适合需要定期释放内存或刷新连接的服务。多个容器会依次重启，并等待上一个就绪。</p>
      <p v-if="schedules.error" class="admin-error">{{ schedules.error }}</p>
      <ul class="remote-list">
        <li v-for="item in schedules.items" :key="item.schedule_id">
          <div class="grow">
            <strong>{{ item.name }}</strong> <span class="tone-label" :data-tone="item.enabled ? 'ok' : 'muted'">{{ item.enabled ? '启用' : '已暂停' }}</span>
            <span class="cell-sub">{{ describeSchedule(item) }}（{{ item.timezone }}），重启 {{ (item.target?.container_ids || []).map(nameFor).join('、') }}</span>
            <span class="cell-sub">下次执行 {{ item.enabled ? formatDateTime(item.next_run_at) : '—' }}{{ item.last_run_at ? `，上次 ${formatRelative(item.last_run_at)}${item.last_status ? `（${runState(item.last_status).label}）` : ''}` : '' }}</span>
          </div>
          <div class="row-actions">
            <button type="button" class="admin-button small" @click="openHistory(item)">记录</button>
            <template v-if="isAdmin">
              <button type="button" class="admin-button small" @click="openSchedule(item)">编辑</button>
              <button type="button" class="admin-button small" @click="toggleSchedule(item)">{{ item.enabled ? '暂停' : '启用' }}</button>
              <button type="button" class="admin-button small danger" @click="deleteSchedule(item)">删除</button>
            </template>
          </div>
        </li>
        <li v-if="schedules.loaded && !schedules.items.length && !schedules.error" class="admin-empty">还没有定时任务。</li>
      </ul>
    </template>

    <template v-else-if="tab === 'updates'">
      <p class="admin-hint">检查更新会对比镜像的最新版本。更新时用新镜像重建容器，保留原有的名称、端口、挂载和环境变量；失败时会自动恢复原容器。容器内没有挂载出来的数据会随旧容器一起丢弃。</p>
      <p v-if="updates.error" class="admin-error">{{ updates.error }}</p>
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>容器</th><th>自动更新</th><th class="hide-narrow">上次检查</th><th class="hide-narrow">异常自动处理</th><th><span class="sr-only">操作</span></th></tr></thead>
          <tbody>
            <tr v-for="item in selectable" :key="item.id">
              <td><strong>{{ nameOf(item) }}</strong><span class="cell-sub mono">{{ item.image }}</span></td>
              <td>
                <span class="tone-label" :data-tone="policyFor(item.id)?.auto_update_enabled ? 'ok' : 'muted'">{{ policyFor(item.id)?.auto_update_enabled ? `每 ${Math.round(policyFor(item.id).check_interval_seconds / 3600)} 小时` : '关闭' }}</span>
                <span v-if="policyFor(item.id)?.circuit_open" class="cell-sub">连续失败，已暂停自动更新</span>
              </td>
              <td class="hide-narrow">{{ formatRelative(policyFor(item.id)?.last_check_at) }}</td>
              <td class="hide-narrow">{{ policyFor(item.id)?.recovery_enabled ? (policyFor(item.id)?.recovery_circuit_open ? '已暂停（多次处理无效）' : '开启') : '关闭' }}</td>
              <td class="cell-actions">
                <div v-if="isAdmin" class="row-actions">
                  <button type="button" class="admin-button small" :disabled="Boolean(updates.busy[item.id])" @click="checkUpdate(item)">{{ updates.busy[item.id] ? '正在更新' : '检查更新' }}</button>
                  <button type="button" class="admin-button small" @click="openPolicy(item)">设置</button>
                  <button v-if="policyFor(item.id)?.circuit_open || policyFor(item.id)?.recovery_circuit_open" type="button" class="admin-button small" @click="resetCircuit(item)">恢复自动处理</button>
                </div>
              </td>
            </tr>
            <tr v-if="!selectable.length"><td colspan="5" class="admin-empty">没有读取到容器。</td></tr>
          </tbody>
        </table>
      </div>
      <p class="admin-hint drawer-section">面板自己的容器不在列表里：更新面板请在 Container Station 中操作，或重新拉取镜像后重建容器。</p>
    </template>

    <template v-else-if="tab === 'mirrors'">
      <form v-if="isAdmin" class="drawer-section network-form" @submit.prevent="saveNetwork">
        <h2>HTTP 代理</h2>
        <p class="admin-hint">面板自己访问外网时使用，例如发送 Telegram 通知、检查面板新版本。拉取镜像由 Docker 完成，不走这里的代理，请用下面的加速源。</p>
        <div class="wb-toolbar">
          <input v-if="network.editing" v-model="network.proxyUrl" class="admin-input mono" type="text" autocomplete="off" placeholder="http://192.168.1.2:7890 或 http://用户名:密码@地址:端口" aria-label="代理地址" />
          <span v-else class="mono grow">{{ network.proxyUrl }}</span>
          <button v-if="!network.editing" type="button" class="admin-button small" @click="network.editing = true; network.proxyUrl = ''">修改</button>
          <button v-if="network.configured && network.editing" type="button" class="admin-button small" @click="loadNetwork">取消修改</button>
          <button type="button" class="admin-button small" :disabled="network.testing || (network.editing && !network.proxyUrl.trim())" @click="testProxy">{{ network.testing ? '正在测试' : '测试' }}</button>
        </div>
        <p v-if="network.test" class="admin-hint"><span class="tone-label" :data-tone="network.test.ok ? 'ok' : 'error'">{{ network.test.ok ? '可用' : '不可用' }}</span> {{ network.test.ok ? `通过代理访问 Docker Hub 用时 ${network.test.latency_ms} 毫秒` : network.test.error === 'proxy_auth_required' ? '代理要求账号密码' : network.test.error || `状态码 ${network.test.status}` }}</p>
        <div class="check-row">
          <span>用于</span>
          <label v-for="(label, key) in SCOPE_NAMES" :key="key" class="form-check"><input v-model="network.scopes" type="checkbox" :value="key" /> {{ label }}</label>
        </div>
        <p class="cell-sub">留空保存即不使用代理。账号密码加密保存，页面上不会显示密码。</p>

        <h2>镜像源模式</h2>
        <div class="mode-list" role="radiogroup" aria-label="镜像源模式">
          <label v-for="[value, label, note] in MIRROR_MODES" :key="value" class="mode-option" :data-active="network.mode === value">
            <input v-model="network.mode" type="radio" name="mirror-mode" :value="value" />
            <span><strong>{{ label }}</strong><span class="cell-sub">{{ note }}</span></span>
          </label>
        </div>
        <label v-if="network.mode !== 'native'" class="form-field">默认加速源
          <select v-model="network.defaultMirror" class="admin-select" required>
            <option value="" disabled>选择一个加速源</option>
            <option v-for="item in mirrors.items" :key="item.id" :value="item.id">{{ item.name }}（{{ item.url }}）</option>
          </select>
        </label>
        <p class="cell-sub">对“容器 → 更新”、自动升级和镜像页的拉取都生效；只有 Docker Hub 的镜像会走加速源。</p>
        <p v-if="network.error" class="admin-error">{{ network.error }}</p>
        <div class="admin-actions"><button type="submit" class="admin-button primary" :disabled="network.saving">{{ network.saving ? '正在保存' : '保存' }}</button></div>
      </form>
      <h2 class="drawer-section">加速源</h2>
      <p class="admin-hint">在国内直接从 Docker Hub 拉取镜像经常很慢或失败，可以在容器的自动化设置里选一个加速源。公共加速源的可用性经常变化，建议先测速。</p>
      <p v-if="mirrors.error" class="admin-error">{{ mirrors.error }}</p>
      <ul class="remote-list">
        <li v-for="item in mirrors.items" :key="item.id">
          <div class="grow">
            <strong>{{ item.name }}</strong> <span v-if="item.kind !== 'builtin'" class="chip">自定义</span>
            <span class="cell-sub mono">{{ item.url }}</span>
            <span class="cell-sub">{{ item.note || item.scope }}{{ mirrors.probes[item.id] ? `；${probeText(mirrors.probes[item.id])}` : '' }}</span>
          </div>
          <div class="row-actions">
            <button type="button" class="admin-button small" :disabled="mirrors.probes[item.id]?.loading" @click="probeMirror(item)">测速</button>
            <button v-if="isAdmin && item.kind !== 'builtin'" type="button" class="admin-button small danger" @click="deleteMirror(item)">删除</button>
          </div>
        </li>
      </ul>
      <form v-if="isAdmin" class="form-grid drawer-section" @submit.prevent="addMirror">
        <label class="form-field">名称<input v-model="mirrors.form.name" class="admin-input" required maxlength="64" /></label>
        <label class="form-field">地址<input v-model="mirrors.form.url" class="admin-input mono" type="url" required placeholder="https://mirror.example.com" /></label>
        <div class="admin-actions wide"><button type="submit" class="admin-button">添加自定义加速源</button></div>
      </form>
    </template>

    <template v-else>
      <p v-if="runs.error" class="admin-error">{{ runs.error }}</p>
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>时间</th><th>容器</th><th>结果</th><th class="hide-narrow">镜像</th></tr></thead>
          <tbody>
            <tr v-for="item in runs.items" :key="item.run_id">
              <td>{{ formatDateTime(item.created_at) }}</td>
              <td>{{ nameFor(item.container_id_after || item.container_id_before) }}</td>
              <td><span class="tone-label" :data-tone="runState(item.status).tone">{{ runState(item.status).label }}</span><span v-if="item.error_code" class="cell-sub">{{ item.error_code }}</span></td>
              <td class="hide-narrow mono">{{ shortId(item.old_image_id) }} → {{ shortId(item.new_image_id) || '—' }}</td>
            </tr>
            <tr v-if="runs.loaded && !runs.items.length && !runs.error"><td colspan="4" class="admin-empty">还没有更新记录。</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <AdminDialog :open="scheduleForm.open" :title="scheduleForm.item ? `编辑 ${scheduleForm.item.name}` : '新建定时重启'" wide @close="scheduleForm.open = false">
      <form class="form-grid" @submit.prevent="submitSchedule">
        <label class="form-field">名称<input v-model="scheduleForm.name" class="admin-input" required maxlength="80" placeholder="例如：每周日凌晨重启下载器" /></label>
        <label class="form-field">频率
          <select v-model="scheduleForm.type" class="admin-select">
            <option value="daily">每天</option>
            <option value="weekly">每周指定几天</option>
            <option value="every_n_days">每隔几天</option>
          </select>
        </label>
        <label class="form-field">时间<input v-model="scheduleForm.time" class="admin-input" type="time" required /></label>
        <label class="form-field">时区<input v-model="scheduleForm.timezone" class="admin-input" required /></label>
        <div v-if="scheduleForm.type === 'weekly'" class="form-field wide">星期
          <div class="chip-row">
            <button v-for="(label, day) in WEEKDAYS" :key="day" type="button" class="pick-chip" :aria-pressed="scheduleForm.weekdays.includes(day)" @click="toggleIn(scheduleForm.weekdays, day)">{{ label }}</button>
          </div>
        </div>
        <template v-if="scheduleForm.type === 'every_n_days'">
          <label class="form-field">间隔天数<input v-model.number="scheduleForm.interval" class="admin-input" type="number" min="1" max="365" /></label>
          <label class="form-field">从这天开始计算<input v-model="scheduleForm.anchor" class="admin-input" type="date" /></label>
        </template>
        <div class="form-field wide">要重启的容器（1 到 10 个）
          <div class="chip-row">
            <button v-for="item in selectable" :key="item.id" type="button" class="pick-chip" :aria-pressed="scheduleForm.containers.some((id) => item.id.startsWith(id) || id.startsWith(item.id))"
              @click="scheduleForm.containers.some((id) => item.id.startsWith(id) || id.startsWith(item.id)) ? scheduleForm.containers = scheduleForm.containers.filter((id) => !(item.id.startsWith(id) || id.startsWith(item.id))) : scheduleForm.containers.push(item.id)">{{ nameOf(item) }}</button>
          </div>
        </div>
        <label class="form-field">面板停机期间错过的执行
          <select v-model="scheduleForm.missed" class="admin-select">
            <option value="skip">跳过，等下次</option>
            <option value="run_once">启动后补执行一次</option>
          </select>
        </label>
        <label class="form-field">容器之间间隔（秒）<input v-model.number="scheduleForm.stagger" class="admin-input" type="number" min="0" max="60" /></label>
        <p v-if="scheduleForm.error" class="admin-error wide">{{ scheduleForm.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="scheduleForm.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="scheduleForm.busy || !scheduleForm.containers.length">{{ scheduleForm.busy ? '正在保存' : '保存' }}</button>
        </div>
      </form>
    </AdminDialog>

    <AdminDialog :open="history.open" :title="history.title" wide @close="history.open = false">
      <p v-if="history.loading" class="admin-empty">正在读取…</p>
      <ul v-else class="remote-list">
        <li v-for="run in history.runs" :key="run.run_id">
          <div class="grow"><strong>{{ formatDateTime(run.scheduled_for) }}</strong> <span class="tone-label" :data-tone="runState(run.status).tone">{{ runState(run.status).label }}</span><span v-if="run.error_code" class="cell-sub">{{ ERRORS[run.error_code] || run.error_code }}</span></div>
        </li>
        <li v-if="!history.runs.length" class="admin-empty">还没有执行过。</li>
      </ul>
      <div class="admin-actions admin-dialog-actions"><button type="button" class="admin-button primary" @click="history.open = false">关闭</button></div>
    </AdminDialog>

    <AdminDialog :open="preview.open" :title="`检查 ${preview.container ? nameOf(preview.container) : ''} 的更新`" wide @close="preview.open = false">
      <p v-if="preview.loading" class="admin-empty">正在对比远程镜像…</p>
      <p v-else-if="preview.error" class="admin-error">{{ preview.error }}</p>
      <template v-else-if="preview.plan">
        <p v-if="!preview.plan.update_available">已经是最新版本，不需要更新。</p>
        <template v-else>
          <p>镜像 <span class="mono">{{ preview.plan.image_reference }}</span> 有新版本。更新会停止当前容器，用新镜像按原配置重建；新容器启动失败时会自动换回原容器。</p>
          <dl class="kv">
            <dt>当前版本</dt><dd class="mono">{{ (preview.plan.current_digests || []).map((value) => shortId(value, 19)).join('，') || shortId(preview.plan.current_image_id, 19) }}</dd>
            <dt>最新版本</dt><dd class="mono">{{ (preview.plan.latest_digests || []).map((value) => shortId(value, 19)).join('，') || shortId(preview.plan.latest_image_id, 19) }}</dd>
            <template v-if="preview.plan.mirror"><dt>加速源</dt><dd>{{ preview.plan.mirror.name || preview.plan.mirror.id || preview.plan.mirror }}</dd></template>
            <dt>计划有效至</dt><dd>{{ formatDateTime(preview.plan.expires_at) }}</dd>
          </dl>
          <p v-if="preview.plan.data_rollback === false" class="admin-hint drawer-section">注意：如果新版本修改了数据卷里的数据（例如数据库升级），换回原容器时这些修改不会撤销。</p>
          <label class="form-check drawer-section"><input v-model="preview.acknowledged" type="checkbox" /> 我已了解，开始更新</label>
        </template>
      </template>
      <div class="admin-actions admin-dialog-actions">
        <button type="button" class="admin-button" @click="preview.open = false">关闭</button>
        <button v-if="preview.plan?.update_available" type="button" class="admin-button primary" :disabled="!preview.acknowledged || preview.applying" @click="applyUpdate">立即更新</button>
      </div>
    </AdminDialog>

    <AdminDialog :open="policyForm.open" :title="`${policyForm.container ? nameOf(policyForm.container) : ''} 的自动化设置`" wide @close="policyForm.open = false">
      <form class="form-grid" @submit.prevent="submitPolicy">
        <label class="form-check wide"><input v-model="policyForm.values.auto_update_enabled" type="checkbox" /> 自动更新镜像</label>
        <label class="form-field">检查间隔（小时）<input v-model.number="policyForm.values.check_hours" class="admin-input" type="number" min="1" max="168" :disabled="!policyForm.values.auto_update_enabled" /></label>
        <label class="form-field">拉取镜像使用
          <select v-model="policyForm.values.mirror_id" class="admin-select">
            <option :value="null">官方仓库</option>
            <option v-for="item in mirrors.items" :key="item.id" :value="item.id">{{ item.name }}</option>
          </select>
        </label>
        <label class="form-check wide"><input v-model="policyForm.values.cleanup_old_image" type="checkbox" /> 更新成功后删除旧镜像</label>

        <label class="form-check wide policy-section"><input v-model="policyForm.values.recovery_enabled" type="checkbox" /> 容器异常时自动重启</label>
        <template v-if="policyForm.values.recovery_enabled">
          <label class="form-check"><input v-model="policyForm.values.recover_on_unhealthy" type="checkbox" /> 健康检查失败时</label>
          <label class="form-check"><input v-model="policyForm.values.recover_on_abnormal_exit" type="checkbox" /> 异常退出时</label>
          <label class="form-check"><input v-model="policyForm.values.recover_on_normal_exit" type="checkbox" /> 正常退出时也重启</label>
          <label class="form-check"><input v-model="policyForm.values.recover_on_daemon_restart" type="checkbox" /> Docker 重启后拉起</label>
          <label class="form-field">CPU 持续超过（%，留空不检查）<input v-model="policyForm.values.cpu_threshold_percent" class="admin-input" type="number" min="1" max="100" /></label>
          <label class="form-field">内存持续超过（%，留空不检查）<input v-model="policyForm.values.memory_threshold_percent" class="admin-input" type="number" min="1" max="100" /></label>
          <label class="form-field">连续超过几次才处理<input v-model.number="policyForm.values.threshold_consecutive_samples" class="admin-input" type="number" min="2" max="20" /></label>
          <label class="form-field">两次处理至少间隔（秒）<input v-model.number="policyForm.values.recovery_cooldown_seconds" class="admin-input" type="number" min="60" max="86400" /></label>
          <label class="form-field">最多连续处理次数<input v-model.number="policyForm.values.max_recovery_attempts" class="admin-input" type="number" min="1" max="10" /></label>
          <p class="admin-hint wide">达到最多次数后会暂停自动处理并发出告警，避免反复重启。手动停止的容器不会被自动拉起。</p>
        </template>
        <p v-if="policyForm.error" class="admin-error wide">{{ policyForm.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="policyForm.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="policyForm.busy">{{ policyForm.busy ? '正在保存' : '保存' }}</button>
        </div>
      </form>
    </AdminDialog>
  </div>
</template>

<style scoped>
.pick-chip { min-height: 30px; padding: 0 12px; border: 1px solid var(--skin-border); border-radius: min(var(--control-radius), 14px); background: transparent; color: var(--skin-muted); font-size: 13px; }
.pick-chip[aria-pressed="true"] { border-color: var(--skin-accent); background: color-mix(in srgb, var(--skin-accent) 18%, transparent); color: var(--skin-text); }
.policy-section { margin-top: 8px; padding-top: 12px; border-top: 1px solid var(--skin-border-soft); }
</style>

<style>
.network-form h2 { margin: 18px 0 6px; font-size: 15px; }
.network-form h2:first-child { margin-top: 0; }
.check-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; margin: 8px 0; }
.mode-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 8px; margin: 6px 0 10px; }
.mode-option { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px; border: 1px solid var(--skin-border); border-radius: min(var(--control-radius), 10px); cursor: pointer; }
.mode-option[data-active="true"] { border-color: var(--skin-accent); background: color-mix(in srgb, var(--skin-accent) 10%, transparent); }
.mode-option span { display: grid; gap: 2px; }
</style>
