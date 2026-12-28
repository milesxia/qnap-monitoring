<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { uiLocale } from '../i18n/index.js'
import { RouterLink } from 'vue-router'
import { apiGet } from '../lib/api.js'
import { useSession } from '../lib/session.js'
import { AUTOMATION_STATES, automationError } from '../lib/auditNames.js'
import { PATHS } from '../shell/nav.js'
import { OVERVIEW_GROUPS, moduleByKey } from './modules.js'

const REFRESH_MS = 30000

// Read-only endpoints behind each ledger row.
const SOURCES = {
  docker: ['/api/docker/status', '/api/docker/containers'],
  compose: ['/api/compose/projects'],
  nodes: ['/api/nodes'],
  integrations: ['/api/integrations/summary'],
  navigation: ['/api/navigation/cards'],
  schedules: ['/api/automation/update-manager/health', '/api/automation/schedules'],
  notifications: ['/api/notifications/channels'],
  security: ['/api/security/capabilities', '/api/security/audit/integrity'],
  users: ['/api/users'],
  system: ['/api/system/status'],
}

const COMPOSE_WARNINGS = {
  share_mount_unavailable: '没有挂载 /share，无法扫描 Compose 项目目录。',
}

const rows = ref({})
const loading = ref(false)
const loadedAt = ref(null)
let timer = null

async function settle(path) {
  try {
    return { ok: true, data: await apiGet(path) }
  } catch (failure) {
    return { ok: false, status: failure.status || 0, message: failure.message }
  }
}

function unavailable(result) {
  if (result.status === 403) return { tone: 'muted', label: '无权限', facts: [], note: '当前账号无权查看这个模块。' }
  return { tone: 'error', label: '读取失败', facts: [], note: result.message || '服务器没有返回结果。' }
}

function clock(value) {
  if (!value) return '—'
  const date = typeof value === 'number' ? new Date(value) : new Date(String(value))
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleTimeString(uiLocale(), { hour12: false })
}

const builders = {
  docker([status, containers]) {
    if (!status.ok) return unavailable(status)
    const engine = status.data?.engine || {}
    if (!engine.enabled) {
      return { tone: 'muted', label: '未启用', facts: [], note: '设置 QNAP_DOCKER_ENABLED=true 并挂载 Docker socket 后即可启用。' }
    }
    const facts = [
      ['引擎版本', engine.engine_version || '—'],
      ['访问方式', engine.read_only_client ? '只读' : '读写'],
      ['写操作', engine.mutations_enabled ? '已开启' : '已关闭'],
      ['容器', containers.ok ? (containers.data?.count ?? 0) : '—'],
    ]
    if (engine.connected) return { tone: 'ok', label: '已连接', facts }
    return { tone: 'warn', label: '未连接', facts, note: `引擎状态：${engine.state || '未知'}` }
  },
  compose([result]) {
    if (!result.ok) return unavailable(result)
    const data = result.data || {}
    if (data.configured === false) return { tone: 'muted', label: '未配置', facts: [], note: '还没有配置 Compose 项目的扫描目录。' }
    const projects = data.projects || []
    const facts = [['项目', projects.length], ['扫描目录', (data.roots || []).length], ['最近扫描', clock(data.scan?.scanned_at)]]
    const warning = (data.warnings || [])[0]
    if (warning) return { tone: 'warn', label: '需要注意', facts, note: COMPOSE_WARNINGS[warning.code] || `扫描警告：${warning.code}` }
    return projects.length ? { tone: 'ok', label: '正常', facts } : { tone: 'muted', label: '暂无项目', facts }
  },
  nodes([result]) {
    if (!result.ok) return unavailable(result)
    const items = result.data?.items || []
    if (!items.length) return { tone: 'muted', label: '未添加', facts: [], note: '还没有接入远程主机，可以通过 SSH 或 Agent 接入。' }
    const online = items.filter((node) => node.status === 'online').length
    const facts = [['节点', items.length], ['在线', online], ['未在线', items.length - online]]
    return online < items.length ? { tone: 'warn', label: '部分离线', facts } : { tone: 'ok', label: '全部在线', facts }
  },
  integrations([result]) {
    if (!result.ok) return unavailable(result)
    const s = result.data || {}
    if (!s.total) return { tone: 'muted', label: '未添加', facts: [], note: '还没有添加服务实例。' }
    const facts = [['实例', s.total], ['在线', s.online ?? 0], ['离线', s.offline ?? 0], ['未知', s.unknown ?? 0]]
    return s.offline ? { tone: 'warn', label: '有实例离线', facts } : { tone: 'ok', label: '运行中', facts }
  },
  navigation([result]) {
    if (!result.ok) return unavailable(result)
    const cards = result.data?.cards || []
    if (!cards.length) return { tone: 'muted', label: '暂无卡片', facts: [], note: '可以从 Docker 容器直接生成导航卡片。' }
    return { tone: 'ok', label: '已配置', facts: [['卡片', cards.length]] }
  },
  schedules([health, schedules]) {
    if (!health.ok) return unavailable(health)
    const h = health.data || {}
    const facts = [
      ['更新管理', AUTOMATION_STATES[h.state] || '—'],
      ['自动更新', h.automatic_updates_default ? '默认开启' : '默认关闭'],
      ['定时任务', schedules.ok ? (schedules.data?.schedules || []).length : '—'],
    ]
    if (h.last_error) return { tone: 'warn', label: '需要注意', facts, note: automationError(h.last_error) }
    return h.running ? { tone: 'ok', label: '运行中', facts } : { tone: 'warn', label: '未运行', facts }
  },
  notifications([result]) {
    if (!result.ok) return unavailable(result)
    const count = (result.data?.items || []).length
    if (!count) return { tone: 'muted', label: '未配置', facts: [], note: '添加通知渠道后，告警才能送达。' }
    return { tone: 'ok', label: '已配置', facts: [['渠道', count]] }
  },
  security([capabilities, integrity]) {
    if (!integrity.ok) return unavailable(integrity)
    const audit = integrity.data || {}
    const caps = capabilities.ok ? capabilities.data || {} : null
    const facts = [
      ['审计记录', audit.checked ?? 0],
      ['完整性', audit.valid ? '已通过' : '未通过'],
      ['配置导入', caps ? (caps.imports_ready ? '可用' : '不可用') : '—'],
    ]
    if (!audit.valid) return { tone: 'error', label: '审计链异常', facts, note: '审计记录的完整性校验没有通过。' }
    return { tone: 'ok', label: '审计链完整', facts }
  },
  users([result]) {
    if (!result.ok) return unavailable(result)
    const data = result.data
    const items = Array.isArray(data) ? data : (data?.users || data?.items || [])
    const pending = items.filter((item) => item.must_change_password).length
    const facts = [['账号', items.length], ['管理员', items.filter((item) => item.role === 'admin').length], ['已停用', items.filter((item) => item.enabled === false).length]]
    if (pending) return { tone: 'warn', label: '需要注意', facts, note: `${pending} 个账号仍在使用初始或临时密码。` }
    return { tone: 'ok', label: '正常', facts }
  },
  system([result]) {
    if (!result.ok) return unavailable(result)
    const s = result.data || {}
    const facts = [['版本', s.version || '—'], ['运行模式', s.mode === 'full' ? '完整模式' : '轻量模式'], ['历史数据', s.recording ? '正在记录' : '未记录']]
    return { tone: 'ok', label: '运行中', facts }
  },
}

