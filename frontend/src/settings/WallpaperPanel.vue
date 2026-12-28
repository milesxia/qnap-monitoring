<script setup>
// Wallpaper of 清玻. Every change shows behind the page at once and is kept
// when saved.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { apiGet, apiRequest } from '../lib/api.js'
import { scheme } from '../lib/appearance.js'
import { confirmAction } from '../lib/confirm.js'
import { formatBytes } from '../lib/format.js'
import { notify } from '../lib/toast.js'
import { loadWallpaper, saveWallpaper, wallpaper } from '../lib/wallpaper.js'
import { KIND_NAMES, PALETTES, PHONE_KINDS, SCENES, UPLOADED_KINDS, WALLPAPER_KINDS, cleanUrl, normalizeScope } from '../lib/wallpaperModel.js'
import SceneArt from '../design/SceneArt.vue'

const ACCEPT = { image: 'image/jpeg,image/png,image/webp,image/gif,image/avif', video: 'video/mp4,video/webm' }
const copy = (value) => JSON.parse(JSON.stringify(value))
const scope = ref(copy(wallpaper.theme.dashboard))
const saved = ref(JSON.stringify(scope.value))
const paper = computed(() => scope.value.wallpaper)
const files = ref([])
const usage = ref({ count: 0, bytes: 0 })
const limits = ref(null)
const progress = ref(0)
const target = ref('main')
const input = ref(null)
const error = ref('')
const saving = ref(false)
const dirty = computed(() => JSON.stringify(scope.value) !== saved.value)
const uploaded = computed(() => UPLOADED_KINDS.includes(paper.value.kind))
const images = computed(() => files.value.filter((item) => item.kind === 'image'))
const choices = computed(() => files.value.filter((item) => item.kind === paper.value.kind))
const incomplete = computed(() => (uploaded.value && !paper.value.asset) || (paper.value.kind === 'url' && !cleanUrl(paper.value.url)) || (paper.value.phone === 'image' && !paper.value.phone_asset) || (paper.value.phone === 'url' && !cleanUrl(paper.value.phone_url)))

watch(scope, () => { wallpaper.preview = dirty.value ? normalizeScope(copy(scope.value)) : null }, { deep: true })

async function loadFiles() {
  try {
    const data = await apiGet('/api/appearance/wallpapers')
    files.value = data.items || []
    usage.value = data.usage || usage.value
    limits.value = data.limits || null
  } catch (failure) {
    error.value = `读取壁纸失败：${failure.message}`
  }
}
function setKind(kind) {
  paper.value.kind = kind
  paper.value.asset = UPLOADED_KINDS.includes(kind) ? files.value.find((item) => item.kind === kind)?.wallpaper_id || null : null
}
function setScene(scene) {
  paper.value.kind = 'scene'
  paper.value.scene = scene
  paper.value.asset = null
}
function setPhone(kind) {
  paper.value.phone = kind
  if (kind === 'image' && !paper.value.phone_asset) paper.value.phone_asset = images.value[0]?.wallpaper_id || null
}
function pickFile(place) {
  error.value = ''
  target.value = place
  input.value?.click()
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
  request.upload.onprogress = (step) => { if (step.lengthComputable) progress.value = Math.max(1, Math.round((step.loaded / step.total) * 100)) }
  request.onload = async () => {
    progress.value = 0
    let data = {}
    try { data = JSON.parse(request.responseText || '{}') } catch { data = {} }
    if (request.status === 201) {
      await loadFiles()
      if (target.value === 'phone' && data.kind === 'image') Object.assign(paper.value, { phone: 'image', phone_asset: data.wallpaper_id })
      else Object.assign(paper.value, { kind: data.kind, asset: data.wallpaper_id })
    } else if (request.status === 413 && !data.detail) {
      error.value = '上传被拒绝：文件超过了服务器或反向代理允许的大小。通过外网域名访问时，可以改用局域网地址上传。'
    } else {
      error.value = data.detail?.message || data.detail || `上传失败（HTTP ${request.status}）`
    }
  }
  request.onerror = () => {
    progress.value = 0
    error.value = '上传中断，请检查网络后重试。'
  }
  progress.value = 1
  request.send(file)
}
async function remove(item) {
  if (!(await confirmAction({ title: `删除壁纸“${item.name}”？`, message: '正在使用它的地方会换回动态风景。', confirmLabel: '删除', danger: true }))) return
  try {
    await apiRequest(`/api/appearance/wallpapers/${item.wallpaper_id}`, { method: 'DELETE' })
    await Promise.all([loadWallpaper(), loadFiles()])
    if (paper.value.asset === item.wallpaper_id) setScene(paper.value.scene)
    if (paper.value.phone_asset === item.wallpaper_id) Object.assign(paper.value, { phone: 'same', phone_asset: null })
  } catch (failure) {
    error.value = `删除失败：${failure.message}`
  }
}
function undo() {
  scope.value = JSON.parse(saved.value)
  error.value = ''
}
async function save() {
  saving.value = true
  error.value = ''
  try {
    scope.value = copy(await saveWallpaper(scope.value))
    saved.value = JSON.stringify(scope.value)
    wallpaper.preview = null
    notify('壁纸已保存')
  } catch (failure) {
    error.value = failure.code === 'wallpaper_not_found' ? '所选壁纸已被删除，请重新选择。' : `保存失败：${failure.message}`
  } finally {
    saving.value = false
  }
}
onMounted(async () => {
  await Promise.all([loadWallpaper(), loadFiles()])
  scope.value = copy(wallpaper.theme.dashboard)
  saved.value = JSON.stringify(scope.value)
})
onBeforeUnmount(() => { wallpaper.preview = null })
</script>

