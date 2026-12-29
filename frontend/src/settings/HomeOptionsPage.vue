<script setup>
// What the home page shows. Title, clock, search and the group bar are shared by
// everyone; how cards open and the rotation are the user's own.
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { apiGet, apiRequest } from '../lib/api.js'
import { appearance } from '../lib/appearance.js'
import { OPEN_MODES } from '../design/designs.js'
import { CAROUSEL_CHOICES } from '../home/layout.js'
import PlacePicker from '../home/PlacePicker.vue'
import { applyHome, home, loadHome } from '../lib/home.js'
import { useSession } from '../lib/session.js'
import { notify } from '../lib/toast.js'
import { loadWallpaper } from '../lib/wallpaper.js'

const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const form = reactive({ page_title: '', slogan: '', hero: {}, search_engines: [], default_engine: '', group_bar: false })
const saved = ref('')
const state = reactive({ saving: false, applying: false, error: '' })
const dirty = computed(() => JSON.stringify(form) !== saved.value)
const carousel = reactive({ seconds: 0, layout: null, stamp: null, ready: false })

function fill() {
  Object.assign(form, JSON.parse(JSON.stringify({ page_title: home.page_title, slogan: home.slogan, hero: home.hero, search_engines: home.search_engines, default_engine: home.default_engine, group_bar: home.group_bar })))
  saved.value = JSON.stringify(form)
}
async function save() {
  const engines = form.search_engines.filter((engine) => engine.name.trim() || engine.url.trim())
  if (engines.some((engine) => !engine.name.trim() || !/^https?:\/\/\S+$/i.test(engine.url.trim()) || !engine.url.includes('{query}'))) {
    state.error = '每个搜索引擎都要有名称，地址以 http:// 或 https:// 开头并包含 {query}。'
    return
  }
  state.error = ''
  state.saving = true
  try {
    applyHome(await apiRequest('/api/home/settings', { method: 'PUT', body: { ...form, page_title: form.page_title.trim(), slogan: form.slogan.trim(), search_engines: engines.map(({ id, name, url }) => ({ id, name: name.trim(), url: url.trim() })) } }))
    fill()
    notify('已保存首页设置')
  } catch (failure) {
    state.error = `保存失败：${failure.message}`
  } finally {
    state.saving = false
  }
}
function addEngine() {
  form.search_engines.push({ id: `engine-${Date.now().toString(36)}`, name: '', url: '' })
}
function removeEngine(index) {
  const [removed] = form.search_engines.splice(index, 1)
  if (removed?.id === form.default_engine) form.default_engine = form.search_engines[0]?.id || ''
}
async function applyDockerPanel() {
  state.applying = true
  try {
    applyHome(await apiRequest('/api/home/settings/apply-docker-panel', { method: 'POST', body: {} }))
    await loadWallpaper()
    appearance.design = 'glass'
    fill()
    notify('已应用 Docker-Panel 的外观')
  } catch (failure) {
    notify(`应用失败：${failure.message}`, 'error')
  } finally {
    state.applying = false
  }
}
async function setCarousel(seconds) {
  try {
    const layout = { version: 2, sections: [], items: [], ...(carousel.layout || {}), carousel_seconds: seconds }
    const result = await apiRequest('/api/layouts/desktop?device=desktop', { method: 'PUT', body: { layout, expected_updated_at: carousel.stamp } })
    Object.assign(carousel, { seconds, layout, stamp: result.updated_at })
    notify('已保存')
  } catch (failure) {
    notify(`保存失败：${failure.message}`, 'error')
  }
}
watch(() => [home.page_title, home.search_engines.length], () => { if (!dirty.value) fill() })
onMounted(async () => {
  await loadHome()
  fill()
  try {
    const data = await apiGet('/api/layouts/desktop?device=desktop')
    Object.assign(carousel, { layout: data?.layout || null, stamp: data?.updated_at ?? null, seconds: Number(data?.layout?.carousel_seconds) || 0, ready: true })
  } catch { carousel.ready = true }
})
</script>

