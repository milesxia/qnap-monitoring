<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import * as echarts from 'echarts'

const user = ref(null)
const page = ref('dashboard')
const loading = ref(true)
const loginError = ref('')
const loginForm = reactive({ username: 'qnap', password: '' })
const summary = ref(null)
const systemStatus = ref(null)
const users = ref([])
const historyRange = ref('24h')
const historyMetric = ref('cpu')
const historyData = ref([])
const historyChartEl = ref(null)
const realtimeChartEl = ref(null)
const realtimePoints = reactive([])
const toast = ref('')
const newUser = reactive({ username: '', password: '', role: 'viewer' })
const settingsForm = reactive({ device_name: '' })
const passwordForm = reactive({ current_password: '', new_password: '' })
let timer = null
let historyChart = null
let realtimeChart = null

const canOperate = computed(() => ['operator', 'admin'].includes(user.value?.role))
const isAdmin = computed(() => user.value?.role === 'admin')
const mode = computed(() => summary.value?.mode || systemStatus.value?.mode || 'lite')
const recording = computed(() => mode.value === 'full')

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  let data = {}
  try { data = await response.json() } catch {}
  if (response.status === 401) {
    user.value = null
    throw new Error('登录状态已失效')
  }
  if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`)
  return data
}

function flash(message) {
  toast.value = message
  window.setTimeout(() => { if (toast.value === message) toast.value = '' }, 2600)
}

async function bootstrap() {
  loading.value = true
  try {
    const data = await api('/api/auth/me')
    user.value = data.user
    await refreshAll()
  } catch {
    user.value = null
  } finally {
    loading.value = false
  }
}

async function login() {
  loginError.value = ''
  try {
    const data = await api('/api/auth/login', { method: 'POST', body: JSON.stringify(loginForm) })
    user.value = data.user
    loginForm.password = ''
    await refreshAll()
  } catch (error) {
    loginError.value = error.message
  }
}

async function logout() {
  try { await api('/api/auth/logout', { method: 'POST' }) } catch {}
  user.value = null
  summary.value = null
  page.value = 'dashboard'
}

async function changePassword() {
  try {
    const data = await api('/api/auth/change-password', { method: 'POST', body: JSON.stringify(passwordForm) })
    user.value = data.user
    passwordForm.current_password = ''
    passwordForm.new_password = ''
    flash('密码已修改')
  } catch (error) { flash(error.message) }
}

async function refreshAll() {
  await Promise.all([refreshSummary(), refreshSystem()])
  if (isAdmin.value) await loadUsers()
  if (page.value === 'history') await loadHistory()
}

async function refreshSummary() {
  if (!user.value) return
  try {
    const data = await api('/api/dashboard/summary')
    summary.value = data
    settingsForm.device_name = data.device_name || ''
    realtimePoints.push({
      ts: data.server_time * 1000,
      cpu: data.cpu_percent,
      memory: data.memory_percent,
    })
    while (realtimePoints.length > 120) realtimePoints.shift()
    renderRealtimeChart()
  } catch (error) { console.warn(error) }
}

async function refreshSystem() {
  if (!user.value) return
  try { systemStatus.value = await api('/api/system/status') } catch {}
}

async function setMode(nextMode) {
  if (!canOperate.value || nextMode === mode.value) return
  try {
    await api('/api/system/mode', { method: 'PUT', body: JSON.stringify({ mode: nextMode }) })
    await refreshAll()
    flash(nextMode === 'full' ? 'Full 已开启，开始记录历史数据' : 'Lite 已开启，历史数据停止新增')
  } catch (error) { flash(error.message) }
}

async function saveSettings() {
  try {
    await api('/api/system/settings', { method: 'PUT', body: JSON.stringify(settingsForm) })
    await refreshSummary()
    flash('设备名称已保存')
  } catch (error) { flash(error.message) }
}

async function loadUsers() {
  if (!isAdmin.value) return
  try { users.value = (await api('/api/users')).users } catch (error) { flash(error.message) }
}

async function createUser() {
  try {
    await api('/api/users', { method: 'POST', body: JSON.stringify(newUser) })
    Object.assign(newUser, { username: '', password: '', role: 'viewer' })
    await loadUsers()
    flash('用户已创建')
  } catch (error) { flash(error.message) }
}

async function updateUser(item, patch) {
  try {
    await api(`/api/users/${item.id}`, { method: 'PUT', body: JSON.stringify(patch) })
    await loadUsers()
    flash('用户已更新')
  } catch (error) { flash(error.message) }
}

async function resetUserPassword(item) {
  const password = window.prompt(`为 ${item.username} 设置临时密码（至少 10 位）`)
  if (!password) return
  try {
    await api(`/api/users/${item.id}/reset-password`, { method: 'POST', body: JSON.stringify({ password }) })
    flash('临时密码已设置，该用户下次登录需修改密码')
  } catch (error) { flash(error.message) }
}

async function deleteUser(item) {
  if (!window.confirm(`确认删除用户 ${item.username}？`)) return
  try {
    await api(`/api/users/${item.id}`, { method: 'DELETE' })
    await loadUsers()
    flash('用户已删除')
  } catch (error) { flash(error.message) }
}

async function loadHistory() {
  try {
    const data = await api(`/api/history/standard/${historyMetric.value}?range=${historyRange.value}`)
    historyData.value = data.points || []
    await nextTick()
    renderHistoryChart(data.unit)
  } catch (error) {
    historyData.value = []
    flash(error.message)
  }
}

function renderRealtimeChart() {
  if (!realtimeChartEl.value || !user.value) return
  if (!realtimeChart) realtimeChart = echarts.init(realtimeChartEl.value)
  realtimeChart.setOption({
    animation: false,
    tooltip: { trigger: 'axis' },
    legend: { data: ['CPU', '内存'], textStyle: { color: '#94a3b8' } },
    grid: { left: 48, right: 20, top: 42, bottom: 32 },
    xAxis: { type: 'time', axisLabel: { color: '#94a3b8' }, splitLine: { show: false } },
    yAxis: { type: 'value', min: 0, max: 100, axisLabel: { color: '#94a3b8', formatter: '{value}%' }, splitLine: { lineStyle: { color: '#1e293b' } } },
    series: [
      { name: 'CPU', type: 'line', showSymbol: false, data: realtimePoints.filter(p => p.cpu != null).map(p => [p.ts, p.cpu]) },
      { name: '内存', type: 'line', showSymbol: false, data: realtimePoints.filter(p => p.memory != null).map(p => [p.ts, p.memory]) },
    ],
  })
}

function renderHistoryChart(unit = '') {
  if (!historyChartEl.value) return
  if (!historyChart) historyChart = echarts.init(historyChartEl.value)
  historyChart.setOption({
    animation: false,
    tooltip: { trigger: 'axis' },
    grid: { left: 54, right: 22, top: 28, bottom: 36 },
    xAxis: { type: 'time', axisLabel: { color: '#94a3b8' }, splitLine: { show: false } },
    yAxis: { type: 'value', axisLabel: { color: '#94a3b8', formatter: value => `${formatNumber(value)}${unit}` }, splitLine: { lineStyle: { color: '#1e293b' } } },
    series: [{ name: '平均值', type: 'line', showSymbol: false, data: historyData.value.map(p => [p.point_ts * 1000, p.avg_value]), areaStyle: { opacity: 0.08 } }],
  })
}

function resizeCharts() {
  realtimeChart?.resize()
  historyChart?.resize()
}

function formatNumber(value, digits = 1) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  return Number(value).toFixed(digits)
}
function formatBytes(value) {
  if (value == null) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let v = Number(value), i = 0
  while (Math.abs(v) >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(i > 2 ? 2 : 1)} ${units[i]}`
}
function formatRate(value) { return value == null ? '—' : `${formatBytes(value)}/s` }
function formatUptime(seconds) {
  if (seconds == null) return '—'
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  return `${days}天 ${hours}小时`
}
function roleName(role) { return ({ viewer: '查看者', operator: '运维', admin: '管理员' })[role] || role }
function metricLabel(item) {
  const label = item.labels?.model || item.labels?.slot || item.labels?.bdf || item.labels?.device || ''
  return label ? `${item.metric} · ${label}` : item.metric
}