<template>
  <div class="wallpaper">
    <div class="wp-scenes" role="group" aria-label="动态风景"><button v-for="(name, id) in SCENES" :key="id" type="button" :aria-pressed="paper.kind === 'scene' && paper.scene === id" @click="setScene(id)"><SceneArt :scene="id" :scheme="scheme" /><span>{{ name }}</span></button></div>
    <div class="wp-kinds segmented" role="group" aria-label="壁纸类型"><button v-for="kind in WALLPAPER_KINDS" :key="kind" type="button" :aria-pressed="paper.kind === kind" @click="kind === 'scene' ? setScene(paper.scene) : setKind(kind)">{{ KIND_NAMES[kind] }}</button></div>

    <div v-if="uploaded" class="wp-files">
      <div v-for="item in choices" :key="item.wallpaper_id" :class="{ on: paper.asset === item.wallpaper_id }"><button type="button" :aria-pressed="paper.asset === item.wallpaper_id" :title="item.name" @click="paper.asset = item.wallpaper_id"><img v-if="item.kind === 'image'" :src="item.url" alt="" loading="lazy" /><video v-else :src="`${item.url}#t=0.1`" muted preload="metadata" playsinline></video></button><button type="button" class="wp-delete" :aria-label="`删除 ${item.name}`" @click="remove(item)">×</button></div>
      <button type="button" class="wp-add" :disabled="progress > 0" @click="pickFile('main')">{{ progress && target === 'main' ? `上传中 ${progress}%` : `上传${KIND_NAMES[paper.kind]}` }}</button>
    </div>
    <p v-if="uploaded && limits" class="muted">图片不超过 {{ formatBytes(limits.image_bytes) }}，视频不超过 {{ formatBytes(limits.video_bytes) }}（MP4 或 WebM）。已用 {{ usage.count }}/{{ limits.count }} 个，{{ formatBytes(usage.bytes) }} / {{ formatBytes(limits.bytes) }}。</p>
    <label v-if="paper.kind === 'url'">图片地址<input v-model.trim="paper.url" type="url" inputmode="url" maxlength="1000" placeholder="https://example.com/wallpaper.jpg" /></label>
    <div v-if="['gradient', 'particles', 'stars'].includes(paper.kind)" class="segmented" role="group" aria-label="配色"><button v-for="(palette, id) in PALETTES" :key="id" type="button" :aria-pressed="paper.palette === id" @click="paper.palette = id">{{ palette.name }}</button></div>

    <div v-if="paper.kind !== 'scene'" class="wp-sliders">
      <label><span>{{ scheme === 'light' ? '提亮' : '压暗' }} <b class="num">{{ paper.dim }}%</b></span><input v-model.number="paper.dim" type="range" min="0" max="80" /></label>
      <label v-if="uploaded || paper.kind === 'url'"><span>模糊 <b class="num">{{ paper.blur }}px</b></span><input v-model.number="paper.blur" type="range" min="0" max="30" /></label>
      <label><span>格子不透明度 <b class="num">{{ scope.opacity ?? (scheme === 'light' ? 80 : 62) }}%</b></span><input type="range" min="30" max="100" :value="scope.opacity ?? (scheme === 'light' ? 80 : 62)" @input="scope.opacity = Number($event.target.value)" /></label>
    </div>
    <template v-if="paper.kind !== 'scene'">
      <div class="wp-phone"><span>手机壁纸</span><div class="segmented" role="group" aria-label="手机壁纸"><button v-for="(name, kind) in PHONE_KINDS" :key="kind" type="button" :aria-pressed="paper.phone === kind" @click="setPhone(kind)">{{ name }}</button></div></div>
      <div v-if="paper.phone === 'image'" class="wp-files"><div v-for="item in images" :key="item.wallpaper_id" :class="{ on: paper.phone_asset === item.wallpaper_id }"><button type="button" :aria-pressed="paper.phone_asset === item.wallpaper_id" :title="item.name" @click="paper.phone_asset = item.wallpaper_id"><img :src="item.url" alt="" loading="lazy" /></button></div><button type="button" class="wp-add" :disabled="progress > 0" @click="pickFile('phone')">{{ progress && target === 'phone' ? `上传中 ${progress}%` : '上传图片' }}</button></div>
      <label v-if="paper.phone === 'url'">手机壁纸地址<input v-model.trim="paper.phone_url" type="url" inputmode="url" maxlength="1000" placeholder="https://example.com/phone.jpg" /></label>
      <label v-if="['video', 'gradient', 'particles', 'stars'].includes(paper.kind)" class="wp-check"><input type="checkbox" :checked="paper.mobile === 'animate'" @change="paper.mobile = $event.target.checked ? 'animate' : 'static'" />在手机上也保持动态（更费电）</label>
    </template>

    <input ref="input" type="file" hidden :accept="target === 'phone' ? ACCEPT.image : ACCEPT[paper.kind]" @change="upload" />
    <p v-if="error" class="error-box">{{ error }}</p>
    <div v-if="dirty" class="wp-actions"><button type="button" class="primary" :disabled="saving || incomplete" @click="save">{{ saving ? '正在保存' : '保存壁纸' }}</button><button type="button" class="ghost" @click="undo">放弃修改</button></div>
  </div>
