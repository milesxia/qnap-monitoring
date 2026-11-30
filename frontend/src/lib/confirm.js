import { reactive } from 'vue'

export const confirmState = reactive({ open: false, title: '', message: '', confirmLabel: '确认', danger: false, resolve: null })

export function confirmAction({ title, message = '', confirmLabel = '确认', danger = false }) {
  if (confirmState.resolve) confirmState.resolve(false)
  return new Promise((resolve) => {
    Object.assign(confirmState, { open: true, title, message, confirmLabel, danger, resolve })
  })
}

export function settleConfirm(result) {
  const resolve = confirmState.resolve
  Object.assign(confirmState, { open: false, resolve: null })
  if (resolve) resolve(result)
}
