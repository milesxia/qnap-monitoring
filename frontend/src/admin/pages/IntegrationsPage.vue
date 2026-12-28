<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { formatBytes, formatDateTime, formatRelative } from '../../lib/format.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'

const CATEGORIES = {
  nas: 'NAS', qnap_apps: 'QNAP 应用', media: '影音', media_automation: '影音自动化', servarr: '*arr 系列', download: '下载',
  photo: '照片', file: '文件', storage: '存储', network: '网络', security: '安全', operations: '运维', database: '数据库',
  development: '开发', automation: '自动化', smart_home: '智能家居', home: '家庭', ai: 'AI', custom: '自定义',
}
const LEVELS = { full: '完整数据', partial: '部分数据', health: '仅健康检查', custom: '自定义' }
const STATES = { online: ['ok', '在线'], degraded: ['warn', '部分异常'], offline: ['error', '离线'], unknown: ['pending', '未检测'] }
const CREDENTIALS = {
  api_key: ['API Key', true], token: ['访问令牌', true], bearer_token: ['Bearer 令牌', true], username: ['用户名', false],
  password: ['密码', true], community: ['SNMP 团体名', true], snmp_version: ['SNMP 版本', false],
  auth_protocol: ['认证协议', false], auth_password: ['认证密码', true], privacy_protocol: ['加密协议', false], privacy_password: ['加密密码', true],
}
const ERRORS = {
  authentication_failed: '认证失败，请检查 API Key、令牌或用户名密码。', qnap_authentication_failed: 'QNAP 登录失败，请检查账号密码。',
  upstream_unreachable: '无法连接到服务，请检查地址和端口，以及面板能否访问它。', upstream_timeout: '连接超时，服务没有及时响应。',
  upstream_http_error: '服务返回了 HTTP 错误，请确认地址指向的是这个服务。', upstream_redirect_rejected: '服务返回了跳转，为安全起见没有跟随。请直接填写最终地址，注意 http 与 https。',
  upstream_request_failed: '请求失败。', upstream_response_too_large: '服务返回的数据过大。', invalid_upstream_json: '服务返回的数据无法识别，请确认地址和服务类型。',
  invalid_upstream_xml: '服务返回的数据无法识别。', base_url_required: '请填写服务地址。', credentials_required: '请填写认证信息。',
  api_key_required: '请填写 API Key。', token_required: '请填写访问令牌。', qnap_https_required: '连接 QNAP 的 QTS 接口必须使用 HTTPS。',
  snmp_timeout: 'SNMP 无响应，请确认已在 QTS 中开启 SNMP，并检查团体名。', snmp_community_required: '请填写 SNMP 团体名。',
  protected_local_qnap: '本机 NAS 实例是内置的，不能删除。', instance_disabled: '这个实例已停用。',
  local_qnap_metrics_unavailable: '本机硬件数据暂时不可用，请在“系统”页检查采集状态。',
  two_factor_required: '这个账号开启了两步验证，面板无法登录。请在 DSM 里单独建一个不开两步验证的管理员账号。',
  ip_blocked: '登录失败次数太多，DSM 暂时封锁了面板的 IP。', upstream_api_error: '服务的接口返回了错误。',
  upstream_rpc_error: 'CloudDrive2 返回了错误。', invalid_upstream_protobuf: '服务返回的数据无法识别，请确认地址指向 CloudDrive2。',
  admin_required: '只有管理员可以删除。', invalid_hashes: '任务标识不正确。', invalid_torrent_ids: '任务标识不正确。',
}
// Download tasks: qBittorrent states and Transmission status numbers.
const QB_STATES = {
  downloading: ['ok', '下载中'], forcedDL: ['ok', '下载中'], metaDL: ['pending', '获取信息'], stalledDL: ['pending', '等待中'], queuedDL: ['pending', '排队中'],
  uploading: ['ok', '做种中'], forcedUP: ['ok', '做种中'], stalledUP: ['ok', '做种中'], queuedUP: ['pending', '排队中'],
  pausedDL: ['muted', '已暂停'], stoppedDL: ['muted', '已暂停'], pausedUP: ['muted', '已完成'], stoppedUP: ['muted', '已完成'],
  checkingDL: ['pending', '校验中'], checkingUP: ['pending', '校验中'], checkingResumeData: ['pending', '校验中'], moving: ['pending', '移动中'],
  error: ['error', '出错'], missingFiles: ['error', '文件缺失'],
}
const TR_STATES = { 0: ['muted', '已暂停'], 1: ['pending', '等待校验'], 2: ['pending', '校验中'], 3: ['pending', '排队中'], 4: ['ok', '下载中'], 5: ['pending', '排队做种'], 6: ['ok', '做种中'] }

