<script setup>
import { onMounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { apiGet, apiRequest } from '../lib/api.js'
import { formatDateTime } from '../lib/format.js'
import { useSession } from '../lib/session.js'
import { notify } from '../lib/toast.js'
import SelfCheck from './SelfCheck.vue'

const { hasRole } = useSession()
const status = ref(null)
const update = ref(null)
const state = reactive({ name: '', error: '', saving: false, checking: false })

async function load() {
  try {
    status.value = await apiGet('/api/system/status')
    state.name = status.value.device_name || ''
    state.error = ''
  } catch (failure) {
    state.error = failure.message
  }
}
async function check(refresh = false) {
  if (!hasRole('admin')) return
  state.checking = true
  try {
    update.value = await apiGet(`/api/system/update-check${refresh ? '?refresh=true' : ''}`)
  } catch {
    update.value = null
  } finally {
    state.checking = false
  }
}
async function save() {
  state.saving = true
  try {
    await apiRequest('/api/system/settings', { method: 'PUT', body: { device_name: state.name.trim() } })
    notify('已保存设备名称')
    await load()
  } catch (failure) {
    notify(`保存失败：${failure.message}`, 'error')
  } finally {
    state.saving = false
  }
}
onMounted(() => { load(); check() })
</script>

<template>
  <div>
    <p v-if="state.error" class="error-box">{{ state.error }}</p>
    <section v-if="status" class="panel setting-rows">
      <form class="setting-row" @submit.prevent="save"><span><strong>设备名称</strong><small>显示在左上角和浏览器标签上。</small></span><span class="setting-inline"><input v-model="state.name" maxlength="80" required aria-label="设备名称" /><button type="submit" class="primary" :disabled="state.saving || !state.name.trim() || state.name.trim() === status.device_name">保存</button></span></form>
      <div class="setting-row"><span><strong>面板版本</strong><small v-if="update?.update_available">有新版本 {{ update.latest }}。把镜像版本改成它，重新创建容器即可升级，数据会保留。升级前建议先下载一份备份。</small><small v-else-if="update">已是最新版本。</small></span><span class="setting-inline"><b class="num" translate="no">{{ status.version }}</b><a v-if="update?.update_available" class="ghost" :href="update.tags_url" target="_blank" rel="noopener noreferrer">查看版本</a><button v-else-if="hasRole('admin')" type="button" class="ghost" :disabled="state.checking" @click="check(true)">{{ state.checking ? '正在检查' : '检查更新' }}</button></span></div>
      <div class="setting-row"><span><strong>备份与恢复</strong><small>生成加密备份，或者用备份恢复设置和历史数据。</small></span><RouterLink class="ghost" to="/settings/security">打开</RouterLink></div>
      <div class="setting-row"><span><strong>服务器时间</strong></span><b class="num">{{ formatDateTime(status.server_time) }}</b></div>
    </section>
    <SelfCheck v-if="hasRole('operator')" :version="status?.version" />
  </div>
</template>
