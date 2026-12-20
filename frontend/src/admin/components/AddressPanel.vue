<script setup>
import { onMounted, reactive } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { notify } from '../../lib/toast.js'

const state = reactive({ loaded: false, error: '', saving: false, busy: '', form: {}, tokenConfigured: false, token: '', result: '' })

function fill(policy) {
  state.form = {
    internal_host: policy.internal_host || '', internal_scheme: policy.internal_scheme || 'http',
    external_base_url: policy.external_base_url || '', lucky_enabled: Boolean(policy.lucky_enabled),
    lucky_base_url: policy.lucky_base_url || '', lucky_sync_interval_seconds: policy.lucky_sync_interval_seconds || 30,
  }
  state.tokenConfigured = Boolean(policy.lucky_token_configured)
  state.status = policy.lucky_last_sync_status
  state.loaded = true
}

async function load() {
  try {
    fill((await apiGet('/api/navigation/address-policy/local')).policy)
    state.error = ''
  } catch (failure) {
    state.error = failure.message
  }
}

async function save() {
  state.saving = true
  try {
    const body = { ...state.form, internal_host: state.form.internal_host || null, external_base_url: state.form.external_base_url || null, lucky_base_url: state.form.lucky_base_url || null }
    if (state.token) body.lucky_token = state.token
    fill((await apiRequest('/api/navigation/address-policy/local', { method: 'PUT', body })).policy)
    state.token = ''
    notify('已保存地址设置', 'ok')
  } catch (failure) {
    notify(`保存失败：${failure.message}`, 'error')
  } finally {
    state.saving = false
  }
}

async function run(kind) {
  state.busy = kind
  state.result = ''
  try {
    if (kind === 'test') {
      const result = await apiPost('/api/navigation/lucky/test', {})
      state.result = result.ok ? 'Lucky 连接正常，OpenToken 有效。' : 'Lucky 连接失败。'
    } else if (kind === 'sync') {
      const result = await apiPost('/api/navigation/lucky/sync', { apply: true })
      state.result = `已同步：更新了 ${result.updated || 0} 张卡片的外网地址。`
    } else {
      const result = await apiPost('/api/navigation/addressing/refresh-internal', { apply: true })
      state.result = `已更新 ${result.updated || 0} 张卡片的内网地址，跳过 ${result.skipped || 0} 张。`
    }
  } catch (failure) {
    state.result = `失败：${failure.message}`
  } finally {
    state.busy = ''
  }
}

onMounted(load)
</script>

<template>
  <section class="drawer-section">
    <h2>自动地址与 Lucky</h2>
    <p class="admin-hint">容器卡片的内网地址用“NAS 内网地址 + 端口”自动生成；外网地址可以从 Lucky 的反向代理规则自动对应。卡片上手动改过的地址不会被覆盖。</p>
    <p v-if="state.error" class="admin-error">{{ state.error }}</p>
    <template v-if="state.loaded">
      <div class="address-form">
        <label class="form-field">NAS 内网地址<input v-model.trim="state.form.internal_host" class="admin-input mono" type="text" placeholder="例如 192.168.2.210" /></label>
        <label class="form-field">内网协议
          <select v-model="state.form.internal_scheme" class="admin-select"><option value="http">http</option><option value="https">https</option></select>
        </label>
        <label class="form-field wide">外网基础地址（可选）<input v-model.trim="state.form.external_base_url" class="admin-input mono" type="text" placeholder="例如 https://nas.example.com" /></label>
      </div>
      <h3>Lucky</h3>
      <div class="address-form">
        <label class="form-check"><input v-model="state.form.lucky_enabled" type="checkbox" /> 用 Lucky 生成外网地址</label>
        <label class="form-field wide">Lucky 地址<input v-model.trim="state.form.lucky_base_url" class="admin-input mono" type="text" placeholder="例如 http://192.168.2.210:16601" /></label>
        <label class="form-field wide">OpenToken<input v-model="state.token" class="admin-input mono" type="password" autocomplete="off" :placeholder="state.tokenConfigured ? '已设置，留空不修改' : '在 Lucky 的设置里复制'" /></label>
        <label class="form-field">同步间隔（秒）<input v-model.number="state.form.lucky_sync_interval_seconds" class="admin-input" type="number" min="30" max="86400" /></label>
      </div>
      <div class="admin-actions">
        <button type="button" class="admin-button primary" :disabled="state.saving" @click="save">{{ state.saving ? '正在保存' : '保存' }}</button>
        <button type="button" class="admin-button" :disabled="Boolean(state.busy) || !state.form.internal_host" @click="run('internal')">{{ state.busy === 'internal' ? '正在更新' : '更新内网地址' }}</button>
        <button type="button" class="admin-button" :disabled="Boolean(state.busy) || !state.tokenConfigured" @click="run('test')">{{ state.busy === 'test' ? '正在测试' : '测试 Lucky' }}</button>
        <button type="button" class="admin-button" :disabled="Boolean(state.busy) || !state.tokenConfigured || !state.form.lucky_enabled" @click="run('sync')">{{ state.busy === 'sync' ? '正在同步' : '从 Lucky 同步外网地址' }}</button>
      </div>
      <p v-if="state.result" class="admin-hint">{{ state.result }}</p>
    </template>
  </section>
</template>

<style scoped>
.address-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px 14px; align-items: end; margin: 10px 0; }
.address-form .wide { grid-column: span 2; }
h3 { margin: 14px 0 0; font-size: 14px; }
@media (max-width: 560px) { .address-form .wide { grid-column: auto; } }
</style>