// Where the key is found, for the services most people connect.
const KEY_HELP = {
  emby: '密钥在 Emby 的“设置 → 高级 → API 密钥”里新建。', jellyfin: '密钥在 Jellyfin 的“控制台 → API 密钥”里新建。',
  moviepilot_v3: '密钥是 MoviePilot“设定 → 系统”里的 API 令牌（API_TOKEN）。', transmission: '填 Transmission 网页界面的用户名和密码，没有设置密码就留空。',
  qbittorrent: '填 qBittorrent 网页界面的用户名和密码。', plex: '令牌是 Plex 的 X-Plex-Token。',
}
const route = useRoute()
const router = useRouter()
const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const canOperate = computed(() => hasRole('operator'))
const tab = ref('instances')
const catalog = ref([])
const instances = ref([])
const loaded = ref(false)
const error = ref('')
const busy = ref({})
const current = ref(null)
const snapshot = ref(null)
const picker = reactive({ open: false, query: '', category: '' })
const form = reactive({ open: false, instance: null, provider: null, name: '', base_url: '', credentials: {}, poll_interval: 60, enabled: true, busy: false, error: '' })
const discovery = reactive({ items: [], loading: false, loaded: false, error: '' })
const torrentQuery = ref('')
const removing = reactive({ open: false, row: null, files: false, busy: false })

const providerById = computed(() => Object.fromEntries(catalog.value.map((item) => [item.id, item])))
const categories = computed(() => [...new Set(catalog.value.map((item) => item.category))])
const filteredProviders = computed(() => {
  const text = picker.query.trim().toLowerCase()
  return catalog.value.filter((item) => item.id !== 'qnap_local'
    && (!picker.category || item.category === picker.category)
    && (!text || item.name.toLowerCase().includes(text) || item.id.includes(text)))
})
const summary = computed(() => {
  if (!loaded.value) return '正在读取集成服务…'
  const online = instances.value.filter((item) => stateOf(item) === 'online').length
  return `${instances.value.length} 个服务实例，${online} 个在线。`
})

function stateOf(item) {
  if (!item.enabled) return 'disabled'
  return item.snapshot_state?.state || 'unknown'
}

function stateLabel(item) {
  const state = stateOf(item)
  if (state === 'disabled') return { tone: 'muted', label: '已停用' }
  const [tone, label] = STATES[state] || ['muted', state]
  return { tone, label }
}

function explain(code, fallback = '') {
  if (!code) return fallback
  return ERRORS[code] || fallback || code
}

