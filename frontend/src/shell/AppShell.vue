<script setup>
import { computed, onMounted, watch, watchEffect } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'
import { appearance, forgetAppearance, loadAppearance } from '../lib/appearance.js'
import { home, loadHome } from '../lib/home.js'
import { clearMetrics, refresh, summary } from '../lib/metrics.js'
import { ROLE_NAMES, useSession } from '../lib/session.js'
import { loadWallpaper } from '../lib/wallpaper.js'
import AdminOverlays from '../admin/components/AdminOverlays.vue'
import Backdrop from '../design/Backdrop.vue'
import AccountMenu from './AccountMenu.vue'
import LoginView from './LoginView.vue'
import PasswordGate from './PasswordGate.vue'
import SearchPalette from './SearchPalette.vue'
import { search } from './search.js'
import { ICONS, MAIN_NAV } from './nav.js'

const route = useRoute()
const { user, status, error, load, hasRole } = useSession()

const isDisplay = computed(() => Boolean(user.value?.display))
const items = computed(() => MAIN_NAV.filter((item) => !item.role || hasRole(item.role)))
const needed = computed(() => [...route.matched].reverse().find((record) => record.meta.role)?.meta.role || '')
const allowed = computed(() => !needed.value || hasRole(needed.value))
const title = computed(() => home.page_title || summary.value?.device_name || 'QNAP NAS')
const pageTitle = computed(() => [...route.matched].reverse().find((record) => record.meta.title)?.meta.title || '')

const isActive = (item) => (item.to === '/' ? route.path === '/' : route.path === item.to || route.path.startsWith(`${item.to}/`))

watchEffect(() => {
  document.title = route.meta.home || !pageTitle.value ? `${title.value} · QNAP Monitoring` : `${pageTitle.value} · ${title.value}`
})

watch(user, (current, previous) => {
  if (current && current.id !== previous?.id) {
    loadAppearance()
    loadWallpaper()
    if (!current.must_change_password) {
      loadHome()
      if (!summary.value) refresh() // the device name in the top bar
    }
  }
  if (!current) {
    forgetAppearance()
    clearMetrics()
  }
})
onMounted(load)
</script>

<template>
  <div class="app" :class="{ 'is-home': route.meta.home, 'is-display': isDisplay, 'is-signed-out': !user }">
    <Backdrop />
    <div v-if="status === 'idle' || status === 'loading'" class="center-screen"><div class="spinner" role="status" aria-label="正在加载"></div></div>
    <LoginView v-else-if="status === 'signed-out'" />
    <div v-else-if="status === 'error'" class="center-screen">
      <section class="gate">
        <h1>无法读取登录状态</h1>
        <p>{{ error }}</p>
        <button type="button" class="primary" @click="load">重试</button>
      </section>
    </div>
    <PasswordGate v-else-if="user.must_change_password" />
    <template v-else>
      <header v-if="!isDisplay" class="topnav">
        <RouterLink to="/" class="topnav-brand"><strong translate="no">{{ title }}</strong><small v-if="home.slogan && home.hero.slogan" translate="no">{{ home.slogan }}</small></RouterLink>
        <nav class="mainnav" aria-label="主导航">
          <RouterLink v-for="item in items" :key="item.key" :to="item.to" :class="{ on: isActive(item) }" :aria-current="isActive(item) ? 'page' : undefined">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="ICONS[item.key]" /></svg><span>{{ item.title }}</span>
          </RouterLink>
        </nav>
        <div class="topnav-side">
          <button v-if="home.hero.search" type="button" class="icon-button" aria-label="搜索" title="搜索（按 /）" @click="search.open = true"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-4-4" /></svg></button>
          <AccountMenu />
        </div>
      </header>
      <main class="page" :data-design-page="appearance.design">
        <section v-if="!allowed" class="gate inline">
          <h1>需要{{ ROLE_NAMES[needed] }}权限</h1>
          <p>当前账号 {{ user.username }} 的角色是{{ ROLE_NAMES[user.role] || user.role }}。如需使用这个页面，请联系管理员调整角色。</p>
          <RouterLink class="button" to="/">返回首页</RouterLink>
        </section>
        <RouterView v-else />
      </main>
      <SearchPalette v-if="!isDisplay && home.hero.search" />
    </template>
    <AdminOverlays />
  </div>
</template>
