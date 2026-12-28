// Shared fetch wrapper.

let unauthorized = () => {}
// The shell shows the sign-in page when any request finds the session gone.
export function onUnauthorized(handler) { unauthorized = handler }

export class ApiError extends Error {
  constructor(message, status, code, detail) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}

function detailMessage(detail, status) {
  if (typeof detail === 'string' && detail) return detail
  if (detail && typeof detail === 'object' && typeof detail.message === 'string') return detail.message
  return `请求失败（HTTP ${status}）`
}

export async function apiRequest(path, options = {}) {
  const { headers, body, ...rest } = options
  const init = { credentials: 'same-origin', ...rest, headers: { Accept: 'application/json', ...(headers || {}) } }
  if (body !== undefined) {
    init.body = typeof body === 'string' ? body : JSON.stringify(body)
    init.headers['Content-Type'] = 'application/json'
  }
  const response = await fetch(path, init)
  const text = await response.text()
  let data = null
  if (text) {
    try { data = JSON.parse(text) } catch { data = null }
  }
  if (!response.ok) {
    const detail = data ? data.detail : undefined
    const code = detail && typeof detail === 'object' ? detail.code : undefined
    // Other 401s (a remote node or router refusing its password) carry their own code.
    if (response.status === 401 && path !== '/api/auth/login' && (!code || code === 'authentication_required')) unauthorized()
    throw new ApiError(detailMessage(detail, response.status), response.status, code, detail)
  }
  return data
}

export const apiGet = (path) => apiRequest(path)
export const apiPost = (path, body) => apiRequest(path, { method: 'POST', body })
