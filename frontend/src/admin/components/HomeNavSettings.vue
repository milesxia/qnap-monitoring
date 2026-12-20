<script setup>
// The 导航 tab of the home settings: shown in the drawer on the home page and,
// through it, on the admin's 首页设置 page.
import '../admin.css'
import '../workbench.css'
import AddressPanel from './AddressPanel.vue'
import AutoCardsPanel from './AutoCardsPanel.vue'
import ProtectedContainersPanel from './ProtectedContainersPanel.vue'

defineProps({ isAdmin: { type: Boolean, default: false } })
const target = window.self !== window.top ? '_top' : '_self'
</script>

<template>
  <div class="home-nav-settings admin-root">
    <section class="drawer-section">
      <h2>卡片与分组</h2>
      <p class="admin-hint">新建、编辑、排序卡片和分组，导入其他导航面板，按用户限制可见。</p>
      <div class="admin-actions">
        <a class="admin-button" href="/admin/navigation" :target="target">管理卡片和分组</a>
        <a class="admin-button" href="/admin/integrations" :target="target">集成中心</a>
      </div>
    </section>
    <template v-if="isAdmin">
      <AutoCardsPanel />
      <AddressPanel />
      <ProtectedContainersPanel />
    </template>
    <p v-else class="admin-hint">自动容器卡片、地址和隐藏容器只有管理员可以设置。</p>
  </div>
</template>

<style scoped>
.home-nav-settings { display: grid; gap: 14px; min-height: 0; }
.home-nav-settings :deep(.drawer-section) { padding: 16px 18px; border: 1px solid var(--skin-border-soft); border-radius: var(--skin-radius, 14px); background: var(--skin-surface, transparent); }
.home-nav-settings :deep(h2) { margin: 0 0 6px; font-size: 16px; }
</style>
