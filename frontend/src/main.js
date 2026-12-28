import { createApp } from 'vue'
import { RouterView } from 'vue-router'
import router from './router.js'
import './design/tokens.css'
import './design/base.css'
import './design/shell.css'
import './admin/admin.css'
import './settings/rows.css'
import { initAppearance } from './lib/appearance.js'
import { prepareI18n, startTranslating } from './i18n/index.js'

// Installable app: service workers need HTTPS (or localhost), so a panel
// opened as http://<LAN IP>:3300 works as a normal page.
if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {})
  })
}

initAppearance()
// The English catalogue loads before the first render, so no Chinese flashes.
prepareI18n().finally(() => {
  startTranslating()
  createApp(RouterView).use(router).mount('#app')
})
