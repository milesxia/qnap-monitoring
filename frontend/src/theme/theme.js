// Pure theme logic shared by the runtime and the editor. Mirrors
// app/services/theme.py, which has the final say on what is saved.

export const SCOPES = ['dashboard', 'admin']
export const SCOPE_NAMES = { dashboard: '看板', admin: '管理后台' }
export const WALLPAPER_KINDS = ['none', 'image', 'video', 'gradient', 'particles', 'stars']
export const KIND_NAMES = { none: '无', image: '图片', video: '视频', gradient: '流动渐变', particles: '粒子', stars: '星空' }
export const UPLOADED_KINDS = ['image', 'video']
export const PALETTES = {
  accent: { name: '跟随主题色', colors: null },
  aurora: { name: '极光', colors: ['#0f766e', '#6d28d9', '#1d4ed8'] },
  sunset: { name: '晚霞', colors: ['#c2410c', '#be185d', '#6d28d9'] },
  ocean: { name: '深海', colors: ['#0e7490', '#1e40af', '#0f172a'] },
  forest: { name: '森林', colors: ['#15803d', '#0f766e', '#3f6212'] },
}
export const ACCENT_PRESETS = ['#2563eb', '#7c3aed', '#db2777', '#dc2626', '#ea580c', '#ca8a04', '#16a34a', '#0891b2']
const HEX = /^#[0-9a-f]{6}$/i
const ASSET = /^wp_[A-Za-z0-9_-]{16,40}$/

function clamp(value, low, high, fallback) {
  if (value === null || value === undefined || value === '' || typeof value === 'boolean') return fallback
  const number = Math.round(Number(value))
  return Number.isFinite(number) ? Math.max(low, Math.min(high, number)) : fallback
}

export function defaultScope() {
  return { accent: null, blur: null, opacity: null, wallpaper: { kind: 'none', asset: null, palette: 'aurora', dim: 30, blur: 0, mobile: 'static' } }
}

export function normalizeScope(raw) {
  const source = raw && typeof raw === 'object' ? raw : {}
  const paper = source.wallpaper && typeof source.wallpaper === 'object' ? source.wallpaper : {}
  let kind = WALLPAPER_KINDS.includes(paper.kind) ? paper.kind : 'none'
  let asset = typeof paper.asset === 'string' && ASSET.test(paper.asset) ? paper.asset : null
  if (!UPLOADED_KINDS.includes(kind)) asset = null
  else if (!asset) kind = 'none'
  return {
    accent: typeof source.accent === 'string' && HEX.test(source.accent) ? source.accent.toLowerCase() : null,
    blur: clamp(source.blur, 0, 40, null),
    opacity: clamp(source.opacity, 30, 100, null),
    wallpaper: {
      kind,
      asset,
      palette: Object.prototype.hasOwnProperty.call(PALETTES, paper.palette) ? paper.palette : 'aurora',
      dim: clamp(paper.dim, 0, 80, 30),
      blur: clamp(paper.blur, 0, 30, 0),
      mobile: paper.mobile === 'animate' ? 'animate' : 'static',
    },
  }
}

export function normalizeTheme(raw) {
  const source = raw && typeof raw === 'object' ? raw : {}
  return Object.fromEntries(SCOPES.map((scope) => [scope, normalizeScope(source[scope])]))
}

// Accepts #rgb, #rrggbb, #rrggbbaa, rgb() and rgba() with comma or space syntax.
export function parseColor(text) {
  const value = String(text || '').trim().toLowerCase()
  let match = value.match(/^#([0-9a-f]{3,8})$/)
  if (match) {
    let hex = match[1]
    if (hex.length === 3 || hex.length === 4) hex = [...hex].map((ch) => ch + ch).join('')
    if (hex.length !== 6 && hex.length !== 8) return null
    const a = hex.length === 8 ? parseInt(hex.slice(6, 8), 16) / 255 : 1
    return { r: parseInt(hex.slice(0, 2), 16), g: parseInt(hex.slice(2, 4), 16), b: parseInt(hex.slice(4, 6), 16), a }
  }
  match = value.match(/^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/)
  if (!match) return null
  let a = match[4] === undefined ? 1 : parseFloat(match[4])
  if (match[4]?.endsWith('%')) a /= 100
  return { r: Number(match[1]), g: Number(match[2]), b: Number(match[3]), a: Math.max(0, Math.min(1, a)) }
}

export function rgba(color, alpha) {
  const a = Math.round(Math.max(0, Math.min(1, alpha)) * 1000) / 1000
  return `rgba(${Math.round(color.r)},${Math.round(color.g)},${Math.round(color.b)},${a})`
}

export function mixHex(hex, target, amount) {
  const from = parseColor(hex)
  const to = parseColor(target)
  if (!from || !to) return hex
  const channel = (a, b) => Math.round(a + (b - a) * amount).toString(16).padStart(2, '0')
  return `#${channel(from.r, to.r)}${channel(from.g, to.g)}${channel(from.b, to.b)}`
}

export function paletteColors(palette, accent) {
  const preset = PALETTES[palette]?.colors
  if (preset) return preset
  const base = parseColor(accent) ? accent : '#2563eb'
  return [base, mixHex(base, '#7c3aed', 0.55), mixHex(base, '#0f172a', 0.6)]
}

// CSS variables to set on the root element for one scope. `base` holds the
// current skin's own surface colours, so opacity keeps each skin's hue.
export function themeVariables(scope, base = {}) {
  const vars = {}
  if (scope.accent) {
    vars['--skin-accent'] = scope.accent
    vars['--skin-accent-hover'] = mixHex(scope.accent, '#ffffff', 0.14)
  }
  if (scope.blur !== null && scope.blur !== undefined) vars['--skin-blur'] = `${scope.blur}px`
  if (scope.opacity !== null && scope.opacity !== undefined) {
    const alpha = scope.opacity / 100
    const surfaces = [['--skin-surface', base.surface, 0], ['--skin-surface-strong', base.surfaceStrong, 0.08], ['--skin-sidebar', base.sidebar, 0.06]]
    for (const [name, value, extra] of surfaces) {
      const color = parseColor(value)
      if (color) vars[name] = rgba(color, Math.min(1, alpha + extra))
    }
  }
  return vars
}

// Whether the wallpaper should move: never for still kinds or with the
// system's reduced-motion setting, and on phones only when asked.
export function animates({ wallpaper, reducedMotion = false, mobile = false }) {
  if (!['video', 'gradient', 'particles', 'stars'].includes(wallpaper?.kind)) return false
  if (reducedMotion) return false
  return !mobile || wallpaper.mobile === 'animate'
}

export function wallpaperUrl(asset) {
  return ASSET.test(String(asset || '')) ? `/api/appearance/wallpapers/${asset}` : ''
}
