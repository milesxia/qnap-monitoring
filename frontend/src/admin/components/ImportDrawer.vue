<script setup>
import { computed, ref } from 'vue'
import { apiPost, apiRequest } from '../../lib/api.js'
import { formatBytes } from '../../lib/format.js'
import { notify } from '../../lib/toast.js'

const emit = defineEmits(['close', 'imported'])

const MAX_FILE = 20 * 1024 * 1024
const SOURCES = [
  ['Sun-Panel', '系统设置 → 导入导出 → 导出配置，得到一个 JSON 文件。'],
  ['Docker-Panel', '备份功能导出的 JSON 备份文件。'],
  ['Homepage', '配置目录里的 services.yaml 和 bookmarks.yaml，可以一起选。'],
  ['Dashy', '配置文件 conf.yml（通常在 user-data 目录）。'],
  ['Homarr', '旧版（0.x）的看板配置 JSON（data/configs 目录里，或升级 1.x 前导出的那个文件）。'],
  ['Heimdall', '设置里导出的 JSON；旧版本可以直接选 config/www/app.sqlite。'],
  ['Flame', '数据目录里的 db.sqlite。'],
  ['QNAP Monitoring', '从这里导出的导航 JSON。'],
]
const FORMATS = {
  'sun-panel.config.v1': 'Sun-Panel 配置', 'docker-panel.backup.schema4': 'Docker-Panel 备份', 'qnap-monitoring.navigation.v1': 'QNAP Monitoring 导出',
  'homepage.services': 'Homepage 服务', 'homepage.bookmarks': 'Homepage 书签', 'dashy.conf': 'Dashy 配置', 'homarr.legacy': 'Homarr 旧版导出',
  'heimdall.items': 'Heimdall 导出', 'heimdall.db': 'Heimdall 数据库', 'flame.db': 'Flame 数据库',
}
const KIND_NAMES = { unsupported_file: '无法识别的文件', group_match: '分组对应', source_association: '同名服务', card_match: '已有相似的卡片', field: '取值不一致' }
const FIELD_NAMES = { title: '名称', group_id: '分组', icon_ref: '图标', internal_url: '内网地址', external_url: '外网地址', description: '描述' }
const OPTION_NAMES = { skip: '跳过', new: '新建一张卡片', merge: '当作同一个服务合并', separate: '分别保留为不同的服务', preserve: '放进现有（已改名的）分组' }
const ACTIONS = { new: '新增', merge: '更新', skip: '不变' }
const WARNINGS = { remote_icon_reference: '部分图标使用外部网址，浏览器会直接从那个网址加载。' }

const batchId = ref('')
const files = ref([])
const uploading = ref(false)
const preview = ref(null)
const decisions = ref({})
const busy = ref(false)
const error = ref('')
const receipt = ref(null)

const warnings = computed(() => (preview.value?.warnings || []).map((item) => WARNINGS[item.code] || item.message))
const pending = computed(() => preview.value?.unresolved?.length || 0)

function formatName(file) {
  if (!file.supported) return '无法识别'
  return FORMATS[file.format] || file.format
}

function optionText(conflict, option) {
  if (conflict.kind === 'field') return option.value || '（空）'
  if (OPTION_NAMES[option.id]) return OPTION_NAMES[option.id]
  if (conflict.kind === 'card_match') return `合并到现有卡片“${option.label}”`
  if (conflict.kind === 'group_match') return `放进现有分组“${option.label}”`
  return option.label || option.id
}

function conflictTitle(conflict) {
  const label = conflict.kind === 'field' ? FIELD_NAMES[conflict.label] || conflict.label : conflict.label
  return `${KIND_NAMES[conflict.kind] || conflict.kind}：${label}`
}

async function ensureBatch() {
  if (!batchId.value) batchId.value = (await apiPost('/api/security/imports/batches', {})).batch_id
  return batchId.value
}

