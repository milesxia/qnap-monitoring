<script setup>
import { computed, onMounted, ref } from 'vue'
import { apiGet, apiRequest } from '../../lib/api.js'
import { formatBytes, formatDateTime } from '../../lib/format.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'

// What each SNMP probe outcome means and what to do in QTS.
const SNMP_HELP = {
  ok: 'NAS 正常响应 SNMP 查询，温度、风扇和存储数据可以正常采集。',
  not_configured: '没有设置 NAS_IP。请在部署文件的环境变量中填写这台 NAS 的局域网 IP，然后重新创建容器。',
  timeout: 'NAS 没有响应 SNMP 查询。最常见的原因是 SNMP 没有开启，或者团体名不一致：在 QTS 的“控制台 → 网络和文件服务 → SNMP”中勾选“启用 SNMP 服务”，选择 SNMP V1/V2，并确认团体名（Community）与部署文件中的 SNMP_COMMUNITY 完全一致。',
  refused: 'NAS 拒绝了 SNMP 请求，SNMP 服务很可能没有开启。请在 QTS 的“控制台 → 网络和文件服务 → SNMP”中启用 SNMP 服务（V1/V2）。',
  dns_failed: 'NAS_IP 无法解析，请改填 NAS 的局域网 IP 地址。',
  network_error: '无法访问 NAS_IP 所指的地址，请确认 IP 是否正确、容器能否访问这台 NAS。',
  invalid_response: '收到了无法识别的响应，请确认 NAS_IP 指向的是这台 NAS，并且 SNMP 端口为 161。',
  snmp_error: 'NAS 返回了 SNMP 错误，请在 QTS 中检查 SNMP 设置，确认使用 V1/V2。',
}

const MOUNT_NAMES = {
  host_proc: ['/host-proc', 'CPU、内存与进程数据'],
  host_sys: ['/host-sys', '硬件传感器与网卡数据'],
  host_config: ['/host-etc-config', 'QTS 型号与配置信息'],
  share: ['/share', '共享文件夹与 Compose 项目扫描'],
}

const { hasRole } = useSession()
const canOperate = computed(() => hasRole('operator'))
const status = ref(null)
const statusError = ref('')
const diag = ref(null)
const diagError = ref('')
const diagLoading = ref(false)
const deviceName = ref('')
const savingName = ref(false)
const switchingMode = ref(false)

const snmpTone = computed(() => {
  if (!diag.value) return 'pending'
  return diag.value.snmp.ok ? 'ok' : diag.value.snmp.code === 'not_configured' ? 'muted' : 'warn'
})

async function loadStatus() {
  try {
    status.value = await apiGet('/api/system/status')
    deviceName.value = status.value.device_name || ''
    statusError.value = ''
  } catch (failure) {
    statusError.value = failure.message
  }
}

async function loadDiagnostics() {
  if (!canOperate.value) return
  diagLoading.value = true
  try {
    diag.value = await apiGet('/api/system/diagnostics')
    diagError.value = ''
  } catch (failure) {
    diagError.value = failure.message
  } finally {
    diagLoading.value = false
  }
}

async function saveName() {
  savingName.value = true
  try {
    await apiRequest('/api/system/settings', { method: 'PUT', body: { device_name: deviceName.value.trim() } })
    notify('已保存设备名称', 'ok')
    await loadStatus()
  } catch (failure) {
    notify(`保存失败：${failure.message}`, 'error')
  } finally {
    savingName.value = false
  }
}

async function setMode(mode) {
  if (!status.value || status.value.mode === mode) return
  switchingMode.value = true
  try {
    await apiRequest('/api/system/mode', { method: 'PUT', body: { mode } })
    notify(mode === 'full' ? '已切换到完整模式，开始记录历史数据' : '已切换到轻量模式，不再记录新的历史数据', 'ok')
    await loadStatus()
  } catch (failure) {
    notify(`切换失败：${failure.message}`, 'error')
  } finally {
    switchingMode.value = false
  }
}

