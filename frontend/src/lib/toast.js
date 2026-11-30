import { reactive } from 'vue'

export const toasts = reactive([])
let sequence = 0

export function notify(message, tone = 'ok') {
  const id = ++sequence
  toasts.push({ id, message, tone })
  window.setTimeout(() => {
    const index = toasts.findIndex((item) => item.id === id)
    if (index >= 0) toasts.splice(index, 1)
  }, tone === 'error' ? 7000 : 3500)
}
