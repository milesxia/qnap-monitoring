<script setup>
import { computed, onMounted, reactive } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { formatDateTime } from '../../lib/format.js'
import { notify } from '../../lib/toast.js'

const emit = defineEmits(['scanned'])
const state = reactive({ loaded: false, error: '', saving: false, scanning: false, form: { enabled: true, scan_interval_seconds: 300, group_name: '容器', remote_nodes: true }, last: null })
const INTERVALS = [[60, '1 分钟'], [300, '5 分钟'], [900, '15 分钟'], [1800, '30 分钟'], [3600, '1 小时']]
const summary = computed(() => {
  const last = state.last
  if (!last) return ['还没有扫描过。']
  const parts = [`新建 ${last.created.length} 张`, `关联 ${last.linked.length} 张`]
  if (last.removed) parts.push(`${last.removed} 个容器已不在`)
  if (last.restored) parts.push(`${last.restored} 个容器已恢复`)
  if (last.errors?.length) parts.push(`${last.errors.length} 个错误`)
  return parts
})

function apply(result) {
  Object.assign(state.form, result.settings)
  state.last = result.last_result
  state.loaded = true
}

async function load() {
  try {
    apply(await apiGet('/api/navigation/auto-cards'))
    state.error = ''
  } catch (failure) {
    state.error = failure.message
  }
}

async function save() {
  state.saving = true
  try {
    apply(await apiRequest('/api/navigation/auto-cards', { method: 'PUT', body: { ...state.form } }))
    notify('已保存自动容器卡片设置', 'ok')
  } catch (failure) {
    notify(`保存失败：${failure.message}`, 'error')
  } finally {
    state.saving = false
  }
}

async function scan() {
  state.scanning = true
  try {
    apply(await apiPost('/api/navigation/auto-cards/scan', {}))
    emit('scanned')
  } catch (failure) {
    notify(`扫描失败：${failure.message}`, 'error')
  } finally {
    state.scanning = false
  }
}

onMounted(load)
</script>

<template>
  <section class="drawer-section auto-cards">
    <h2>自动容器卡片</h2>
    <p class="admin-hint">定时扫描本机和远程节点的容器，给有端口映射的容器自动建卡片，每个节点放进各自的分组。你改过、隐藏或删掉的卡片，以后扫描不会再改动或重新出现；容器删除后卡片标记为“已不在”，不会自动删除；地址相同的已有卡片（比如从 Docker-Panel 导入的）会直接关联，不重复建。</p>
    <p v-if="state.error" class="admin-error">{{ state.error }}</p>
    <template v-if="state.loaded">
      <div class="auto-cards-form">
        <label class="form-check"><input v-model="state.form.enabled" type="checkbox" /> 自动建卡片</label>
        <label class="form-check"><input v-model="state.form.remote_nodes" type="checkbox" /> 包括远程节点</label>
        <label class="form-field">本机分组名称<input v-model="state.form.group_name" class="admin-input" type="text" maxlength="64" /></label>
        <label class="form-field">扫描间隔
          <select v-model.number="state.form.scan_interval_seconds" class="admin-select">
            <option v-for="[value, label] in INTERVALS" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
      </div>
      <p class="cell-sub">远程节点的分组叫“节点名 + 本机分组名称”。</p>
      <div class="admin-actions">
        <button type="button" class="admin-button primary" :disabled="state.saving" @click="save">{{ state.saving ? '正在保存' : '保存' }}</button>
        <button type="button" class="admin-button" :disabled="state.scanning" @click="scan">{{ state.scanning ? '正在扫描' : '立即扫描' }}</button>
      </div>
      <p class="cell-sub">上次扫描：<span>{{ state.last ? formatDateTime(state.last.started_at) : '—' }}</span> · <template v-for="(part, index) in summary" :key="part"><span v-if="index">，</span><span>{{ part }}</span></template></p>
      <ul v-if="state.last?.created?.length || state.last?.linked?.length" class="plain-list cell-sub">
        <li v-for="item in state.last.created" :key="'c' + item.card_id"><span>新建：</span><span translate="no">{{ item.name }}</span></li>
        <li v-for="item in state.last.linked" :key="'l' + item.name"><span>关联：</span><span translate="no">{{ item.name }} → {{ item.card }}</span></li>
      </ul>
    </template>
  </section>
</template>

<style scoped>
.auto-cards-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px 16px; align-items: end; margin: 10px 0; }
</style>
