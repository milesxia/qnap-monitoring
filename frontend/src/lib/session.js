import { ref } from 'vue'
import { ApiError, apiGet, apiPost, onUnauthorized } from './api.js'

const ROLE_LEVEL = { viewer: 1, operator: 2, admin: 3 }
export const ROLE_NAMES = { viewer: '查看者', operator: '运维', admin: '管理员' }

const user = ref(null)
const status = ref('idle') // idle | loading | ready | signed-out | error
const error = ref('')

async function load() {
  status.value = 'loading'
  error.value = ''
  try {
    const data = await apiGet('/api/auth/me')
    user.value = data.user
    status.value = 'ready'
  } catch (failure) {
    user.value = null
    if (failure instanceof ApiError && failure.status === 401) {
      status.value = 'signed-out'
    } else {
      status.value = 'error'
      error.value = failure.message
    }
  }
}

async function login(username, password) {
  const data = await apiPost('/api/auth/login', { username, password })
  user.value = data.user
  status.value = 'ready'
}

function signedOut() {
  user.value = null
  status.value = 'signed-out'
}
onUnauthorized(signedOut)

async function logout() {
  try { await apiPost('/api/auth/logout') } catch { /* the session may already be gone */ }
  signedOut()
}

function hasRole(minimum) {
  return (ROLE_LEVEL[user.value?.role] || 0) >= ROLE_LEVEL[minimum]
}

export function useSession() {
  return { user, status, error, load, login, logout, signedOut, hasRole }
}
