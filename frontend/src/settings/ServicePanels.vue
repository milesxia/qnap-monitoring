<script setup>
// 设置 → 集成: one row per service with a switch. On shows its panel on the home page, off hides it and
// keeps the key. A service that needs a key opens its form right below the row, nothing else to look for.
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { apiGet, apiPost, apiRequest } from '../lib/api.js'
import { confirmAction } from '../lib/confirm.js'
import { formatRelative } from '../lib/format.js'
import { useSession } from '../lib/session.js'
import { notify } from '../lib/toast.js'
import CardIcon from '../home/CardIcon.vue'
import ConnectionReport from './ConnectionReport.vue'
import './rows.css'

const LABELS = { api_key: 'API 密钥', token: '令牌', username: '用户名', password: '密码', client_id: 'Client ID', client_secret: 'Client Secret' }
const OWN_LABELS = { 'aria2.token': 'RPC 密钥', 'lucky.token': 'OpenToken', 'npm.username': '登录邮箱', 'pihole.password': '网页密码或 API 令牌', 'jackett.api_key': 'API Key', 'openlist.token': '管理员令牌', 'nextcloud.token': '服务器信息令牌', 'nextcloud.password': '应用密码' }
const { hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const route = useRoute()
const router = useRouter()
const data = reactive({ items: [], others: [], groups: [], loaded: false, error: '' })
const query = ref('')
const busy = reactive(new Set())
const form = reactive({ key: '', url: '', values: {}, entities: '', trust: false, error: '', report: null, testing: false })
let timer = 0

const label = (row, field) => OWN_LABELS[`${row.provider_id}.${field}`] || LABELS[field] || field
const matches = (row) => { const text = query.value.trim().toLowerCase(); return !text || [row.name, row.provider_name, row.container, row.provider_id].some((part) => String(part || '').toLowerCase().includes(text)) }
const here = computed(() => data.items.filter(matches))
const more = computed(() => data.groups.map((group) => ({ ...group, rows: data.others.filter((row) => row.group === group.id && matches(row)) })).filter((group) => group.rows.length))
const on = computed(() => data.items.filter((row) => row.enabled).length)
const waiting = computed(() => data.items.filter((row) => !row.enabled).length)
const either = (row) => ['openlist', 'nextcloud', 'nezha'].includes(row.provider_id)

async function load() {
  try {
    const found = await apiGet('/api/integrations/panels')
    Object.assign(data, { items: found.items, others: found.others, groups: found.groups, error: '' })
  } catch (failure) {
    data.error = failure.message
  } finally {
    data.loaded = true
  }
}

function status(row) {
  if (busy.has(row.key)) return ['muted', '正在连接…']
  if (!row.enabled) return row.instance_id ? ['muted', row.known_fields.length ? '已关闭，密钥还留着' : '已关闭'] : row.running === false ? ['muted', '容器没有运行'] : null
  if (row.state === 'offline') return ['bad', row.error || '连不上', row.error_code]
  if (row.state === 'unknown') return ['muted', '等待第一次读取']
  return ['ok', row.state === 'degraded' ? '部分数据没有读到' : '首页已显示']
}

async function edit(row, error = '', report = null) {
  const known = row.known_fields
  Object.assign(form, { key: row.key, url: row.url, values: Object.fromEntries(row.fields.map((field) => [field.key, ''])), entities: row.entities || '', trust: row.verify_tls === false, error, report, testing: false })
  await nextTick()
  const box = document.querySelector('.pn-form')
  if (!box) return
  box.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  const empty = [...box.querySelectorAll('input:not([type=checkbox])')].find((input) => !input.value && !known.includes(input.dataset.field))
  ;(empty || box.querySelector('input'))?.focus({ preventScroll: true })
}

async function flip(row, event) {
  const wanted = event.target.checked
  event.target.checked = row.enabled // the switch follows the service, not the finger
  if (busy.has(row.key)) return
  if (row.instance_id) return change(row, wanted)
  if (!wanted) return
  if (form.key === row.key) return submit(row)
  if (!row.url || row.fields.some((field) => field.required)) return edit(row)
  // No key needed as far as we know: just try. The form opens when the service disagrees.
  Object.assign(form, { url: row.url, values: {}, entities: '', trust: false })
  await connect(row)
}

async function change(row, enabled) {
  busy.add(row.key)
  try {
    const result = await apiPost(`/api/integrations/panels/${row.instance_id}/switch`, { enabled })
    if (result.error) notify(`${row.name} 已打开，但暂时读不到数据：${withCode(result.error.message, result.error.error_code)}`, 'error')
    else notify(enabled ? `首页已显示 ${row.name}` : `首页不再显示 ${row.name}`, 'ok')
    await load()
    const fresh = data.items.find((item) => item.instance_id === row.instance_id)
    if (fresh && result.error?.code === 'authentication_failed') edit(fresh, result.error.message)
    else if (!enabled && form.key === row.key) form.key = ''
  } catch (failure) {
    if (failure.code === 'credentials_required') edit(row)
    else notify(`没有成功：${failure.message}`, 'error')
  } finally {
    busy.delete(row.key)
  }
}

const withCode = (message, code) => (code ? `${message}（错误码 ${code}）` : message)
const bodyOf = (row) => ({ provider_id: row.provider_id, name: row.name, base_url: form.url.trim(), credentials: form.values, container: row.container || undefined, verify_tls: !form.trust, entities: row.provider_id === 'home_assistant' ? form.entities : undefined })

async function connect(row) {
  busy.add(row.key)
  form.error = ''
  form.report = null
  const body = bodyOf(row)
  try {
    if (row.instance_id) await apiRequest(`/api/integrations/panels/${row.instance_id}`, { method: 'PUT', body })
    else await apiPost('/api/integrations/panels', body)
    form.key = ''
    form.values = {}
    notify(`连接正常，首页已显示 ${row.name}`, 'ok')
    await load()
  } catch (failure) {
    const report = failure.detail?.report || null
    const message = report ? '' : withCode(failure.message, failure.detail?.error_code)
    if (form.key === row.key) Object.assign(form, { error: message, report })
    else await edit(row, message, report)
  } finally {
    busy.delete(row.key)
  }
}
const submit = (row) => connect(row)

// Tries what the form says and shows each step. Nothing is stored, the switch stays as it is.
async function probe(row) {
  Object.assign(form, { testing: true, error: '', report: null })
  try {
    const report = await apiPost(`/api/integrations/panels/test${row.instance_id ? `?instance_id=${encodeURIComponent(row.instance_id)}` : ''}`, bodyOf(row))
    if (form.key === row.key) form.report = report
  } catch (failure) {
    if (form.key === row.key) form.error = withCode(failure.message, failure.detail?.error_code)
  } finally {
    form.testing = false
  }
}
function adopt(row, better) {
  form.url = better.url
  return better.accepted ? connect(row) : probe(row)
}

async function remove(row) {
  if (!(await confirmAction({ title: `删除 ${row.name} 的连接？`, message: '会删除保存的地址和密钥，不影响服务本身。以后可以重新打开。', confirmLabel: '删除', danger: true }))) return
  try {
    await apiRequest(`/api/integrations/instances/${row.instance_id}`, { method: 'DELETE' })
    form.key = ''
    notify(`已删除 ${row.name} 的连接`, 'ok')
  } catch (failure) {
    notify(`删除失败：${failure.message}`, 'error')
  }
  await load()
}

onMounted(async () => {
  await load()
  const wanted = route.query.connect
  if (wanted) {
    const row = [...data.items, ...data.others].find((item) => item.provider_id === wanted && !item.enabled)
    router.replace({ query: {} })
    if (row && isAdmin.value) edit(row)
  }
  timer = window.setInterval(() => { if (!document.hidden && !busy.size) load() }, 15000)
})
onUnmounted(() => window.clearInterval(timer))
defineExpose({ load })
</script>

<template>
  <div class="pn">
    <div class="pn-top"><p v-if="!data.loaded">正在识别容器里的服务…</p><p v-else-if="data.items.length"><strong>{{ on }}</strong> <span>个面板已打开</span><template v-if="waiting"> · <strong>{{ waiting }}</strong> <span>个服务可以打开</span></template></p><p v-else>没有识别到能显示面板的容器，可以在下面手动打开。</p>
      <input v-model="query" type="search" class="admin-input" placeholder="搜索服务" aria-label="搜索服务" /></div>
    <p v-if="data.error" class="admin-error">{{ data.error }}</p>

    <template v-for="block in [{ id: 'here', name: '', rows: here }, ...more]" :key="block.id">
      <h3 v-if="block.id !== 'here'" class="pn-group">{{ block.name }}</h3>
      <ul v-if="block.rows.length" class="pn-list">
        <li v-for="row in block.rows" :key="row.key" class="pn-row" :class="{ open: form.key === row.key }">
          <div class="pn-line"><CardIcon :card="{ look: row.look, title: row.name }" :size="42" />
            <div class="pn-text"><p class="pn-name"><strong translate="no">{{ row.instance_id || row.container ? row.name : row.provider_name }}</strong><small v-if="(row.instance_id || row.container) && row.name.toLowerCase() !== row.provider_name.toLowerCase()">{{ row.provider_name }}</small></p>
              <p class="pn-note">{{ row.description }}</p>
              <p v-if="status(row)" class="pn-state" :data-tone="status(row)[0]"><i class="pn-dot" aria-hidden="true"></i><span>{{ status(row)[1] }}</span><code v-if="status(row)[2]" translate="no">{{ status(row)[2] }}</code><span v-if="row.enabled && row.seen" class="num">{{ formatRelative(row.seen) }}</span></p></div>
            <button v-if="isAdmin && row.instance_id" type="button" class="admin-button small" :aria-expanded="form.key === row.key" @click="form.key === row.key ? (form.key = '') : edit(row)">设置</button>
            <input type="checkbox" class="switch" role="switch" :checked="row.enabled" :disabled="!isAdmin || busy.has(row.key)" :aria-label="`在首页显示 ${row.name}`" @change="flip(row, $event)" /></div>

          <form v-if="form.key === row.key" class="pn-form" @submit.prevent="submit(row)">
            <p class="pn-help">{{ row.help }}</p>
            <label class="wide"><span>服务地址</span><input v-model="form.url" class="admin-input mono" data-field="url" required inputmode="url" spellcheck="false" autocomplete="off" placeholder="http://192.168.1.10:8096" /><small>填局域网地址，不要填 localhost。从浏览器地址栏整段复制过来也行。</small></label>
            <label v-for="field in row.fields" :key="field.key"><span>{{ label(row, field.key) }}<small v-if="!field.required || (either(row) && field.key === 'token')">可以不填</small></span><input v-model="form.values[field.key]" class="admin-input" :type="field.secret ? 'password' : 'text'" :data-field="field.key" :autocomplete="field.secret ? 'new-password' : 'off'" spellcheck="false" :placeholder="row.known_fields.includes(field.key) ? '已保存，不改就留空' : ''" /></label>
            <label v-if="row.provider_id === 'home_assistant'" class="wide"><span>要显示的实体<small>可以不填</small></span><input v-model="form.entities" class="admin-input mono" data-field="entities" spellcheck="false" autocomplete="off" placeholder="sensor.living_room_temperature, light.desk" /><small>用逗号隔开。不填就显示温度、湿度这类传感器。</small></label>
            <label v-if="/^https:/i.test(form.url)" class="pn-check wide"><input v-model="form.trust" type="checkbox" /><span>接受自签名证书</span></label>
            <p v-if="form.error" class="admin-error wide" role="alert">{{ form.error }}</p>
            <ConnectionReport v-if="form.report" class="wide" :report="form.report" :busy="busy.has(row.key) || form.testing" @adopt="adopt(row, $event)" />
            <div class="pn-actions wide"><button v-if="row.instance_id" type="button" class="admin-button danger" @click="remove(row)">删除连接</button><button type="button" class="admin-button" @click="form.key = ''">取消</button><button type="button" class="admin-button" data-act="test" :disabled="busy.has(row.key) || form.testing || !form.url.trim()" @click="probe(row)">{{ form.testing ? '正在测试' : '测试连接' }}</button><button type="submit" class="admin-button primary" :disabled="busy.has(row.key) || form.testing">{{ busy.has(row.key) ? '正在连接' : row.enabled ? '保存' : '连接并打开' }}</button></div>
          </form>
        </li>
      </ul>
    </template>
    <p v-if="data.loaded && query && !here.length && !more.length" class="admin-empty">没有找到。只想检查是否在线的服务，可以在“全部连接”里用“通用 HTTP 服务”添加。</p>
  </div>
</template>

<style>
.pn-top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px 20px; margin: 4px 0 10px; } .pn-top p { font-size: 15px; } .pn-top input { width: min(100%, 240px); }
.pn-group { margin: 30px 0 4px; font-size: 14px; font-weight: 600; color: var(--skin-muted); }
.pn-list { margin: 0; padding: 0; list-style: none; } .pn-row + .pn-row { border-top: 1px solid var(--skin-border-soft); }
.pn-line { display: flex; align-items: center; gap: 16px; min-height: 84px; padding: 12px 0; } .pn-text { flex: 1; min-width: 0; } .pn-line .switch { flex: none; }
.pn-name { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 10px; } .pn-name strong { min-width: 0; overflow-wrap: anywhere; font-size: 16px; font-weight: 600; } .pn-name small { font-size: 13px; color: var(--skin-muted); }
.pn-note { font-size: 14px; line-height: 1.5; color: var(--skin-muted); }
.pn-state { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 3px; font-size: 13px; color: var(--skin-muted); } .pn-state[data-tone="ok"] { color: var(--ok); } .pn-state[data-tone="bad"] { color: var(--bad); } .pn-state .num { color: var(--skin-muted); }
.pn-state code { font-family: var(--font-mono); font-size: 12px; } .pn-dot { flex: none; width: 8px; height: 8px; border-radius: 50%; background: currentColor; }
.pn-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 18px; margin: 0 0 18px 58px; padding: 18px 20px 20px; border-radius: min(var(--skin-radius), 20px); background: var(--skin-nav-active); animation: pn-open .28s ease; } .pn-form .wide, .pn-help, .pn-actions { grid-column: 1 / -1; }
.pn-form label { display: grid; align-content: start; gap: 6px; font-size: 14px; } .pn-form label > span { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; font-weight: 500; } .pn-form small { font-size: 13px; font-weight: 400; color: var(--skin-muted); } .pn-help { font-size: 14px; line-height: 1.6; }
.pn-form .admin-input { width: 100%; } .pn-form .pn-check { display: flex; align-items: center; gap: 10px; } .pn-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 10px; } .pn-actions .danger { margin-right: auto; }
@keyframes pn-open { from { opacity: 0; transform: translateY(-6px); } }
:root[data-motion="off"] .pn-form { animation: none; }
:root[data-design="grid"] .pn-form { border-radius: 0; border: 1px solid var(--skin-border); background: none; }
@media (max-width: 760px) { .pn-row.open .pn-note { -webkit-line-clamp: none !important; } .pn-line { gap: 12px; min-height: 76px; } .pn-form { grid-template-columns: minmax(0, 1fr); margin-left: 0; padding: 16px; } .pn-note { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; } .pn-line .admin-button.small { min-height: 40px; } .pn-actions .admin-button { min-height: 44px; } }
</style>
