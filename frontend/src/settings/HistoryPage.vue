<script setup>
// Whether history is kept and for how long, and where the live figures come from.
import { computed, onMounted, reactive, ref } from 'vue'
import { apiGet, apiRequest } from '../lib/api.js'
import { formatBytes, formatDateTime } from '../lib/format.js'
import { notify } from '../lib/toast.js'

// What each SNMP probe outcome means and what to do in QTS.
const SNMP_HELP = {
  ok: 'NAS 正常响应 SNMP 查询，温度、风扇和硬盘数据可以正常采集。',
  not_configured: '没有设置 NAS_IP。请在部署文件的环境变量中填写这台 NAS 的局域网 IP，然后重新创建容器。',
  timeout: 'NAS 没有响应 SNMP 查询。最常见的原因是 SNMP 没有开启，或者团体名不一致：在 QTS 的“控制台 → 网络和文件服务 → SNMP”中勾选“启用 SNMP 服务”，选择 SNMP V1/V2，并确认团体名（Community）与部署文件中的 SNMP_COMMUNITY 完全一致。',
  refused: 'NAS 拒绝了 SNMP 请求，SNMP 服务很可能没有开启。请在 QTS 的“控制台 → 网络和文件服务 → SNMP”中启用 SNMP 服务（V1/V2）。',
  dns_failed: 'NAS_IP 无法解析，请改填 NAS 的局域网 IP 地址。',
  network_error: '无法访问 NAS_IP 所指的地址，请确认 IP 是否正确、容器能否访问这台 NAS。',
  invalid_response: '收到了无法识别的响应，请确认 NAS_IP 指向的是这台 NAS，并且 SNMP 端口为 161。',
  snmp_error: 'NAS 返回了 SNMP 错误，请在 QTS 中检查 SNMP 设置，确认使用 V1/V2。',
}
const MOUNT_NAMES = { host_proc: 'CPU、内存与进程数据', host_sys: '硬件传感器与网卡数据', host_config: 'QTS 型号与配置信息', share: '共享文件夹与 Compose 项目扫描' }
const COLLECTORS = { qnap: 'QNAP SNMP', host: '宿主机', realtime: '实时资源', process: '进程', pcie: 'PCIe', fan: '风扇' }
const DAYS = [7, 14, 30, 60, 90, 180, 365]
const status = ref(null)
const summary = ref(null)
const diag = ref(null)
const state = reactive({ error: '', diagError: '', checking: false, busy: false })
const days = computed(() => [...new Set([...DAYS, status.value?.retention_days || 30])].sort((a, b) => a - b))
const snmpTone = computed(() => (diag.value?.snmp.ok ? 'ok' : diag.value?.snmp.code === 'not_configured' ? 'muted' : 'warn'))

async function load() {
  try {
    ;[status.value, summary.value] = await Promise.all([apiGet('/api/system/status'), apiGet('/api/dashboard/summary')])
    state.error = ''
  } catch (failure) {
    state.error = failure.message
  }
}
async function check() {
  state.checking = true
  try {
    diag.value = await apiGet('/api/system/diagnostics')
    state.diagError = ''
  } catch (failure) {
    state.diagError = failure.message
  } finally {
    state.checking = false
  }
}
async function save(changes, message) {
  state.busy = true
  try {
    Object.assign(status.value, await apiRequest('/api/system/history', { method: 'PUT', body: changes }))
    notify(message)
  } catch (failure) {
    notify(`保存失败：${failure.message}`, 'error')
  } finally {
    state.busy = false
  }
}
onMounted(() => { load(); check() })
</script>

