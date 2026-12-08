<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ApiError, apiGet } from '../../lib/api.js'
import { formatBytes, formatDateTime } from '../../lib/format.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import StepUpDialog from '../components/StepUpDialog.vue'

const IMAGE = 'milesxia/qnap-monitoring'
const DATA_DIR = '/share/Container/qnap-monitoring'

const ACCOUNT_ACTIONS = {
  login: '登录', login_failed: '登录失败', logout: '退出登录',
  change_password: '修改密码', change_password_failed: '修改密码时输错原密码',
  step_up: '再次验证密码', step_up_failed: '再次验证密码失败',
  revoke_session: '退出一台设备', revoke_other_sessions: '退出其他所有设备', revoke_user_sessions: '管理员强制下线',
  create_user: '新建用户', update_user: '修改用户', delete_user: '删除用户', reset_password: '重置密码',
  display_link_create: '新建展示链接', display_link_revoke: '吊销展示链接', display_claim: '展示屏启用',
  display_claim_failed: '展示链接无效', display_claim_rejected: '外网尝试使用展示链接',
  backup_download: '下载备份', change_mode: '切换运行模式', update_settings: '修改系统设置', docker_task_cancel: '取消 Docker 任务',
}
const FILE_NAMES = {
  'app.db': '账号、设置与导航', 'integrations.db': '集成中心', 'security-center.db': '安全中心与审计',
  'metrics.db': '历史监控数据', 'notifications.key': '通知渠道密钥', 'integrations.key': '集成凭据密钥',
  'navigation.key': '导航凭据密钥', 'security-center.key': '安全中心密钥',
}

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const tab = ref('account')
const account = reactive({ items: [], next: null, failuresOnly: false, loaded: false, error: '' })
const requests = reactive({ items: [], next: null, loaded: false, error: '', integrity: null })
const backup = reactive({ inventory: null, error: '', password: '', repeat: '', includeMetrics: false, busy: false, result: null, stepUp: false })
const version = ref('')

const passwordProblem = computed(() => {
  if (!backup.password) return ''
  if (backup.password.length < 12) return '备份密码至少 12 个字符。'
  if (backup.repeat && backup.repeat !== backup.password) return '两次输入的密码不一致。'
  return ''
})
const imageRef = computed(() => `${IMAGE}:${version.value || '版本号'}`)
const archiveName = computed(() => backup.result?.filename || '备份文件名.qnbk')
const restoreCommands = computed(() => [
  ['在 Container Station 中停止面板容器，或在 NAS 的 SSH 中运行：', 'docker stop qnap-monitoring'],
  [`把备份文件复制到面板的数据目录 ${DATA_DIR}，然后查看备份内容并核对校验值（会提示输入备份密码）：`,
    `docker run --rm -it --entrypoint python3 -v ${DATA_DIR}:/data ${imageRef.value} -m app.services.security_center.backup_cli inspect /data/${archiveName.value}`],
  ['确认无误后恢复。校验值必须与下载时显示的一致：',
    `docker run --rm -it --entrypoint python3 -v ${DATA_DIR}:/data ${imageRef.value} -m app.services.security_center.backup_cli restore /data/${archiveName.value} --confirm-sha256 ${backup.result?.sha256 || '备份的SHA256校验值'} --confirm-offline-restore`],
  ['恢复完成后重新启动面板：', 'docker start qnap-monitoring'],
])

function describeAccount(item) {
  const detail = item.detail && typeof item.detail === 'object' ? item.detail : {}
  const parts = []
  if (detail.username && detail.username !== item.username) parts.push(`用户名 ${detail.username}`)
  if (detail.target) parts.push(`对象 ${detail.target}`)
  if (detail.name) parts.push(detail.name)
  if (detail.address) parts.push(`来源 ${detail.address}`)
  if (detail.locked_seconds) parts.push(`已锁定 ${Math.ceil(detail.locked_seconds / 60)} 分钟`)
  if (detail.revoked !== undefined) parts.push(`${detail.revoked} 个登录`)
  if (detail.from && detail.to) parts.push(`${detail.from} → ${detail.to}`)
  if (!parts.length && typeof item.detail === 'string') parts.push(item.detail)
  return parts.join('，')
}

