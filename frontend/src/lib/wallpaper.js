// The wallpaper behind 清玻, saved with the account.
import { reactive } from 'vue'
import { apiGet, apiRequest } from './api.js'
import { normalizeTheme } from './wallpaperModel.js'

export const wallpaper = reactive({ theme: normalizeTheme(null), preview: null })

export async function loadWallpaper() {
  try {
    wallpaper.theme = normalizeTheme((await apiGet('/api/auth/appearance'))?.preferences?.theme)
  } catch {
    wallpaper.theme = normalizeTheme(null)
  }
}

export async function saveWallpaper(scope) {
  const result = await apiRequest('/api/auth/appearance/theme', { method: 'PUT', body: { theme: { ...wallpaper.theme, dashboard: scope } } })
  wallpaper.theme = normalizeTheme(result.theme)
  return wallpaper.theme.dashboard
}