<template>
  <div>
    <p v-if="state.error" class="error-box">{{ state.error }}</p>
    <section v-if="status" class="panel setting-rows">
      <label class="setting-row"><span><strong>保存历史数据</strong><small>打开后可以在“监控”里查看过去的曲线。关闭不会删除已有的数据。</small></span><input type="checkbox" class="switch" role="switch" :checked="status.recording" :disabled="state.busy" @change="save({ recording: $event.target.checked }, $event.target.checked ? '已开始保存历史数据' : '已停止保存历史数据')" /></label>
      <label class="setting-row"><span><strong>保留多久</strong><small>超过的数据会自动清理。</small></span><select :value="status.retention_days" :disabled="state.busy || !status.recording" @change="save({ retention_days: Number($event.target.value) }, '已保存保留时间')"><option v-for="day in days" :key="day" :value="day">{{ day }} 天</option></select></label>
      <div v-if="status.metrics_db?.exists" class="setting-row"><span><strong>已占用</strong><small>{{ status.metrics_db.series }} 项指标，{{ status.metrics_db.raw_samples + status.metrics_db.minute_samples }} 条记录</small></span><b class="num">{{ formatBytes(status.metrics_db.size_bytes) }}</b></div>
    </section>

    <section class="panel"><div class="panel-title"><h2>数据来源</h2><button type="button" class="ghost small" :disabled="state.checking" @click="load(); check()">{{ state.checking ? '正在检测' : '重新检测' }}</button></div>
      <ul v-if="summary?.collectors" class="source-grid"><li v-for="(item, name) in summary.collectors" :key="name"><span class="tone-label" :data-tone="item.ok ? 'ok' : 'error'">{{ COLLECTORS[name] || name }}</span><small :title="item.last_error_detail || ''">{{ item.ok ? `${item.sample_count} 项数据` : item.last_error || '等待第一次采集' }}</small></li></ul>
      <p v-if="state.diagError" class="error-box">{{ state.diagError }}</p>
      <ul v-if="diag" class="remote-list">
        <li><div class="grow"><strong>SNMP</strong> <span class="tone-label" :data-tone="snmpTone">{{ diag.snmp.ok ? '正常' : diag.snmp.code === 'not_configured' ? '未配置' : '无响应' }}</span><span class="cell-sub">{{ SNMP_HELP[diag.snmp.code] || `检测结果：${diag.snmp.code}` }}</span><span v-if="diag.snmp.host" class="cell-sub mono">{{ diag.snmp.host }}:161{{ diag.snmp.system ? `，${diag.snmp.system}` : '' }}</span></div></li>
        <li v-for="mount in diag.mounts" :key="mount.key"><div class="grow"><strong>{{ MOUNT_NAMES[mount.key] || mount.key }}</strong> <span class="tone-label" :data-tone="mount.ok ? 'ok' : 'warn'">{{ mount.ok ? '已挂载' : '未挂载' }}</span><span class="cell-sub mono">{{ mount.path }}</span></div></li>
        <li><div class="grow"><strong>特权模式</strong> <span class="tone-label" :data-tone="diag.privileged ? 'ok' : 'warn'">{{ diag.privileged ? '已开启' : '未开启' }}</span><span class="cell-sub">{{ diag.privileged ? '可以读取显卡和硬件接口上的风扇数据。' : '未开启时读不到显卡数据和硬件接口上的风扇读数，其他数据不受影响。' }}</span></div></li>
        <li><div class="grow"><strong>Docker 连接</strong> <span class="tone-label" :data-tone="diag.docker_socket.ok ? 'ok' : 'warn'">{{ diag.docker_socket.ok ? '已挂载' : '未挂载' }}</span><span class="cell-sub mono">{{ diag.docker_socket.path }}</span></div></li>
      </ul>
      <p v-if="diag" class="muted source-note">检测只读取信息，不会修改 QTS 的任何设置。检测于 {{ formatDateTime(diag.checked_at) }}。</p>
    </section>
  </div>
</template>

<style>
.source-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px 20px; margin: 0 0 14px; padding: 0; list-style: none; } .source-grid small { display: block; padding-left: 16px; color: var(--skin-muted); font-size: 13px; } .source-note { margin-top: 14px; font-size: 14px; }
</style>
