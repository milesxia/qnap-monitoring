<script setup>
// The same home settings as the gear on the home page: the home page is shown in
// a frame with its settings drawer open, so every change is previewed live.
</script>

<template>
  <div class="module-page home-settings-page">
    <p class="admin-hint">这里和首页右上角齿轮打开的是同一个设置面板：外观、系统看板和导航都在一起，左边就是首页本身，改动会立即显示。外观和系统看板是你自己的偏好；标题、标语、自动容器卡片、地址和隐藏容器对所有人生效。</p>
    <iframe class="home-settings-frame" src="/?embed=home-settings" title="首页设置预览"></iframe>
  </div>
</template>

<style scoped>
.home-settings-page { display: flex; flex-direction: column; gap: 12px; min-height: 0; }
.home-settings-frame { width: 100%; height: calc(100vh - 170px); min-height: 560px; border: 1px solid var(--skin-border); border-radius: 12px; background: var(--skin-surface-strong); }
@media (max-width: 720px) { .home-settings-frame { height: calc(100vh - 140px); } }
</style>