async function uploadFiles(event) {
  const chosen = [...(event.target.files || [])]
  event.target.value = ''
  if (!chosen.length) return
  error.value = ''
  uploading.value = true
  preview.value = null
  try {
    const id = await ensureBatch()
    for (const file of chosen) {
      if (file.size > MAX_FILE) {
        error.value = `“${file.name}”超过 20 MB，已跳过。`
        continue
      }
      const response = await fetch(`/api/security/imports/batches/${id}/files?filename=${encodeURIComponent(file.name)}`, {
        method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'Content-Type': 'application/octet-stream' }, body: file,
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data?.detail?.message || (typeof data?.detail === 'string' ? data.detail : `HTTP ${response.status}`))
      if (data.duplicate) notify(`“${file.name}”已经在列表里了`, 'warn')
      else files.value.push({ ...data, name: file.name, size: file.size })
    }
    if (files.value.length) await runPreview()
  } catch (failure) {
    error.value = `上传失败：${failure.message}`
  } finally {
    uploading.value = false
  }
}

async function removeFile(file) {
  try {
    await apiRequest(`/api/security/imports/batches/${batchId.value}/files/${file.file_id}`, { method: 'DELETE' })
    files.value = files.value.filter((item) => item.file_id !== file.file_id)
    decisions.value = {}
    preview.value = null
    if (files.value.length) await runPreview()
  } catch (failure) {
    error.value = `移除失败：${failure.message}`
  }
}

async function runPreview() {
  busy.value = true
  error.value = ''
  try {
    preview.value = await apiPost(`/api/security/imports/batches/${batchId.value}/preview`, { decisions: decisions.value })
  } catch (failure) {
    if (failure.code === 'stale_conflict_choices' && Object.keys(decisions.value).length) {
      decisions.value = {}
      busy.value = false
      return runPreview()
    }
    preview.value = null
    error.value = `生成预览失败：${failure.message}`
  } finally {
    busy.value = false
  }
}

function choose(conflict, optionId) {
  decisions.value = { ...decisions.value, [conflict.id]: optionId }
  runPreview()
}