async function loadAccount(more = false) {
  try {
    const query = new URLSearchParams({ limit: '100' })
    if (account.failuresOnly) query.set('failures', 'true')
    if (more && account.next) query.set('before', String(account.next))
    const data = await apiGet(`/api/security/account-events?${query}`)
    account.items = more ? [...account.items, ...(data.events || [])] : data.events || []
    account.next = data.next_before
    account.error = ''
  } catch (failure) {
    account.error = failure.message
  } finally {
    account.loaded = true
  }
}

async function loadRequests(more = false) {
  try {
    const query = new URLSearchParams({ limit: '100' })
    if (more && requests.next) query.set('before', String(requests.next))
    const data = await apiGet(`/api/security/audit?${query}`)
    requests.items = more ? [...requests.items, ...(data.events || [])] : data.events || []
    requests.next = data.next_before
    requests.error = ''
  } catch (failure) {
    requests.error = failure.message
  } finally {
    requests.loaded = true
  }
}

async function checkIntegrity() {
  try {
    requests.integrity = await apiGet('/api/security/audit/integrity')
  } catch (failure) {
    notify(`校验失败：${failure.message}`, 'error')
  }
}

async function loadBackup() {
  try {
    backup.inventory = await apiGet('/api/security/backups/inventory')
    backup.error = ''
  } catch (failure) {
    backup.error = failure.message
  }
  try {
    version.value = (await apiGet('/api/system/status'))?.version || ''
  } catch {
    version.value = ''
  }
}

function showTab(key) {
  tab.value = key
  if (key === 'account' && !account.loaded) loadAccount()
  if (key === 'requests' && !requests.loaded) loadRequests()
  if (key === 'backup' && !backup.inventory) loadBackup()
}

async function createBackup() {
  backup.busy = true
  try {
    const response = await fetch('/api/security/backups/download', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/octet-stream' },
      body: JSON.stringify({ password: backup.password, include_metrics: backup.includeMetrics }),
    })
    if (!response.ok) {
      let detail = null
      try { detail = (await response.json())?.detail } catch { detail = null }
      throw new ApiError(detail?.message || `请求失败（HTTP ${response.status}）`, response.status, detail?.code, detail)
    }
    const blob = await response.blob()
    const filename = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') || '')?.[1] || 'qnap-monitoring.qnbk'
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 2000)
    backup.result = { filename, sha256: response.headers.get('X-Archive-SHA256') || '', size: blob.size }
    backup.password = ''
    backup.repeat = ''
    notify('备份已生成并开始下载', 'ok')
  } catch (failure) {
    if (failure.code === 'step_up_required') {
      backup.stepUp = true
      return
    }
    const known = { backup_busy: '另一个备份正在生成，请稍后再试。', restore_recovery_required: '有一次中断的恢复需要先处理，暂时不能备份。' }
    notify(`生成备份失败：${known[failure.code] || failure.message}`, 'error')
  } finally {
    backup.busy = false
  }
}

function stepUpDone() {
  backup.stepUp = false
  createBackup()
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    notify('已复制到剪贴板', 'ok')
  } catch {
    notify('无法自动复制，请手动选中复制。', 'warn')
  }
}

