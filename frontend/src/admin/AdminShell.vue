<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watchEffect } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { apiGet } from '../lib/api.js'
import { usePref } from '../lib/prefs.js'
import { ROLE_NAMES, useSession } from '../lib/session.js'
import { resetTheme } from '../theme/runtime.js'
import LanguageSwitch from '../components/LanguageSwitch.vue'
import { ADMIN_GROUPS, moduleByKey } from './modules.js'
import AdminOverlays from './components/AdminOverlays.vue'
import './admin.css'

const SKINS = ['classic', 'tech', 'light', 'glass', 'wallboard']
const route = useRoute()
const router = useRouter()
const { user, status, error, load, logout, hasRole } = useSession()
const originalTitle = document.title
const density = usePref('qm.admin.density', 'comfortable')
const collapsed = usePref('qm.admin.sidebarCollapsed', false)

const pageTitle = computed(() => route.meta?.title || '管理后台')
const ThemeEditor = defineAsyncComponent(() => import('../theme/ThemeEditor.vue'))
const themeOpen = ref(false)
const canEnter = computed(() => hasRole('operator'))
const roleName = computed(() => ROLE_NAMES[user.value?.role] || user.value?.role || '')

watchEffect(() => {
  document.title = `${pageTitle.value} - QNAP Monitoring 管理后台`
})

// Opening /admin directly skips the dashboard, which normally applies the
// saved skin; apply it here so both pages look the same.
async function applySavedSkin() {
  if (document.documentElement.dataset.skin) return
  try {
    const data = await apiGet('/api/auth/appearance')
    const prefs = data?.preferences || data || {}
    if (SKINS.includes(prefs.skin)) document.documentElement.dataset.skin = prefs.skin
  } catch {
    // The default skin tokens in style.css still apply.
  }
}

async function signOut() {
  await logout()
  resetTheme()
  router.push('/')
}

onMounted(async () => {
  await load()
  if (status.value === 'ready') applySavedSkin()
})

onBeforeUnmount(() => {
  document.title = originalTitle
})
</script>

<template>
  <div class="admin-root">
    <div v-if="status === 'idle' || status === 'loading'" class="admin-center">
      <div class="spinner" role="status" aria-label="正在加载"></div>
    </div>

    <div v-else-if="status === 'signed-out'" class="admin-center">
      <section class="admin-gate">
        <h1>请先登录</h1>
        <p>管理后台和看板使用同一个账号。登录看板后，从顶栏的“管理后台”进入。</p>
        <div class="admin-actions"><RouterLink class="admin-button primary" to="/">前往登录</RouterLink></div>
      </section>
    </div>

    <div v-else-if="status === 'error'" class="admin-center">
      <section class="admin-gate">
        <h1>无法读取登录状态</h1>
        <p>{{ error }}</p>
        <div class="admin-actions">
          <button type="button" class="admin-button primary" @click="load">重试</button>
          <RouterLink class="admin-button" to="/">返回看板</RouterLink>
        </div>
      </section>
    </div>

    <div v-else-if="user.must_change_password" class="admin-center">
      <section class="admin-gate">
        <h1>请先修改初始密码</h1>
        <p>为保护面板安全，账号仍在使用初始密码时无法进入管理后台。请先在看板中设置新密码。</p>
        <div class="admin-actions"><RouterLink class="admin-button primary" to="/">去修改密码</RouterLink></div>
      </section>
    </div>

    <div v-else-if="!canEnter" class="admin-center">
      <section class="admin-gate">
        <h1>需要运维或管理员权限</h1>
        <p>当前账号 {{ user.username }} 的角色是{{ roleName }}，只能使用看板。如需进入管理后台，请联系管理员调整角色。</p>
        <div class="admin-actions"><RouterLink class="admin-button primary" to="/">返回看板</RouterLink></div>
      </section>
    </div>

    <div v-else class="admin-layout" :class="{ collapsed }" :data-density="density">
      <aside class="admin-sidebar">
        <div class="admin-brand-row">
          <RouterLink to="/admin" class="admin-brand"><span class="brand-mark small">QM</span><span class="admin-label">管理后台</span></RouterLink>
          <button type="button" class="admin-collapse" :aria-label="collapsed ? '展开侧栏' : '收起侧栏'" :aria-expanded="!collapsed" @click="collapsed = !collapsed">{{ collapsed ? '»' : '«' }}</button>
        </div>
        <nav aria-label="管理后台">
          <div class="admin-nav-group">
            <RouterLink to="/admin" class="admin-nav-link" active-class="" exact-active-class="active" title="概览"><span class="admin-nav-initial" aria-hidden="true">概</span><span class="admin-label">概览</span></RouterLink>
          </div>
          <div v-for="group in ADMIN_GROUPS" :key="group.title" class="admin-nav-group">
            <h2>{{ group.title }}</h2>
            <RouterLink v-for="key in group.items" :key="key" :to="`/admin/${moduleByKey[key].path}`" class="admin-nav-link" active-class="active" :title="moduleByKey[key].title"><span class="admin-nav-initial" aria-hidden="true">{{ moduleByKey[key].title.slice(0, 1) }}</span><span class="admin-label">{{ moduleByKey[key].title }}</span></RouterLink>
          </div>
        </nav>
        <div class="admin-sidebar-foot"><RouterLink to="/" class="admin-nav-link" title="返回看板"><span class="admin-nav-initial" aria-hidden="true">←</span><span class="admin-label">返回看板</span></RouterLink></div>
      </aside>
      <div class="admin-main">
        <header class="admin-topbar">
          <h1>{{ pageTitle }}</h1>
          <div class="admin-account">
            <div class="admin-segmented" role="group" aria-label="信息密度">
              <button type="button" :aria-pressed="density === 'comfortable'" @click="density = 'comfortable'">舒适</button>
              <button type="button" :aria-pressed="density === 'compact'" @click="density = 'compact'">紧凑</button>
            </div>
            <span class="admin-account-name"><strong>{{ user.username }}</strong><small>{{ roleName }}</small></span>
            <LanguageSwitch />
            <button type="button" class="admin-button" :aria-expanded="themeOpen" @click="themeOpen = !themeOpen">外观</button>
            <button type="button" class="admin-button" @click="signOut">退出登录</button>
          </div>
        </header>
        <main class="admin-content"><RouterView /></main>
        <aside v-if="themeOpen" class="admin-drawer theme-drawer" role="dialog" aria-label="外观设置">
          <header>
            <div class="grow"><h2>外观</h2><span class="cell-sub">主题色、毛玻璃、透明度和壁纸，可以和看板分开设置。</span></div>
            <button type="button" class="admin-button" @click="themeOpen = false">关闭</button>
          </header>
          <div class="drawer-body"><ThemeEditor initial-scope="admin" :can-admin="true" @close="themeOpen = false" /></div>
        </aside>
      </div>
    </div>
    <AdminOverlays />
  </div>
</template>
