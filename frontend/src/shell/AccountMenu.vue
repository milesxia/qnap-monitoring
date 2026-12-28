<script setup>
// Personal things only: light or dark, language, password, full screen, sign out.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { SCHEMES } from '../design/designs.js'
import { appearance } from '../lib/appearance.js'
import { display } from '../lib/home.js'
import { ROLE_NAMES, useSession } from '../lib/session.js'
import LanguageSwitch from '../components/LanguageSwitch.vue'

const { user, logout } = useSession()
const router = useRouter()
const route = useRoute()
const open = ref(false)
const root = ref(null)
const initial = computed(() => Array.from(user.value?.username || '?')[0].toUpperCase())

function onPointer(event) {
  if (open.value && !root.value?.contains(event.target)) open.value = false
}
function onKey(event) {
  if (event.key === 'Escape' && open.value) {
    open.value = false
    root.value?.querySelector('button')?.focus()
  }
}
async function showFullscreen() {
  open.value = false
  if (route.path !== '/') await router.push('/')
  await nextTick()
  display.request += 1
}

watch(() => route.fullPath, () => { open.value = false })
onMounted(() => {
  document.addEventListener('pointerdown', onPointer)
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onPointer)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div ref="root" class="account">
    <button type="button" class="avatar" :aria-expanded="open" aria-label="我的账号" :title="user.username" @click="open = !open"><span translate="no">{{ initial }}</span></button>
    <div v-if="open" class="account-menu">
      <p class="account-who"><strong translate="no">{{ user.username }}</strong><small>{{ ROLE_NAMES[user.role] || user.role }}</small></p>
      <div class="account-row"><span>明暗</span>
        <div class="segmented" role="group" aria-label="明暗"><button v-for="[id, name] in SCHEMES" :key="id" type="button" :aria-pressed="appearance.scheme === id" @click="appearance.scheme = id">{{ name }}</button></div>
      </div>
      <div class="account-row"><span>语言</span><LanguageSwitch /></div>
      <RouterLink class="account-link" to="/account">密码和登录设备</RouterLink>
      <button type="button" class="account-link" @click="showFullscreen">全屏展示首页</button>
      <button type="button" class="account-link" @click="logout">退出登录</button>
    </div>
  </div>
</template>
