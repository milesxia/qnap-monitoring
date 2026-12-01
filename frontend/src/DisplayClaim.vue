<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { apiPost } from './lib/api.js'

const route = useRoute()
const router = useRouter()
const error = ref('')

onMounted(async () => {
  const token = String(route.params.token || '')
  // Remove the token from the address bar and history straight away.
  window.history.replaceState(window.history.state, '', '/display')
  try {
    await apiPost('/api/display/claim', { token })
    router.replace('/')
  } catch (failure) {
    error.value = failure.message
  }
})
</script>

<template>
  <div class="display-claim">
    <section>
      <h1>{{ error ? '无法启用展示模式' : '正在启用展示模式…' }}</h1>
      <p v-if="error">{{ error }}</p>
      <p v-else>这台设备将以只读方式长期显示看板。</p>
    </section>
  </div>
</template>

<style scoped>
.display-claim { min-height: 100vh; display: grid; place-items: center; padding: 24px; color: var(--skin-text); }
section { width: min(100%, 420px); padding: 28px; border: 1px solid var(--skin-border); border-radius: var(--skin-radius); background: var(--skin-surface-strong); }
h1 { margin: 0 0 8px; font-size: 20px; }
p { margin: 0; color: var(--skin-muted); line-height: 1.65; }
</style>