onMounted(() => {
  loadStatus()
  loadDiagnostics()
})
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <p class="page-lead">{{ status ? `QNAP Monitoring ${status.version}` : '正在读取系统信息…' }}</p>
      <button type="button" class="admin-button" @click="loadStatus(); loadDiagnostics()">刷新</button>
    </section>
    <p v-if="statusError" class="admin-error">{{ statusError }}</p>

    <template v-if="status">
      <section class="drawer-section">
        <h3>基本设置</h3>
        <dl class="kv">
          <dt>设备名称</dt>
          <dd>
            <form v-if="canOperate" class="inline-form" @submit.prevent="saveName">
              <input v-model="deviceName" class="admin-input" maxlength="80" required aria-label="设备名称" />
              <button type="submit" class="admin-button small" :disabled="savingName || !deviceName.trim() || deviceName.trim() === status.device_name">保存</button>
            </form>
            <span v-else>{{ status.device_name }}</span>
          </dd>
          <dt>运行模式</dt>
          <dd>
            <div class="admin-segmented" role="group" aria-label="运行模式">
              <button type="button" :aria-pressed="status.mode === 'lite'" :disabled="!canOperate || switchingMode" @click="setMode('lite')">轻量模式</button>
              <button type="button" :aria-pressed="status.mode === 'full'" :disabled="!canOperate || switchingMode" @click="setMode('full')">完整模式</button>
            </div>
            <span class="cell-sub">轻量模式只显示实时数据；完整模式会额外记录历史数据，用于“历史分析”页面。</span>
          </dd>
          <dt>服务器时间</dt><dd>{{ formatDateTime(status.server_time) }}</dd>
        </dl>
      </section>

      <section class="drawer-section">
        <h3>历史数据</h3>
        <dl class="kv">
          <dt>记录状态</dt><dd>{{ status.recording ? '正在记录' : '未记录（轻量模式）' }}</dd>
          <dt>保留时间</dt><dd>原始数据 {{ status.raw_retention_hours }} 小时，按分钟汇总的数据 {{ status.retention_days }} 天</dd>
          <template v-if="status.metrics_db?.exists">
            <dt>指标数量</dt><dd>{{ status.metrics_db.series }}</dd>
            <dt>样本数量</dt><dd>{{ status.metrics_db.raw_samples }} 条原始，{{ status.metrics_db.minute_samples }} 条汇总</dd>
            <dt>占用空间</dt><dd>{{ formatBytes(status.metrics_db.size_bytes) }}</dd>
          </template>
        </dl>
        <p class="admin-hint drawer-section">保留时间由环境变量 QNAP_HISTORY_RETENTION_DAYS 和 QNAP_RAW_RETENTION_HOURS 控制，修改后重新创建容器生效。</p>
      </section>
    </template>

    <section class="drawer-section">
      <h3>硬件数据采集 <button v-if="canOperate" type="button" class="admin-button small" :disabled="diagLoading" @click="loadDiagnostics">{{ diagLoading ? '正在检测' : '重新检测' }}</button></h3>
      <p v-if="!canOperate" class="admin-hint">只有运维和管理员可以查看采集诊断。</p>
      <p v-else-if="diagError" class="admin-error">{{ diagError }}</p>
      <p v-else-if="!diag" class="admin-empty">正在检测…</p>
      <template v-else>
        <ul class="remote-list">
          <li>
            <div class="grow">
              <strong>SNMP</strong> <span class="tone-label" :data-tone="snmpTone">{{ diag.snmp.ok ? '正常' : diag.snmp.code === 'not_configured' ? '未配置' : '无响应' }}</span>
              <span class="cell-sub">{{ SNMP_HELP[diag.snmp.code] || `检测结果：${diag.snmp.code}` }}</span>
              <span v-if="diag.snmp.host" class="cell-sub mono">{{ diag.snmp.host }}:161{{ diag.snmp.system ? `，${diag.snmp.system}` : '' }}</span>
            </div>
          </li>
          <li v-for="mount in diag.mounts" :key="mount.key">
            <div class="grow">
              <strong>{{ MOUNT_NAMES[mount.key]?.[1] || mount.key }}</strong> <span class="tone-label" :data-tone="mount.ok ? 'ok' : 'warn'">{{ mount.ok ? '已挂载' : '未挂载' }}</span>
              <span class="cell-sub mono">{{ mount.path }}</span>
            </div>
          </li>
          <li>
            <div class="grow">
              <strong>特权模式</strong> <span class="tone-label" :data-tone="diag.privileged ? 'ok' : 'warn'">{{ diag.privileged ? '已开启' : '未开启' }}</span>
              <span class="cell-sub">{{ diag.privileged ? '可以读取显卡和硬件接口上的风扇数据。' : '未开启时读不到显卡数据和硬件接口上的风扇读数，其他数据不受影响。' }}</span>
            </div>
          </li>
          <li>
            <div class="grow">
              <strong>Docker 连接</strong> <span class="tone-label" :data-tone="diag.docker_socket.ok ? 'ok' : 'warn'">{{ diag.docker_socket.ok ? '已挂载' : '未挂载' }}</span>
              <span class="cell-sub mono">{{ diag.docker_socket.path }}</span>
            </div>
          </li>
        </ul>
        <p class="admin-hint drawer-section">诊断只读取信息，不会修改 QTS 的任何设置。检测于 {{ formatDateTime(diag.checked_at) }}。</p>
      </template>
    </section>
    <section class="drawer-section">
      <h2>备份与恢复</h2>
      <p class="admin-hint">生成加密备份、上传备份并恢复，都在 <RouterLink to="/admin/security">安全中心 → 备份与恢复</RouterLink>。面板的运行记录在 <RouterLink to="/admin/logs">运行日志</RouterLink>。</p>
    </section>
  </div>
</template>

<style scoped>
.inline-form { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.inline-form .admin-input { width: min(100%, 260px); }
</style>