watch([historyMetric, historyRange], () => { if (page.value === 'history') loadHistory() })
watch(page, async value => {
  if (value === 'history') await loadHistory()
  if (value === 'users') await loadUsers()
})

onMounted(async () => {
  await bootstrap()
  timer = window.setInterval(() => { if (user.value) { refreshSummary(); refreshSystem() } }, 5000)
  window.addEventListener('resize', resizeCharts)
})
onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
  window.removeEventListener('resize', resizeCharts)
  realtimeChart?.dispose()
  historyChart?.dispose()
})
</script>

<template>
  <div v-if="loading" class="center-screen"><div class="spinner"></div></div>

  <div v-else-if="!user" class="login-shell">
    <form class="login-card" @submit.prevent="login">
      <div class="brand-mark">QM</div>
      <h1>QNAP Monitoring</h1>
      <p>统一 NAS 监控看板</p>
      <label>用户名<input v-model.trim="loginForm.username" autocomplete="username" /></label>
      <label>密码<input v-model="loginForm.password" type="password" autocomplete="current-password" autofocus /></label>
      <div v-if="loginError" class="error-box">{{ loginError }}</div>
      <button class="primary" type="submit">登录</button>
    </form>
  </div>

  <div v-else class="app-shell">
    <aside class="sidebar">
      <div class="brand"><span class="brand-mark small">QM</span><div><strong>QNAP Monitoring</strong><small>V9 Unified</small></div></div>
      <nav>
        <button :class="{active: page==='dashboard'}" @click="page='dashboard'">实时监控</button>
        <button :class="{active: page==='history'}" @click="page='history'">历史分析</button>
        <button v-if="isAdmin" :class="{active: page==='users'}" @click="page='users'">账号管理</button>
        <button v-if="canOperate" :class="{active: page==='settings'}" @click="page='settings'">系统设置</button>
        <button :class="{active: page==='account'}" @click="page='account'">我的账号</button>
      </nav>
      <div class="sidebar-foot"><span>{{ user.username }}</span><small>{{ roleName(user.role) }}</small><button @click="logout">退出</button></div>
    </aside>

    <main class="main">
      <header class="topbar">
        <div><h1>{{ summary?.device_name || 'QNAP NAS' }}</h1><p>单入口 · 单看板 · Lite / Full</p></div>
        <div class="mode-switch" v-if="canOperate">
          <button :class="{selected: mode==='lite'}" @click="setMode('lite')">Lite</button>
          <button :class="{selected: mode==='full'}" @click="setMode('full')">Full</button>
        </div>
        <div v-else class="mode-pill" :class="mode">{{ mode.toUpperCase() }}</div>
      </header>

      <div v-if="user.must_change_password" class="warning-banner">
        <span>当前账号仍使用临时/初始密码，请尽快修改。</span>
        <button class="ghost" @click="page='account'">去修改密码</button>
      </div>

      <section v-if="page==='dashboard'" class="content">
        <div class="mode-info">
          <span class="status-dot" :class="recording ? 'recording' : 'lite'"></span>
          <strong>{{ recording ? 'Full：正在记录历史数据' : 'Lite：只显示实时数据，不新增监控历史' }}</strong>
          <span v-if="!recording && systemStatus?.metrics_db?.exists">已有历史数据会继续保留，可随时查看。</span>
        </div>

        <div class="cards four">
          <article class="metric-card"><span>CPU</span><strong>{{ formatNumber(summary?.cpu_percent) }}%</strong><small>Load {{ formatNumber(summary?.load1, 2) }}</small></article>
          <article class="metric-card"><span>内存</span><strong>{{ formatNumber(summary?.memory_percent) }}%</strong><small>{{ formatBytes(summary?.memory_used_bytes) }} / {{ formatBytes(summary?.memory_total_bytes) }}</small></article>
          <article class="metric-card"><span>网络</span><strong>↓ {{ formatRate(summary?.network_rx_bps) }}</strong><small>↑ {{ formatRate(summary?.network_tx_bps) }}</small></article>
          <article class="metric-card"><span>数据卷</span><strong>{{ formatNumber(summary?.storage_used_percent) }}%</strong><small>{{ formatBytes(summary?.storage_used_bytes) }} / {{ formatBytes(summary?.storage_total_bytes) }}</small></article>
        </div>

        <div class="panel"><div class="panel-title"><h2>实时趋势</h2><span>浏览器内保留最近约 10 分钟</span></div><div ref="realtimeChartEl" class="chart"></div></div>

        <div class="cards three">
          <article class="metric-card"><span>CPU 温度</span><strong>{{ formatNumber(summary?.cpu_temperature) }}°C</strong></article>
          <article class="metric-card"><span>系统温度</span><strong>{{ formatNumber(summary?.system_temperature) }}°C</strong></article>
          <article class="metric-card"><span>运行时间</span><strong class="smaller">{{ formatUptime(summary?.uptime_seconds) }}</strong></article>
        </div>

        <div class="grid-2">
          <section class="panel"><div class="panel-title"><h2>硬盘温度</h2><span>{{ summary?.disks?.length || 0 }} 块</span></div>
            <div class="list" v-if="summary?.disks?.length"><div class="list-row" v-for="(disk, i) in summary.disks" :key="i"><div><strong>{{ disk.disk_description || `硬盘 ${disk.disk_id || i+1}` }}</strong><small>{{ disk.disk_model || '' }}</small></div><b>{{ formatNumber(disk.temperature) }}°C</b></div></div><div v-else class="empty">暂无硬盘温度数据</div>
          </section>
          <section class="panel"><div class="panel-title"><h2>风扇</h2><span>{{ summary?.fans?.length || 0 }} 个</span></div>
            <div class="list" v-if="summary?.fans?.length"><div class="list-row" v-for="(fan, i) in summary.fans" :key="i"><div><strong>{{ fan.fan_name || `风扇 ${i+1}` }}</strong><small>{{ fan.fan_type || fan.source }}</small></div><b>{{ Math.round(fan.rpm) }} RPM</b></div></div><div v-else class="empty">暂无有效风扇数据</div>
          </section>
        </div>

        <section class="panel"><div class="panel-title"><h2>高负载进程</h2><span>Top {{ summary?.processes?.length || 0 }}</span></div>
          <div class="table-wrap"><table><thead><tr><th>进程</th><th>PID</th><th>用户</th><th>CPU</th><th>内存</th><th>状态</th></tr></thead><tbody><tr v-for="row in summary?.processes || []" :key="`${row.pid}-${row.process}`"><td :title="row.command">{{ row.process }}</td><td>{{ row.pid }}</td><td>{{ row.user }}</td><td>{{ formatNumber(row.cpu_percent) }}%</td><td>{{ formatNumber(row.memory_percent) }}%</td><td>{{ row.state }}</td></tr></tbody></table></div>
        </section>

        <section class="panel"><div class="panel-title"><h2>PCIe / GPU / NVMe</h2><span>实时探测</span></div>
          <div class="hardware-grid" v-if="summary?.hardware?.length"><div class="hardware-item" v-for="(item, i) in summary.hardware" :key="i"><span>{{ metricLabel(item) }}</span><strong>{{ formatNumber(item.value, 2) }}</strong></div></div><div v-else class="empty">当前没有可展示的扩展硬件指标</div>
        </section>

        <section class="panel"><div class="panel-title"><h2>采集器状态</h2><span>{{ summary?.sample_metric_count || 0 }} 个实时指标</span></div>
          <div class="collector-grid"><div v-for="(state, name) in summary?.collectors || {}" :key="name" class="collector"><span class="status-dot" :class="state.ok ? 'recording':'error'"></span><div><strong>{{ name }}</strong><small v-if="state.ok">{{ state.sample_count }} metrics · {{ state.latency_ms }}ms</small><small v-else :title="state.last_error">{{ state.last_error || '等待首次采集' }}</small></div></div></div>
        </section>
      </section>

      <section v-else-if="page==='history'" class="content">
        <div class="panel history-head"><div><h2>历史分析</h2><p>{{ recording ? 'Full 正在持续写入历史数据。' : '当前为 Lite，已有历史仍可查看，但不会新增记录。' }}</p></div><div class="filters"><select v-model="historyMetric"><option value="cpu">CPU</option><option value="memory">内存</option><option value="network_rx">网络下载</option><option value="network_tx">网络上传</option><option value="storage">存储使用率</option><option value="cpu_temp">CPU 温度</option><option value="system_temp">系统温度</option></select><select v-model="historyRange"><option value="1h">1 小时</option><option value="6h">6 小时</option><option value="24h">24 小时</option><option value="7d">7 天</option><option value="30d">30 天</option></select></div></div>
        <div class="panel"><div ref="historyChartEl" class="chart history-chart"></div><div v-if="!historyData.length" class="empty overlay-empty">当前时间范围暂无历史数据</div></div>
        <div class="cards three"><article class="metric-card"><span>数据库</span><strong class="smaller">{{ systemStatus?.metrics_db?.exists ? '已创建' : '尚未创建' }}</strong></article><article class="metric-card"><span>Raw 样本</span><strong class="smaller">{{ systemStatus?.metrics_db?.raw_samples || 0 }}</strong></article><article class="metric-card"><span>数据库大小</span><strong class="smaller">{{ formatBytes(systemStatus?.metrics_db?.size_bytes || 0) }}</strong></article></div>
      </section>

      <section v-else-if="page==='users' && isAdmin" class="content">
        <div class="panel"><div class="panel-title"><h2>新增用户</h2><span>Viewer / Operator / Admin</span></div><div class="form-grid"><input v-model.trim="newUser.username" placeholder="用户名" /><input v-model="newUser.password" type="password" placeholder="临时密码，至少 10 位" /><select v-model="newUser.role"><option value="viewer">查看者</option><option value="operator">运维</option><option value="admin">管理员</option></select><button class="primary" @click="createUser">创建</button></div></div>
        <div class="panel"><div class="panel-title"><h2>账号管理</h2><span>{{ users.length }} 个账号</span></div><div class="table-wrap"><table><thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>最近登录</th><th>操作</th></tr></thead><tbody><tr v-for="item in users" :key="item.id"><td>{{ item.username }} <small v-if="item.must_change_password" class="tag">需改密码</small></td><td><select :value="item.role" @change="updateUser(item,{role:$event.target.value})" :disabled="item.id===user.id"><option value="viewer">查看者</option><option value="operator">运维</option><option value="admin">管理员</option></select></td><td><button class="ghost" @click="updateUser(item,{enabled:!item.enabled})" :disabled="item.id===user.id">{{ item.enabled ? '已启用' : '已停用' }}</button></td><td>{{ item.last_login_at ? new Date(item.last_login_at*1000).toLocaleString() : '从未' }}</td><td class="actions"><button class="ghost" @click="resetUserPassword(item)">重置密码</button><button class="danger" @click="deleteUser(item)" :disabled="item.id===user.id">删除</button></td></tr></tbody></table></div></div>
      </section>

      <section v-else-if="page==='settings' && canOperate" class="content">
        <div class="grid-2"><div class="panel"><div class="panel-title"><h2>设备设置</h2></div><label>看板设备名称<input v-model.trim="settingsForm.device_name" /></label><button class="primary inline" @click="saveSettings">保存</button></div><div class="panel"><div class="panel-title"><h2>运行模式</h2></div><p class="muted">Lite：实时只读，不新增监控历史。Full：同一套实时监控，同时写入 SQLite 历史库。</p><div class="mode-switch large"><button :class="{selected: mode==='lite'}" @click="setMode('lite')">Lite</button><button :class="{selected: mode==='full'}" @click="setMode('full')">Full</button></div></div></div>
        <div class="panel"><div class="panel-title"><h2>旧版数据</h2></div><p class="muted">V9 不再使用 Grafana / Prometheus，但升级不会自动删除旧数据，便于回滚。</p><div class="legacy"><span>/data/grafana：{{ systemStatus?.legacy_data?.grafana_exists ? '存在' : '不存在' }}</span><span>/data/prometheus：{{ systemStatus?.legacy_data?.prometheus_exists ? '存在' : '不存在' }}</span></div></div>
      </section>

      <section v-else-if="page==='account'" class="content">
        <div class="panel"><div class="panel-title"><h2>我的账号</h2><span>{{ roleName(user.role) }}</span></div><div class="account-summary"><strong>{{ user.username }}</strong><span>权限：{{ roleName(user.role) }}</span><span v-if="user.must_change_password" class="account-warning">当前密码需要修改</span></div></div>
        <div class="panel"><div class="panel-title"><h2>修改密码</h2></div><div class="form-grid password"><input v-model="passwordForm.current_password" type="password" placeholder="当前密码" /><input v-model="passwordForm.new_password" type="password" placeholder="新密码，至少 10 位" /><button class="primary" @click="changePassword">修改密码</button></div></div>
      </section>
    </main>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>
