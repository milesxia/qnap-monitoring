import { ref, watch } from 'vue'

// Per-viewer interface conveniences. Browser storage can be missing or throw
// (private windows, blocked site data), so every access is guarded and the
// defaults always work.
function read(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key)
    return raw === null ? fallback : JSON.parse(raw)
  } catch {
    return fallback
  }
}

export function usePref(key, fallback) {
  const value = ref(read(key, fallback))
  watch(value, (next) => {
    try {
      window.localStorage.setItem(key, JSON.stringify(next))
    } catch {
      // Keep the in-memory value only.
    }
  }, { deep: true })
  return value
}
