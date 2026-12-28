<script setup>
import { reactive } from 'vue'
import { useSession } from '../lib/session.js'
import LanguageSwitch from '../components/LanguageSwitch.vue'

const { login } = useSession()
const form = reactive({ username: 'qnap', password: '', busy: false, error: '' })

async function submit() {
  form.busy = true
  form.error = ''
  try {
    await login(form.username, form.password)
  } catch (failure) {
    form.error = failure.message
  } finally {
    form.password = ''
    form.busy = false
  }
}
</script>

<template>
  <div class="center-screen">
    <form class="gate login" @submit.prevent="submit">
      <h1 translate="no">QNAP Monitoring</h1>
      <label>用户名<input v-model.trim="form.username" name="username" autocomplete="username" required /></label>
      <label>密码<input v-model="form.password" name="password" type="password" autocomplete="current-password" required autofocus /></label>
      <p v-if="form.error" class="error-box" role="alert">{{ form.error }}</p>
      <button type="submit" class="primary" :disabled="form.busy">{{ form.busy ? '正在登录' : '登录' }}</button>
      <LanguageSwitch />
    </form>
  </div>
</template>
