<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { apiGet, apiRequest } from '../lib/api.js'
import { formatBytes } from '../lib/format.js'
import { ACCENT_PRESETS, ICON_SHAPES, KIND_NAMES, PALETTES, PHONE_KINDS, SCOPE_NAMES, UPLOADED_KINDS, WALLPAPER_KINDS, cleanUrl, defaultScope, normalizeScope, normalizeTheme } from './theme.js'
import { clearPreview, getTheme, previewTheme, setTheme } from './runtime.js'

const props = defineProps({
  initialScope: { type: String, default: 'dashboard' },
  canAdmin: { type: Boolean, default: false },
})
const emit = defineEmits(['close'])

const ACCEPT = { image: 'image/jpeg,image/png,image/webp,image/gif,image/avif', video: 'video/mp4,video/webm' }
const scope = ref(props.initialScope === 'admin' && props.canAdmin ? 'admin' : 'dashboard')
const theme = ref(normalizeTheme(getTheme()))
const savedJson = ref(JSON.stringify(theme.value))
const wallpapers = ref([])
const usage = ref({ count: 0, bytes: 0 })
const limits = ref(null)
const progress = ref(0)
const saving = ref(false)
const message = ref('')
const error = ref('')
const fileInput = ref(null)
const uploadTarget = ref('main')

const scopes = computed(() => (props.canAdmin ? ['dashboard', 'admin'] : ['dashboard']))
const config = computed(() => theme.value[scope.value])
const paper = computed(() => config.value.wallpaper)
const dirty = computed(() => JSON.stringify(theme.value) !== savedJson.value)
const uploaded = computed(() => UPLOADED_KINDS.includes(paper.value.kind))
const choices = computed(() => wallpapers.value.filter((item) => item.kind === paper.value.kind))
const missingAsset = computed(() => scopes.value.find((name) => UPLOADED_KINDS.includes(theme.value[name].wallpaper.kind) && !theme.value[name].wallpaper.asset))
const badUrl = computed(() => scopes.value.find((name) => {
  const item = theme.value[name].wallpaper
  return (item.kind === 'url' && !cleanUrl(item.url)) || (item.phone === 'url' && !cleanUrl(item.phone_url))
}))
const imageChoices = computed(() => wallpapers.value.filter((item) => item.kind === 'image'))

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

// Whatever is being edited shows live behind the editor until it closes.
watch([theme, scope], () => previewTheme(normalizeScope(clone(config.value))), { deep: true, immediate: true })

async function loadWallpapers() {
  try {
    const data = await apiGet('/api/appearance/wallpapers')
    wallpapers.value = data.items || []
    usage.value = data.usage || usage.value
    limits.value = data.limits || null
  } catch (failure) {
    error.value = `读取壁纸失败：${failure.message}`
  }
}

async function load() {
  try {
    const data = await apiGet('/api/auth/appearance')
    theme.value = normalizeTheme(data?.preferences?.theme)
    savedJson.value = JSON.stringify(theme.value)
  } catch (failure) {
    error.value = `读取外观设置失败：${failure.message}`
  }
  await loadWallpapers()
}

function override(field, value) {
  config.value[field] = value
}

function setKind(kind) {
  paper.value.kind = kind
  if (UPLOADED_KINDS.includes(kind)) {
    const current = wallpapers.value.find((item) => item.wallpaper_id === paper.value.asset && item.kind === kind)
    paper.value.asset = current?.wallpaper_id || wallpapers.value.find((item) => item.kind === kind)?.wallpaper_id || null
  } else {
    paper.value.asset = null
  }
}

function pickFile(target = 'main') {
  error.value = ''
  uploadTarget.value = target
  fileInput.value?.click()
}

function setPhone(kind) {
  paper.value.phone = kind
  if (kind === 'image' && !paper.value.phone_asset) paper.value.phone_asset = imageChoices.value[0]?.wallpaper_id || null
}