<template>
  <div>
    <section class="panel setting-rows">
      <div class="setting-row place-row"><span><strong>电脑上的位置</strong><small>系统数据和容器各在哪一边。中间的线可以拖，调整两边的大小。</small></span><PlacePicker kind="wide" /></div>
      <div class="setting-row place-row"><span><strong>手机上的显示方式</strong><small>分屏是上下两半，各自滑动。单屏一次看一边，点标签或左右滑切换。首页上的“单屏”“分屏”按钮也能随时换。</small></span><PlacePicker kind="phone" /></div>
      <div class="setting-row"><span><strong>窗口和格子</strong><small>在首页拖动排序，调宽窄，隐藏不看的。电脑和手机分开保存。</small></span><RouterLink class="ghost" to="/?edit=1">去首页调整</RouterLink></div>
      <div class="setting-row"><span><strong>点格子时怎么打开</strong><small>{{ OPEN_MODES.find(([id]) => id === appearance.openMode)[2] }}。按住 Ctrl（Mac 上是 ⌘）点，总是在新标签页打开；右键可以选内网或外网地址。</small></span><div class="segmented" role="group" aria-label="点格子时怎么打开"><button v-for="[id, name] in OPEN_MODES" :key="id" type="button" :aria-pressed="appearance.openMode === id" @click="appearance.openMode = id">{{ name }}</button></div></div>
      <div v-if="carousel.ready" class="setting-row"><span><strong>全屏展示时轮播分组</strong><small>挂墙展示时，每隔一段时间换一个分组。从右上角的头像菜单进入全屏。</small></span><select :value="carousel.seconds" aria-label="轮播间隔" @change="setCarousel(Number($event.target.value))"><option v-for="seconds in CAROUSEL_CHOICES" :key="seconds" :value="seconds">{{ seconds ? `每 ${seconds} 秒` : '不轮播' }}</option></select></div>
    </section>

    <form class="panel home-form" @submit.prevent="save">
      <div class="panel-title"><h2>所有人看到的内容</h2><span v-if="!isAdmin">只有管理员可以修改</span></div>
      <fieldset :disabled="!isAdmin">
        <div class="home-form-pair"><label>页面标题<input v-model="form.page_title" maxlength="40" placeholder="留空就用设备名称" /></label><label>标语<input v-model="form.slogan" maxlength="120" placeholder="显示在标题下面" /></label></div>
        <div class="home-form-checks">
          <label><input v-model="form.hero.time" type="checkbox" />时间</label><label><input v-model="form.hero.seconds" type="checkbox" :disabled="!form.hero.time" />显示秒</label><label><input v-model="form.hero.date" type="checkbox" />日期</label><label><input v-model="form.hero.search" type="checkbox" />搜索</label><label><input v-model="form.hero.slogan" type="checkbox" />标语</label><label><input v-model="form.group_bar" type="checkbox" />底部分组栏</label>
        </div>
        <div v-if="form.hero.search" class="engines"><h3>搜索引擎</h3>
          <div v-for="(engine, index) in form.search_engines" :key="engine.id" class="engine"><input v-model="form.default_engine" type="radio" name="default-engine" :value="engine.id" :aria-label="`默认：${engine.name || index + 1}`" title="设为默认" /><input v-model="engine.name" maxlength="20" placeholder="名称" aria-label="名称" translate="no" /><input v-model="engine.url" maxlength="300" placeholder="https://example.com/search?q={query}" aria-label="搜索地址" translate="no" /><button type="button" class="ghost small" @click="removeEngine(index)">删除</button></div>
          <p class="muted">圆点选的是默认搜索引擎。地址里用 {query} 代表要搜索的文字。</p>
          <button type="button" class="ghost small" :disabled="form.search_engines.length >= 10" @click="addEngine">添加搜索引擎</button>
        </div>
      </fieldset>
      <p v-if="state.error" class="error-box">{{ state.error }}</p>
      <button v-if="isAdmin" type="submit" class="primary" :disabled="state.saving || !dirty">{{ state.saving ? '正在保存' : '保存' }}</button>
    </form>

    <section v-if="isAdmin && home.docker_panel_profile" class="panel"><div class="setting-row"><span><strong>从 Docker-Panel 导入的外观</strong><small>把导入的标题、标语、搜索引擎、分组栏和电脑壁纸用到首页，并切换到清玻。</small></span><button type="button" class="ghost" :disabled="state.applying" @click="applyDockerPanel">{{ state.applying ? '正在应用' : '应用' }}</button></div></section>
  </div>
</template>

<style>
.home-form fieldset { display: grid; gap: 18px; margin: 0 0 18px; padding: 0; border: 0; min-width: 0; } .home-form-pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; } .home-form-checks { display: flex; flex-wrap: wrap; gap: 6px 24px; } .home-form-checks label { display: flex; align-items: center; gap: 9px; min-height: 40px; color: var(--skin-text); font-size: 15px; }
.engines { display: grid; gap: 10px; justify-items: start; } .engines h3 { font-size: 16px; font-weight: 600; } .engine { display: grid; grid-template-columns: auto minmax(90px, 160px) minmax(0, 1fr) auto; align-items: center; gap: 10px; width: 100%; } @media (max-width: 760px) { .engine { grid-template-columns: auto minmax(0, 1fr) auto; } .engine input:nth-of-type(3) { grid-column: 2 / -1; } }
</style>
