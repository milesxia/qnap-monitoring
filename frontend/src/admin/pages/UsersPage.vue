<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { describeAgent, formatDateTime, formatRelative, strongPassword } from '../../lib/format.js'
import { ROLE_NAMES, useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'

const ROLES = ['viewer', 'operator', 'admin']
const ROLE_HINTS = { viewer: '只能查看，不能操作。', operator: '可以操作容器和远程节点，不能管理用户和设置。', admin: '可以管理用户、节点和全部设置。' }

const { user: me, hasRole } = useSession()
const isAdmin = computed(() => hasRole('admin'))
const users = ref([])
const loaded = ref(false)
const listError = ref('')
const current = ref(null)
const sessions = ref([])
const sessionsError = ref('')
const create = reactive({ open: false, username: '', role: 'viewer', password: '', busy: false, error: '' })
const reset = reactive({ open: false, target: null, password: '', busy: false, error: '' })
const tab = ref('accounts')
const displays = reactive({ items: [], loaded: false, error: '' })
const newDisplay = reactive({ open: false, name: '', user_id: null, busy: false, error: '', url: '' })

const summary = computed(() => {
  if (!isAdmin.value) return '用户与权限'
  if (!loaded.value) return '正在读取用户…'
  const admins = users.value.filter((item) => item.role === 'admin' && item.enabled).length
  return `${users.value.length} 个账号，其中 ${admins} 个管理员。`
})

function statusOf(item) {
  if (!item.enabled) return { tone: 'muted', label: '已停用' }
  if (item.must_change_password) return { tone: 'warn', label: '待修改密码' }
  return { tone: 'ok', label: '正常' }
}

async function loadUsers() {
  if (!isAdmin.value) return
  try {
    users.value = (await apiGet('/api/users'))?.users || []
    listError.value = ''
    if (current.value) current.value = users.value.find((item) => item.id === current.value.id) || null
  } catch (failure) {
    listError.value = failure.message
  } finally {
    loaded.value = true
  }
}

async function openUser(item) {
  current.value = item
  sessions.value = []
  sessionsError.value = ''
  try {
    sessions.value = (await apiGet(`/api/users/${item.id}/sessions`))?.sessions || []
  } catch (failure) {
    sessionsError.value = failure.message
  }
}

async function updateUser(item, changes, successText) {
  try {
    await apiRequest(`/api/users/${item.id}`, { method: 'PUT', body: changes })
    notify(successText, 'ok')
  } catch (failure) {
    notify(`修改失败：${failure.message}`, 'error')
  }
  await loadUsers()
}

async function changeRole(item, role) {
  if (role === item.role) return
  if (item.id === me.value?.id && role !== 'admin') {
    const ok = await confirmAction({ title: '降低你自己的权限？', message: '保存后你将不能再管理用户和设置，需要请其他管理员恢复。', confirmLabel: '降低权限', danger: true })
    if (!ok) return
  }
  await updateUser(item, { role }, `已把 ${item.username} 的角色改为${ROLE_NAMES[role]}`)
}

async function toggleEnabled(item) {
  if (item.enabled) {
    const ok = await confirmAction({ title: `停用 ${item.username}？`, message: '停用后这个账号会立即在所有设备上失效，也不能再登录。可以随时重新启用。', confirmLabel: '停用', danger: true })
    if (!ok) return
  }
  await updateUser(item, { enabled: !item.enabled }, item.enabled ? `已停用 ${item.username}` : `已启用 ${item.username}`)
  if (current.value) openUser(current.value)
}

async function forceSignOut(item) {
  const self = item.id === me.value?.id
  const ok = await confirmAction({
    title: self ? '退出你在其他设备上的登录？' : `让 ${item.username} 在所有设备上退出？`,
    message: self ? '当前这台设备会保持登录。' : '对方需要重新输入密码才能登录。适合在设备丢失或怀疑密码泄露时使用。',
    confirmLabel: '全部退出',
    danger: true,
  })
  if (!ok) return
  try {
    const result = await apiPost(`/api/users/${item.id}/sessions/revoke-all`)
    notify(`已退出 ${result?.revoked ?? 0} 个登录`, 'ok')
  } catch (failure) {
    notify(`操作失败：${failure.message}`, 'error')
  }
  openUser(item)
}

async function deleteUser(item) {
  const ok = await confirmAction({ title: `删除账号 ${item.username}？`, message: '删除后无法恢复，这个账号的个人布局和外观设置也会一并删除。如果只是暂时不让对方使用，可以改为停用。', confirmLabel: '删除', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/users/${item.id}`, { method: 'DELETE' })
    notify(`已删除 ${item.username}`, 'ok')
    current.value = null
  } catch (failure) {
    notify(`删除失败：${failure.message}`, 'error')
  }
  await loadUsers()
}

function openCreate() {
  Object.assign(create, { open: true, username: '', role: 'viewer', password: strongPassword(), busy: false, error: '' })
}

async function submitCreate() {
  create.busy = true
  create.error = ''
  try {
    const result = await apiPost('/api/users', { username: create.username.trim(), role: create.role, password: create.password })
    notify(`已创建 ${result.user.username}，对方首次登录时需要修改密码`, 'ok')
    create.open = false
    await loadUsers()
  } catch (failure) {
    create.error = failure.message
  } finally {
    create.busy = false
  }
}

function openReset(item) {
  Object.assign(reset, { open: true, target: item, password: strongPassword(), busy: false, error: '' })
}

async function submitReset() {
  reset.busy = true
  reset.error = ''
  try {
    await apiPost(`/api/users/${reset.target.id}/reset-password`, { password: reset.password })
    notify(`已重置 ${reset.target.username} 的密码，对方的所有登录已失效`, 'ok')
    reset.open = false
    await loadUsers()
    if (current.value) openUser(current.value)
  } catch (failure) {
    reset.error = failure.message
  } finally {
    reset.busy = false
  }
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    notify('已复制到剪贴板', 'ok')
  } catch {
    notify('无法自动复制，请手动选中复制。', 'warn')
  }
}

async function loadDisplays() {
  try {
    displays.items = (await apiGet('/api/display-links'))?.items || []
    displays.error = ''
  } catch (failure) {
    displays.error = failure.message
  } finally {
    displays.loaded = true
  }
}

function showTab(key) {
  tab.value = key
  if (key === 'displays' && !displays.loaded) loadDisplays()
}

function openNewDisplay() {
  const viewer = users.value.find((item) => item.role === 'viewer' && item.enabled)
  Object.assign(newDisplay, { open: true, name: '', user_id: viewer?.id ?? me.value?.id ?? null, busy: false, error: '', url: '' })
}

async function submitNewDisplay() {
  newDisplay.busy = true
  newDisplay.error = ''
  try {
    const result = await apiPost('/api/display-links', { name: newDisplay.name.trim(), user_id: Number(newDisplay.user_id) })
    newDisplay.url = `${window.location.origin}${result.path}`
    await loadDisplays()
  } catch (failure) {
    newDisplay.error = failure.message
  } finally {
    newDisplay.busy = false
  }
}

function closeNewDisplay() {
  newDisplay.open = false
  newDisplay.url = ''
}

async function revokeDisplay(item) {
  const ok = await confirmAction({ title: `吊销展示链接 ${item.name}？`, message: '使用这条链接的屏幕会立即退出展示模式。之后需要重新生成链接才能再次使用。', confirmLabel: '吊销', danger: true })
  if (!ok) return
  try {
    await apiRequest(`/api/display-links/${item.link_id}`, { method: 'DELETE' })
    notify(`已吊销 ${item.name}`, 'ok')
  } catch (failure) {
    notify(`吊销失败：${failure.message}`, 'error')
  }
  await loadDisplays()
}

onMounted(loadUsers)
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <p class="page-lead">{{ summary }}</p>
      <div v-if="isAdmin" class="admin-actions">
        <button v-if="tab === 'accounts'" type="button" class="admin-button primary" @click="openCreate">新建用户</button>
        <button v-else type="button" class="admin-button primary" @click="openNewDisplay">新建展示链接</button>
        <button type="button" class="admin-button" @click="tab === 'accounts' ? loadUsers() : loadDisplays()">刷新</button>
      </div>
    </section>
    <div v-if="isAdmin" class="admin-toolbar">
      <div class="admin-segmented" role="tablist" aria-label="用户与权限">
        <button type="button" role="tab" :aria-selected="tab === 'accounts'" @click="showTab('accounts')">账号</button>
        <button type="button" role="tab" :aria-selected="tab === 'displays'" @click="showTab('displays')">展示链接</button>
      </div>
    </div>
    <p v-if="!isAdmin" class="admin-hint">只有管理员可以管理用户。你自己的密码和登录设备可以在右上角头像菜单的“密码和登录设备”里管理。</p>
    <p v-if="listError" class="admin-error">{{ listError }}</p>

    <template v-if="isAdmin && tab === 'displays'">
      <p class="admin-hint">展示链接用于墙上的平板或电视：只能在局域网内打开，以只读的查看者身份长期显示首页，不会因为会话过期而掉线。屏幕会显示所绑定账号可见的卡片。</p>
      <p v-if="displays.error" class="admin-error">{{ displays.error }}</p>
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>名称</th><th>绑定账号</th><th class="hide-narrow">在线屏幕</th><th class="hide-narrow">最近使用</th><th><span class="sr-only">操作</span></th></tr></thead>
          <tbody>
            <tr v-for="item in displays.items" :key="item.link_id">
              <td><strong>{{ item.name }}</strong><span class="cell-sub">由 {{ item.created_by || '—' }} 创建于 {{ formatDateTime(item.created_at) }}</span></td>
              <td>{{ item.username }}</td>
              <td class="hide-narrow">{{ item.active_sessions }}</td>
              <td class="hide-narrow">{{ item.last_used_at ? `${formatRelative(item.last_used_at)}，${item.last_address || '未知地址'}` : '尚未使用' }}</td>
              <td class="cell-actions"><div class="row-actions"><button type="button" class="admin-button small danger" @click="revokeDisplay(item)">吊销</button></div></td>
            </tr>
            <tr v-if="displays.loaded && !displays.items.length && !displays.error"><td colspan="5" class="admin-empty">还没有展示链接。</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <div v-if="isAdmin && tab === 'accounts'" class="admin-table-wrap">
      <table class="admin-table">
        <thead><tr><th>用户名</th><th>状态</th><th>角色</th><th class="hide-narrow">最近登录</th><th class="hide-narrow">创建于</th></tr></thead>
        <tbody>
          <tr v-for="item in users" :key="item.id" class="selectable" :aria-selected="current?.id === item.id" @click="openUser(item)">
            <td><strong>{{ item.username }}</strong> <span v-if="item.id === me?.id" class="chip">当前账号</span></td>
            <td><span class="tone-label" :data-tone="statusOf(item).tone">{{ statusOf(item).label }}</span></td>
            <td>{{ ROLE_NAMES[item.role] || item.role }}</td>
            <td class="hide-narrow">{{ formatRelative(item.last_login_at) }}</td>
            <td class="hide-narrow">{{ formatDateTime(item.created_at) }}</td>
          </tr>
          <tr v-if="loaded && !users.length && !listError"><td colspan="5" class="admin-empty">还没有用户。</td></tr>
        </tbody>
      </table>
    </div>

    <aside v-if="current" class="admin-drawer" role="dialog" :aria-label="`用户 ${current.username}`">
      <header>
        <div class="grow">
          <h2>{{ current.username }}</h2>
          <span class="tone-label" :data-tone="statusOf(current).tone">{{ statusOf(current).label }}</span>
        </div>
        <button type="button" class="admin-button small" @click="current = null">关闭</button>
      </header>
      <div class="drawer-body">
        <section class="drawer-section">
          <h3>角色</h3>
          <div class="admin-segmented" role="group" aria-label="角色">
            <button v-for="role in ROLES" :key="role" type="button" :aria-pressed="current.role === role" @click="changeRole(current, role)">{{ ROLE_NAMES[role] }}</button>
          </div>
          <p class="admin-hint drawer-section">{{ ROLE_HINTS[current.role] }}</p>
        </section>
        <section class="drawer-section">
          <h3>账号</h3>
          <dl class="kv">
            <dt>创建于</dt><dd>{{ formatDateTime(current.created_at) }}</dd>
            <dt>最近登录</dt><dd>{{ formatDateTime(current.last_login_at) }}</dd>
          </dl>
          <div class="admin-actions drawer-section">
            <button type="button" class="admin-button small" @click="openReset(current)">重置密码</button>
            <template v-if="current.id !== me?.id">
              <button type="button" class="admin-button small" @click="toggleEnabled(current)">{{ current.enabled ? '停用账号' : '启用账号' }}</button>
              <button type="button" class="admin-button small danger" @click="deleteUser(current)">删除账号</button>
            </template>
          </div>
        </section>
        <section class="drawer-section">
          <h3>登录设备 <button v-if="sessions.length" type="button" class="admin-button small danger" @click="forceSignOut(current)">{{ current.id === me?.id ? '退出其他设备' : '全部退出' }}</button></h3>
          <p v-if="sessionsError" class="admin-error">{{ sessionsError }}</p>
          <ul class="remote-list">
            <li v-for="item in sessions" :key="item.session_id">
              <div class="grow">
                <strong>{{ describeAgent(item.user_agent) }}</strong> <span v-if="item.current" class="chip">当前设备</span>
                <span class="cell-sub">{{ item.client_address || '未知地址' }}，最近活动 {{ formatRelative(item.last_seen_at) }}，登录于 {{ formatDateTime(item.created_at) }}</span>
              </div>
            </li>
            <li v-if="!sessions.length && !sessionsError" class="admin-empty">没有有效的登录。</li>
          </ul>
        </section>
      </div>
    </aside>

    <AdminDialog :open="newDisplay.open" title="新建展示链接" @close="closeNewDisplay">
      <template v-if="!newDisplay.url">
        <p>屏幕会显示所绑定账号可见的卡片，但权限始终是只读的查看者。建议为展示设备单独创建一个查看者账号。</p>
        <form class="form-grid" @submit.prevent="submitNewDisplay">
          <label class="form-field wide">名称<input v-model="newDisplay.name" class="admin-input" required maxlength="60" placeholder="例如：客厅电视" /></label>
          <label class="form-field wide">绑定账号
            <select v-model="newDisplay.user_id" class="admin-select" required>
              <option v-for="item in users.filter((entry) => entry.enabled)" :key="item.id" :value="item.id">{{ item.username }}（{{ ROLE_NAMES[item.role] }}）</option>
            </select>
          </label>
          <p v-if="newDisplay.error" class="admin-error wide">{{ newDisplay.error }}</p>
          <div class="admin-actions admin-dialog-actions wide">
            <button type="button" class="admin-button" @click="closeNewDisplay">取消</button>
            <button type="submit" class="admin-button primary" :disabled="newDisplay.busy">{{ newDisplay.busy ? '正在生成' : '生成链接' }}</button>
          </div>
        </form>
      </template>
      <template v-else>
        <p>在要常驻展示的设备上，用浏览器打开下面的地址。链接只显示这一次，并且只能在局域网内使用。</p>
        <pre class="log-view command">{{ newDisplay.url }}</pre>
        <div class="admin-actions admin-dialog-actions">
          <button type="button" class="admin-button" @click="copyText(newDisplay.url)">复制链接</button>
          <button type="button" class="admin-button primary" @click="closeNewDisplay">完成</button>
        </div>
      </template>
    </AdminDialog>

    <AdminDialog :open="create.open" title="新建用户" @close="create.open = false">
      <p>新用户首次登录时必须修改密码。请把下面的初始密码告诉对方。</p>
      <form class="form-grid" @submit.prevent="submitCreate">
        <label class="form-field wide">用户名<input v-model="create.username" class="admin-input" required maxlength="64" autocomplete="off" /></label>
        <label class="form-field wide">角色
          <select v-model="create.role" class="admin-select">
            <option v-for="role in ROLES" :key="role" :value="role">{{ ROLE_NAMES[role] }}：{{ ROLE_HINTS[role] }}</option>
          </select>
        </label>
        <label class="form-field wide">初始密码<input v-model="create.password" class="admin-input mono" required minlength="10" maxlength="256" autocomplete="off" spellcheck="false" /></label>
        <div class="admin-actions wide">
          <button type="button" class="admin-button small" @click="create.password = strongPassword()">重新生成</button>
          <button type="button" class="admin-button small" @click="copyText(create.password)">复制密码</button>
        </div>
        <p v-if="create.error" class="admin-error wide">{{ create.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="create.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="create.busy">{{ create.busy ? '正在创建' : '创建' }}</button>
        </div>
      </form>
    </AdminDialog>

    <AdminDialog :open="reset.open" :title="`重置 ${reset.target?.username || ''} 的密码`" @close="reset.open = false">
      <p>重置后，对方在所有设备上的登录会立即失效，下次登录时必须修改密码。</p>
      <form class="form-grid" @submit.prevent="submitReset">
        <label class="form-field wide">新密码<input v-model="reset.password" class="admin-input mono" required minlength="10" maxlength="256" autocomplete="off" spellcheck="false" /></label>
        <div class="admin-actions wide">
          <button type="button" class="admin-button small" @click="reset.password = strongPassword()">重新生成</button>
          <button type="button" class="admin-button small" @click="copyText(reset.password)">复制密码</button>
        </div>
        <p v-if="reset.error" class="admin-error wide">{{ reset.error }}</p>
        <div class="admin-actions admin-dialog-actions wide">
          <button type="button" class="admin-button" @click="reset.open = false">取消</button>
          <button type="submit" class="admin-button primary" :disabled="reset.busy">{{ reset.busy ? '正在重置' : '重置密码' }}</button>
        </div>
      </form>
    </AdminDialog>
  </div>
</template>
