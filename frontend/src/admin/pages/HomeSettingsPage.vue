<script setup>
// The same home settings as the gear on the home page: the home page is shown in
// a frame with its settings drawer open, so every change is previewed live.
// A reverse proxy that forbids framing (X-Frame-Options: DENY) leaves the frame
// blank; that is noticed and the settings are offered on the home page instead.
import { onBeforeUnmount, onMounted, ref } from 'vue'

const frame = ref(null)
const blocked = ref(false)
let timer = null

function frameShowsPanel() {
  try {
    const doc = frame.value?.contentDocument
    return Boolean(doc && doc.querySelector('#app')?.childElementCount)
  } catch {
    return false
  }
}

function check() {
  blocked.value = !frameShowsPanel()
}

function onLoad() {
  clearTimeout(timer)
  // The panel renders right after its scripts load; give it a moment before deciding.
  timer = setTimeout(check, 2500)
}

onMounted(() => { timer = setTimeout(check, 8000) })
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <div class="module-page home-settings-page">
    <p class="admin-hint">这里和首页右上角齿轮打开的是同一个设置面板：外观、系统看板和导航都在一起，左边就是首页本身，改动会立即显示。外观和系统看板是你自己的偏好；标题、标语、自动容器卡片、地址和隐藏容器对所有人生效。</p>
    <div v-if="blocked" class="admin-notice home-settings-blocked">
      <p>预览框里没有显示面板。通常是反向代理给页面加了 X-Frame-Options: DENY（或 frame-ancestors 'none'），浏览器不允许把面板嵌在这里。可以直接在首页打开同一个设置面板；如果想在这里使用，把反向代理的这项设置改成 SAMEORIGIN。</p>
      <a class="admin-button primary" href="/?open=settings">在首页打开设置</a>
    </div>
    <iframe ref="frame" class="home-settings-frame" :class="{ hidden: blocked }" src="/?embed=home-settings" title="首页设置预览" @load="onLoad"></iframe>
  </div>
</template>

<style scoped>
.home-settings-page { display: flex; flex-direction: column; gap: 12px; min-height: 0; }
.home-settings-frame { width: 100%; height: calc(100vh - 170px); min-height: 560px; border: 1px solid var(--skin-border); border-radius: 12px; background: var(--skin-surface-strong); }
.home-settings-frame.hidden { display: none; }
.home-settings-blocked { display: grid; gap: 10px; margin: 0; }
.home-settings-blocked p { margin: 0; }
.home-settings-blocked .admin-button { justify-self: start; }
@media (max-width: 720px) { .home-settings-frame { height: calc(100vh - 140px); } }
</style>
