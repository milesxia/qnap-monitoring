<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { apiGet, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { usePref } from '../../lib/prefs.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import '../workbench.css'

const LEVELS = [['', '全部级别'], ['INFO', '信息及以上'], ['WARNING', '警告及以上'], ['ERROR', '只看错误']]
const SOURCES = { docker: '容器', compose: 'Compose', automation: '自动化', notification: '通知', security: '安全', integration: '集成', nodes: '远程节点', web: '网页服务', system: '系统' }
const TONES = { DEBUG: 'muted', INFO: 'ok', WARNING: 'warn', ERROR: 'error', CRITICAL: 'error' }
const REFRESH_MS = 5000

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const filters = reactive({ level: '', source: '', q: '' })
const follow = usePref('qm.admin.logs.follow', true)
const items = ref([])
const sources = ref(Object.keys(SOURCES))
const error = ref('')
const loading = ref(false)
const view = ref(null)
let timer = null
let searchTimer = null

function query(sinceId = 0) {
  const params = new URLSearchParams({ limit: '1000' })
  if (filters.level) params.set('level', filters.level)
  if (filters.source) params.set('source', filters.source)
  if (filters.q.trim()) params.set('q', filters.q.trim())
  if (sinceId) params.set('since_id', String(sinceId))
  return `/api/system/logs?${params}`
}

async function load(incremental = false) {
  if (!isAdmin.value) return
  loading.value = !incremental
  try {
    const last = incremental && items.value.length ? items.value[items.value.length - 1].id : 0
    const result = await apiGet(query(last))
    items.value = incremental ? [...items.value, ...result.items].slice(-3000) : result.items
    sources.value = result.sources || sources.value
    error.value = ''
    if (follow.value && result.items.length) {
      await nextTick()
      if (view.value) view.value.scrollTop = view.value.scrollHeight
    }
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}

function clock(seconds) {
  const date = new Date(seconds * 1000)
  const pad = (value) => String(value).padStart(2, '0')
  return `${date.getMonth() + 1}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

async function clearLog() {
  if (!(await confirmAction({ title: '清空运行日志？', message: '会删除面板保存的全部运行日志，审计记录不受影响。', confirmLabel: '清空', danger: true }))) return
  try {
    await apiRequest('/api/system/logs', { method: 'DELETE' })
    items.value = []
    notify('已清空运行日志', 'ok')
  } catch (failure) {
    notify(`清空失败：${failure.message}`, 'error')
  }
}

watch(() => [filters.level, filters.source], () => load())
watch(() => filters.q, () => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => load(), 300)
})

onMounted(() => {
  load()
  timer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && follow.value) load(true)
  }, REFRESH_MS)
})

onBeforeUnmount(() => {
  window.clearInterval(timer)
  window.clearTimeout(searchTimer)
})
</script>

<template>
  <div class="module-page">
    <section class="wb-head">
      <span class="wb-node">运行日志</span>
      <span class="cell-sub">面板自己的运行记录：容器和 Compose 任务、自动化、通知、远程节点和错误。重启后仍保留，最多约 4 MB。</span>
    </section>
    <p v-if="!isAdmin" class="admin-hint">只有管理员可以查看运行日志。</p>
    <template v-else>
      <div class="wb-toolbar">
        <input v-model="filters.q" class="admin-input" type="search" placeholder="搜索日志内容" aria-label="搜索日志" />
        <select v-model="filters.level" class="admin-select" aria-label="级别">
          <option v-for="[value, label] in LEVELS" :key="value" :value="value">{{ label }}</option>
        </select>
        <select v-model="filters.source" class="admin-select" aria-label="来源">
          <option value="">全部来源</option>
          <option v-for="key in sources" :key="key" :value="key">{{ SOURCES[key] || key }}</option>
        </select>
        <label class="form-check"><input v-model="follow" type="checkbox" /> 自动刷新</label>
        <button type="button" class="admin-button small" :disabled="loading" @click="load()">刷新</button>
        <a class="admin-button small" href="/api/system/logs/export" download>导出</a>
        <button type="button" class="admin-button small danger" @click="clearLog">清空</button>
      </div>
      <p v-if="error" class="admin-error">{{ error }}</p>
      <div ref="view" class="log-table" role="log" aria-live="off">
        <div v-for="item in items" :key="item.id" class="log-row" :data-level="item.level">
          <span class="mono log-time">{{ clock(item.time) }}</span>
          <span class="tone-label" :data-tone="TONES[item.level] || 'muted'">{{ item.level }}</span>
          <span class="log-source">{{ SOURCES[item.source] || item.source }}</span>
          <span class="log-message mono">{{ item.message }}</span>
        </div>
        <p v-if="!items.length && !loading" class="admin-empty">没有符合条件的日志。</p>
      </div>
    </template>
  </div>
</template>

<style scoped>
.log-table { max-height: calc(100vh - 260px); min-height: 280px; overflow: auto; margin-top: 12px; border: 1px solid var(--skin-border); border-radius: min(var(--control-radius), 10px); background: color-mix(in srgb, var(--skin-surface-strong) 70%, transparent); }
.log-row { display: grid; grid-template-columns: 118px 76px 84px 1fr; gap: 10px; align-items: baseline; padding: 6px 12px; border-bottom: 1px solid color-mix(in srgb, var(--skin-border) 60%, transparent); font-size: 13px; }
.log-row[data-level="ERROR"], .log-row[data-level="CRITICAL"] { background: color-mix(in srgb, var(--bad) 12%, transparent); }
.log-row[data-level="WARNING"] { background: color-mix(in srgb, var(--warn) 10%, transparent); }
.log-time, .log-source { color: var(--skin-muted); white-space: nowrap; }
.log-message { white-space: pre-wrap; word-break: break-word; }
@media (max-width: 720px) {
  .log-row { grid-template-columns: 1fr auto; }
  .log-source { display: none; }
  .log-message { grid-column: 1 / -1; }
}
</style>
