<script setup>
import { onMounted, ref, watch } from 'vue'
import { ApiError, apiGet, apiPost } from '../../lib/api.js'
import { iconUrl, onIconError } from '../../lib/icons.js'

const iconRef = defineModel({ type: String, default: '' })
const props = defineProps({ suggestion: { type: String, default: '' } })

const SOURCES = [['builtin', '内置图标'], ['iconify', '图标库'], ['upload', '上传'], ['url', '网址'], ['favicon', '网站图标']]
const source = ref('builtin')
const query = ref('')
const builtin = ref([])
const iconify = ref([])
const providerBase = ref('')
const urlInput = ref('')
const busy = ref(false)
const error = ref('')
let timer = null

async function searchBuiltin() {
  try {
    const params = new URLSearchParams({ limit: '60' })
    if (query.value.trim()) params.set('query', query.value.trim())
    builtin.value = (await apiGet(`/api/navigation/icons/catalog?${params}`))?.icons || []
    error.value = ''
  } catch (failure) {
    error.value = failure.message
  }
}

async function searchIconify() {
  if (!query.value.trim()) {
    iconify.value = []
    return
  }
  busy.value = true
  try {
    if (!providerBase.value) providerBase.value = (await apiGet('/api/navigation/icons/provider'))?.base_url || 'https://api.iconify.design'
    iconify.value = (await apiGet(`/api/navigation/icons/iconify/search?query=${encodeURIComponent(query.value.trim())}&limit=48`))?.icons || []
    error.value = ''
  } catch (failure) {
    error.value = `图标库暂时无法访问：${failure.message}`
  } finally {
    busy.value = false
  }
}

function onQuery() {
  window.clearTimeout(timer)
  timer = window.setTimeout(() => (source.value === 'iconify' ? searchIconify() : searchBuiltin()), 300)
}

async function cached(promise) {
  busy.value = true
  error.value = ''
  try {
    const result = await promise
    iconRef.value = result.icon_ref
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}

function pickIconify(name) {
  const [prefix, icon] = name.split(':')
  cached(apiPost('/api/navigation/icons/import/iconify', { prefix, name: icon }))
}

async function upload(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  if (file.size > 512 * 1024) {
    error.value = '图标文件不能超过 512 KB。'
    return
  }
  cached((async () => {
    const response = await fetch(`/api/navigation/icons/upload?filename=${encodeURIComponent(file.name.slice(0, 120))}`, {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': file.type || 'application/octet-stream' }, body: file,
    })
    const data = await response.json().catch(() => null)
    if (!response.ok) throw new ApiError(data?.detail?.message || `上传失败（HTTP ${response.status}）`, response.status, data?.detail?.code)
    return data
  })())
}

function importUrl() {
  const value = urlInput.value.trim()
  if (!value) return
  cached(source.value === 'favicon'
    ? apiPost('/api/navigation/icons/import/favicon', { website_url: value })
    : apiPost('/api/navigation/icons/import/url', { url: value }))
}

watch(source, (value) => {
  error.value = ''
  if (value === 'builtin') searchBuiltin()
  if (value === 'iconify') searchIconify()
  if (value === 'favicon' && !urlInput.value) urlInput.value = props.suggestion
})

onMounted(searchBuiltin)
</script>

<template>
  <div class="icon-picker">
    <div class="icon-current">
      <img :src="iconUrl(iconRef)" alt="" @error="onIconError" />
      <span class="cell-sub mono">{{ iconRef || '未选择，使用默认图标' }}</span>
      <button v-if="iconRef" type="button" class="admin-button small" @click="iconRef = ''">清除</button>
    </div>
    <div class="admin-segmented" role="tablist" aria-label="图标来源">
      <button v-for="[key, label] in SOURCES" :key="key" type="button" role="tab" :aria-selected="source === key" @click="source = key">{{ label }}</button>
    </div>
    <template v-if="source === 'builtin' || source === 'iconify'">
      <input v-model="query" class="admin-input" type="search" :placeholder="source === 'iconify' ? '输入英文关键词，例如 movie、download' : '搜索内置图标'" @input="onQuery" />
      <div class="icon-grid">
        <template v-if="source === 'builtin'">
          <button v-for="icon in builtin" :key="icon.id" type="button" class="icon-option" :aria-pressed="iconRef === icon.icon_ref" :title="icon.title" @click="iconRef = icon.icon_ref">
            <img :src="icon.asset_url" alt="" loading="lazy" /><span>{{ icon.title }}</span>
          </button>
        </template>
        <template v-else>
          <button v-for="name in iconify" :key="name" type="button" class="icon-option" :title="name" :disabled="busy" @click="pickIconify(name)">
            <img :src="`${providerBase}/${name.replace(':', '/')}.svg`" alt="" loading="lazy" /><span>{{ name.split(':')[1] }}</span>
          </button>
        </template>
      </div>
      <p v-if="source === 'iconify'" class="admin-hint">图标库来自 Iconify。选中后会下载并保存在面板本地，之后不再依赖外网。</p>
    </template>
    <label v-else-if="source === 'upload'" class="admin-button">{{ busy ? '正在上传' : '选择图片文件' }}<input type="file" accept="image/png,image/svg+xml,image/webp,image/jpeg,image/x-icon" class="sr-only" :disabled="busy" @change="upload" /></label>
    <form v-else class="icon-url" @submit.prevent="importUrl">
      <input v-model="urlInput" class="admin-input" :placeholder="source === 'favicon' ? '服务的网址，例如 https://jellyfin.example.com' : '图片地址，例如 https://example.com/logo.png'" />
      <button type="submit" class="admin-button small" :disabled="busy">{{ busy ? '正在获取' : '获取' }}</button>
    </form>
    <p v-if="source === 'upload'" class="admin-hint">支持 PNG、SVG、WebP、JPEG、ICO，最大 512 KB。SVG 会自动去除脚本。</p>
    <p v-if="error" class="admin-error">{{ error }}</p>
  </div>
</template>

<style scoped>
.icon-picker { display: grid; gap: 10px; }
.icon-current { display: flex; align-items: center; gap: 10px; min-width: 0; }
.icon-current img { width: 40px; height: 40px; object-fit: contain; border-radius: min(var(--control-radius), 8px); }
.icon-current .mono { overflow-wrap: anywhere; }
.icon-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(76px, 1fr)); gap: 6px; max-height: 240px; overflow-y: auto; }
.icon-option { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 8px 4px; border: 1px solid transparent; border-radius: min(var(--control-radius), 8px); background: transparent; color: var(--skin-muted); font-size: 11px; }
.icon-option:hover { background: var(--skin-nav-active); }
.icon-option[aria-pressed="true"] { border-color: var(--skin-accent); color: var(--skin-text); }
.icon-option img { width: 32px; height: 32px; object-fit: contain; }
.icon-option span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.icon-url { display: flex; gap: 8px; }
.icon-url .admin-input { flex: 1; min-width: 0; }
</style>
