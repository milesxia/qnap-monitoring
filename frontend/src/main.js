import { createApp } from 'vue'
import Root from './Root.vue'
import router from './router.js'
import './style.css'
import './adaptive.css'
import { initTheme } from './theme/runtime.js'
import { prepareI18n, startTranslating } from './i18n/index.js'

// The English catalogue loads before the first render, so no Chinese flashes.
prepareI18n().finally(() => {
  startTranslating()
  createApp(Root).use(router).mount('#app')
  initTheme(router)
})