</template>

<style>
.wallpaper { display: grid; gap: 14px; } .wallpaper .segmented { justify-self: start; }
.wp-scenes { display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 12px; } .wp-scenes button { padding: 0; border: 0; border-radius: 16px; background: none; font-size: 14px; } .wp-scenes svg { width: 100%; aspect-ratio: 16 / 9; border-radius: 14px; } .wp-scenes span { display: block; padding: 6px 0 0; } .wp-scenes button[aria-pressed="true"] svg { box-shadow: 0 0 0 3px var(--skin-accent); } .wp-scenes button[aria-pressed="true"] { font-weight: 600; }
.wp-files { display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 10px; } .wp-files > div { position: relative; aspect-ratio: 16 / 10; border-radius: 12px; overflow: hidden; } .wp-files > div.on { box-shadow: 0 0 0 3px var(--skin-accent); } .wp-files > div > button:first-child { width: 100%; height: 100%; padding: 0; border: 0; background: var(--skin-input); } .wp-files img, .wp-files video { width: 100%; height: 100%; object-fit: cover; }
.wp-files .wp-delete { position: absolute; top: 4px; right: 4px; width: 30px; height: 30px; padding: 0; border: 0; border-radius: 50%; background: rgba(0, 0, 0, .66); color: #ffffff; font-size: 18px; line-height: 1; } .wp-add { aspect-ratio: 16 / 10; border: 1.5px dashed var(--skin-border); border-radius: 12px; background: none; font-size: 14px; }
.wp-sliders { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px 28px; } .wp-sliders span { display: flex; justify-content: space-between; } .wp-phone { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; } .wp-check { display: flex; align-items: center; gap: 10px; } .wp-actions { display: flex; gap: 10px; }
</style>
