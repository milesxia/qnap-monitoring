<script setup>
import { computed, onMounted, ref } from 'vue'
import { apiGet } from '../../lib/api.js'
import { formatDateTime } from '../../lib/format.js'
import { useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import '../workbench.css'

const PROJECT_STATES = { ok: ['ok', '可读写'], read_only: ['warn', '只读'], not_mounted: ['error', '未挂载'] }
const TYPES = { bind: '目录', volume: '数据卷', socket: 'Docker 接口', tmpfs: '内存' }

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const data = ref(null)
const error = ref('')
const loading = ref(false)
const problems = computed(() => (data.value?.projects || []).filter((item) => item.status !== 'ok'))
const fixLines = computed(() => [...new Set(problems.value.map((item) => item.fix).filter(Boolean))])

async function load() {
  loading.value = true
  try {
    data.value = await apiGet('/api/system/mounts')
    error.value = ''
  } catch (failure) {
    error.value = failure.message
  } finally {
    loading.value = false
  }
}

async function copyFixes() {
  try {
    await navigator.clipboard.writeText(fixLines.value.map((line) => `      ${line}`).join('\n'))
    notify('已复制，粘贴到面板 docker-compose.yml 的 volumes 下面', 'ok')
  } catch {
    notify('浏览器不允许复制，请手动选中复制', 'error')
  }
}

onMounted(() => { if (isAdmin.value) load() })
</script>

<template>
  <div class="module-page">
    <section class="wb-head">
      <span class="wb-node">挂载检查</span>
      <span v-if="data" class="cell-sub">检查于 {{ formatDateTime(data.checked_at) }}</span>
      <span class="grow"></span>
      <button v-if="isAdmin" type="button" class="admin-button" :disabled="loading" @click="load">{{ loading ? '正在检查' : '重新检查' }}</button>
    </section>
    <p v-if="!isAdmin" class="admin-hint">只有管理员可以查看挂载信息。</p>
    <template v-else>
      <p v-if="error" class="admin-error">{{ error }}</p>
      <template v-if="data">
        <div class="wb-stats">
          <div class="wb-stat"><span>面板挂载</span><strong>{{ data.summary.mounts }}</strong></div>
          <div class="wb-stat"><span>可以访问</span><strong>{{ data.summary.accessible }}</strong></div>
          <div class="wb-stat"><span>Compose 项目</span><strong>{{ data.summary.projects }}</strong></div>
          <div class="wb-stat"><span>需要处理</span><strong>{{ data.summary.problems }}</strong></div>
        </div>

        <section class="drawer-section">
          <h2>Compose 项目</h2>
          <p class="admin-hint">面板要编辑和重建一个项目，必须能在和宿主机相同的路径下读写它的文件。下面检查的是 Docker 记录的每个项目的 Compose 文件。</p>
          <div v-if="fixLines.length" class="wb-fix">
            <p>在面板的 docker-compose.yml 的 <span class="mono">volumes:</span> 下加上这几行，然后重新部署面板：</p>
            <div v-for="line in fixLines" :key="line" class="wb-hint-line">{{ line }}</div>
            <button type="button" class="admin-button small" @click="copyFixes">复制</button>
          </div>
          <div class="admin-table-wrap">
            <table class="admin-table">
              <thead><tr><th>项目</th><th>状态</th><th class="hide-narrow">Compose 文件</th><th class="hide-narrow">所在挂载</th></tr></thead>
              <tbody>
                <tr v-for="item in data.projects" :key="item.project_name + item.directory">
                  <td><strong>{{ item.project_name }}</strong><span class="cell-sub mono">{{ item.directory }}</span></td>
                  <td><span class="tone-label" :data-tone="PROJECT_STATES[item.status][0]">{{ PROJECT_STATES[item.status][1] }}</span><span v-if="item.fix" class="cell-sub mono">{{ item.fix }}</span></td>
                  <td class="hide-narrow mono">
                    <span v-for="entry in item.files" :key="entry.path" class="cell-sub">{{ entry.readable ? '✓' : '✗' }} {{ entry.path }}</span>
                  </td>
                  <td class="hide-narrow mono">{{ item.mount ? `${item.mount.source} → ${item.mount.destination}${item.mount.read_write ? '' : '（只读）'}` : '—' }}</td>
                </tr>
                <tr v-if="!data.projects.length"><td colspan="4" class="admin-empty">没有找到 Compose 项目。</td></tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="drawer-section">
          <h2>面板的挂载</h2>
          <p v-if="!data.panel_container_found" class="admin-hint">没有找到面板自己的容器，可能 Docker 集成未启用，或者容器名不是 qnap-monitoring（可以用 QNAP_MANAGEMENT_CONTAINER_NAME 指定）。</p>
          <div v-else class="admin-table-wrap">
            <table class="admin-table">
              <thead><tr><th>宿主机</th><th>容器内</th><th>类型</th><th>权限</th></tr></thead>
              <tbody>
                <tr v-for="item in data.mounts" :key="item.destination">
                  <td class="mono">{{ item.source || '—' }}</td>
                  <td class="mono">{{ item.destination }}<span v-if="!item.accessible" class="cell-sub">无法访问</span></td>
                  <td>{{ TYPES[item.type] || item.type }}</td>
                  <td><span class="tone-label" :data-tone="item.read_write ? 'ok' : 'muted'">{{ item.read_write ? '读写' : '只读' }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </template>
  </div>
</template>
