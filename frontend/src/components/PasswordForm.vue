<script setup>
import { reactive } from 'vue'
import { apiPost } from '../lib/api.js'
import { notify } from '../lib/toast.js'

const emit = defineEmits(['changed'])
const form = reactive({ current: '', next: '', repeat: '', busy: false, error: '' })

async function submit() {
  form.error = ''
  if (form.next !== form.repeat) {
    form.error = '两次输入的新密码不一样。'
    return
  }
  form.busy = true
  try {
    await apiPost('/api/auth/change-password', { current_password: form.current, new_password: form.next })
    Object.assign(form, { current: '', next: '', repeat: '' })
    notify('密码已修改')
    emit('changed')
  } catch (failure) {
    form.error = failure.message
  } finally {
    form.busy = false
  }
}
</script>

<template>
  <form class="password-form" @submit.prevent="submit">
    <label>当前密码<input v-model="form.current" type="password" autocomplete="current-password" required /></label>
    <label>新密码（至少 10 位）<input v-model="form.next" type="password" autocomplete="new-password" minlength="10" required /></label>
    <label>再输入一次新密码<input v-model="form.repeat" type="password" autocomplete="new-password" minlength="10" required /></label>
    <p v-if="form.error" class="error-box" role="alert">{{ form.error }}</p>
    <button type="submit" class="primary" :disabled="form.busy">{{ form.busy ? '正在保存' : '修改密码' }}</button>
  </form>
</template>
