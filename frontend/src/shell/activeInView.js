// On a phone the tab rows scroll sideways; the chosen tab must be visible.
import { nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

export function useActiveInView() {
  const bar = ref(null)
  const route = useRoute()
  async function show() {
    await nextTick()
    const row = bar.value
    const tab = row?.querySelector('.on')
    if (!tab || row.scrollWidth <= row.clientWidth) return
    row.scrollLeft = tab.offsetLeft - row.offsetLeft - (row.clientWidth - tab.offsetWidth) / 2
  }
  onMounted(show)
  watch(() => route.fullPath, show, { flush: 'post' })
  return bar
}