async function load() {
  if (loading.value) return
  loading.value = true
  try {
    const entries = await Promise.all(Object.entries(SOURCES).map(async ([key, paths]) => {
      const results = await Promise.all(paths.map(settle))
      try {
        return [key, builders[key](results)]
      } catch (failure) {
        return [key, { tone: 'error', label: '解析失败', facts: [], note: failure.message }]
      }
    }))
    rows.value = Object.fromEntries(entries)
    loadedAt.value = Date.now()
  } finally {
    loading.value = false
  }
}

const headline = computed(() => {
  const values = Object.values(rows.value)
  if (!values.length) return '正在读取各模块的状态…'
  const count = (tone) => values.filter((row) => row.tone === tone).length
  const parts = [`${values.length} 个模块中 ${count('ok')} 个正常`]
  if (count('warn')) parts.push(`${count('warn')} 个需要注意`)
  if (count('error')) parts.push(`${count('error')} 个读取失败或异常`)
  if (count('muted')) parts.push(`${count('muted')} 个未配置或无权查看`)
  return `${parts.join('，')}。`
})

const { hasRole } = useSession()
const update = ref(null)

// Administrators see when Docker Hub has a newer image; failures stay silent.
async function checkForUpdate() {
  if (!hasRole('admin')) return
  try {
    update.value = await apiGet('/api/system/update-check')
  } catch {
    update.value = null
  }
}

onMounted(() => {
  checkForUpdate()
  load()
  timer = window.setInterval(() => {
    if (document.visibilityState === 'visible') load()
  }, REFRESH_MS)
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div class="overview">
    <div v-if="update?.update_available" class="update-notice" role="status">
      <strong>有新版本 {{ update.latest }}</strong>
      <span>当前是 {{ update.current }}。在 Container Station 里把镜像版本改为 {{ update.latest }} 后重新创建容器即可升级，数据目录会保留；升级前建议先在安全中心下载一份加密备份。</span>
      <a :href="update.tags_url" target="_blank" rel="noopener noreferrer">查看版本列表</a>
    </div>
    <div class="overview-headline">
      <p aria-live="polite">{{ headline }}</p>
      <div class="overview-meta">
        <span v-if="loadedAt">更新于 {{ clock(loadedAt) }}</span>
        <button type="button" class="admin-button" :disabled="loading" @click="load">{{ loading ? '正在刷新' : '刷新' }}</button>
      </div>
    </div>
    <section v-for="group in OVERVIEW_GROUPS" :key="group.title" class="ledger-group">
      <h2>{{ group.title }}</h2>
      <ul class="ledger">
        <li v-for="key in group.items" :key="key" class="ledger-row" :data-tone="rows[key]?.tone || 'pending'">
          <span class="ledger-state"><i class="dot" aria-hidden="true"></i>{{ rows[key]?.label || '读取中' }}</span>
          <RouterLink class="ledger-name" :to="PATHS[key]">{{ moduleByKey[key].title }}</RouterLink>
          <dl v-if="rows[key]?.facts?.length" class="ledger-facts">
            <div v-for="[name, value] in rows[key].facts" :key="name"><dt>{{ name }}</dt><dd>{{ value }}</dd></div>
          </dl>
          <p v-if="rows[key]?.note" class="ledger-note">{{ rows[key].note }}</p>
        </li>
      </ul>
    </section>
  </div>
</template>

<style>
.update-notice { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 12px; margin-bottom: 16px; padding: 12px 16px; border-left: 3px solid var(--skin-accent); border-radius: 0 10px 10px 0; background: color-mix(in srgb, var(--skin-accent) 12%, transparent); font-size: 14px; line-height: 1.6; }
.update-notice span { flex: 1 1 320px; color: var(--skin-muted); }
.update-notice a { color: var(--skin-accent); }
</style>
