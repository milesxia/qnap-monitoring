<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { apiGet, apiPost, apiRequest } from '../../lib/api.js'
import { confirmAction } from '../../lib/confirm.js'
import { describeAgent, formatDateTime, formatRelative, strongPassword } from '../../lib/format.js'
import { ROLE_NAMES, useSession } from '../../lib/session.js'
import { notify } from '../../lib/toast.js'
import AdminDialog from '../components/AdminDialog.vue'

const ROLES = ['viewer', 'operator', 'admin']
const ROLE_HINTS = { viewer: '只能查看看板。', operator: '可以操作容器和远程节点，不能管理用户和设置。', admin: '可以管理用户、节点和全部设置。' }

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

onMounted(loadUsers)
</script>

<template>
  <div class="module-page">
    <section class="page-strip">
      <p class="page-lead">{{ summary }}</p>
      <div v-if="isAdmin" class="admin-actions">
        <button type="button" class="admin-button primary" @click="openCreate">新建用户</button>
        <button type="button" class="admin-button" @click="loadUsers">刷新</button>
      </div>
    </section>
    <p v-if="!isAdmin" class="admin-hint">只有管理员可以管理用户。你自己的密码和登录设备可以在看板设置的“我的账号”里管理。</p>
    <p v-if="listError" class="admin-error">{{ listError }}</p>

    <div v-if="isAdmin" class="admin-table-wrap">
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
