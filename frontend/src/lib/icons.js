// Turns a navigation icon_ref into an image URL the browser can load.
export const FALLBACK_ICON = '/api/navigation/icons/assets/builtin/service'

export function iconUrl(ref) {
  const value = String(ref || '')
  if (value.startsWith('builtin:')) return `/api/navigation/icons/assets/builtin/${encodeURIComponent(value.slice(8))}`
  if (value.startsWith('cache:')) return `/api/navigation/icons/assets/cache/${encodeURIComponent(value.slice(6))}`
  if (/^https?:\/\//.test(value)) return value
  return FALLBACK_ICON
}

export function onIconError(event) {
  if (!event.target.src.endsWith(FALLBACK_ICON)) event.target.src = FALLBACK_ICON
}