function formatValue(field, value) {
  if (value === null || value === undefined || value === '') return '—'
  if (field.value_type === 'timestamp') return formatDateTime(value)
  if (field.value_type === 'percent') return `${Math.round(Number(value) * 10) / 10}%`
  if (field.value_type === 'status') return STATES[value]?.[1] || String(value)
  if (field.value_type === 'number') {
    if (field.unit === 'B/s') return `${formatBytes(value)}/s`
    if (field.unit === 's' && Number(value) > 3600) return `${Math.floor(value / 86400)} 天 ${Math.floor((value % 86400) / 3600)} 小时`
    const rounded = Math.round(Number(value) * 100) / 100
    return field.unit && field.unit !== 'ticks' ? `${rounded} ${field.unit}` : String(rounded)
  }
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

const snapshotRows = computed(() => {
  const provider = providerById.value[current.value?.provider_id]
  const data = snapshot.value?.snapshot?.data || {}
  if (!provider) return []
  return provider.fields.filter((field) => !['state', 'observed_at', 'latency_ms'].includes(field.key) && data[field.key] !== undefined)
    .map((field) => ({ label: field.label, value: formatValue(field, data[field.key]) }))
})

const torrentRows = computed(() => {
  const provider = current.value?.provider_id
  const list = snapshot.value?.snapshot?.data?.torrents
  if (!['qbittorrent', 'transmission'].includes(provider) || !Array.isArray(list)) return []
  const text = torrentQuery.value.trim().toLowerCase()
  return list.map((item) => {
    const qb = provider === 'qbittorrent'
    const [tone, label] = (qb ? QB_STATES[item.state] : TR_STATES[item.status]) || ['muted', qb ? item.state : String(item.status)]
    return {
      key: String(qb ? item.hash : item.id), ref: qb ? item.hash : item.id, name: String(item.name || ''),
      tone, label, paused: tone === 'muted', progress: Math.round(Number(qb ? item.progress : item.percentDone) * 1000) / 10,
      down: qb ? item.dlspeed : item.rateDownload, up: qb ? item.upspeed : item.rateUpload,
    }
  }).filter((row) => !text || row.name.toLowerCase().includes(text)).slice(0, 100)
})

async function torrentAction(row, action, extra = {}) {
  const item = current.value
  const payload = { ...(item.provider_id === 'qbittorrent' ? { hashes: [row.ref] } : { ids: [row.ref] }), ...extra }
  await withBusy(item, `torrent:${row.key}`, async () => {
    try {
      await apiPost(`/api/integrations/instances/${item.instance_id}/actions/${action}`, { payload })
      notify(action === 'delete' ? `已删除“${row.name}”` : '已发送，几秒后刷新可以看到变化。')
    } catch (failure) {
      notify(`操作失败：${explain(failure.code, failure.message)}`, 'error')
    }
  })
  await refreshInstance(item)
}

function askRemove(row) {
  Object.assign(removing, { open: true, row, files: false, busy: false })
}

async function confirmRemove() {
  removing.busy = true
  await torrentAction(removing.row, 'delete', { delete_files: removing.files })
  Object.assign(removing, { open: false, row: null, busy: false })
}

async function load() {
  try {
    const [catalogData, instanceData] = await Promise.all([
      catalog.value.length ? Promise.resolve({ items: catalog.value }) : apiGet('/api/integrations/catalog'),
      apiGet('/api/integrations/instances'),
    ])
    catalog.value = catalogData.items || []
    instances.value = instanceData.items || []
    error.value = ''
    if (current.value) current.value = instances.value.find((item) => item.instance_id === current.value.instance_id) || null
  } catch (failure) {
    error.value = failure.message
  } finally {
    loaded.value = true
  }
}

async function openInstance(item) {
  current.value = item
  snapshot.value = item.snapshot_state || null
  try {
    snapshot.value = await apiGet(`/api/integrations/instances/${item.instance_id}/snapshot`)
  } catch {
    // Keep the snapshot that came with the list.
  }
}

async function withBusy(item, key, task) {
  busy.value = { ...busy.value, [item.instance_id]: key }
  try {
    await task()
  } finally {
    const next = { ...busy.value }
    delete next[item.instance_id]
    busy.value = next
  }
}

function testInstance(item) {
  return withBusy(item, 'test', async () => {
    try {
      const result = await apiPost(`/api/integrations/instances/${item.instance_id}/test`)
      if (result.ok) notify(`${item.name} 连接正常${result.latency_ms ? `，响应 ${result.latency_ms} 毫秒` : ''}`, 'ok')
      else notify(`${item.name} 连接失败：${explain(result.error_code, result.state)}`, 'error')
    } catch (failure) {
      notify(`${item.name} 连接失败：${explain(failure.code, failure.message)}`, 'error')
    }
    await load()
    if (current.value?.instance_id === item.instance_id) openInstance(current.value)
  })
}

function refreshInstance(item) {
  return withBusy(item, 'refresh', async () => {
    try {
      await apiPost(`/api/integrations/instances/${item.instance_id}/refresh`)
    } catch (failure) {
      notify(`刷新失败：${explain(failure.code, failure.message)}`, 'error')
    }
    await load()
    if (current.value?.instance_id === item.instance_id) openInstance(current.value)
  })
}

async function toggleEnabled(item) {
  try {
    await apiRequest(`/api/integrations/instances/${item.instance_id}`, { method: 'PUT', body: { enabled: !item.enabled } })
    notify(item.enabled ? `已停用 ${item.name}，不再采集数据` : `已启用 ${item.name}`, 'ok')
  } catch (failure) {
    notify(`修改失败：${explain(failure.code, failure.message)}`, 'error')
  }
  await load()
}

async function deleteInstance(item) {
  const ok = await confirmAction({ title: `删除 ${item.name}？`, message: '会同时删除保存的认证信息和采集到的数据，不影响服务本身。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/integrations/instances/${item.instance_id}`, { method: 'DELETE' })
    notify(`已删除 ${item.name}`, 'ok')
    current.value = null
  } catch (failure) {
    notify(`删除失败：${explain(failure.code, failure.message)}`, 'error')
  }
  await load()
}

function openPicker() {
  Object.assign(picker, { open: true, query: '', category: '' })
}

function openForm(provider, instance = null, prefill = {}) {
  picker.open = false
  Object.assign(form, {
    open: true, instance, provider, busy: false, error: '',
    name: instance?.name || prefill.name || provider.name,
    base_url: instance?.base_url || prefill.base_url || '',
    credentials: Object.fromEntries(provider.auth_fields.map((key) => [key, ''])),
    poll_interval: instance?.poll_interval || 60,
    enabled: instance ? instance.enabled : true,
  })
}

function editInstance(item) {
  const provider = providerById.value[item.provider_id]
  if (provider) openForm(provider, item)
}

async function submitForm() {
  let created = null
  form.busy = true
  form.error = ''
  const typed = Object.fromEntries(Object.entries(form.credentials).filter(([, value]) => String(value).trim() !== ''))
  const body = { name: form.name.trim(), base_url: form.base_url.trim(), poll_interval: Number(form.poll_interval) || 60, enabled: form.enabled }
  // Credentials replace the stored set as a whole, so only send them when typed.
  if (!form.instance || Object.keys(typed).length) body.credentials = typed
  try {
    if (form.instance) await apiRequest(`/api/integrations/instances/${form.instance.instance_id}`, { method: 'PUT', body })
    else created = await apiPost('/api/integrations/instances', { ...body, provider_id: form.provider.id })
    form.open = false
    await load()
    // A new connection is tried at once: a wrong key shows up here, not later on the home page.
    if (created?.instance_id) testInstance(created)
    else notify(`已保存 ${body.name}，建议测试一次连接`, 'ok')
    if (tab.value === 'discover') loadDiscovery()
  } catch (failure) {
    form.error = explain(failure.code, failure.message)
  } finally {
    form.busy = false
  }
}

async function loadDiscovery() {
  discovery.loading = true
  discovery.error = ''
  try {
    discovery.items = (await apiGet('/api/integrations/discover'))?.items || []
  } catch (failure) {
    discovery.error = failure.code === 'docker_engine_unavailable' ? 'Docker 不可用，无法识别容器里的服务。' : explain(failure.code, failure.message)
  } finally {
    discovery.loading = false
    discovery.loaded = true
  }
}

function suggestedUrl(item) {
  const port = item.ports.find((entry) => entry.private_port === item.default_port && entry.public_port) || item.ports.find((entry) => entry.public_port)
  return port ? `http://${window.location.hostname}:${port.public_port}` : ''
}

function addDiscovered(item) {
  const provider = providerById.value[item.provider_id]
  if (provider) openForm(provider, null, { name: item.container_name || provider.name, base_url: suggestedUrl(item) })
}

function showTab(key) {
  tab.value = key
  if (key === 'discover' && !discovery.loaded) loadDiscovery()
}

onMounted(async () => {
  await load()
  // The home page sends people here with the service it found.
  const provider = providerById.value[route.query.connect]
  if (provider && isAdmin.value) openForm(provider, null, { name: String(route.query.name || provider.name).slice(0, 100), base_url: String(route.query.url || '') })
  if (route.query.connect) router.replace({ query: {} })
})
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <p class="page-lead">{{ summary }}</p>
      <div class="admin-actions">
        <button v-if="isAdmin" type="button" class="admin-button primary" @click="openPicker">添加服务</button>
        <button type="button" class="admin-button" @click="tab === 'discover' ? loadDiscovery() : load()">刷新</button>
      </div>
    </section>
    <div class="admin-toolbar">
      <div class="admin-segmented" role="tablist" aria-label="集成中心">
        <button type="button" role="tab" :aria-selected="tab === 'instances'" @click="showTab('instances')">服务实例</button>
        <button type="button" role="tab" :aria-selected="tab === 'discover'" @click="showTab('discover')">从容器识别</button>
      </div>
    </div>

    <template v-if="tab === 'instances'">
      <p class="admin-hint">接入服务后，面板会定期读取它们的状态和关键数据，例如下载速度、正在播放的内容，用于首页的格子和告警。认证信息加密保存，不会再显示出来。</p>
      <p v-if="error" class="admin-error">{{ error }}</p>
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>名称</th><th>状态</th><th class="hide-narrow">服务类型</th><th class="hide-narrow">最近成功</th><th><span class="sr-only">操作</span></th></tr></thead>
          <tbody>
            <tr v-for="item in instances" :key="item.instance_id" class="selectable" :aria-selected="current?.instance_id === item.instance_id" @click="openInstance(item)">
              <td><strong>{{ item.name }}</strong><span class="cell-sub mono">{{ item.base_url || '本机' }}</span></td>
              <td><span class="tone-label" :data-tone="stateLabel(item).tone">{{ stateLabel(item).label }}</span><span v-if="item.snapshot_state?.last_error_code" class="cell-sub">{{ explain(item.snapshot_state.last_error_code) }}</span></td>
              <td class="hide-narrow">{{ providerById[item.provider_id]?.name || item.provider_id }}</td>
              <td class="hide-narrow">{{ formatRelative(item.snapshot_state?.last_success_at) }}</td>
              <td class="cell-actions" @click.stop>
                <div class="row-actions">
                  <button v-if="isAdmin" type="button" class="admin-button small" :disabled="Boolean(busy[item.instance_id])" @click="testInstance(item)">{{ busy[item.instance_id] === 'test' ? '正在测试' : '测试连接' }}</button>
                  <button v-else-if="canOperate" type="button" class="admin-button small" :disabled="Boolean(busy[item.instance_id])" @click="refreshInstance(item)">刷新</button>
                </div>
              </td>
            </tr>
            <tr v-if="loaded && !instances.length && !error"><td colspan="5" class="admin-empty">还没有接入服务。</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <template v-else>
      <p class="admin-hint">按容器镜像识别出可以接入的服务。也可以给容器加上标签 qnap.monitoring.provider=服务类型 来指定。</p>
      <p v-if="discovery.loading" class="admin-empty">正在识别…</p>
      <p v-else-if="discovery.error" class="admin-error">{{ discovery.error }}</p>
      <ul v-else class="remote-list">
        <li v-for="item in discovery.items" :key="item.container_id">
          <div class="grow">
            <strong>{{ item.container_name }}</strong> <span class="chip">{{ item.provider_name }}</span> <span v-if="item.already_configured" class="chip">已接入</span>
            <span class="cell-sub mono">{{ item.image }}</span>
            <span class="cell-sub">{{ item.status }}{{ suggestedUrl(item) ? `，建议地址 ${suggestedUrl(item)}` : '，没有映射端口' }}</span>
          </div>
          <button v-if="isAdmin && !item.already_configured" type="button" class="admin-button small primary" @click="addDiscovered(item)">接入</button>
        </li>
        <li v-if="discovery.loaded && !discovery.items.length" class="admin-empty">没有识别到可以接入的服务。</li>
      </ul>
    </template>

    <aside v-if="current" class="admin-drawer" role="dialog" :aria-label="`服务 ${current.name}`">
      <header>
        <div class="grow">
          <h2>{{ current.name }}</h2>
          <span class="tone-label" :data-tone="stateLabel(current).tone">{{ stateLabel(current).label }}</span>
          <span class="cell-sub">{{ providerById[current.provider_id]?.name }}，{{ LEVELS[providerById[current.provider_id]?.capability_level] || '' }}</span>
        </div>
        <button type="button" class="admin-button small" @click="current = null">关闭</button>
      </header>
      <div class="drawer-body">
        <div class="admin-actions drawer-actions">
          <button v-if="canOperate" type="button" class="admin-button small" :disabled="Boolean(busy[current.instance_id])" @click="refreshInstance(current)">立即刷新</button>
          <template v-if="isAdmin">
            <button type="button" class="admin-button small" :disabled="Boolean(busy[current.instance_id])" @click="testInstance(current)">测试连接</button>
            <button type="button" class="admin-button small" @click="editInstance(current)">编辑</button>
            <button type="button" class="admin-button small" @click="toggleEnabled(current)">{{ current.enabled ? '停用' : '启用' }}</button>
            <button v-if="current.provider_id !== 'qnap_local'" type="button" class="admin-button small danger" @click="deleteInstance(current)">删除</button>
          </template>
        </div>
        <dl class="kv">
          <dt>地址</dt><dd class="mono">{{ current.base_url || '本机' }}</dd>
          <dt>采集间隔</dt><dd>每 {{ current.poll_interval }} 秒{{ current.poll_when_hidden ? '' : '（只在首页打开时采集）' }}</dd>
          <dt>认证信息</dt><dd>{{ current.credentials_configured ? `已设置（${(current.credential_fields || []).map((key) => CREDENTIALS[key]?.[0] || key).join('、')}）` : '未设置' }}</dd>
          <dt>最近尝试</dt><dd>{{ formatDateTime(snapshot?.last_attempt_at) }}</dd>
          <dt>最近成功</dt><dd>{{ formatDateTime(snapshot?.last_success_at) }}</dd>
          <template v-if="snapshot?.latency_ms"><dt>响应时间</dt><dd>{{ snapshot.latency_ms }} 毫秒</dd></template>
          <template v-if="snapshot?.last_error_code"><dt>最近错误</dt><dd>{{ explain(snapshot.last_error_code) }}</dd></template>
        </dl>
        <section class="drawer-section">
          <h3>采集到的数据</h3>
          <dl v-if="snapshotRows.length" class="kv">
            <template v-for="row in snapshotRows" :key="row.label"><dt>{{ row.label }}</dt><dd>{{ row.value }}</dd></template>
          </dl>
          <p v-else class="admin-empty">还没有采集到数据。测试连接成功后，几十秒内会出现。</p>
        </section>
        <section v-if="['qbittorrent', 'transmission'].includes(current.provider_id) && snapshot?.snapshot?.data?.torrents" class="drawer-section">
          <h3>下载任务</h3>
          <input v-model="torrentQuery" class="admin-input" type="search" placeholder="按名称筛选" aria-label="筛选任务" />
          <ul class="remote-list torrent-list">
            <li v-for="row in torrentRows" :key="row.key">
              <div class="grow">
                <strong class="torrent-name" translate="no">{{ row.name }}</strong>
                <span class="cell-sub"><span class="tone-label" :data-tone="row.tone">{{ row.label }}</span> {{ row.progress }}% · ↓ {{ formatBytes(row.down || 0) }}/s · ↑ {{ formatBytes(row.up || 0) }}/s</span>
              </div>
              <div v-if="canOperate" class="row-actions">
                <button type="button" class="admin-button small" :disabled="Boolean(busy[current.instance_id])" @click="torrentAction(row, row.paused ? 'resume' : 'pause')">{{ row.paused ? '继续' : '暂停' }}</button>
                <button type="button" class="admin-button small" :disabled="Boolean(busy[current.instance_id])" @click="torrentAction(row, current.provider_id === 'qbittorrent' ? 'recheck' : 'verify')">校验</button>
                <button v-if="isAdmin" type="button" class="admin-button small danger" :disabled="Boolean(busy[current.instance_id])" @click="askRemove(row)">删除</button>
              </div>
            </li>
            <li v-if="!torrentRows.length" class="admin-empty">没有任务。</li>
          </ul>
        </section>
      </div>
    </aside>

    <AdminDialog :open="removing.open" title="删除下载任务" @close="removing.open = false">
      <p>确定删除“<span translate="no">{{ removing.row?.name }}</span>”？</p>
      <label class="check-row"><input v-model="removing.files" type="checkbox" /> 同时删除已经下载的文件（不能恢复）</label>
      <div class="admin-actions">
        <button type="button" class="admin-button" @click="removing.open = false">取消</button>
        <button type="button" class="admin-button danger" :disabled="removing.busy" @click="confirmRemove">{{ removing.files ? '删除任务和文件' : '只删除任务' }}</button>
      </div>
    </AdminDialog>

    <AdminDialog :open="picker.open" title="选择要接入的服务" wide @close="picker.open = false">
      <div class="admin-toolbar">
        <input v-model="picker.query" class="admin-input" type="search" placeholder="搜索服务名称" aria-label="搜索服务" />
        <select v-model="picker.category" class="admin-select" aria-label="分类">
          <option value="">全部分类</option>
          <option v-for="key in categories" :key="key" :value="key">{{ CATEGORIES[key] || key }}</option>
        </select>
      </div>
      <ul class="remote-list provider-list">
        <li v-for="item in filteredProviders" :key="item.id">
          <div class="grow"><strong>{{ item.name }}</strong> <span class="chip">{{ CATEGORIES[item.category] || item.category }}</span> <span class="chip">{{ LEVELS[item.capability_level] }}</span><span class="cell-sub">{{ item.description }}</span></div>
          <button type="button" class="admin-button small primary" @click="openForm(item)">选择</button>
        </li>
        <li v-if="!filteredProviders.length" class="admin-empty">没有匹配的服务。不在列表里的服务可以选择“通用 HTTP”做健康检查。</li>
      </ul>
    </AdminDialog>

    <AdminDialog :open="form.open" :title="form.instance ? `编辑 ${form.instance.name}` : `接入 ${form.provider?.name || ''}`" wide @close="form.open = false">
      <template v-if="form.provider">
        <p v-if="form.provider.description">{{ form.provider.description }}</p>
        <p v-if="KEY_HELP[form.provider.id]" class="admin-hint wide">{{ KEY_HELP[form.provider.id] }}</p>
        <form class="form-grid" @submit.prevent="submitForm">
          <label class="form-field">名称<input v-model="form.name" class="admin-input" required maxlength="100" /></label>
          <label class="form-field">采集间隔（秒）<input v-model.number="form.poll_interval" class="admin-input" type="number" min="5" max="600" /></label>
          <label class="form-field wide">服务地址
            <input v-model="form.base_url" class="admin-input mono" :placeholder="form.provider.default_port ? `例如 http://192.168.1.10:${form.provider.default_port}` : '例如 http://192.168.1.10:8080'" />
            <span class="cell-sub">填写面板能访问到的地址，通常是局域网 IP 加端口。面板运行在容器里，不要填 localhost。</span>
          </label>
          <label v-for="key in form.provider.auth_fields" :key="key" class="form-field">{{ CREDENTIALS[key]?.[0] || key }}
            <input v-model="form.credentials[key]" class="admin-input" :type="CREDENTIALS[key]?.[1] ? 'password' : 'text'" autocomplete="off" spellcheck="false"
              :placeholder="form.instance?.credentials_configured ? '留空则保持不变' : ''" />
          </label>
          <p v-if="form.instance?.credentials_configured && form.provider.auth_fields.length" class="admin-hint wide">认证信息会整体替换：要修改时，请把需要的各项都重新填写。</p>
          <a v-if="form.provider.docs_url" class="admin-hint wide" :href="form.provider.docs_url" target="_blank" rel="noopener noreferrer">查看这个服务的接口文档</a>
          <label class="form-check wide"><input v-model="form.enabled" type="checkbox" /> 启用采集</label>
          <p v-if="form.error" class="admin-error wide">{{ form.error }}</p>
          <div class="admin-actions admin-dialog-actions wide">
            <button type="button" class="admin-button" @click="form.open = false">取消</button>
            <button type="submit" class="admin-button primary" :disabled="form.busy">{{ form.busy ? '正在保存' : '保存' }}</button>
          </div>
        </form>
      </template>
    </AdminDialog>
  </div>
</template>

<style scoped>
.provider-list { max-height: 420px; overflow-y: auto; }
.provider-list .chip { margin-left: 4px; }
.torrent-list { max-height: 460px; margin-top: 8px; overflow-y: auto; }
.torrent-name { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.check-row { display: flex; align-items: center; gap: 8px; margin: 12px 0; }
</style>
