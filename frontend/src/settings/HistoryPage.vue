<script setup>
// Whether history is kept and for how long, and where the live figures come from.
import { computed, onMounted, reactive, ref } from 'vue'
import { apiGet, apiRequest } from '../lib/api.js'
import { formatBytes, formatDateTime } from '../lib/format.js'
import { COLLECTORS, MOUNT_NAMES, SNMP_HELP } from '../lib/selfCheck.js'
import { notify } from '../lib/toast.js'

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