function upload(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  const video = file.type.startsWith('video/')
  const limit = video ? limits.value?.video_bytes : limits.value?.image_bytes
  if (limit && file.size > limit) {
    error.value = `${video ? '视频' : '图片'}不能超过 ${formatBytes(limit)}，这个文件有 ${formatBytes(file.size)}。`
    return
  }
  // XMLHttpRequest reports upload progress, which matters for videos over the internet.
  const request = new XMLHttpRequest()
  request.open('POST', '/api/appearance/wallpapers')
  request.withCredentials = true
  request.setRequestHeader('Content-Type', 'application/octet-stream')
  request.setRequestHeader('X-File-Name', encodeURIComponent(file.name))
  request.upload.onprogress = (progressEvent) => {
    if (progressEvent.lengthComputable) progress.value = Math.max(1, Math.round((progressEvent.loaded / progressEvent.total) * 100))
  }
  request.onload = async () => {
    progress.value = 0
    let data = {}
    try {
      data = JSON.parse(request.responseText || '{}')
    } catch {
      data = {}
    }
    if (request.status === 201) {
      await loadWallpapers()
      if (uploadTarget.value === 'phone' && data.kind === 'image') {
        paper.value.phone = 'image'
        paper.value.phone_asset = data.wallpaper_id
      } else {
        paper.value.kind = data.kind
        paper.value.asset = data.wallpaper_id
      }
      message.value = `已上传“${data.name}”，保存后生效。`
    } else if (request.status === 413 && !data.detail) {
      error.value = '上传被拒绝：文件超过了服务器或反向代理允许的大小。通过外网域名访问时，可以改用局域网地址上传。'
    } else {
      error.value = data.detail || `上传失败（HTTP ${request.status}）`
    }
  }
  request.onerror = () => {
    progress.value = 0
    error.value = '上传中断，请检查网络后重试。'
  }
  progress.value = 1
  message.value = ''
  request.send(file)
}

async function remove(item) {
  if (!window.confirm(`删除壁纸“${item.name}”？使用它的看板或后台会改为无壁纸。`)) return
  try {
    const result = await apiRequest(`/api/appearance/wallpapers/${item.wallpaper_id}`, { method: 'DELETE' })
    const saved = normalizeTheme(result.theme)
    for (const name of scopes.value) {
      if (theme.value[name].wallpaper.asset === item.wallpaper_id) theme.value[name].wallpaper = saved[name].wallpaper
    }
    setTheme(result.theme ? saved : getTheme())
    await loadWallpapers()
  } catch (failure) {
    error.value = `删除失败：${failure.message}`
  }
}

function resetScope() {
  theme.value[scope.value] = defaultScope()
}

function cancel() {
  theme.value = JSON.parse(savedJson.value)
  error.value = ''
  message.value = ''
  emit('close')
}

async function save() {
  saving.value = true
  error.value = ''
  try {
    const result = await apiRequest('/api/auth/appearance/theme', { method: 'PUT', body: { theme: theme.value } })
    theme.value = normalizeTheme(result.theme)
    savedJson.value = JSON.stringify(theme.value)
    setTheme(result.theme)
    message.value = '外观已保存，会同步到你登录的其他设备。'
  } catch (failure) {
    error.value = failure.code === 'wallpaper_not_found' ? '所选壁纸已被删除，请重新选择。' : `保存失败：${failure.message}`
  } finally {
    saving.value = false
  }
}

onMounted(load)
onBeforeUnmount(clearPreview)
</script>

