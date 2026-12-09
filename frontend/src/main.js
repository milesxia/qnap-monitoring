import { createApp } from 'vue'
import Root from './Root.vue'
import router from './router.js'
import './style.css'
import { initTheme } from './theme/runtime.js'

createApp(Root).use(router).mount('#app')
initTheme(router)
