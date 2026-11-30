<script setup>
import { computed, onMounted, ref } from 'vue'
import { apiGet, apiPost } from '../../lib/api.js'
import { notify } from '../../lib/toast.js'

const creds = defineModel({ type: Object, required: true })
const props = defineProps({ suggestedName: { type: String, default: '' } })
const keys = ref([])
const generating = ref(false)
const error = ref('')
const selected = computed(() => keys.value.find((key) => key.key_id === creds.value.key_id) || null)

async function loadKeys() {
  try {
    keys.value = (await apiGet('/api/ssh-keys'))?.items || []
  } catch (failure) {
    error.value = failure.message
  }
}

async function generate() {
  generating.value = true
  error.value = ''
  try {
    const base = (props.suggestedName || '').trim() || 'SSH 节点'
    const item = await apiPost('/api/ssh-keys', { name: `${base.slice(0, 90)} 密钥` })
    keys.value = [item, ...keys.value]
    creds.value.key_id = item.key_id
  } catch (failure) {
    error.value = failure.message
  } finally {
    generating.value = false
  }
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text)
    notify('已复制到剪贴板', 'ok')
  } catch {
    notify('无法自动复制，请手动选中命令复制。', 'warn')
  }
}

onMounted(loadKeys)
</script>

<template>
  <label class="form-field">认证方式
    <select v-model="creds.mode" class="admin-select">
      <option value="managed">面板生成的密钥（推荐）</option>
      <option value="key">粘贴已有私钥</option>
      <option value="password">密码</option>
    </select>
  </label>
  <template v-if="creds.mode === 'managed'">
    <label class="form-field">密钥
      <select v-model="creds.key_id" class="admin-select">
        <option value="" disabled>{{ keys.length ? '选择一把密钥' : '还没有密钥，请先生成' }}</option>
        <option v-for="key in keys" :key="key.key_id" :value="key.key_id">{{ key.name }}</option>
      </select>
    </label>
    <div class="form-field wide">
      <div class="admin-actions">
        <button type="button" class="admin-button" :disabled="generating" @click="generate">{{ generating ? '正在生成' : '生成新密钥' }}</button>
        <span v-if="selected" class="cell-sub mono">{{ selected.fingerprint }}</span>
      </div>
    </div>
    <div v-if="selected" class="form-field wide">
      <span>在目标主机上，用要登录的那个用户运行下面的命令，把这把公钥加入授权列表：</span>
      <pre class="log-view command">{{ selected.install_command }}</pre>
      <div class="admin-actions"><button type="button" class="admin-button small" @click="copy(selected.install_command)">复制命令</button></div>
    </div>
  </template>
  <template v-else-if="creds.mode === 'key'">
    <label class="form-field wide">私钥<textarea v-model="creds.private_key" class="admin-textarea" required spellcheck="false" autocomplete="off" placeholder="粘贴以 -----BEGIN 开头的私钥"></textarea></label>
    <label class="form-field">私钥口令（可选）<input v-model="creds.passphrase" class="admin-input" type="password" autocomplete="off" /></label>
  </template>
  <label v-else class="form-field">密码<input v-model="creds.password" class="admin-input" type="password" required autocomplete="off" /></label>
  <p v-if="error" class="admin-error wide">{{ error }}</p>
</template>
