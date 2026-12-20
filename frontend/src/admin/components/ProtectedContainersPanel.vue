<script setup>
import { computed, onMounted, reactive } from 'vue'
import { apiGet, apiRequest } from '../../lib/api.js'
import { notify } from '../../lib/toast.js'

const state = reactive({ names: [], containers: [], pick: '', saving: false, error: '' })
const available = computed(() => state.containers.filter((name) => !state.names.includes(name)))

async function load() {
  try {
    const [saved, listed] = await Promise.all([apiGet('/api/docker/protected'), apiGet('/api/docker/containers?limit=200').catch(() => ({ items: [] }))])
    state.names = saved.names || []
    state.containers = [...new Set((listed.items || []).map((item) => String(item.names?.[0] || '').replace(/^\//, '')).filter(Boolean))].sort()
    state.error = ''
  } catch (failure) {
    state.error = failure.message
  }
}

async function save(next) {
  state.saving = true
  try {
    state.names = (await apiRequest('/api/docker/protected', { method: 'PUT', body: { names: next } })).names
    notify('已保存受保护容器', 'ok')
  } catch (failure) {
    notify(`保存失败：${failure.message}`, 'error')
  } finally {
    state.saving = false
  }
}

function add() {
  if (state.pick) save([...state.names, state.pick])
  state.pick = ''
}

onMounted(load)
</script>

<template>
  <section class="drawer-section">
    <h2>隐藏容器（受保护）</h2>
    <p class="admin-hint">这些容器只有管理员能看到：运维、只读用户和展示屏都看不到它们，也看不到它们的导航卡片和 Compose 项目里的条目。</p>
    <p v-if="state.error" class="admin-error">{{ state.error }}</p>
    <ul v-if="state.names.length" class="plain-list">
      <li v-for="name in state.names" :key="name" class="protected-row"><span class="mono" translate="no">{{ name }}</span>
        <button type="button" class="admin-button small" :disabled="state.saving" @click="save(state.names.filter((item) => item !== name))">取消保护</button></li>
    </ul>
    <p v-else class="cell-sub">还没有受保护的容器。</p>
    <div class="wb-toolbar">
      <select v-model="state.pick" class="admin-select" aria-label="选择容器">
        <option value="">选择本机容器…</option>
        <option v-for="name in available" :key="name" :value="name">{{ name }}</option>
      </select>
      <button type="button" class="admin-button" :disabled="!state.pick || state.saving" @click="add">设为受保护</button>
    </div>
  </section>
</template>

<style scoped>
.protected-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 6px 0; }
</style>