async function commit() {
  busy.value = true
  error.value = ''
  try {
    receipt.value = await apiPost(`/api/security/imports/previews/${preview.value.preview_id}/commit`, {
      preview_digest: preview.value.preview_digest, confirmation: preview.value.confirmation,
    })
    notify('导入完成')
    emit('imported')
  } catch (failure) {
    error.value = `导入失败：${failure.message}。导航数据没有被改动，可以重新生成预览后再试。`
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <aside class="admin-drawer import-drawer" role="dialog" aria-label="导入导航">
    <header>
      <div class="grow">
        <h2>导入导航</h2>
        <span class="cell-sub">从其他导航面板迁移服务卡片和分组。只导入名称、地址、描述和图标，不导入任何账号、密码或 API 密钥；导入前会自动备份当前导航。</span>
      </div>
      <button type="button" class="admin-button" @click="emit('close')">关闭</button>
    </header>
    <div class="drawer-body">
      <section v-if="receipt" class="drawer-section">
        <h3>导入完成</h3>
        <dl class="kv">
          <dt>新增</dt><dd>{{ receipt.summary?.new || 0 }} 张卡片</dd>
          <dt>更新</dt><dd>{{ receipt.summary?.merged || 0 }} 张卡片</dd>
          <dt>未改动</dt><dd>{{ receipt.summary?.skipped || 0 }} 张卡片</dd>
          <dt v-if="receipt.backup?.backup_id">导入前备份</dt><dd v-if="receipt.backup?.backup_id" class="mono">{{ receipt.backup.backup_id }}</dd>
        </dl>
        <p class="cell-sub">新卡片的图标如果没有自动匹配上，可以在卡片列表里逐个修改。</p>
        <button type="button" class="admin-button primary" @click="emit('close')">完成</button>
      </section>

      <template v-else>
        <section class="drawer-section">
          <h3>1. 选择文件</h3>
          <details class="imp-sources">
            <summary>支持哪些来源，文件在哪里</summary>
            <dl class="kv"><template v-for="[name, where] in SOURCES" :key="name"><dt>{{ name }}</dt><dd>{{ where }}</dd></template></dl>
          </details>
          <label class="admin-button primary" :aria-disabled="uploading">
            {{ uploading ? '正在上传' : files.length ? '再添加文件' : '选择文件' }}
            <input type="file" multiple accept=".json,.yaml,.yml,.sqlite,.db,.zip" class="sr-only" :disabled="uploading" @change="uploadFiles" />
          </label>
          <p class="cell-sub">可以一次选多个文件，单个文件不超过 20 MB。复制 SQLite 数据库前，最好先停止对应的程序。</p>
          <ul v-if="files.length" class="imp-files">
            <li v-for="file in files" :key="file.file_id">
              <div class="imp-file-head">
                <strong>{{ file.name }}</strong>
                <span class="tone-label" :data-tone="file.supported ? 'ok' : 'warn'">{{ formatName(file) }}</span>
                <small class="cell-sub">{{ formatBytes(file.size) }}</small>
                <button type="button" class="admin-button small" @click="removeFile(file)">移除</button>
              </div>
              <p v-for="issue in file.issues" :key="issue.code" class="cell-sub">{{ issue.message }}</p>
            </li>
          </ul>
        </section>

        <section v-if="files.length" class="drawer-section">
          <h3>2. 预览 <small v-if="busy">正在计算…</small></h3>
          <template v-if="preview">
            <dl class="kv">
              <dt>新增</dt><dd>{{ preview.summary.new }} 张卡片</dd>
              <dt>更新</dt><dd>{{ preview.summary.merged }} 张卡片</dd>
              <dt>不变</dt><dd>{{ preview.summary.skipped }} 张卡片</dd>
              <dt>需要选择</dt><dd>{{ pending }} 项</dd>
            </dl>
            <ul v-if="warnings.length" class="imp-warnings">
              <li v-for="message in warnings" :key="message">{{ message }}</li>
            </ul>
            <div v-for="conflict in preview.conflicts" :key="conflict.id" class="imp-conflict" :class="{ open: !conflict.selected }">
              <strong>{{ conflictTitle(conflict) }}</strong>
              <label v-for="option in conflict.options" :key="option.id" class="imp-option">
                <input type="radio" :name="conflict.id" :checked="conflict.selected === option.id" :disabled="busy" @change="choose(conflict, option.id)" />
                <span>{{ optionText(conflict, option) }}</span>
              </label>
            </div>
            <details v-if="preview.items.length" class="imp-items">
              <summary>逐项查看（{{ preview.items.length }} 项）</summary>
              <ul>
                <li v-for="item in preview.items.slice(0, 300)" :key="item.card_id"><span class="tone-label" :data-tone="item.action === 'new' ? 'ok' : 'muted'">{{ ACTIONS[item.action] || item.action }}</span> {{ item.title }}</li>
              </ul>
            </details>
          </template>
        </section>

        <section v-if="preview" class="drawer-section">
          <h3>3. 确认导入</h3>
          <p v-if="pending" class="cell-sub">上面还有 {{ pending }} 项需要选择，选完后才能导入。</p>
          <button type="button" class="admin-button primary" :disabled="!preview.ready || busy" @click="commit">{{ busy ? '正在处理' : '确认导入' }}</button>
        </section>
      </template>
      <p v-if="error" class="imp-error" role="alert">{{ error }}</p>
    </div>
  </aside>
</template>

<style>
.import-drawer { width: min(100%, 560px); }
.imp-sources { margin-bottom: 12px; font-size: 13px; }
.imp-sources summary { cursor: pointer; color: var(--skin-accent); }
.imp-sources .kv { margin-top: 8px; grid-template-columns: 110px minmax(0, 1fr); font-size: 13px; }
.imp-files, .imp-warnings, .imp-items ul { display: grid; gap: 8px; margin: 12px 0 0; padding: 0; list-style: none; }
.imp-files li { padding: 10px 12px; border: 1px solid var(--skin-border-soft); border-radius: 10px; }
.imp-file-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.imp-file-head strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 220px; }
.imp-file-head .admin-button { margin-left: auto; }
.imp-files p { margin: 6px 0 0; }
.imp-warnings li { padding: 8px 10px; border-radius: 8px; background: color-mix(in srgb, #f59e0b 12%, transparent); font-size: 13px; line-height: 1.5; }
.imp-conflict { display: grid; gap: 6px; margin-top: 12px; padding: 10px 12px; border: 1px solid var(--skin-border-soft); border-radius: 10px; font-size: 13px; }
.imp-conflict.open { border-color: #f59e0b; }
.imp-option { display: flex; align-items: flex-start; gap: 8px; cursor: pointer; }
.imp-option input { margin-top: 2px; accent-color: var(--skin-accent); }
.imp-items { margin-top: 12px; font-size: 13px; }
.imp-items summary { cursor: pointer; color: var(--skin-accent); }
.imp-items li { display: flex; align-items: center; gap: 8px; }
.imp-error { margin: 16px 0 0; color: #f87171; font-size: 13px; }
</style>
