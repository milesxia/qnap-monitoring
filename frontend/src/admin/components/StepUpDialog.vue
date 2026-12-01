<script setup>
import { ref, watch } from 'vue'
import { apiPost } from '../../lib/api.js'
import AdminDialog from './AdminDialog.vue'

const props = defineProps({ open: Boolean, reason: { type: String, default: '' } })
const emit = defineEmits(['close', 'done'])
const password = ref('')
const busy = ref(false)
const error = ref('')

watch(() => props.open, (open) => {
  if (open) {
    password.value = ''
    error.value = ''
  }
})

async function submit() {
  busy.value = true
  error.value = ''
  try {
    await apiPost('/api/auth/step-up', { password: password.value })
    password.value = ''
    emit('done')
  } catch (failure) {
    error.value = failure.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AdminDialog :open="open" title="再次输入密码" @close="emit('close')">
    <p>{{ reason || '这项操作需要确认是你本人。验证通过后 10 分钟内不用再次输入。' }}</p>
    <form class="form-grid" @submit.prevent="submit">
      <label class="form-field wide">当前密码<input v-model="password" class="admin-input" type="password" required autocomplete="current-password" /></label>
      <p v-if="error" class="admin-error wide">{{ error }}</p>
      <div class="admin-actions admin-dialog-actions wide">
        <button type="button" class="admin-button" @click="emit('close')">取消</button>
        <button type="submit" class="admin-button primary" :disabled="busy || !password">{{ busy ? '正在验证' : '确认' }}</button>
      </div>
    </form>
  </AdminDialog>
</template>
