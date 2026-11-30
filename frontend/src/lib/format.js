const UNITS = ['B', 'KB', 'MB', 'GB', 'TB']

export function formatBytes(value) {
  const number = Number(value)
  if (value === null || value === undefined || !Number.isFinite(number) || number < 0) return '—'
  let size = number
  let unit = 0
  while (size >= 1024 && unit < UNITS.length - 1) {
    size /= 1024
    unit += 1
  }
  return `${size >= 100 || unit === 0 ? Math.round(size) : size.toFixed(1)} ${UNITS[unit]}`
}

export function toDate(value) {
  if (value === null || value === undefined || value === '' || value === 0) return null
  const date = typeof value === 'number' ? new Date(value < 1e12 ? value * 1000 : value) : new Date(String(value))
  return Number.isNaN(date.getTime()) || date.getFullYear() < 2000 ? null : date
}

export function formatDateTime(value) {
  const date = toDate(value)
  return date ? date.toLocaleString('zh-CN', { hour12: false }) : '—'
}

export function formatRelative(value) {
  const date = toDate(value)
  if (!date) return '—'
  const seconds = Math.round((Date.now() - date.getTime()) / 1000)
  if (seconds < 60) return '刚刚'
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`
  return `${Math.floor(seconds / 86400)} 天前`
}

export function shortId(value, length = 12) {
  return String(value || '').replace(/^sha256:/, '').slice(0, length)
}