onMounted(() => {
  if (isAdmin.value) loadAccount()
})
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <p class="page-lead">安全中心</p>
      <button v-if="isAdmin" type="button" class="admin-button" @click="tab === 'account' ? loadAccount() : tab === 'requests' ? loadRequests() : loadBackup()">刷新</button>
    </section>
    <p v-if="!isAdmin" class="admin-hint">只有管理员可以查看审计记录和管理备份。</p>

    <template v-else>
      <div class="admin-toolbar">
        <div class="admin-segmented" role="tablist" aria-label="安全中心">
          <button type="button" role="tab" :aria-selected="tab === 'account'" @click="showTab('account')">登录与账号</button>
          <button type="button" role="tab" :aria-selected="tab === 'requests'" @click="showTab('requests')">操作审计</button>
          <button type="button" role="tab" :aria-selected="tab === 'backup'" @click="showTab('backup')">备份与恢复</button>
        </div>
        <label v-if="tab === 'account'" class="form-check"><input v-model="account.failuresOnly" type="checkbox" @change="loadAccount()" /> 只看失败和被拒绝的尝试</label>
      </div>

      <template v-if="tab === 'account'">
        <p class="admin-hint">登录、修改密码、强制下线、展示链接等账号事件。外网访问时，请留意来源陌生的“登录失败”。</p>
        <p v-if="account.error" class="admin-error">{{ account.error }}</p>
        <div class="admin-table-wrap">
          <table class="admin-table">
            <thead><tr><th>时间</th><th>账号</th><th>事件</th><th class="hide-narrow">详情</th></tr></thead>
            <tbody>
              <tr v-for="item in account.items" :key="item.id">
                <td>{{ formatDateTime(item.created_at) }}</td>
                <td>{{ item.username || '—' }}</td>
                <td><span class="tone-label" :data-tone="/_(failed|rejected)$/.test(item.action) ? 'warn' : 'ok'">{{ ACCOUNT_ACTIONS[item.action] || item.action }}</span></td>
                <td class="hide-narrow">{{ describeAccount(item) }}</td>
              </tr>
              <tr v-if="account.loaded && !account.items.length && !account.error"><td colspan="4" class="admin-empty">没有记录。</td></tr>
            </tbody>
          </table>
        </div>
        <div v-if="account.next" class="admin-actions drawer-section"><button type="button" class="admin-button" @click="loadAccount(true)">加载更早的记录</button></div>
      </template>

      <template v-else-if="tab === 'requests'">
        <div class="admin-actions drawer-section">
          <button type="button" class="admin-button" @click="checkIntegrity">校验审计链</button>
          <a class="admin-button" href="/api/security/audit/export" download>导出全部审计记录</a>
          <span v-if="requests.integrity" class="tone-label" :data-tone="requests.integrity.valid ? 'ok' : 'error'">
            {{ requests.integrity.valid ? `审计链完整，已校验 ${requests.integrity.checked} 条` : `审计链在第 ${requests.integrity.broken_sequence} 条处断开，记录可能被篡改` }}
          </span>
        </div>
        <p class="admin-hint">面板上所有修改类操作都会记录在这里。每条记录都包含上一条的哈希，任何删改都会让校验失败。</p>
        <p v-if="requests.error" class="admin-error">{{ requests.error }}</p>
        <div class="admin-table-wrap">
          <table class="admin-table">
            <thead><tr><th>时间</th><th>操作人</th><th>操作</th><th class="hide-narrow">对象</th><th>结果</th></tr></thead>
            <tbody>
              <tr v-for="item in requests.items" :key="item.sequence">
                <td>{{ formatDateTime(item.created_at) }}</td>
                <td>{{ item.actor }}<span class="cell-sub">{{ item.role }}</span></td>
                <td class="mono">{{ item.action }}</td>
                <td class="hide-narrow mono">{{ item.target }}</td>
                <td><span class="tone-label" :data-tone="item.result === 'success' ? 'ok' : 'warn'">{{ item.result === 'success' ? '成功' : item.result === 'failed' ? '失败' : item.result }}</span></td>
              </tr>
              <tr v-if="requests.loaded && !requests.items.length && !requests.error"><td colspan="5" class="admin-empty">没有记录。</td></tr>
            </tbody>
          </table>
        </div>
        <div v-if="requests.next" class="admin-actions drawer-section"><button type="button" class="admin-button" @click="loadRequests(true)">加载更早的记录</button></div>
      </template>

      <template v-else>
        <p v-if="backup.error" class="admin-error">{{ backup.error }}</p>
        <section class="drawer-section">
          <h3>生成备份</h3>
          <p class="admin-hint">备份包含所有账号、设置、导航卡片、通知渠道、远程节点和它们的加密密钥，用你设置的备份密码加密。面板运行时就可以生成，不影响使用。请妥善保管备份密码，忘记后无法恢复。</p>
          <form class="form-grid" @submit.prevent="createBackup">
            <label class="form-field">备份密码<input v-model="backup.password" class="admin-input" type="password" minlength="12" required autocomplete="new-password" /></label>
            <label class="form-field">再次输入<input v-model="backup.repeat" class="admin-input" type="password" required autocomplete="new-password" /></label>
            <label class="form-check wide"><input v-model="backup.includeMetrics" type="checkbox" /> 同时包含历史监控数据（文件会大很多）</label>
            <p v-if="passwordProblem" class="admin-error wide">{{ passwordProblem }}</p>
            <div class="admin-actions wide">
              <button type="submit" class="admin-button primary" :disabled="backup.busy || !backup.password || backup.password !== backup.repeat || Boolean(passwordProblem)">{{ backup.busy ? '正在生成' : '生成并下载备份' }}</button>
            </div>
          </form>
          <dl v-if="backup.result" class="kv drawer-section">
            <dt>文件</dt><dd class="mono">{{ backup.result.filename }}，{{ formatBytes(backup.result.size) }}</dd>
            <dt>SHA256</dt><dd class="mono">{{ backup.result.sha256 }} <button type="button" class="admin-button small" @click="copyText(backup.result.sha256)">复制</button></dd>
          </dl>
          <p v-if="backup.result" class="admin-hint">请把校验值和备份文件一起保存，恢复时需要用它确认文件没有被替换或损坏。</p>
        </section>

        <section class="drawer-section">
          <h3>恢复备份</h3>
          <p class="admin-hint">恢复会整体替换面板的数据，必须先停止面板，再用一个临时容器执行。整个过程有事务日志，中途失败可以回滚。下面的命令假设数据目录是 {{ DATA_DIR }}、容器名是 qnap-monitoring；如果你改过，请相应替换。</p>
          <ol class="restore-steps">
            <li v-for="([text, command], index) in restoreCommands" :key="index">
              <span>{{ text }}</span>
              <pre class="log-view command">{{ command }}</pre>
              <button type="button" class="admin-button small" @click="copyText(command)">复制命令</button>
            </li>
          </ol>
        </section>

        <section v-if="backup.inventory" class="drawer-section">
          <h3>当前数据文件</h3>
          <ul class="remote-list">
            <li v-for="item in backup.inventory.files" :key="item.path">
              <div class="grow">
                <strong>{{ FILE_NAMES[item.path] || item.path }}</strong>
                <span class="cell-sub mono">{{ item.path }}，{{ item.present ? formatBytes(item.size) : '不存在' }}{{ item.default_scope ? '' : '，默认不备份' }}</span>
              </div>
            </li>
          </ul>
          <p v-if="backup.inventory.restore_journal" class="admin-error drawer-section">检测到一次未完成的恢复（状态：{{ backup.inventory.restore_journal.state }}）。请先用 backup_cli 的 recover 命令处理。</p>
        </section>
      </template>
    </template>

    <StepUpDialog :open="backup.stepUp" reason="备份文件包含全部账号和密钥，下载前需要确认是你本人。验证通过后 10 分钟内不用再次输入。" @close="backup.stepUp = false" @done="stepUpDone" />
  </div>
</template>

<style scoped>
.restore-steps { margin: 0; padding-left: 20px; display: grid; gap: 14px; line-height: 1.6; }
.restore-steps pre { margin: 6px 0; }
</style>