<template>
  <section class="theme-editor">
    <header class="te-head">
      <div>
        <h3>主题与壁纸</h3>
        <p>只影响你自己的账号，看板和管理后台可以分开设置。</p>
      </div>
      <div v-if="scopes.length > 1" class="te-segmented" role="tablist" aria-label="设置范围">
        <button v-for="name in scopes" :key="name" type="button" role="tab" :aria-selected="scope === name" @click="scope = name">{{ SCOPE_NAMES[name] }}</button>
      </div>
    </header>

    <div class="te-row">
      <span class="te-label">主题色</span>
      <div class="te-swatches">
        <button type="button" class="te-follow" :aria-pressed="!config.accent" @click="override('accent', null)">跟随皮肤</button>
        <button v-for="color in ACCENT_PRESETS" :key="color" type="button" class="te-swatch" :style="{ background: color }" :aria-pressed="config.accent === color" :aria-label="`主题色 ${color}`" @click="override('accent', color)"></button>
        <label class="te-custom" title="自定义颜色"><input type="color" :value="config.accent || '#2563eb'" @input="override('accent', $event.target.value)" /><span>自定义</span></label>
      </div>
    </div>

    <div class="te-row">
      <span class="te-label">毛玻璃</span>
      <input type="range" min="0" max="40" :value="config.blur ?? 14" :disabled="config.blur === null" aria-label="毛玻璃强度" @input="override('blur', Number($event.target.value))" />
      <output>{{ config.blur === null ? '皮肤默认' : `${config.blur}px` }}</output>
      <label class="te-check"><input type="checkbox" :checked="config.blur === null" @change="override('blur', $event.target.checked ? null : 14)" />跟随皮肤</label>
    </div>

    <div class="te-row">
      <span class="te-label">卡片不透明度</span>
      <input type="range" min="30" max="100" :value="config.opacity ?? 82" :disabled="config.opacity === null" aria-label="卡片不透明度" @input="override('opacity', Number($event.target.value))" />
      <output>{{ config.opacity === null ? '皮肤默认' : `${config.opacity}%` }}</output>
      <label class="te-check"><input type="checkbox" :checked="config.opacity === null" @change="override('opacity', $event.target.checked ? null : 80)" />跟随皮肤</label>
    </div>

    <div class="te-row te-top">
      <span class="te-label">壁纸</span>
      <div class="te-kinds">
        <button v-for="kind in WALLPAPER_KINDS" :key="kind" type="button" :aria-pressed="paper.kind === kind" @click="setKind(kind)">{{ KIND_NAMES[kind] }}</button>
      </div>
    </div>

    <div v-if="uploaded" class="te-row te-top">
      <span class="te-label">选择{{ KIND_NAMES[paper.kind] }}</span>
      <div class="te-uploads">
        <div class="te-grid">
          <div v-for="item in choices" :key="item.wallpaper_id" class="te-thumb" :class="{ selected: paper.asset === item.wallpaper_id }">
            <button type="button" class="te-thumb-pick" :aria-pressed="paper.asset === item.wallpaper_id" :title="item.name" @click="paper.asset = item.wallpaper_id">
              <img v-if="item.kind === 'image'" :src="item.url" alt="" loading="lazy" />
              <video v-else :src="`${item.url}#t=0.1`" muted preload="metadata" playsinline></video>
            </button>
            <button type="button" class="te-thumb-delete" :aria-label="`删除 ${item.name}`" @click="remove(item)">×</button>
          </div>
          <button type="button" class="te-add" :disabled="progress > 0" @click="pickFile('main')">{{ progress && uploadTarget === 'main' ? `上传中 ${progress}%` : `上传${KIND_NAMES[paper.kind]}` }}</button>
        </div>

        <small v-if="limits">
          图片不超过 {{ formatBytes(limits.image_bytes) }}，视频不超过 {{ formatBytes(limits.video_bytes) }}（MP4 或 WebM，建议 1080p 以内的短循环）。
          已用 {{ usage.count }}/{{ limits.count }} 个，{{ formatBytes(usage.bytes) }} / {{ formatBytes(limits.bytes) }}。
        </small>
      </div>
    </div>

    <div v-if="paper.kind === 'url'" class="te-row te-top">
      <span class="te-label">图片地址</span>
      <div class="te-uploads">
        <input v-model.trim="paper.url" class="te-input" type="url" inputmode="url" maxlength="1000" placeholder="https://example.com/wallpaper.jpg" aria-label="图片地址" />
        <small>每次打开页面时由浏览器直接读取这个地址。面板通过 HTTPS 打开时，http:// 的图片可能被浏览器拦截。</small>
      </div>
    </div>

    <div v-if="['gradient', 'particles', 'stars'].includes(paper.kind)" class="te-row">
      <span class="te-label">配色</span>
      <div class="te-kinds">
        <button v-for="(palette, id) in PALETTES" :key="id" type="button" :aria-pressed="paper.palette === id" @click="paper.palette = id">{{ palette.name }}</button>
      </div>
    </div>

    <template v-if="paper.kind !== 'none'">
      <div class="te-row">
        <span class="te-label">暗化</span>
        <input v-model.number="paper.dim" type="range" min="0" max="80" aria-label="壁纸暗化" />
        <output>{{ paper.dim }}%</output>
      </div>
      <div v-if="uploaded" class="te-row">
        <span class="te-label">模糊</span>
        <input v-model.number="paper.blur" type="range" min="0" max="30" aria-label="壁纸模糊" />
        <output>{{ paper.blur }}px</output>
      </div>
      <div v-if="paper.kind !== 'image'" class="te-row">
        <span class="te-label">手机上</span>
        <div class="te-kinds">
          <button type="button" :aria-pressed="paper.mobile === 'static'" @click="paper.mobile = 'static'">静止（更省电）</button>
          <button type="button" :aria-pressed="paper.mobile === 'animate'" @click="paper.mobile = 'animate'">保持动态</button>
        </div>
      </div>
      <div class="te-row te-top">
        <span class="te-label">手机壁纸</span>
        <div class="te-uploads">
          <div class="te-kinds">
            <button v-for="(name, kind) in PHONE_KINDS" :key="kind" type="button" :aria-pressed="paper.phone === kind" @click="setPhone(kind)">{{ name }}</button>
          </div>
          <div v-if="paper.phone === 'image'" class="te-grid">
            <div v-for="item in imageChoices" :key="item.wallpaper_id" class="te-thumb" :class="{ selected: paper.phone_asset === item.wallpaper_id }">
              <button type="button" class="te-thumb-pick" :aria-pressed="paper.phone_asset === item.wallpaper_id" :title="item.name" @click="paper.phone_asset = item.wallpaper_id">
                <img :src="item.url" alt="" loading="lazy" />
              </button>
            </div>
            <button type="button" class="te-add" :disabled="progress > 0" @click="pickFile('phone')">{{ progress && uploadTarget === 'phone' ? `上传中 ${progress}%` : '上传图片' }}</button>
          </div>
          <input v-if="paper.phone === 'url'" v-model.trim="paper.phone_url" class="te-input" type="url" inputmode="url" maxlength="1000" placeholder="https://example.com/phone.jpg" aria-label="手机壁纸地址" />
          <small>屏幕宽度在 760 像素以内（手机和竖着的小平板）时用这里的图片，竖图更合适。</small>
        </div>
      </div>
      <p class="te-hint">切到其他标签页时动态壁纸会暂停；系统开启“减少动态效果”时始终静止。壁纸较亮时，可以调高暗化或降低卡片透明度来保证文字清晰。</p>
    </template>

    <div class="te-row">
      <span class="te-label">卡片圆角</span>
      <input type="range" min="0" max="28" :value="config.card_radius ?? 14" :disabled="config.card_radius === null" aria-label="卡片圆角" @input="override('card_radius', Number($event.target.value))" />
      <output>{{ config.card_radius === null ? '皮肤默认' : `${config.card_radius}px` }}</output>
      <label class="te-check"><input type="checkbox" :checked="config.card_radius === null" @change="override('card_radius', $event.target.checked ? null : 14)" />跟随皮肤</label>
    </div>

    <div class="te-row">
      <span class="te-label">图标形状</span>
      <div class="te-kinds">
        <button v-for="(name, shape) in ICON_SHAPES" :key="shape" type="button" :aria-pressed="config.icon_shape === shape" @click="override('icon_shape', shape)">{{ name }}</button>
      </div>
    </div>

    <input ref="fileInput" type="file" hidden :accept="uploadTarget === 'phone' ? ACCEPT.image : ACCEPT[paper.kind]" @change="upload" />
    <p v-if="badUrl" class="te-warning">{{ SCOPE_NAMES[badUrl] }}的壁纸地址要以 http:// 或 https:// 开头，不能有空格或引号。</p>
    <p v-if="missingAsset" class="te-warning">{{ SCOPE_NAMES[missingAsset] }}选择了{{ KIND_NAMES[theme[missingAsset].wallpaper.kind] }}壁纸，但还没有上传或选择文件。</p>
    <p v-if="error" class="te-error" role="alert">{{ error }}</p>
    <p v-else-if="message" class="te-message" role="status">{{ message }}</p>

    <footer class="te-actions">
      <button type="button" class="te-button" @click="resetScope">恢复{{ SCOPE_NAMES[scope] }}默认</button>
      <span class="te-spacer"></span>
      <button type="button" class="te-button" :disabled="!dirty" @click="cancel">取消</button>
      <button type="button" class="te-button primary" :disabled="!dirty || saving || Boolean(missingAsset) || Boolean(badUrl)" @click="save">{{ saving ? '正在保存' : '保存' }}</button>
    </footer>
  </section>
