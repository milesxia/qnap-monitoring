<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { apiGet, apiPost, apiRequest } from '../lib/api.js'
import { describeAgent, formatDateTime, formatRelative } from '../lib/format.js'

const emit = defineEmits(['signed-out'])
const sessions = ref([])
const error = ref('')
const message = ref('')
const busy = ref(false)
const confirming = ref('')
let resetTimer = null

async function load() {
  try {
    sessions.value = (await apiGet('/api/auth/sessions'))?.sessions || []
    error.value = ''
  } catch (failure) {
    error.value = failure.message
  }
}

// First click arms the button, a second click within four seconds confirms.
function armed(key) {
  if (confirming.value === key) {
    confirming.value = ''
    return true
  }
  confirming.value = key
  window.clearTimeout(resetTimer)
  resetTimer = window.setTimeout(() => { confirming.value = '' }, 4000)
  return false
}

async function signOut(item) {
  if (!armed(item.session_id)) return
  busy.value = true
  message.value = ''
  try {
    const result = await apiRequest(`/api/auth/sessions/${item.session_id}`, { method: 'DELETE' })
    if (result?.signed_out) {
      emit('signed-out')
      return
    }
    message.value = '已让这台设备退出登录。'
    await load()
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}

async function signOutOthers() {
  if (!armed('others')) return
  busy.value = true
  message.value = ''
  try {
    const result = await apiPost('/api/auth/sessions/revoke-others')
    message.value = `已让 ${result?.revoked ?? 0} 台其他设备退出登录。`
    await load()
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => window.clearTimeout(resetTimer))
</script>

<template>
  <section class="panel">
    <div class="panel-title"><h2>登录设备</h2><span>{{ sessions.length }} 台</span></div>
    <p v-if="error" class="error-box">{{ error }}</p>
    <ul class="session-list">
      <li v-for="item in sessions" :key="item.session_id">
        <div>
          <strong>{{ describeAgent(item.user_agent) }}<span v-if="item.current" class="session-current">当前设备</span></strong>
          <small class="muted">{{ item.client_address || '未知地址' }}，最近活动 {{ formatRelative(item.last_seen_at) }}，登录于 {{ formatDateTime(item.created_at) }}</small>
        </div>
        <button type="button" class="ghost" :disabled="busy" @click="signOut(item)">{{ confirming === item.session_id ? '确认退出' : '退出' }}</button>
      </li>
    </ul>
    <div v-if="sessions.length > 1" class="session-actions">
      <button type="button" class="danger" :disabled="busy" @click="signOutOthers">{{ confirming === 'others' ? '再点一次确认' : '退出其他所有设备' }}</button>
    </div>
    <p v-if="message" class="muted">{{ message }}</p>
  </section>
</template>

<style scoped>
.session-list { list-style: none; margin: 0; padding: 0; }
.session-list li { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--skin-border-soft); }
.session-list li > div { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.session-list small { overflow-wrap: anywhere; }
.session-current { margin-left: 8px; padding: 1px 8px; border-radius: min(var(--control-radius), 14px); background: color-mix(in srgb, var(--skin-accent) 20%, transparent); font-size: 12px; font-weight: 500; }
.session-actions { display: flex; justify-content: flex-end; margin-top: 12px; }
</style>
