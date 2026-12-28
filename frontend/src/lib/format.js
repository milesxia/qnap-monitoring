import { uiLocale } from '../i18n/index.js'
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
  return date ? date.toLocaleString(uiLocale(), { hour12: false }) : '—'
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

// Turns a User-Agent string into a short device label such as "iPhone 上的 Safari".
export function describeAgent(agent) {
  const ua = String(agent || '')
  if (!ua) return '未知设备'
  let browser = '浏览器'
  if (/Edg\//.test(ua)) browser = 'Edge'
  else if (/OPR\//.test(ua)) browser = 'Opera'
  else if (/MicroMessenger/i.test(ua)) browser = '微信'
  else if (/Firefox\//.test(ua)) browser = 'Firefox'
  else if (/Chrome\//.test(ua)) browser = 'Chrome'
  else if (/Safari\//.test(ua)) browser = 'Safari'
  else if (/curl|python|okhttp|Go-http/i.test(ua)) browser = '脚本或命令行'
  let os = ''
  if (/iPhone/.test(ua)) os = 'iPhone'
  else if (/iPad/.test(ua)) os = 'iPad'
  else if (/Android/.test(ua)) os = 'Android'
  else if (/Windows/.test(ua)) os = 'Windows'
  else if (/Mac OS X|Macintosh/.test(ua)) os = 'macOS'
  else if (/Linux/.test(ua)) os = 'Linux'
  return os ? `${os} 上的 ${browser}` : browser
}

export function strongPassword(length = 16) {
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'
  const bytes = new Uint32Array(length)
  window.crypto.getRandomValues(bytes)
  return Array.from(bytes, (value) => alphabet[value % alphabet.length]).join('')
}

// Formats one live integration field ({ value, value_type, unit }) for display.
export function formatField(field) {
  const value = field?.value
  if (value === null || value === undefined || value === '') return '—'
  if (field.value_type === 'timestamp') return formatRelative(value)
  if (field.value_type === 'percent') return `${Math.round(Number(value) * 10) / 10}%`
  if (field.value_type === 'status') return ({ online: '在线', offline: '离线', degraded: '部分异常', unknown: '未知' })[value] || String(value)
  if (field.value_type === 'number') {
    if (field.unit === 'B/s') return `${formatBytes(value)}/s`
    if (field.unit === 's' && Number(value) >= 3600) return Number(value) >= 86400 ? `${Math.floor(value / 86400)} 天` : `${Math.floor(value / 3600)} 小时`
    const rounded = Math.round(Number(value) * 100) / 100
    return field.unit && field.unit !== 'ticks' ? `${rounded} ${field.unit}` : String(rounded)
  }
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

export function formatUptime(seconds) {
  const total = Number(seconds)
  if (!Number.isFinite(total) || total <= 0) return '—'
  const days = Math.floor(total / 86400)
  const hours = Math.floor((total % 86400) / 3600)
  return days ? `${days} 天 ${hours} 小时` : `${hours} 小时 ${Math.floor((total % 3600) / 60)} 分`
}