</template>

<style>
.theme-editor { display: grid; gap: 14px; padding: 18px; border: 1px solid var(--skin-border-soft); border-radius: var(--skin-radius); background: var(--skin-surface); color: var(--skin-text); backdrop-filter: blur(var(--skin-blur)); }
.te-head { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.te-head h3 { margin: 0 0 4px; font-size: 16px; }
.te-head p, .te-hint, .te-uploads small { margin: 0; color: var(--skin-muted); font-size: 12px; line-height: 1.6; }
.te-row { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-size: 13px; }
.te-row.te-top { align-items: flex-start; }
.te-label { flex: none; width: 6.5em; color: var(--skin-muted); }
.te-row input[type="range"] { flex: 1; min-width: 120px; max-width: 320px; accent-color: var(--skin-accent); }
.te-row output { min-width: 4.5em; font-variant-numeric: tabular-nums; }
.te-check { display: inline-flex; align-items: center; gap: 4px; color: var(--skin-muted); }
.te-segmented, .te-kinds, .te-swatches { display: flex; flex-wrap: wrap; gap: 6px; }
.te-segmented button, .te-kinds button, .te-follow, .te-button { min-height: 32px; padding: 0 12px; border: 1px solid var(--skin-border); border-radius: 8px; background: transparent; color: var(--skin-text); font-size: 13px; cursor: pointer; }
.te-segmented button[aria-selected="true"], .te-kinds button[aria-pressed="true"], .te-follow[aria-pressed="true"] { border-color: var(--skin-accent); background: color-mix(in srgb, var(--skin-accent) 18%, transparent); font-weight: 600; }
.te-swatch { width: 28px; height: 28px; padding: 0; border: 2px solid transparent; border-radius: 50%; cursor: pointer; }
.te-swatch[aria-pressed="true"] { border-color: var(--skin-text); box-shadow: 0 0 0 2px var(--skin-bg); }
.te-custom { display: inline-flex; align-items: center; gap: 6px; color: var(--skin-muted); cursor: pointer; }
.te-custom input { width: 30px; height: 30px; padding: 0; border: 0; background: none; cursor: pointer; }
.te-uploads { display: grid; flex: 1; gap: 8px; min-width: 0; }
.te-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(112px, 1fr)); gap: 8px; }
.te-thumb { position: relative; aspect-ratio: 16 / 10; border: 2px solid transparent; border-radius: 10px; overflow: hidden; }
.te-thumb.selected { border-color: var(--skin-accent); }
.te-thumb-pick { display: block; width: 100%; height: 100%; padding: 0; border: 0; background: var(--skin-input); cursor: pointer; }
.te-thumb-pick img, .te-thumb-pick video { width: 100%; height: 100%; object-fit: cover; display: block; }
.te-thumb-delete { position: absolute; top: 4px; right: 4px; width: 24px; height: 24px; padding: 0; border: 0; border-radius: 50%; background: rgba(0,0,0,.6); color: #fff; font-size: 15px; line-height: 1; cursor: pointer; }
.te-add { aspect-ratio: 16 / 10; border: 1px dashed var(--skin-border); border-radius: 10px; background: transparent; color: var(--skin-muted); font-size: 13px; cursor: pointer; }
.te-warning { margin: 0; color: #f59e0b; font-size: 13px; }
.te-input { width: 100%; min-width: 0; min-height: 34px; padding: 0 10px; border: 1px solid var(--skin-border); border-radius: 8px; background: var(--skin-input, transparent); color: var(--skin-text); font: inherit; font-size: 13px; }
.te-error { margin: 0; color: #f87171; font-size: 13px; }
.te-message { margin: 0; color: var(--skin-muted); font-size: 13px; }
.te-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding-top: 4px; }
.te-spacer { flex: 1; }
.te-button.primary { border-color: transparent; background: var(--skin-accent); color: #fff; font-weight: 600; }
.te-button:disabled { opacity: .5; cursor: default; }
@media (max-width: 760px) {
  .te-label { width: 100%; }
  .te-row input[type="range"] { max-width: none; }
}
</style>
