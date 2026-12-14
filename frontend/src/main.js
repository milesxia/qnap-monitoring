import { createApp } from 'vue'
import Root from './Root.vue'
import router from './router.js'
import './style.css'
import './adaptive.css'
import { initTheme } from './theme/runtime.js'
import { prepareI18n, startTranslating } from './i18n/index.js'

// The English catalogue loads before the first render, so no Chinese flashes.
// Installable app: service workers need HTTPS (or localhost), so a panel
// opened as http://<LAN IP>:3300 works as a normal page.
if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {})
  })
}

prepareI18n().finally(() => {
  startTranslating()
  createApp(Root).use(router).mount('#app')
  initTheme(router)
})
