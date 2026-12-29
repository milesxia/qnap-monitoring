// Small helpers shared by the home page and the admin card list.
import { formatBytes } from './format.js'

const COLOR = /^#[0-9a-f]{6}$/i
export const TEXT_ICON_COLORS = ['#2563eb', '#0891b2', '#059669', '#65a30d', '#d97706', '#dc2626', '#db2777', '#7c3aed', '#475569']

// A card can show up to four characters on a colour instead of an image.
export function textIcon(card) {
  const value = card?.settings?.text_icon
  const text = typeof value?.text === 'string' ? Array.from(value.text.trim()).slice(0, 4).join('') : ''
  if (!text) return null
  return { text, color: COLOR.test(value.color || '') ? value.color : TEXT_ICON_COLORS[0] }
}

// One or two letters for something without a picture, so that neighbours can be told apart:
// MoviePilot → MP, QM-Music → QM, 道理鱼音乐 → 道. Empty when the name starts with neither letter nor digit.
export function initials(name) {
  const title = String(name || '').trim()
  const first = Array.from(title)[0] || ''
  if (/\p{Script=Han}|\p{Script=Hiragana}|\p{Script=Katakana}|\p{Script=Hangul}/u.test(first)) return first
  const parts = title.normalize('NFKC').match(/[A-Z]{2,}(?![a-z])|[A-Z]?[a-z]+|[A-Z]|\d+/g) || []
  if (!parts.length || !/[\p{L}\p{N}]/u.test(first)) return ''
  if (/^[A-Z]{2,}$/.test(parts[0])) return parts[0].slice(0, 2)
  return parts.slice(0, 2).map((part) => part[0]).join('').toUpperCase()
}

const RUN_STATES = {
  running: ['ok', '运行中'],
  paused: ['warn', '已暂停'],
  restarting: ['warn', '正在重启'],
  removing: ['warn', '正在删除'],
  created: ['muted', '未启动'],
  exited: ['error', '已停止'],
  dead: ['error', '已停止'],
  removed: ['muted', '容器已不在'],
}

// State of the container behind a card; null while unknown.
export function runState(entry) {
  if (entry?.acting) return { tone: 'warn', label: entry.acting }
  if (!entry || !RUN_STATES[entry.state]) return null
  if (entry.state === 'running' && entry.health === 'unhealthy') return { tone: 'warn', label: '运行中，健康检查失败' }
  if (entry.state === 'running' && entry.health === 'starting') return { tone: 'warn', label: '正在启动' }
  const [tone, label] = RUN_STATES[entry.state]
  return { tone, label }
}

export function usageParts(entry) {
  if (!entry || entry.state !== 'running') return []
  const parts = []
  if (typeof entry.cpu_percent === 'number') parts.push({ key: 'cpu', label: 'CPU', value: `${entry.cpu_percent < 10 ? entry.cpu_percent.toFixed(1) : Math.round(entry.cpu_percent)}%` })
  if (typeof entry.memory_bytes === 'number') parts.push({ key: 'memory', label: '内存', value: formatBytes(entry.memory_bytes) })
  return parts
}

// Clipboard access needs HTTPS; the panel is often opened by LAN address.
export async function copyText(text) {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // fall through to the older way
    }
  }
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  let copied = false
  try {
    copied = document.execCommand('copy')
  } catch {
    copied = false
  }
  area.remove()
  return copied
}
