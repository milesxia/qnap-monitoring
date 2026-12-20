<script setup>
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import MetricVisual from './components/MetricVisual.vue'
import MobilePerformanceVisual from './components/MobilePerformanceVisual.vue'
import MySessions from './components/MySessions.vue'
import { reloadTheme, resetTheme } from './theme/runtime.js'
import { localizeChart, uiLocale } from './i18n/index.js'
import LanguageSwitch from './components/LanguageSwitch.vue'
const ServiceDesktop = defineAsyncComponent(() => import('./desktop/ServiceDesktop.vue'))
const ThemeEditor = defineAsyncComponent(() => import('./theme/ThemeEditor.vue'))
// Navigation settings come from the admin area; loaded only when that tab opens.
const HomeNavSettings = defineAsyncComponent(() => import('./admin/components/HomeNavSettings.vue'))
import { DASHBOARD_TEMPLATES, DEFAULT_TEMPLATE_ID, OVERVIEW_VISUAL_OPTIONS, CHART_VISUAL_OPTIONS, thumbStyle } from './dashboardTemplates.js'
import './dashboardTemplates.css'
import './dashboardLayouts.css'
import './mobile.css'
import './apple-ui.css'
import './home.css'

const user = ref(null)
// The home page shows live monitoring and the service desktop side by side.
const MAIN_PAGES = ['home', 'history']
const PAGE_KEY = 'qm.dashboard.page'
// Pages of earlier versions, still found in browsers and app shortcuts.
const OLD_PAGES = { dashboard: 'home', desktop: 'home' }
function knownPage(value) {
  const name = OLD_PAGES[value] || value
  return MAIN_PAGES.includes(name) ? name : ''
}
function rememberedPage() {
  // App shortcuts open a page directly, e.g. /?page=history.
  const asked = knownPage(new URLSearchParams(window.location.search).get('page'))
  if (asked) return asked
  try {
    return knownPage(window.localStorage.getItem(PAGE_KEY)) || 'home'
  } catch {
    return 'home'
  }
}
const page = ref(rememberedPage())
const loading = ref(true)
const loginError = ref('')
const loginForm = reactive({ username: 'qnap', password: '' })
const summary = ref(null)
const systemStatus = ref(null)
const users = ref([])
const historyRange = ref('24h')
const historyDashboard = ref({ groups: {} })
const toast = ref('')
const coreRefreshing = ref(false)
const lastCoreRefreshAt = ref(null)
const newUser = reactive({ username: '', password: '', role: 'viewer' })
const settingsForm = reactive({ device_name: '' })
const passwordForm = reactive({ current_password: '', new_password: '' })
const realtimePoints = reactive([])

const APPEARANCE_TEXT = {
  title: '\u770b\u677f\u76ae\u80a4',
  subtitle: '\u4e0e\u5f53\u524d\u8d26\u53f7\u540c\u6b65\uff0c\u7535\u8111\u3001\u624b\u673a\u548c\u5e73\u677f\u5171\u7528\u540c\u4e00\u5916\u89c2',
  reset: '\u6062\u590d\u9ed8\u8ba4',
  density: '\u4fe1\u606f\u5bc6\u5ea6',
}
const SKINS = [
  { id: 'classic', name: '\u7ecf\u5178\u6df1\u8272', description: '\u9ed8\u8ba4\u7a33\u5b9a\u98ce\u683c\uff0c\u4fdd\u7559 V9 \u539f\u6709\u89c2\u611f' },
  { id: 'tech', name: '\u79d1\u6280\u84dd', description: '\u84dd\u9752\u8272\u9ad8\u5bf9\u6bd4\uff0c\u9002\u5408\u8bbe\u5907\u4e0e\u7f51\u7edc\u76d1\u63a7' },
  { id: 'light', name: '\u6781\u7b80\u4eae\u8272', description: '\u767d\u5e95\u4f4e\u9634\u5f71\uff0c\u9002\u5408\u529e\u516c\u5ba4\u4e0e\u767d\u5929\u4f7f\u7528' },
  { id: 'glass', name: '\u73bb\u7483\u62df\u6001', description: '\u534a\u900f\u660e\u6a21\u7cca\u9762\u677f\uff0c\u5c42\u6b21\u611f\u66f4\u5f3a' },
  { id: 'wallboard', name: '\u76d1\u63a7\u5927\u5c4f', description: '\u9ad8\u5bf9\u6bd4\u5927\u5b57\u53f7\uff0c\u9002\u5408\u6302\u5899\u6216\u8fdc\u8ddd\u79bb\u67e5\u770b' },
]
const DENSITIES = [
  { id: 'compact', name: '\u7d27\u51d1' },
  { id: 'standard', name: '\u6807\u51c6' },
  { id: 'spacious', name: '\u5bbd\u677e' },
]
const LAYOUTS = [
  { id: 'auto', name: '\u81ea\u52a8\u5e73\u8861', description: '\u968f\u53ef\u7528\u5bbd\u5ea6\u81ea\u52a8\u51b3\u5b9a\u5217\u6570\uff0c\u63a8\u8350' },
  { id: 'wide', name: '\u5bbd\u5c4f\u591a\u5217', description: '\u5927\u5c4f\u4e0a\u663e\u793a\u66f4\u591a\u5361\u7247\uff0c\u51cf\u5c11\u7eb5\u5411\u6eda\u52a8' },
  { id: 'focus', name: '\u9605\u8bfb\u4f18\u5148', description: '\u5361\u7247\u66f4\u5bbd\uff0c\u9002\u5408\u957f\u6587\u672c\u3001\u8868\u683c\u548c\u8fd1\u8ddd\u79bb\u67e5\u770b' },
]
const OVERVIEW_CUSTOM_FIELDS = [
  { key: 'cpu', label: 'CPU \u663e\u793a' },
  { key: 'memory', label: '\u5185\u5b58\u663e\u793a' },
  { key: 'temperature', label: '\u6e29\u5ea6\u663e\u793a' },
  { key: 'fan', label: '\u98ce\u6247\u663e\u793a' },
  { key: 'storage', label: '\u5b58\u50a8\u663e\u793a' },
  { key: 'network', label: '\u7f51\u7edc\u663e\u793a' },
]
const CHART_CUSTOM_FIELDS = [
  { key: 'cpuMemory', label: 'CPU / \u5185\u5b58\u8d8b\u52bf' },
  { key: 'temperature', label: '\u6e29\u5ea6\u8d8b\u52bf' },
  { key: 'fan', label: '\u98ce\u6247\u8d8b\u52bf' },
  { key: 'network', label: '\u7f51\u7edc\u8d8b\u52bf' },
  { key: 'storage', label: '\u5386\u53f2\u5b58\u50a8\u8d8b\u52bf' },
  { key: 'pcie', label: 'PCIe \u8d8b\u52bf' },
]
const dashboardTemplate = ref(DEFAULT_TEMPLATE_ID)
const templatePreview = ref('')
const widgetOverrides = ref({})
const chartOverrides = ref({})
const customTemplates = ref([])
let templatePreviewSnapshot = null

const skin = ref('classic')
const density = ref('standard')
const layout = ref('auto')
// Share of the home page width given to live monitoring (the cards get the rest).
const HOME_SPLITS = [
  { id: '40', name: '4 : 6', description: '\u5361\u7247\u66f4\u5bbd' },
  { id: '50', name: '5 : 5', description: '\u5404\u5360\u4e00\u534a' },
  { id: '60', name: '6 : 4', description: '\u76d1\u63a7\u66f4\u5bbd' },
]
const homeSplit = ref('50')
const HOME_DIRECTIONS = [
  { id: 'row', name: '左右', description: '监控和卡片并排' },
  { id: 'column', name: '上下', description: '监控在上、卡片在下' },
]
const homeDirection = ref('row')
const homeSwap = ref(false)
const OPEN_MODES = [
  { id: 'tab', name: '新标签页', description: '默认，保留当前页面' },
  { id: 'same', name: '当前页面', description: '直接跳转，按返回回到首页' },
  { id: 'window', name: '小窗口', description: '在居中的独立小窗口里打开' },
  { id: 'viewer', name: '内置浏览', description: '在首页上叠一层打开，有些服务不允许' },
]
const openMode = ref('tab')
const darkSkin = ref('classic')
// The home settings open as a drawer over the live home page. The admin's
// 首页设置 page shows the same drawer by framing "/?embed=home-settings".
const embedSettings = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('embed') === 'home-settings'
// "/?open=settings" opens the drawer normally: the admin page links here when its frame stays blank.
const openSettingsOnLoad = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('open') === 'settings'
const settingsOpen = ref(false)
const DEFAULT_HERO = { slogan: true, time: true, date: true, seconds: false, search: true }
const homeInfo = reactive({
  page_title: '', slogan: '', hero: { ...DEFAULT_HERO }, search_engines: [], default_engine: '', group_bar: false,
  docker_panel_profile: null, applying: false, savingOptions: false,
  form: { page_title: '', slogan: '', hero: { ...DEFAULT_HERO }, search_engines: [], default_engine: '', group_bar: false },
})
const settingsSection = ref('appearance')
const settingsReturnPage = ref('home')
const skinMenuOpen = ref(false)


const realtimeCpuMemoryEl = ref(null)
const realtimeTemperatureEl = ref(null)
const realtimeFanEl = ref(null)
const realtimeNetworkEl = ref(null)
const realtimePcieGpuEl = ref(null)
const realtimePcieTemperatureEl = ref(null)
const realtimePcieFanEl = ref(null)
const realtimePciePowerEl = ref(null)
const realtimePcieNicEl = ref(null)
const realtimePcieStorageEl = ref(null)
const historyCpuMemoryEl = ref(null)
const historyTemperatureEl = ref(null)
const historyFanEl = ref(null)
const historyNetworkEl = ref(null)
const historyStorageEl = ref(null)
const historyPcieGpuEl = ref(null)
const historyPcieTemperatureEl = ref(null)
const historyPcieFanEl = ref(null)
const historyPciePowerEl = ref(null)
const historyPcieNicEl = ref(null)
const historyPcieStorageEl = ref(null)

const charts = {}
let timer = null
let chartResizeObserver = null
let chartResizeFrame = 0
let chartAppearanceRefreshPending = false

const canOperate = computed(() => ['operator', 'admin'].includes(user.value?.role))
const isAdmin = computed(() => user.value?.role === 'admin')
const mode = computed(() => summary.value?.mode || systemStatus.value?.mode || 'lite')
const recording = computed(() => mode.value === 'full')
const storageReady = computed(() => Boolean(summary.value?.storage?.ready))
const maxDiskTemp = computed(() => Math.max(0, ...(summary.value?.disks || []).map(row => Number(row.temperature) || 0)))
const maxFanRpm = computed(() => Math.max(0, ...(summary.value?.fans || []).map(row => Number(row.rpm) || 0)))

const currentSkin = computed(() => SKINS.find(item => item.id === skin.value) || SKINS[0])
const currentDensity = computed(() => DENSITIES.find(item => item.id === density.value) || DENSITIES[1])
const currentLayout = computed(() => LAYOUTS.find(item => item.id === layout.value) || LAYOUTS[0])
const allDashboardTemplates = computed(() => [...DASHBOARD_TEMPLATES, ...customTemplates.value])
const currentDashboardTemplate = computed(() => allDashboardTemplates.value.find(item => item.id === dashboardTemplate.value) || DASHBOARD_TEMPLATES.find(item => item.id === DEFAULT_TEMPLATE_ID) || DASHBOARD_TEMPLATES[0])
const displayDashboardTemplate = computed(() => allDashboardTemplates.value.find(item => item.id === (templatePreview.value || dashboardTemplate.value)) || currentDashboardTemplate.value)
const dashboardTemplateDirty = computed(() => {
  const base = currentDashboardTemplate.value
  if (!base) return false
  return Object.keys(widgetOverrides.value || {}).length > 0
    || Object.keys(chartOverrides.value || {}).length > 0
    || (Boolean(base.skin) && skin.value !== base.skin)
    || density.value !== base.density
    || layout.value !== base.layout
})

function appearanceStorageKey() {
  const identity = user.value?.id ?? user.value?.username ?? 'guest'
  return `qnap-monitoring:appearance:${identity}`
}

let appearanceRemoteUpdatedAt = 0
let appearanceSyncTimer = 0
let appearanceApplyingRemote = false

function appearancePayload() {
  return {
    skin: skin.value,
    density: density.value,
    layout: layout.value,
    homeSplit: homeSplit.value,
    homeDirection: homeDirection.value,
    homeSwap: homeSwap.value,
    openMode: openMode.value,
    darkSkin: darkSkin.value,
    dashboardTemplate: dashboardTemplate.value,
    widgetOverrides: { ...(widgetOverrides.value || {}) },
    chartOverrides: { ...(chartOverrides.value || {}) },
    customTemplates: [...(customTemplates.value || [])],
  }
}

function readAppearanceCache() {
  try {
    const saved = JSON.parse(localStorage.getItem(appearanceStorageKey()) || 'null')
    return saved && typeof saved === 'object' ? saved : null
  } catch {
    return null
  }
}

function writeAppearanceCache(payload, updatedAt = Date.now()) {
  try {
    localStorage.setItem(appearanceStorageKey(), JSON.stringify({ ...payload, _updatedAt: updatedAt }))
  } catch {}
}

function applyAppearancePayload(saved) {
  customTemplates.value = Array.isArray(saved?.customTemplates)
    ? saved.customTemplates.filter(item => item && item.id && item.visuals && item.charts)
    : []
  const availableTemplateIds = new Set([...DASHBOARD_TEMPLATES, ...customTemplates.value].map(item => item.id))
  const savedTemplate = saved?.dashboardTemplate || saved?.template
  dashboardTemplate.value = availableTemplateIds.has(savedTemplate) ? savedTemplate : DEFAULT_TEMPLATE_ID
  templatePreview.value = ''
  templatePreviewSnapshot = null
  widgetOverrides.value = saved?.widgetOverrides && typeof saved.widgetOverrides === 'object' ? saved.widgetOverrides : {}
  chartOverrides.value = saved?.chartOverrides && typeof saved.chartOverrides === 'object' ? saved.chartOverrides : {}
  skin.value = SKINS.some(item => item.id === saved?.skin) ? saved.skin : 'classic'
  density.value = DENSITIES.some(item => item.id === saved?.density) ? saved.density : 'standard'
  layout.value = LAYOUTS.some(item => item.id === saved?.layout) ? saved.layout : 'auto'
  homeSplit.value = HOME_SPLITS.some(item => item.id === saved?.homeSplit) ? saved.homeSplit : '50'
  homeDirection.value = HOME_DIRECTIONS.some(item => item.id === saved?.homeDirection) ? saved.homeDirection : 'row'
  homeSwap.value = saved?.homeSwap === true
  openMode.value = OPEN_MODES.some(item => item.id === saved?.openMode) ? saved.openMode : 'tab'
  darkSkin.value = SKINS.some(item => item.id === saved?.darkSkin && item.id !== 'light') ? saved.darkSkin : 'classic'
}

function updateBrowserThemeColor() {
  if (typeof document === 'undefined') return
  let meta = document.querySelector('meta[name="theme-color"]')
  if (!meta) {
    meta = document.createElement('meta')
    meta.setAttribute('name', 'theme-color')
    document.head.appendChild(meta)
  }
  const colors = { classic: '#08111f', tech: '#01070d', light: '#f3f6fb', glass: '#0c1126', wallboard: '#020708' }
  meta.setAttribute('content', colors[skin.value] || colors.classic)
  document.documentElement.style.colorScheme = skin.value === 'light' ? 'light' : 'dark'
}

function applyAppearanceToDom() {
  const root = document.documentElement
  root.dataset.skin = skin.value
  root.dataset.density = density.value
  root.dataset.layout = layout.value
  root.dataset.dashboardTemplate = templatePreview.value || dashboardTemplate.value
  updateBrowserThemeColor()
}

async function syncAppearanceNow() {
  if (!user.value || appearanceApplyingRemote) return
  const payload = appearancePayload()
  try {
    const result = await api('/api/auth/appearance', {
      method: 'PUT',
      body: JSON.stringify({ preferences: payload }),
    })
    appearanceRemoteUpdatedAt = Number(result?.updated_at || appearanceRemoteUpdatedAt || 0)
    writeAppearanceCache(payload, appearanceRemoteUpdatedAt * 1000 || Date.now())
  } catch (error) {
    console.warn('appearance sync failed', error)
  }
}

function queueAppearanceSync() {
  if (typeof window === 'undefined' || !user.value || appearanceApplyingRemote) return
  if (appearanceSyncTimer) window.clearTimeout(appearanceSyncTimer)
  appearanceSyncTimer = window.setTimeout(() => {
    appearanceSyncTimer = 0
    syncAppearanceNow()
  }, 220)
}

async function loadAppearance() {
  const cached = readAppearanceCache()
  let selected = cached
  let remote = null
  try {
    remote = await api('/api/auth/appearance')
  } catch (error) {
    console.warn('appearance load fallback to browser cache', error)
  }

  if (remote?.configured && remote.preferences) {
    selected = remote.preferences
    appearanceRemoteUpdatedAt = Number(remote.updated_at || 0)
  }

  appearanceApplyingRemote = true
  applyAppearancePayload(selected)
  applyAppearanceToDom()
  appearanceApplyingRemote = false
  writeAppearanceCache(appearancePayload(), appearanceRemoteUpdatedAt * 1000 || Date.now())

  // V10 migration: the first authenticated browser carrying a V9 local preference
  // seeds the account profile only when the server has no preference yet.
  if (!remote?.configured && cached) await syncAppearanceNow()
}

function saveAppearance() {
  const payload = appearancePayload()
  writeAppearanceCache(payload)
  queueAppearanceSync()
}

async function refreshAppearanceFromServer() {
  if (!user.value || appearanceApplyingRemote) return
  try {
    const remote = await api('/api/auth/appearance')
    const updatedAt = Number(remote?.updated_at || 0)
    if (!remote?.configured || updatedAt <= appearanceRemoteUpdatedAt) return
    appearanceRemoteUpdatedAt = updatedAt
    appearanceApplyingRemote = true
    applyAppearancePayload(remote.preferences)
    applyAppearanceToDom()
    writeAppearanceCache(appearancePayload(), updatedAt * 1000)
    appearanceApplyingRemote = false
    await refreshMountedChartsForAppearance()
  } catch (error) {
    console.warn('appearance refresh failed', error)
    appearanceApplyingRemote = false
  }
}

function handleAppearanceVisibility() {
  if (document.visibilityState === 'visible') refreshAppearanceFromServer()
}

function nextChartFrame() {
  if (typeof requestAnimationFrame === 'undefined') return Promise.resolve()
  return new Promise(resolve => requestAnimationFrame(resolve))
}

function disposeDetachedCharts() {
  Object.entries(charts).forEach(([key, chart]) => {
    const dom = chart?.getDom?.()
    if (!dom || !dom.isConnected) {
      chart?.dispose?.()
      delete charts[key]
    }
  })
}

async function refreshMountedChartsForAppearance() {
  if (!['home', 'history'].includes(page.value)) {
    chartAppearanceRefreshPending = true
    disposeDetachedCharts()
    return
  }
  await nextTick()
  await nextChartFrame()
  await nextChartFrame()
  disposeDetachedCharts()
  if (page.value === 'home') renderRealtimeCharts()
  if (page.value === 'history') renderHistoryCharts()
  observeChartElements()
  resizeCharts()
  chartAppearanceRefreshPending = false
}

async function refreshChartsForAppearance() {
  chartAppearanceRefreshPending = true
  await refreshMountedChartsForAppearance()
}

async function setSkin(nextSkin) {
  if (!SKINS.some(item => item.id === nextSkin)) return
  skin.value = nextSkin
  applyAppearanceToDom()
  saveAppearance()
  skinMenuOpen.value = false
  await refreshChartsForAppearance()
}

// One tap between the light skin and the dark skin used before it.
async function toggleLightDark() {
  if (skin.value === 'light') {
    await setSkin(darkSkin.value || 'classic')
  } else {
    darkSkin.value = skin.value
    await setSkin('light')
  }
}

function setOpenMode(next) {
  if (!OPEN_MODES.some(item => item.id === next)) return
  openMode.value = next
  saveAppearance()
}

async function setDensity(nextDensity) {
  if (!DENSITIES.some(item => item.id === nextDensity)) return
  density.value = nextDensity
  applyAppearanceToDom()
  saveAppearance()
  await refreshChartsForAppearance()
}

function setHomeSplit(next) {
  if (!HOME_SPLITS.some(item => item.id === next)) return
  homeSplit.value = next
  saveAppearance()
}

function setHomeDirection(next) {
  if (!HOME_DIRECTIONS.some(item => item.id === next)) return
  homeDirection.value = next
  saveAppearance()
  refreshMountedChartsForAppearance()
}

function setHomeSwap(value) {
  homeSwap.value = Boolean(value)
  saveAppearance()
}

function applyHomeData(data) {
  homeInfo.page_title = data.page_title || ''
  homeInfo.slogan = data.slogan || ''
  homeInfo.hero = { ...DEFAULT_HERO, ...(data.hero || {}) }
  homeInfo.search_engines = Array.isArray(data.search_engines) ? data.search_engines : []
  homeInfo.default_engine = data.default_engine || homeInfo.search_engines[0]?.id || ''
  homeInfo.group_bar = Boolean(data.group_bar)
  homeInfo.form.page_title = homeInfo.page_title
  homeInfo.form.slogan = homeInfo.slogan
  homeInfo.form.hero = { ...homeInfo.hero }
  homeInfo.form.search_engines = homeInfo.search_engines.map((engine) => ({ ...engine }))
  homeInfo.form.default_engine = homeInfo.default_engine
  homeInfo.form.group_bar = homeInfo.group_bar
}

async function loadHomeInfo() {
  try {
    const data = await api('/api/home/settings')
    applyHomeData(data)
    homeInfo.docker_panel_profile = data.docker_panel_profile || null
  } catch {}
}

function addSearchEngine() {
  if (homeInfo.form.search_engines.length >= 10) return
  homeInfo.form.search_engines.push({ id: `engine-${Date.now().toString(36)}`, name: '', url: '' })
}

function removeSearchEngine(index) {
  const [removed] = homeInfo.form.search_engines.splice(index, 1)
  if (removed?.id === homeInfo.form.default_engine) homeInfo.form.default_engine = homeInfo.form.search_engines[0]?.id || ''
}

async function saveHomeOptions() {
  const engines = homeInfo.form.search_engines.filter((engine) => engine.name.trim() || engine.url.trim())
  if (engines.some((engine) => !engine.name.trim() || !/^https?:\/\/\S+$/i.test(engine.url.trim()) || !engine.url.includes('{query}'))) {
    flash('每个搜索引擎都要有名称，地址以 http:// 或 https:// 开头并包含 {query}')
    return
  }
  homeInfo.savingOptions = true
  try {
    const data = await api('/api/home/settings', { method: 'PUT', body: JSON.stringify({
      hero: homeInfo.form.hero, group_bar: homeInfo.form.group_bar, default_engine: homeInfo.form.default_engine,
      search_engines: engines.map(({ id, name, url }) => ({ id, name: name.trim(), url: url.trim() })),
    }) })
    applyHomeData(data)
    flash('已保存首页的时间、搜索和分组栏')
  } catch (error) {
    flash(`保存失败：${error.message}`)
  } finally {
    homeInfo.savingOptions = false
  }
}

async function saveHomeInfo() {
  try {
    const data = await api('/api/home/settings', { method: 'PUT', body: JSON.stringify({ page_title: homeInfo.form.page_title, slogan: homeInfo.form.slogan }) })
    homeInfo.page_title = homeInfo.form.page_title = data.page_title
    homeInfo.slogan = homeInfo.form.slogan = data.slogan
    flash('已保存页面标题和标语')
  } catch (error) {
    flash(`保存失败：${error.message}`)
  }
}

async function applyDockerPanelAppearance() {
  homeInfo.applying = true
  try {
    const data = await api('/api/home/settings/apply-docker-panel', { method: 'POST', body: JSON.stringify({}) })
    applyHomeData(data)
    reloadTheme()
    flash('已应用 Docker-Panel 的外观')
  } catch (error) {
    flash(`应用失败：${error.message}`)
  } finally {
    homeInfo.applying = false
  }
}

async function setLayout(nextLayout) {
  if (!LAYOUTS.some(item => item.id === nextLayout)) return
  layout.value = nextLayout
  applyAppearanceToDom()
  saveAppearance()
  await refreshChartsForAppearance()
}

async function resetAppearance() {
  await applyDashboardTemplate(DEFAULT_TEMPLATE_ID, false)
  flash('\u5df2\u6062\u590d\u9ed8\u8ba4\u770b\u677f\u6a21\u677f')
}

function findDashboardTemplate(id) {
  return allDashboardTemplates.value.find(item => item.id === id) || DASHBOARD_TEMPLATES.find(item => item.id === DEFAULT_TEMPLATE_ID) || DASHBOARD_TEMPLATES[0]
}

function effectiveOverviewMode(key) {
  return widgetOverrides.value?.[key] || displayDashboardTemplate.value?.visuals?.[key] || 'number'
}

function effectiveChartMode(key) {
  return chartOverrides.value?.[key] || displayDashboardTemplate.value?.charts?.[key] || 'line'
}

function overviewOptionsFor(key) {
  if (key === 'network') return OVERVIEW_VISUAL_OPTIONS.filter(item => ['number', 'lcd'].includes(item.id))
  return OVERVIEW_VISUAL_OPTIONS
}

async function setWidgetOverride(key, mode) {
  if (!overviewOptionsFor(key).some(item => item.id === mode)) return
  widgetOverrides.value = { ...widgetOverrides.value, [key]: mode }
  templatePreview.value = ''
  templatePreviewSnapshot = null
  applyAppearanceToDom()
  saveAppearance()
  await refreshChartsForAppearance()
}

async function setChartOverride(key, mode) {
  if (!CHART_VISUAL_OPTIONS.some(item => item.id === mode)) return
  chartOverrides.value = { ...chartOverrides.value, [key]: mode }
  templatePreview.value = ''
  templatePreviewSnapshot = null
  applyAppearanceToDom()
  saveAppearance()
  await refreshChartsForAppearance()
}

function resolvedVisuals() {
  return Object.fromEntries(OVERVIEW_CUSTOM_FIELDS.map(item => [item.key, effectiveOverviewMode(item.key)]))
}

function resolvedCharts() {
  return Object.fromEntries(CHART_CUSTOM_FIELDS.map(item => [item.key, effectiveChartMode(item.key)]))
}

async function previewDashboardTemplate(id) {
  const template = findDashboardTemplate(id)
  if (!template) return
  if (!templatePreviewSnapshot) {
    templatePreviewSnapshot = {
      skin: skin.value,
      density: density.value,
      layout: layout.value,
      dashboardTemplate: dashboardTemplate.value,
      widgetOverrides: { ...(widgetOverrides.value || {}) },
      chartOverrides: { ...(chartOverrides.value || {}) },
    }
  }
  templatePreview.value = template.id
  if (template.skin) skin.value = template.skin
  density.value = template.density
  layout.value = template.layout
  applyAppearanceToDom()
  await refreshChartsForAppearance()
}

async function cancelDashboardTemplatePreview() {
  if (!templatePreviewSnapshot) {
    templatePreview.value = ''
    applyAppearanceToDom()
    return
  }
  skin.value = templatePreviewSnapshot.skin
  density.value = templatePreviewSnapshot.density
  layout.value = templatePreviewSnapshot.layout
  dashboardTemplate.value = templatePreviewSnapshot.dashboardTemplate
  widgetOverrides.value = { ...templatePreviewSnapshot.widgetOverrides }
  chartOverrides.value = { ...templatePreviewSnapshot.chartOverrides }
  templatePreview.value = ''
  templatePreviewSnapshot = null
  applyAppearanceToDom()
  await refreshChartsForAppearance()
}

async function applyDashboardTemplate(id, announce = true) {
  const template = findDashboardTemplate(id)
  if (!template) return
  dashboardTemplate.value = template.id
  templatePreview.value = ''
  templatePreviewSnapshot = null
  widgetOverrides.value = {}
  chartOverrides.value = {}
  if (template.skin) skin.value = template.skin
  density.value = template.density
  layout.value = template.layout
  applyAppearanceToDom()
  saveAppearance()
  skinMenuOpen.value = false
  await refreshChartsForAppearance()
  if (announce) flash(`\u5df2\u5e94\u7528\u6a21\u677f\uff1a${template.name}`)
}

async function restoreDashboardTemplateDefaults() {
  await applyDashboardTemplate(dashboardTemplate.value, false)
  flash('\u5df2\u6062\u590d\u5f53\u524d\u6a21\u677f\u9ed8\u8ba4')
}

function saveCurrentAsCustomTemplate() {
  const name = window.prompt('\u8bf7\u8f93\u5165\u81ea\u5b9a\u4e49\u6a21\u677f\u540d\u79f0')
  if (!name?.trim()) return
  const item = {
    id: `custom-${Date.now()}`,
    code: 'MY',
    name: name.trim(),
    description: '\u4ece\u5f53\u524d\u770b\u677f\u663e\u793a\u65b9\u5f0f\u4fdd\u5b58',
    inspiration: '\u6211\u7684\u6a21\u677f',
    preview: 'custom',
    custom: true,
    skin: skin.value,
    density: density.value,
    layout: layout.value,
    visuals: resolvedVisuals(),
    charts: resolvedCharts(),
  }
  customTemplates.value = [...customTemplates.value, item]
  dashboardTemplate.value = item.id
  widgetOverrides.value = {}
  chartOverrides.value = {}
  templatePreview.value = ''
  templatePreviewSnapshot = null
  applyAppearanceToDom()
  saveAppearance()
  flash(`\u5df2\u4fdd\u5b58\u6211\u7684\u6a21\u677f\uff1a${item.name}`)
}

async function deleteCustomTemplate(item) {
  if (!item?.custom) return
  if (!window.confirm(`\u786e\u8ba4\u5220\u9664\u81ea\u5b9a\u4e49\u6a21\u677f ${item.name}\uff1f`)) return
  customTemplates.value = customTemplates.value.filter(template => template.id !== item.id)
  if (dashboardTemplate.value === item.id) {
    await applyDashboardTemplate(DEFAULT_TEMPLATE_ID, false)
  } else {
    saveAppearance()
  }
  flash('\u81ea\u5b9a\u4e49\u6a21\u677f\u5df2\u5220\u9664')
}

function chartCssVar(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return value || fallback
}


function openSettings(section = 'appearance') {
  settingsSection.value = section
  settingsOpen.value = true
}

function closeSettingsOnEscape(event) {
  if (event.key === 'Escape' && settingsOpen.value && !document.querySelector('dialog[open]')) closeSettings()
}

function closeSettings() {
  if (embedSettings) return
  settingsOpen.value = false
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  let data = {}
  try { data = await response.json() } catch {}
  if (response.status === 401 && path !== '/api/auth/login') {
    user.value = null
    throw new Error('登录状态已失效')
  }
  if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`)
  return data
}

function flash(message) {
  toast.value = message
  window.setTimeout(() => { if (toast.value === message) toast.value = '' }, 2600)
}

async function bootstrap() {
  loading.value = true
  try {
    const data = await api('/api/auth/me')
    user.value = data.user
    if (data.user?.display) page.value = 'home'
    reloadTheme()
    await loadAppearance()
    loadHomeInfo()
    if (embedSettings || (openSettingsOnLoad && !data.user?.display)) openSettings('appearance')
    await refreshAll()
  } catch {
    user.value = null
  } finally {
    loading.value = false
  }
}

async function login() {
  loginError.value = ''
  try {
    const data = await api('/api/auth/login', { method: 'POST', body: JSON.stringify(loginForm) })
    user.value = data.user
    loginForm.password = ''
    reloadTheme()
    await loadAppearance()
    loadHomeInfo()
    if (embedSettings || (openSettingsOnLoad && !data.user?.display)) openSettings('appearance')
    await refreshAll()
  } catch (error) {
    loginError.value = error.message
  }
}

async function logout() {
  try { await api('/api/auth/logout', { method: 'POST' }) } catch {}
  user.value = null
  summary.value = null
  page.value = 'home'
  resetTheme()
}

async function changePassword() {
  try {
    const wasForced = Boolean(user.value?.must_change_password)
    const data = await api('/api/auth/change-password', { method: 'POST', body: JSON.stringify(passwordForm) })
    user.value = data.user
    passwordForm.current_password = ''
    passwordForm.new_password = ''
    if (wasForced) {
      closeSettings()
      await refreshAll()
    }
    flash('密码已修改')
  } catch (error) { flash(error.message) }
}

async function refreshAll() {
  if (user.value?.must_change_password) {
    openSettings('account')
    return
  }
  await Promise.all([refreshSummary(), refreshSystem()])
  if (isAdmin.value) await loadUsers()
  if (page.value === 'history') await loadHistoryDashboard()
}

function diskKey(row, index) {
  return String(row.disk_id || row.disk_model || row.disk_description || index)
}
function diskName(row, index) {
  const id = row.disk_id || index + 1
  return `硬盘 ${id}${row.disk_model ? ` · ${row.disk_model}` : ''}`
}
function fanKey(row, index) {
  return String(row.fan_uid || `${row.fan_type || row.source || 'fan'}-${row.channel || index}`)
}
function fanName(row, index) {
  return row.fan_name || `风扇 ${index + 1}`
}

const PCIE_CHART_METRICS = new Set([
  'qnap_pcie_gpu_utilization_percent',
  'qnap_pcie_gpu_memory_usage_percent',
  'qnap_pcie_accelerator_utilization_percent',
  'qnap_pcie_accelerator_memory_usage_percent',
  'qnap_pcie_gpu_encoder_percent',
  'qnap_pcie_gpu_decoder_percent',
  'qnap_pcie_gpu_temperature_celsius',
  'qnap_pcie_sensor_temperature_celsius',
  'qnap_pcie_gpu_fan_percent',
  'qnap_pcie_gpu_power_watts',
  'qnap_pcie_sensor_power_watts',
  'qnap_pcie_nic_receive_bits_per_second',
  'qnap_pcie_nic_transmit_bits_per_second',
  'qnap_pcie_storage_read_bytes_per_second',
  'qnap_pcie_storage_write_bytes_per_second',
])


const PCIE_ACCESSORY_GUIDE = [
  { id: 'network', name: '高速网卡', examples: '1 / 2.5 / 5 / 10 / 25 / 100GbE', chart: '识别到外接网口后显示链路与速率；吞吐趋势需至少两个 30 秒样本' },
  { id: 'qm2', name: 'QM2 / NVMe', examples: 'M.2 NVMe / NVMe + 10GbE', chart: '直接识别到 NVMe 控制器时显示容量、温度与读写趋势' },
  { id: 'accelerator', name: 'GPU / AI 加速', examples: 'NVIDIA GPU / Edge AI Accelerator', chart: 'NVIDIA 使用 QNAP GPU Driver 遥测；其他加速卡仅展示驱动实际暴露的指标' },
  { id: 'storage', name: 'SAS / SATA / PCIe JBOD', examples: 'HBA / 储存扩展卡', chart: '可显示设备状态与通用传感器；当前不伪造 HBA/JBOD 控制器吞吐' },
  { id: 'interface', name: '接口扩展', examples: 'USB / Thunderbolt / Fibre Channel / Wi-Fi', chart: '支持实际 PCIe 设备识别；只有驱动暴露标准指标时才显示性能数据' },
]

const PCIE_CHART_GROUPS = [
  { id: 'gpu', label: 'GPU / AI', metrics: ['qnap_pcie_gpu_utilization_percent', 'qnap_pcie_gpu_memory_usage_percent', 'qnap_pcie_accelerator_utilization_percent', 'qnap_pcie_accelerator_memory_usage_percent', 'qnap_pcie_gpu_temperature_celsius', 'qnap_pcie_gpu_power_watts'] },
  { id: 'nic', label: '网卡吞吐', metrics: ['qnap_pcie_nic_receive_bits_per_second', 'qnap_pcie_nic_transmit_bits_per_second'] },
  { id: 'storage', label: 'NVMe 读写', metrics: ['qnap_pcie_storage_read_bytes_per_second', 'qnap_pcie_storage_write_bytes_per_second'] },
  { id: 'sensor', label: '温度 / 功耗', metrics: ['qnap_pcie_sensor_temperature_celsius', 'qnap_pcie_sensor_power_watts'] },
]

const pcieChartCapabilities = computed(() => PCIE_CHART_GROUPS.map(group => ({
  ...group,
  available: group.metrics.some(metric => hasHardwareMetric(metric)),
})))

function pcieMetricTitle(item, index = 0) {
  const labels = item.labels || {}
  const prefix = [labels.slot, labels.model || labels.interface || labels.device].filter(Boolean).join(' · ')
  const suffix = ({
    qnap_pcie_gpu_utilization_percent: 'GPU',
    qnap_pcie_accelerator_utilization_percent: 'AI',
    qnap_pcie_accelerator_memory_usage_percent: 'AI MEM',
    qnap_pcie_gpu_memory_usage_percent: '显存',
    qnap_pcie_gpu_encoder_percent: '编码器',
    qnap_pcie_gpu_decoder_percent: '解码器',
    qnap_pcie_gpu_temperature_celsius: '温度',
    qnap_pcie_sensor_temperature_celsius: '温度',
    qnap_pcie_gpu_fan_percent: '风扇',
    qnap_pcie_gpu_power_watts: '功耗',
    qnap_pcie_sensor_power_watts: '功耗',
    qnap_pcie_nic_receive_bits_per_second: '下载',
    qnap_pcie_nic_transmit_bits_per_second: '上传',
    qnap_pcie_storage_read_bytes_per_second: '读取',
    qnap_pcie_storage_write_bytes_per_second: '写入',
  })[item.metric] || item.metric || `指标 ${index + 1}`
  return prefix ? `${prefix} · ${suffix}` : suffix
}

function pcieMetricKey(item, index = 0) {
  const labels = item.labels || {}
  return [item.metric, labels.bdf, labels.slot, labels.model, labels.interface, labels.device, labels.channel, index].filter(value => value !== '' && value != null).join('|')
}

function pcieMetricsForDevice(device, names) {
  const wanted = new Set(Array.isArray(names) ? names : [names])
  const bdf = String(device?.bdf || '').toLowerCase()
  return (summary.value?.hardware || []).filter(item => {
    if (!wanted.has(item.metric)) return false
    if (!bdf) return true
    return String(item.labels?.bdf || '').toLowerCase() === bdf
  })
}

function pcieAggregate(device, names, mode = 'max') {
  const values = pcieMetricsForDevice(device, names)
    .map(item => Number(item.value))
    .filter(Number.isFinite)
  if (!values.length) return null
  if (mode === 'sum') return values.reduce((total, value) => total + value, 0)
  return Math.max(...values)
}

function formatBitsRate(value) {
  if (value == null || !Number.isFinite(Number(value))) return '—'
  const units = ['b/s', 'Kb/s', 'Mb/s', 'Gb/s', 'Tb/s']
  let current = Number(value), index = 0
  while (Math.abs(current) >= 1000 && index < units.length - 1) { current /= 1000; index++ }
  return `${current.toFixed(index ? 1 : 0)} ${units[index]}`
}

function pcieDeviceInterfaces(device) {
  const values = pcieMetricsForDevice(device, [
    'qnap_pcie_nic_receive_bits_per_second',
    'qnap_pcie_nic_transmit_bits_per_second',
    'qnap_pcie_nic_speed_mbps',
  ]).map(item => item.labels?.interface).filter(Boolean)
  return [...new Set(values)].join(' + ')
}

function pcieDeviceStats(device) {
  const stats = []
  const add = (key, label, value, display) => {
    if (value == null || !Number.isFinite(Number(value))) return
    stats.push({ key, label, display: display(value) })
  }
  add('gpu-util', 'GPU 负载', pcieAggregate(device, 'qnap_pcie_gpu_utilization_percent'), value => `${formatNumber(value)}%`)
  add('ai-util', 'AI', pcieAggregate(device, 'qnap_pcie_accelerator_utilization_percent'), value => `${formatNumber(value)}%`)
  add('ai-mem', 'AI MEM', pcieAggregate(device, 'qnap_pcie_accelerator_memory_usage_percent'), value => `${formatNumber(value)}%`)
  add('vram', '显存', pcieAggregate(device, 'qnap_pcie_gpu_memory_usage_percent'), value => `${formatNumber(value)}%`)
  add('encoder', '编码器', pcieAggregate(device, 'qnap_pcie_gpu_encoder_percent'), value => `${formatNumber(value)}%`)
  add('decoder', '解码器', pcieAggregate(device, 'qnap_pcie_gpu_decoder_percent'), value => `${formatNumber(value)}%`)
  const temperature = pcieAggregate(device, ['qnap_pcie_gpu_temperature_celsius', 'qnap_pcie_storage_temperature_celsius', 'qnap_pcie_sensor_temperature_celsius'])
  add('temperature', '温度', temperature, value => `${formatNumber(value)}°C`)
  const power = pcieAggregate(device, ['qnap_pcie_gpu_power_watts', 'qnap_pcie_sensor_power_watts'], 'sum')
  add('power', '功耗', power, value => `${formatNumber(value)} W`)
  add('gpu-fan', 'GPU 风扇', pcieAggregate(device, 'qnap_pcie_gpu_fan_percent'), value => `${formatNumber(value)}%`)
  add('sensor-fan', '风扇', pcieAggregate(device, 'qnap_pcie_sensor_fan_rpm'), value => `${formatNumber(value, 0)} RPM`)
  add('nic-rx', '下载', pcieAggregate(device, 'qnap_pcie_nic_receive_bits_per_second', 'sum'), formatBitsRate)
  add('nic-tx', '上传', pcieAggregate(device, 'qnap_pcie_nic_transmit_bits_per_second', 'sum'), formatBitsRate)
  add('nic-speed', '链路', pcieAggregate(device, 'qnap_pcie_nic_speed_mbps', 'sum'), value => `${formatNumber(value, 0)} Mbps`)
  add('storage-read', '读取', pcieAggregate(device, 'qnap_pcie_storage_read_bytes_per_second', 'sum'), formatRate)
  add('storage-write', '写入', pcieAggregate(device, 'qnap_pcie_storage_write_bytes_per_second', 'sum'), formatRate)
  add('storage-capacity', '容量', pcieAggregate(device, 'qnap_pcie_storage_capacity_bytes', 'sum'), formatBytes)
  return stats.slice(0, 8)
}

function hasHardwareMetric(names) {
  const wanted = new Set(Array.isArray(names) ? names : [names])
  return (summary.value?.hardware || []).some(item => wanted.has(item.metric))
}

function pcieNoMetricMessage(device) {
  if (String(device?.vendor || '').toUpperCase() !== 'NVIDIA') {
    return '已识别设备，但当前驱动 / sysfs 未暴露可绘制性能指标，不生成虚假曲线。'
  }
  const telemetry = (summary.value?.hardware || []).find(item => item.metric === 'qnap_pcie_nvidia_telemetry_available')
  if (!telemetry) return '已识别 NVIDIA GPU，正在等待 NVIDIA 遥测采样。'
  if (Number(telemetry.value) > 0) return 'NVIDIA 遥测已连接，正在等待可绘制 GPU 指标。'
  const status = String(telemetry.labels?.status || '')
  const labels = {
    package_missing: '未找到 QNAP NVIDIA GPU Driver 包',
    binary_missing: '未找到 QNAP nvidia-smi',
    execution_failed: 'QNAP nvidia-smi 执行失败',
    empty_output: 'QNAP nvidia-smi 未返回 GPU 数据',
    parse_failed: 'NVIDIA 遥测数据解析失败',
  }
  return `已识别 NVIDIA GPU，但${labels[status] || 'NVIDIA 遥测暂不可用'}。`
}

async function applySummaryData(data) {
  summary.value = data
  settingsForm.device_name = data.device_name || ''
  if (data.realtime_sample_timestamp) lastCoreRefreshAt.value = Number(data.realtime_sample_timestamp)

  const diskTemps = {}
  ;(data.disks || []).forEach((row, index) => {
    diskTemps[diskKey(row, index)] = { name: diskName(row, index), value: Number(row.temperature) }
  })
  const fanSpeeds = {}
  ;(data.fans || []).forEach((row, index) => {
    fanSpeeds[fanKey(row, index)] = { name: fanName(row, index), value: Number(row.rpm) }
  })
  const pcieMetrics = {}
  ;(data.hardware || []).forEach((item, index) => {
    if (!PCIE_CHART_METRICS.has(item.metric)) return
    pcieMetrics[pcieMetricKey(item, index)] = {
      name: pcieMetricTitle(item, index),
      metric: item.metric,
      value: Number(item.value),
    }
  })
  const point = {
    ts: Number(data.realtime_sample_timestamp || data.server_time) * 1000,
    cpu: data.cpu_percent,
    memory: data.memory_percent,
    networkRx: data.network_rx_bps,
    networkTx: data.network_tx_bps,
    cpuTemp: data.cpu_temperature,
    systemTemp: data.system_temperature,
    diskTemps,
    fanSpeeds,
    pcieMetrics,
  }
  const previousPoint = realtimePoints[realtimePoints.length - 1]
  if (previousPoint && previousPoint.ts === point.ts) realtimePoints.splice(realtimePoints.length - 1, 1, point)
  else realtimePoints.push(point)
  while (realtimePoints.length > 120) realtimePoints.shift()
  await nextTick()
  renderRealtimeCharts()
}

async function refreshSummary() {
  if (!user.value) return
  try {
    const data = await api('/api/dashboard/summary')
    await applySummaryData(data)
  } catch (error) { console.warn(error) }
}

async function refreshSystem() {
  if (!user.value) return
  try { systemStatus.value = await api('/api/system/status') } catch {}
}

async function manualRefreshCore() {
  if (!user.value || coreRefreshing.value) return
  coreRefreshing.value = true
  try {
    const data = await api('/api/dashboard/refresh', { method: 'POST' })
    await applySummaryData(data)
    const memoryOk = data.manual_refresh?.memory !== false
    flash(memoryOk ? 'CPU、内存、网络已刷新' : 'CPU、网络已刷新；内存沿用最近自动采样')
  } catch (error) {
    flash(`实时数据刷新失败：${error.message}`)
  } finally {
    coreRefreshing.value = false
  }
}

async function setMode(nextMode) {
  if (!canOperate.value || nextMode === mode.value) return
  try {
    await api('/api/system/mode', { method: 'PUT', body: JSON.stringify({ mode: nextMode }) })
    await refreshAll()
    flash(nextMode === 'full' ? 'Full 已开启，开始记录历史数据' : 'Lite 已开启，历史数据停止新增')
  } catch (error) { flash(error.message) }
}

async function saveSettings() {
  try {
    await api('/api/system/settings', { method: 'PUT', body: JSON.stringify(settingsForm) })
    await refreshSummary()
    flash('设备名称已保存')
  } catch (error) { flash(error.message) }
}

async function loadUsers() {
  if (!isAdmin.value) return
  try { users.value = (await api('/api/users')).users } catch (error) { flash(error.message) }
}

async function createUser() {
  try {
    await api('/api/users', { method: 'POST', body: JSON.stringify(newUser) })
    Object.assign(newUser, { username: '', password: '', role: 'viewer' })
    await loadUsers()
    flash('用户已创建')
  } catch (error) { flash(error.message) }
}

async function updateUser(item, patch) {
  try {
    await api(`/api/users/${item.id}`, { method: 'PUT', body: JSON.stringify(patch) })
    await loadUsers()
    flash('用户已更新')
  } catch (error) { flash(error.message) }
}

async function resetUserPassword(item) {
  const password = window.prompt(`为 ${item.username} 设置临时密码（至少 10 位）`)
  if (!password) return
  try {
    await api(`/api/users/${item.id}/reset-password`, { method: 'POST', body: JSON.stringify({ password }) })
    flash('临时密码已设置，该用户下次登录需修改密码')
  } catch (error) { flash(error.message) }
}

async function deleteUser(item) {
  if (!window.confirm(`确认删除用户 ${item.username}？`)) return
  try {
    await api(`/api/users/${item.id}`, { method: 'DELETE' })
    await loadUsers()
    flash('用户已删除')
  } catch (error) { flash(error.message) }
}

async function loadHistoryDashboard() {
  try {
    historyDashboard.value = await api(`/api/history/dashboard?range=${historyRange.value}`)
    await nextTick()
    renderHistoryCharts()
  } catch (error) {
    historyDashboard.value = { groups: {} }
    flash(error.message)
  }
}

// The chart library is about 600 KB; it is fetched the first time a chart is on screen.
let echarts = null
let echartsLoading = null

function loadCharts() {
  if (!echartsLoading) {
    echartsLoading = import('./lib/echarts.js').then((module) => {
      echarts = module.default
      nextTick(() => {
        if (page.value === 'home') renderRealtimeCharts()
        if (page.value === 'history') renderHistoryCharts()
      })
    }).catch(() => {
      echartsLoading = null
    })
  }
  return echartsLoading
}

function ensureChart(key, el) {
  if (!echarts) {
    if (el) loadCharts()
    return null
  }
  if (!el) return null
  const current = charts[key]
  if (current && current.getDom?.() !== el) {
    current.dispose?.()
    delete charts[key]
  }
  const attached = echarts.getInstanceByDom(el)
  if (attached) {
    charts[key] = attached
    return attached
  }
  if (!charts[key] || charts[key].isDisposed?.()) charts[key] = localizeChart(echarts.init(el))
  return charts[key]
}

function formatAxis(value, unit) {
  if (unit === '%') return `${formatNumber(value, 0)}%`
  if (unit === '°C') return `${formatNumber(value, 0)}°`
  if (unit === 'RPM') return formatCompact(value)
  if (unit === 'B/s') return `${formatBytes(value)}/s`
  if (unit === 'bit/s') return `${formatCompact(value)} b/s`
  if (unit === 'W') return `${formatNumber(value, 0)} W`
  return formatCompact(value)
}

function isMobileChartViewport() {
  return typeof window !== 'undefined' && window.matchMedia('(max-width: 640px)').matches
}

function lineOption(series, unit, { min = null, max = null, style = 'line', showSinglePoint = false } = {}) {
  const chartText = chartCssVar('--chart-text', '#94a3b8')
  const chartGrid = chartCssVar('--chart-grid', '#1e293b')
  const mobile = isMobileChartViewport()
  const chartFontSize = mobile ? 13 : 12
  const chartMode = CHART_VISUAL_OPTIONS.some(item => item.id === style) ? style : 'line'
  const barMode = chartMode === 'bar'
  const areaMode = chartMode === 'area'
  const smoothMode = chartMode === 'smooth'
  const stepMode = chartMode === 'step'
  const yAxis = {
    type: 'value',
    axisLabel: { color: chartText, fontSize: chartFontSize, formatter: value => formatAxis(value, unit) },
    splitLine: { lineStyle: { color: chartGrid } },
  }
  if (min != null) yAxis.min = min
  if (max != null) yAxis.max = max
  return {
    animation: !(typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches),
    animationDuration: mobile ? 260 : 320,
    animationDurationUpdate: mobile ? 160 : 210,
    animationEasing: 'cubicOut',
    animationEasingUpdate: 'cubicOut',
    tooltip: { trigger: 'axis', confine: mobile },
    legend: {
      type: 'scroll',
      textStyle: { color: chartText, fontSize: chartFontSize },
      top: mobile ? 2 : 3,
      itemGap: mobile ? 8 : 10,
      itemWidth: mobile ? 12 : 25,
      itemHeight: mobile ? 7 : 14,
    },
    grid: { left: mobile ? 60 : 58, right: mobile ? 10 : 22, top: mobile ? 50 : 48, bottom: mobile ? 40 : 36 },
    xAxis: { type: 'time', axisLabel: { color: chartText, fontSize: chartFontSize, hideOverlap: true }, splitLine: { show: false } },
    yAxis,
    series: series.map(item => ({
      name: item.name,
      type: barMode ? 'bar' : 'line',
      // ALPHA8_PCIE_SINGLE_POINT_FIX
      showSymbol: showSinglePoint && item.data.length === 1,
      symbolSize: showSinglePoint && item.data.length === 1 ? (mobile ? 8 : 7) : undefined,
      connectNulls: true,
      smooth: smoothMode,
      step: stepMode ? 'middle' : false,
      barMaxWidth: barMode ? (mobile ? 12 : 18) : undefined,
      data: item.data,
      areaStyle: areaMode || (smoothMode && item.area) ? { opacity: areaMode ? 0.12 : 0.07 } : undefined,
      lineStyle: barMode ? undefined : { width: smoothMode ? 2.5 : 2 },
    })),
  }
}

function styledLineOption(key, series, unit, options = {}) {
  return lineOption(series, unit, { ...options, style: effectiveChartMode(key) })
}

// ALPHA9_PCIE_CHART_FIX
function pcieLineOption(series, unit, options = {}) {
  return styledLineOption('pcie', series, unit, { ...options, showSinglePoint: true })
}

function nestedRealtimeSeries(field) {
  const labels = {}
  realtimePoints.forEach(point => {
    Object.entries(point[field] || {}).forEach(([key, item]) => { labels[key] = item.name })
  })
  return Object.entries(labels).map(([key, name]) => ({
    name,
    data: realtimePoints
      .filter(point => point[field]?.[key]?.value != null)
      .map(point => [point.ts, point[field][key].value]),
  }))
}

function pcieRealtimeSeries(metricNames) {
  const wanted = new Set(metricNames)
  const labels = {}
  realtimePoints.forEach(point => {
    Object.entries(point.pcieMetrics || {}).forEach(([key, item]) => {
      if (wanted.has(item.metric)) labels[key] = item.name
    })
  })
  return Object.entries(labels).map(([key, name]) => ({
    name,
    data: realtimePoints
      .filter(point => point.pcieMetrics?.[key]?.value != null)
      .map(point => [point.ts, point.pcieMetrics[key].value]),
  }))
}

function renderRealtimeCharts() {
  const cpuMemory = ensureChart('rt-cpu-memory', realtimeCpuMemoryEl.value)
  cpuMemory?.setOption(styledLineOption('cpuMemory', [
    { name: 'CPU 使用率', data: realtimePoints.filter(p => p.cpu != null).map(p => [p.ts, p.cpu]), area: true },
    { name: '内存使用率', data: realtimePoints.filter(p => p.memory != null).map(p => [p.ts, p.memory]), area: true },
  ], '%', { min: 0, max: 100 }), true)

  const temperatures = [
    { name: 'CPU 温度', data: realtimePoints.filter(p => p.cpuTemp != null).map(p => [p.ts, p.cpuTemp]) },
    { name: '系统温度', data: realtimePoints.filter(p => p.systemTemp != null).map(p => [p.ts, p.systemTemp]) },
    ...nestedRealtimeSeries('diskTemps'),
  ].filter(row => row.data.length)
  ensureChart('rt-temperature', realtimeTemperatureEl.value)?.setOption(styledLineOption('temperature', temperatures, '°C'), true)

  const fans = nestedRealtimeSeries('fanSpeeds')
  ensureChart('rt-fan', realtimeFanEl.value)?.setOption(styledLineOption('fan', fans, 'RPM', { min: 0 }), true)

  ensureChart('rt-network', realtimeNetworkEl.value)?.setOption(styledLineOption('network', [
    { name: '下载', data: realtimePoints.filter(p => p.networkRx != null).map(p => [p.ts, p.networkRx]), area: true },
    { name: '上传', data: realtimePoints.filter(p => p.networkTx != null).map(p => [p.ts, p.networkTx]), area: true },
  ], 'B/s', { min: 0 }), true)

  ensureChart('rt-pcie-gpu', realtimePcieGpuEl.value)?.setOption(pcieLineOption(pcieRealtimeSeries([
    'qnap_pcie_gpu_utilization_percent', 'qnap_pcie_gpu_memory_usage_percent', 'qnap_pcie_accelerator_utilization_percent', 'qnap_pcie_accelerator_memory_usage_percent', 'qnap_pcie_gpu_encoder_percent', 'qnap_pcie_gpu_decoder_percent',
  ]), '%', { min: 0, max: 100 }), true)
  ensureChart('rt-pcie-temperature', realtimePcieTemperatureEl.value)?.setOption(pcieLineOption(pcieRealtimeSeries([
    'qnap_pcie_gpu_temperature_celsius', 'qnap_pcie_sensor_temperature_celsius',
  ]), '°C'), true)
  ensureChart('rt-pcie-fan', realtimePcieFanEl.value)?.setOption(pcieLineOption(pcieRealtimeSeries(['qnap_pcie_gpu_fan_percent']), '%', { min: 0, max: 100 }), true)
  ensureChart('rt-pcie-power', realtimePciePowerEl.value)?.setOption(pcieLineOption(pcieRealtimeSeries([
    'qnap_pcie_gpu_power_watts', 'qnap_pcie_sensor_power_watts',
  ]), 'W', { min: 0 }), true)
  ensureChart('rt-pcie-nic', realtimePcieNicEl.value)?.setOption(pcieLineOption(pcieRealtimeSeries([
    'qnap_pcie_nic_receive_bits_per_second', 'qnap_pcie_nic_transmit_bits_per_second',
  ]), 'bit/s', { min: 0 }), true)
  ensureChart('rt-pcie-storage', realtimePcieStorageEl.value)?.setOption(pcieLineOption(pcieRealtimeSeries([
    'qnap_pcie_storage_read_bytes_per_second', 'qnap_pcie_storage_write_bytes_per_second',
  ]), 'B/s', { min: 0 }), true)
}

function historySeries(group) {
  return (group || []).filter(row => row.points?.length).map(row => ({
    name: row.title,
    data: row.points.map(point => [point.point_ts * 1000, point.avg_value]),
  }))
}

function renderHistoryCharts() {
  const groups = historyDashboard.value?.groups || {}
  ensureChart('history-cpu-memory', historyCpuMemoryEl.value)?.setOption(styledLineOption('cpuMemory', historySeries(groups.cpu_memory), '%', { min: 0, max: 100 }), true)
  ensureChart('history-temperature', historyTemperatureEl.value)?.setOption(styledLineOption('temperature', historySeries(groups.temperatures), '°C'), true)
  ensureChart('history-fan', historyFanEl.value)?.setOption(styledLineOption('fan', historySeries(groups.fans), 'RPM', { min: 0 }), true)
  ensureChart('history-network', historyNetworkEl.value)?.setOption(styledLineOption('network', historySeries(groups.network), 'B/s', { min: 0 }), true)
  ensureChart('history-storage', historyStorageEl.value)?.setOption(styledLineOption('storage', historySeries(groups.storage), '%', { min: 0, max: 100 }), true)
  ensureChart('history-pcie-gpu', historyPcieGpuEl.value)?.setOption(pcieLineOption(historySeries(groups.pcie_gpu), '%', { min: 0, max: 100 }), true)
  ensureChart('history-pcie-temperature', historyPcieTemperatureEl.value)?.setOption(pcieLineOption(historySeries(groups.pcie_temperature), '°C'), true)
  ensureChart('history-pcie-fan', historyPcieFanEl.value)?.setOption(pcieLineOption(historySeries(groups.pcie_fan_percent), '%', { min: 0, max: 100 }), true)
  ensureChart('history-pcie-power', historyPciePowerEl.value)?.setOption(pcieLineOption(historySeries(groups.pcie_power), 'W', { min: 0 }), true)
  ensureChart('history-pcie-nic', historyPcieNicEl.value)?.setOption(pcieLineOption(historySeries(groups.pcie_nic), 'bit/s', { min: 0 }), true)
  ensureChart('history-pcie-storage', historyPcieStorageEl.value)?.setOption(pcieLineOption(historySeries(groups.pcie_storage), 'B/s', { min: 0 }), true)
}

function resizeCharts() { Object.values(charts).forEach(chart => chart?.resize()) }

function observeChartElements() {
  if (typeof ResizeObserver === 'undefined') return
  if (!chartResizeObserver) {
    chartResizeObserver = new ResizeObserver(() => {
      if (chartResizeFrame) cancelAnimationFrame(chartResizeFrame)
      chartResizeFrame = requestAnimationFrame(() => {
        chartResizeFrame = 0
        resizeCharts()
      })
    })
  }
  chartResizeObserver.disconnect()
  document.querySelectorAll('.chart').forEach(element => chartResizeObserver.observe(element))
}

function formatNumber(value, digits = 1) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  return Number(value).toFixed(digits)
}
function formatCompact(value) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  return new Intl.NumberFormat(uiLocale(), { notation: 'compact', maximumFractionDigits: 1 }).format(Number(value))
}
function formatBytes(value) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let v = Number(value), i = 0
  while (Math.abs(v) >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(i > 2 ? 2 : 1)} ${units[i]}`
}
function formatRate(value) { return value == null ? '—' : `${formatBytes(value)}/s` }
function splitNetworkMembers(value) {
  return String(value || '').split(',').map(item => item.trim()).filter(Boolean)
}
function networkPathLabel(network) {
  if (!network?.interface || network.interface === 'none') return '未连通'
  if (network.is_aggregated || network.selection === 'link_aggregation' || network.interface_type === 'bond') return '链路聚合'
  if (network.interface_type === 'physical') return '物理 Adapter'
  return '自动识别'
}
function networkMainLabel(network) {
  if (!network?.interface || network.interface === 'none') return '未识别到连通通路'
  if (network.is_aggregated || network.selection === 'link_aggregation' || network.interface_type === 'bond') {
    return `链路聚合 · ${network.interface}`
  }
  const label = network.adapter_name || network.alias || network.interface
  return label === network.interface ? network.interface : `${label} · ${network.interface}`
}
function networkLinkInfo(network) {
  if (!network?.interface || network.interface === 'none') return '—'
  const members = splitNetworkMembers(network.members)
  if (network.is_aggregated || network.selection === 'link_aggregation' || network.interface_type === 'bond') {
    const parts = []
    if (members.length) parts.push(members.join(' + '))
    if (network.bond_mode) parts.push(network.bond_mode)
    parts.push(network.link_state || 'unknown')
    return parts.join(' · ')
  }
  const parts = []
  if (network.speed_mbps) parts.push(`${formatNumber(network.speed_mbps,0)} Mbps`)
  parts.push(network.link_state || 'unknown')
  return parts.join(' · ')
}
function networkAggregateMembers(row) {
  const members = splitNetworkMembers(row?.members)
  return members.length ? members.join(' + ') : '—'
}
function formatUptime(seconds) {
  if (seconds == null) return '—'
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return `${days}天 ${hours}小时 ${minutes}分`
}
function formatTime(timestamp) {
  if (!timestamp) return '—'
  return new Date(Number(timestamp) * 1000).toLocaleString()
}
function roleName(role) { return ({ viewer: '查看者', operator: '运维', admin: '管理员' })[role] || role }
function collectorName(name) { return ({ qnap: 'QNAP SNMP', host: '宿主机', realtime: '实时资源', process: '进程', pcie: 'PCIe', fan: '风扇' })[name] || name }
function diskHealth(status) {
  const raw = String(status ?? '').trim()
  if (!raw) return '无数据'
  if (/^(0|good|normal|ready|ok|healthy|正常|良好)$/i.test(raw)) return '健康'
  if (/warning|degraded|rebuild|caution|警告|降级|重建/i.test(raw)) return '警告'
  if (/error|failed|failure|bad|critical|异常|错误|失败|-6|-9/i.test(raw)) return '异常'
  if (raw === '-5') return '未安装'
  if (raw === '-4') return '状态未知'
  return raw
}
function metricLabel(item) {
  const label = item.labels?.model || item.labels?.slot || item.labels?.device || item.labels?.bdf || ''
  return label ? `${item.metric} · ${label}` : item.metric
}
function historyHasData(group) { return (group || []).some(row => row.points?.length) }

watch(historyRange, () => { if (page.value === 'history') loadHistoryDashboard() })
watch(() => [homeInfo.page_title, summary.value?.device_name], ([title, device]) => {
  if (typeof document !== 'undefined') document.title = title || (device ? `${device} · QNAP Monitoring` : 'QNAP Monitoring')
})
watch(settingsOpen, async () => {
  await nextTick()
  resizeCharts()
})
watch(page, async value => {
  if (MAIN_PAGES.includes(value)) {
    try { window.localStorage.setItem(PAGE_KEY, value) } catch {}
  }
  if (value === 'history') await loadHistoryDashboard()
  if (value === 'home' || value === 'history') {
    await refreshMountedChartsForAppearance()
  } else {
    await nextTick()
    disposeDetachedCharts()
    observeChartElements()
  }
})
watch(settingsSection, async value => {
  await nextTick()
  observeChartElements()
})

onMounted(async () => {
  applyAppearanceToDom()
  await bootstrap()
  await nextTick()
  observeChartElements()
  timer = window.setInterval(() => { if (user.value && !user.value.must_change_password && !coreRefreshing.value) { refreshSummary(); refreshSystem() } }, 5000)
  window.addEventListener('resize', resizeCharts)
  window.addEventListener('keydown', closeSettingsOnEscape)
  window.addEventListener('focus', refreshAppearanceFromServer)
  document.addEventListener('visibilitychange', handleAppearanceVisibility)
})
onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
  if (chartResizeFrame) cancelAnimationFrame(chartResizeFrame)
  chartResizeObserver?.disconnect()
  window.removeEventListener('resize', resizeCharts)
  window.removeEventListener('keydown', closeSettingsOnEscape)
  window.removeEventListener('focus', refreshAppearanceFromServer)
  document.removeEventListener('visibilitychange', handleAppearanceVisibility)
  if (appearanceSyncTimer) window.clearTimeout(appearanceSyncTimer)
  Object.values(charts).forEach(chart => chart?.dispose())
})
</script>

<template>
  <div v-if="loading" class="center-screen"><div class="spinner"></div></div>

  <div v-else-if="!user" class="login-shell">
    <form class="login-card" @submit.prevent="login">
      <div class="brand-mark">QM</div>
      <h1>QNAP Monitoring</h1>
      <p>QNAP NAS 通用系统资源看板</p>
      <label>用户名<input v-model.trim="loginForm.username" autocomplete="username" /></label>
      <label>密码<input v-model="loginForm.password" type="password" autocomplete="current-password" autofocus /></label>
      <div v-if="loginError" class="error-box">{{ loginError }}</div>
      <button class="primary" type="submit">登录</button>
      <LanguageSwitch />
    </form>
  </div>

  <div v-else class="app-shell">
    <main class="main" :class="{ 'main--home': page==='home' }">
      <header class="topbar">
        <div class="topbar-brand">
          <span class="brand-mark small">QM</span>
          <div><h1>{{ homeInfo.page_title || summary?.device_name || summary?.device?.hostname || 'QNAP NAS' }}</h1><p v-if="homeInfo.slogan && homeInfo.hero.slogan" class="home-slogan">{{ homeInfo.slogan }}</p><p v-else>{{ summary?.device?.model || 'QNAP NAS' }} · QNAP Monitoring V11</p></div>
        </div>
        <div class="top-actions">
          <button type="button" class="top-nav-button" :class="{ active: page==='home' }" @click="page='home'">首页</button>
          <button type="button" class="top-nav-button" :class="{ active: page==='history' }" @click="page='history'">历史分析</button>
          <button v-if="canOperate" type="button" class="top-nav-button" @click="$router.push('/admin')">管理后台</button>
          <!-- ALPHA10_MOBILE_UX_V3: mode control is always visible; RBAC only controls operability. -->
          <div class="top-mode-control" aria-label="Lite / Full 模式切换">
            <span class="top-mode-control__label">采集模式</span>
            <div class="mode-switch top-mode-switch" :class="{ full: mode==='full', readonly: !canOperate }">
              <button type="button" :disabled="!canOperate" :aria-pressed="mode==='lite'" :class="{ selected: mode==='lite' }" @click="setMode('lite')">Lite</button>
              <button type="button" :disabled="!canOperate" :aria-pressed="mode==='full'" :class="{ selected: mode==='full' }" @click="setMode('full')">Full</button>
            </div>
            <small v-if="!canOperate" class="top-mode-readonly top-mode-hint">只读</small>
          </div>
          <button class="core-refresh-button" :disabled="coreRefreshing" @click="manualRefreshCore" title="立即重新采样 CPU、内存和主网络">
            <span class="refresh-icon" :class="{ spinning: coreRefreshing }"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6v5h-5"/><path d="M19 11a7.5 7.5 0 1 0 .2 4"/></svg></span>
            <span class="refresh-copy">{{ coreRefreshing ? '刷新中' : '刷新实时数据' }}</span>
          </button>
          <button v-if="!user?.display" type="button" class="theme-toggle-button" :aria-label="skin === 'light' ? '切换到深色' : '切换到浅色'" :title="skin === 'light' ? '切换到深色' : '切换到浅色'" @click="toggleLightDark">
            <svg v-if="skin === 'light'" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>
            <svg v-else viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
          </button>
          <button v-if="!user?.display" type="button" class="settings-button" :class="{ active: settingsOpen }" @click="settingsOpen ? closeSettings() : openSettings('appearance')">
            <span class="settings-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1a1.7 1.7 0 0 0 1.9.3A1.7 1.7 0 0 0 10 3V2.8h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1z"/></svg></span><span class="settings-copy">设置</span>
          </button>
        </div>
      </header>

      <div v-if="user.must_change_password" class="warning-banner">
        <span>当前账号仍使用临时/初始密码，请尽快修改。</span>
        <button class="ghost" @click="openSettings('account')">去修改密码</button>
      </div>

      <div v-if="page==='home'" class="home-split" :data-split="homeSplit" :data-direction="homeDirection" :data-swap="homeSwap ? 'true' : 'false'">
      <div class="home-pane home-pane--monitor">
      <section class="content dashboard-content">
        <div class="mode-info">
          <span class="status-dot" :class="recording ? 'recording' : 'lite'"></span>
          <strong>{{ recording ? 'Full：实时监控 + SQLite 历史记录' : 'Lite：完整实时监控，不新增历史数据' }}</strong>
          <span v-if="!recording && systemStatus?.metrics_db?.exists">已有历史数据继续保留。</span>
          <span class="sample-stamp">最后实时采样：{{ formatTime(lastCoreRefreshAt) }} · 页面约 5 秒刷新 · CPU/网络 1 秒采样窗口</span>
        </div>

        <div class="overview-grid">
          <article class="overview-card overview-card--device">
            <div class="overview-title"><span>设备与采集</span><i class="status-dot" :class="summary?.core_collectors_ok ? 'recording':'error'"></i></div>
            <strong>{{ summary?.device?.model || 'QNAP NAS' }}</strong>
            <div class="kv-list"><div><span>核心采集</span><b>{{ summary?.core_collectors_ok ? '正常' : '异常/启动中' }}</b></div><div><span>运行时间</span><b>{{ formatUptime(summary?.uptime_seconds) }}</b></div><div><span>实时指标</span><b>{{ summary?.sample_metric_count || 0 }}</b></div></div>
          </article>

          <article class="overview-card overview-card--compute">
            <div class="overview-title"><span>CPU 与内存</span></div>
            <div class="metric-visual-pair desktop-performance-visuals">
              <MetricVisual :mode="effectiveOverviewMode('cpu')" label="CPU" :value="summary?.cpu_percent" :display="`${formatNumber(summary?.cpu_percent)}%`" />
              <MetricVisual :mode="effectiveOverviewMode('memory')" label="MEM" :value="summary?.memory?.percent" :display="`${formatNumber(summary?.memory?.percent)}%`" />
            </div>
            <div class="mobile-performance-grid">
              <MobilePerformanceVisual :mode="effectiveOverviewMode('cpu')" kind="cpu" label="CPU" :value="summary?.cpu_percent" :display="`${formatNumber(summary?.cpu_percent)}%`" />
              <MobilePerformanceVisual :mode="effectiveOverviewMode('memory')" kind="memory" label="MEM" :value="summary?.memory?.percent" :display="`${formatNumber(summary?.memory?.percent)}%`" />
            </div>
            <div class="kv-list"><div><span>内存使用率</span><b>{{ formatNumber(summary?.memory?.percent) }}%</b></div><div><span>已用 / 总内存</span><b>{{ formatBytes(summary?.memory?.used_bytes) }} / {{ formatBytes(summary?.memory?.total_bytes) }}</b></div><div><span>可用内存</span><b>{{ formatBytes(summary?.memory?.available_bytes) }}</b></div></div>
          </article>

          <article class="overview-card overview-card--thermal">
            <div class="overview-title"><span>温度与风扇</span></div>
            <div class="metric-visual-pair desktop-performance-visuals">
              <MetricVisual :mode="effectiveOverviewMode('temperature')" label="CPU TEMP" :value="summary?.cpu_temperature" :max="100" :display="`${formatNumber(summary?.cpu_temperature)}\u00b0C`" />
              <MetricVisual :mode="effectiveOverviewMode('fan')" label="FAN" :value="maxFanRpm" :max="Math.max(3000, maxFanRpm || 0)" :display="maxFanRpm ? `${Math.round(maxFanRpm)} RPM` : '\u2014'" />
            </div>
            <div class="mobile-performance-grid">
              <MobilePerformanceVisual :mode="effectiveOverviewMode('temperature')" kind="temperature" label="CPU TEMP" :value="summary?.cpu_temperature" :max="100" :display="`${formatNumber(summary?.cpu_temperature)}\u00b0C`" />
              <MobilePerformanceVisual :mode="effectiveOverviewMode('fan')" kind="fan" label="FAN" :value="maxFanRpm" :max="Math.max(3000, maxFanRpm || 0)" :display="maxFanRpm ? `${Math.round(maxFanRpm)} RPM` : '\u2014'" />
            </div>
            <div class="kv-list"><div><span>系统温度</span><b>{{ formatNumber(summary?.system_temperature) }}°C</b></div><div><span>硬盘最高温度</span><b>{{ maxDiskTemp ? `${formatNumber(maxDiskTemp)}°C` : '—' }}</b></div><div><span>最高风扇转速</span><b>{{ maxFanRpm ? `${Math.round(maxFanRpm)} RPM` : '—' }}</b></div></div>
          </article>

          <article class="overview-card overview-card--storage">
            <div class="overview-title"><span>存储概览</span><small v-if="!storageReady">首次扫描中</small></div>
            <div class="metric-visual-pair single desktop-performance-visuals">
              <MetricVisual :mode="effectiveOverviewMode('storage')" label="STORAGE" :value="summary?.storage?.used_percent" :display="storageReady ? `${formatNumber(summary?.storage?.used_percent)}%` : '\u68c0\u6d4b\u4e2d'" />
            </div>
            <div class="mobile-performance-grid single">
              <MobilePerformanceVisual :mode="effectiveOverviewMode('storage')" kind="storage" label="STORAGE" :value="summary?.storage?.used_percent" :display="storageReady ? `${formatNumber(summary?.storage?.used_percent)}%` : '\u68c0\u6d4b\u4e2d'" />
            </div>
            <div class="kv-list"><div><span>总容量</span><b>{{ formatBytes(summary?.storage?.total_bytes) }}</b></div><div><span>已用 / 剩余</span><b>{{ formatBytes(summary?.storage?.used_bytes) }} / {{ formatBytes(summary?.storage?.free_bytes) }}</b></div><div><span>共享文件夹</span><b>{{ summary?.storage?.share_count ?? '—' }}</b></div></div>
          </article>

          <article class="overview-card overview-card--network">
            <div class="overview-title"><span>网络流量</span><small>{{ networkPathLabel(summary?.network) }}</small></div>
            <div class="metric-visual-pair desktop-performance-visuals">
              <MetricVisual :mode="effectiveOverviewMode('network')" label="RX" :value="summary?.network?.rx_bps" :display="formatRate(summary?.network?.rx_bps)" />
              <MetricVisual :mode="effectiveOverviewMode('network')" label="TX" :value="summary?.network?.tx_bps" :display="formatRate(summary?.network?.tx_bps)" />
            </div>
            <div class="mobile-performance-grid">
              <MobilePerformanceVisual :mode="effectiveOverviewMode('network')" kind="network" direction="down" label="RX" :value="summary?.network?.rx_bps" :display="formatRate(summary?.network?.rx_bps)" />
              <MobilePerformanceVisual :mode="effectiveOverviewMode('network')" kind="network" direction="up" label="TX" :value="summary?.network?.tx_bps" :display="formatRate(summary?.network?.tx_bps)" />
            </div>
            <div class="kv-list"><div><span>当前上传</span><b>↑ {{ formatRate(summary?.network?.tx_bps) }}</b></div><div><span>当前通路</span><b>{{ networkMainLabel(summary?.network) }}</b></div><div><span>链路信息</span><b>{{ networkLinkInfo(summary?.network) }}</b></div></div>
          </article>
        </div>

        <section class="panel dashboard-section dashboard-section--cpu"><div class="panel-title"><h2>CPU 与内存使用率趋势</h2><span>Lite 浏览器缓存最近约 10 分钟</span></div><div ref="realtimeCpuMemoryEl" class="chart"></div></section>

        <div class="grid-2 dashboard-section-group dashboard-section-group--thermal">
          <section class="panel"><div class="panel-title"><h2>温度趋势</h2><span>CPU / 系统 / 实际硬盘</span></div><div ref="realtimeTemperatureEl" class="chart"></div></section>
          <section class="panel"><div class="panel-title"><h2>风扇转速趋势</h2><span>按实际检测结果动态显示</span></div><div ref="realtimeFanEl" class="chart"></div><div v-if="!summary?.fans?.length" class="empty overlay-empty">当前 NAS 未返回有效风扇 RPM</div></section>
        </div>

        <section class="panel dashboard-section dashboard-section--network"><div class="panel-title"><h2>网络上传与下载趋势</h2><span>{{ networkMainLabel(summary?.network) }} · 自动识别当前连通通路</span></div><div ref="realtimeNetworkEl" class="chart"></div>
          <details v-if="(summary?.network_adapters?.length || 0) + (summary?.network_aggregates?.length || 0)" class="mobile-only-detail mobile-secondary-details mobile-network-details">
            <summary>查看网络接口明细（{{ (summary?.network_adapters?.length || 0) + (summary?.network_aggregates?.length || 0) }}）</summary>
            <div class="mobile-data-card-list">
              <article v-for="(row, i) in summary?.network_aggregates || []" :key="`mobile-agg-${row.interface}-${i}`" class="mobile-data-card">
                <div><strong>{{ row.interface }}</strong><span>{{ row.is_primary ? '主聚合通路' : '链路聚合' }}</span></div>
                <dl><div><dt>状态</dt><dd>{{ row.link_state || (row.link_up ? 'up' : 'down') }}</dd></div><div><dt>成员</dt><dd>{{ networkAggregateMembers(row) }}</dd></div><div><dt>下载</dt><dd>↓ {{ formatRate(row.rx_bps) }}</dd></div><div><dt>上传</dt><dd>↑ {{ formatRate(row.tx_bps) }}</dd></div></dl>
              </article>
              <article v-for="(row, i) in summary?.network_adapters || []" :key="`mobile-net-${row.interface}-${i}`" class="mobile-data-card">
                <div><strong>{{ row.adapter || `Adapter ${i+1}` }}</strong><span>{{ row.interface }}</span></div>
                <dl><div><dt>状态</dt><dd>{{ row.link_state || (row.link_up ? 'up' : 'down') }}</dd></div><div><dt>链路</dt><dd>{{ row.speed_mbps ? `${formatNumber(row.speed_mbps,0)} Mbps` : '—' }}</dd></div><div><dt>下载</dt><dd>↓ {{ formatRate(row.rx_bps) }}</dd></div><div><dt>上传</dt><dd>↑ {{ formatRate(row.tx_bps) }}</dd></div></dl>
              </article>
            </div>
          </details>
          <div v-if="summary?.network_aggregates?.length" class="table-wrap desktop-only-detail"><table><thead><tr><th>角色</th><th>聚合接口</th><th>状态</th><th>聚合模式</th><th>成员</th><th>当前下载</th><th>当前上传</th></tr></thead><tbody>
            <tr v-for="(row, i) in summary.network_aggregates" :key="`${row.interface}-${i}`"><td>{{ row.is_primary ? '主通路' : '聚合接口' }}</td><td>{{ row.interface }}</td><td>{{ row.link_state || (row.link_up ? 'up' : 'down') }}</td><td>{{ row.bond_mode || '—' }}</td><td>{{ networkAggregateMembers(row) }}</td><td>↓ {{ formatRate(row.rx_bps) }}</td><td>↑ {{ formatRate(row.tx_bps) }}</td></tr>
          </tbody></table></div>
          <div class="table-wrap desktop-only-detail"><table><thead><tr><th>QTS 对应</th><th>物理接口</th><th>状态</th><th>所属聚合</th><th>链路</th><th>当前下载</th><th>当前上传</th></tr></thead><tbody>
            <tr v-for="(row, i) in summary?.network_adapters || []" :key="`${row.interface}-${i}`"><td>{{ row.adapter || `Adapter ${i+1}` }}</td><td>{{ row.interface }}</td><td>{{ row.link_state || (row.link_up ? 'up' : 'down') }}</td><td>{{ row.aggregate || '—' }}</td><td>{{ row.speed_mbps ? `${formatNumber(row.speed_mbps,0)} Mbps` : '—' }}</td><td>↓ {{ formatRate(row.rx_bps) }}</td><td>↑ {{ formatRate(row.tx_bps) }}</td></tr>
          </tbody></table></div><div v-if="!summary?.network_adapters?.length && !summary?.network_aggregates?.length" class="empty">当前未识别到可用网络通路。</div>
        </section>

        <div class="section-label dashboard-section-label--storage"><h2>硬盘与存储</h2><span>保持 V8.17 的宿主机、SNMP 与共享目录扫描来源</span></div>
        <section class="panel dashboard-section dashboard-section--storage"><div class="panel-title"><h2>硬盘信息与数据卷</h2><span>{{ summary?.disk_inventory?.length || 0 }} 块物理硬盘</span></div>
          <div v-if="summary?.disk_inventory?.length" class="mobile-only-detail mobile-data-card-list mobile-disk-card-list">
            <article v-for="(disk, i) in summary?.disk_inventory || []" :key="`mobile-disk-${disk.disk_id}-${i}`" class="mobile-data-card">
              <div><strong>硬盘 {{ disk.disk_id || i+1 }}</strong><span>{{ disk.disk_model || '未知型号' }}</span></div>
              <dl><div><dt>容量</dt><dd>{{ formatBytes(disk.capacity_bytes) }}</dd></div><div><dt>健康</dt><dd>{{ diskHealth(disk.status) }}</dd></div><div><dt>温度</dt><dd>{{ formatNumber((summary?.disks || []).find(t => String(t.disk_id)===String(disk.disk_id))?.temperature) }}°C</dd></div></dl>
            </article>
          </div>
          <div class="table-wrap desktop-only-detail"><table><thead><tr><th>槽位</th><th>型号</th><th>容量</th><th>健康度</th><th>当前温度</th></tr></thead><tbody>
            <tr v-for="(disk, i) in summary?.disk_inventory || []" :key="`${disk.disk_id}-${i}`"><td>{{ disk.disk_id || i+1 }}</td><td>{{ disk.disk_model || '—' }}</td><td>{{ formatBytes(disk.capacity_bytes) }}</td><td>{{ diskHealth(disk.status) }}</td><td>{{ formatNumber((summary?.disks || []).find(t => String(t.disk_id)===String(disk.disk_id))?.temperature) }}°C</td></tr>
          </tbody></table></div><div v-if="!summary?.disk_inventory?.length" class="empty">硬盘清单正在通过原有 SNMP 任务识别，首次启动可能需要等待重试。</div>
        </section>

        <section class="panel dashboard-section dashboard-section--shares"><div class="panel-title"><h2>共享文件夹存储使用情况</h2><span>上次扫描：{{ formatTime(summary?.storage?.scan_timestamp) }}</span></div>
          <details v-if="summary?.shared_folders?.length" class="mobile-only-detail mobile-secondary-details mobile-share-details">
            <summary>查看共享文件夹（{{ summary.shared_folders.length }}）</summary>
            <div class="mobile-data-card-list">
              <article v-for="(row, i) in summary.shared_folders" :key="`mobile-share-${row.share}-${i}`" class="mobile-data-card">
                <div><strong>{{ row.share }}</strong><span>{{ row.scan_state==='normal' ? '统计正常' : '统计异常' }}</span></div>
                <dl><div><dt>占用空间</dt><dd>{{ formatBytes(row.size_bytes) }}</dd></div><div><dt>占总容量</dt><dd>{{ formatNumber(row.percent_of_total,2) }}%</dd></div><div><dt>计入已用</dt><dd>{{ row.included==='yes' ? '是' : '否' }}</dd></div><div><dt>实际路径</dt><dd>{{ row.path || '—' }}</dd></div></dl>
              </article>
            </div>
          </details>
          <div class="table-wrap desktop-only-detail"><table class="wide-table"><thead><tr><th>共享文件夹</th><th>占用空间</th><th>占总容量</th><th>计入已用</th><th>统计状态</th><th>实际路径</th></tr></thead><tbody>
            <tr v-for="(row, i) in summary?.shared_folders || []" :key="`${row.share}-${i}`"><td>{{ row.share }}</td><td>{{ formatBytes(row.size_bytes) }}</td><td>{{ formatNumber(row.percent_of_total,2) }}%</td><td>{{ row.included==='yes' ? '是' : '否' }}</td><td>{{ row.scan_state==='normal' ? '正常' : '异常' }}</td><td class="path-cell" :title="row.path">{{ row.path }}</td></tr>
          </tbody></table></div><div v-if="!summary?.shared_folders?.length" class="empty">共享文件夹首次扫描中；大容量 NAS 的首次 du 统计可能需要较长时间。</div>
        </section>

        <section class="panel dashboard-section dashboard-section--process"><div class="panel-title"><h2>当前高负载进程（按 CPU 排序）</h2><span>Top {{ summary?.processes?.length || 0 }}</span></div>
          <details v-if="summary?.processes?.length" class="mobile-only-detail mobile-secondary-details mobile-process-details">
            <summary>查看高负载进程（{{ summary.processes.length }}）</summary>
            <div class="mobile-data-card-list">
              <article v-for="row in summary.processes" :key="`mobile-process-${row.pid}-${row.process}`" class="mobile-data-card mobile-process-card">
                <div><strong>{{ row.process }}</strong><span>PID {{ row.pid }} · {{ row.user }}</span></div>
                <dl><div><dt>CPU</dt><dd>{{ formatNumber(row.cpu_percent) }}%</dd></div><div><dt>内存</dt><dd>{{ formatNumber(row.memory_percent) }}%</dd></div><div><dt>常驻内存</dt><dd>{{ formatBytes(row.rss_bytes) }}</dd></div><div><dt>状态</dt><dd>{{ row.state }}</dd></div></dl>
                <p class="mobile-process-command">{{ row.command }}</p>
              </article>
            </div>
          </details>
          <div class="table-wrap desktop-only-detail"><table class="wide-table"><thead><tr><th>进程</th><th>PID</th><th>用户</th><th>CPU</th><th>内存占比</th><th>常驻内存</th><th>线程</th><th>状态</th><th>命令摘要</th></tr></thead><tbody>
            <tr v-for="row in summary?.processes || []" :key="`${row.pid}-${row.process}`"><td>{{ row.process }}</td><td>{{ row.pid }}</td><td>{{ row.user }}</td><td>{{ formatNumber(row.cpu_percent) }}%</td><td>{{ formatNumber(row.memory_percent) }}%</td><td>{{ formatBytes(row.rss_bytes) }}</td><td>{{ formatNumber(row.thread_count,0) }}</td><td>{{ row.state }}</td><td class="command-cell" :title="row.command">{{ row.command }}</td></tr>
          </tbody></table></div>
        </section>

        <section class="panel dashboard-section dashboard-section--pcie"><div class="panel-title"><h2>PCIe / GPU / NVMe</h2><span>只展示当前 NAS 实际检测到的能力</span></div>
          <div class="pcie-accessory-visualization">
            <div class="desktop-only-detail">
              <div class="pcie-accessory-guide-head"><strong>PCIe 可视化类型</strong><span>仅根据 NAS 实际暴露的指标绘图</span></div>
              <div class="pcie-accessory-guide">
                <article v-for="item in PCIE_ACCESSORY_GUIDE" :key="item.id"><strong>{{ item.name }}</strong><small>{{ item.examples }}</small><span>{{ item.chart }}</span></article>
              </div>
            </div>
            <details class="mobile-only-detail mobile-secondary-details pcie-guide-mobile">
              <summary>支持的 PCIe 可视化类型</summary>
              <div class="pcie-accessory-guide">
                <article v-for="item in PCIE_ACCESSORY_GUIDE" :key="`mobile-${item.id}`"><strong>{{ item.name }}</strong><small>{{ item.examples }}</small><span>{{ item.chart }}</span></article>
              </div>
            </details>
            <div class="pcie-chart-capabilities"><span v-for="item in pcieChartCapabilities" :key="item.id" :class="{ available: item.available }"><i></i>{{ item.label }}{{ item.available ? ' 已检测' : ' 无可绘制指标' }}</span></div>
          </div>
          <div v-if="summary?.pcie_devices?.length" class="pcie-device-card-grid">
            <article v-for="(device, i) in summary.pcie_devices" :key="`${device.bdf}-${i}`" class="pcie-device-card">
              <div class="pcie-device-card__head"><span>{{ device.slot || '未标记槽位' }}</span><b>{{ device.category || '扩展设备' }}</b></div>
              <strong class="pcie-device-card__model">{{ device.model || '未知设备' }}</strong>
              <div class="pcie-device-card__meta"><span>{{ device.driver || '未加载驱动' }}</span><span>{{ device.link || '链路未提供' }}</span><span v-if="pcieDeviceInterfaces(device)">{{ pcieDeviceInterfaces(device) }}</span></div>
              <div v-if="pcieDeviceStats(device).length" class="pcie-device-stat-grid"><div v-for="stat in pcieDeviceStats(device)" :key="stat.key"><span>{{ stat.label }}</span><strong>{{ stat.display }}</strong></div></div>
              <p v-else class="pcie-device-no-metric">{{ pcieNoMetricMessage(device) }}</p>
            </article>
          </div>

          <div class="table-wrap desktop-only-detail" v-if="summary?.pcie_devices?.length"><table><thead><tr><th>槽位</th><th>类型</th><th>设备</th><th>驱动</th><th>状态</th></tr></thead><tbody><tr v-for="(row, i) in summary.pcie_devices" :key="`${row.bdf}-${i}`"><td>{{ row.slot || '—' }}</td><td>{{ row.category || '—' }}</td><td>{{ row.model || '—' }}</td><td>{{ row.driver || '—' }}</td><td>{{ row.status || '—' }}</td></tr></tbody></table></div>
          <div v-else class="empty">当前 NAS 未识别到需要展示的 PCIe 扩展设备；该区域不会预设不存在的 GPU/NVMe。</div>

          <div class="grid-2 pcie-chart-grid" v-if="summary?.pcie_devices?.length">
            <section v-if="hasHardwareMetric(['qnap_pcie_gpu_utilization_percent','qnap_pcie_gpu_memory_usage_percent','qnap_pcie_accelerator_utilization_percent','qnap_pcie_accelerator_memory_usage_percent','qnap_pcie_gpu_encoder_percent','qnap_pcie_gpu_decoder_percent'])" class="subpanel"><div class="panel-title"><h3>显卡／加速器负载与显存</h3></div><div ref="realtimePcieGpuEl" class="chart compact-chart"></div></section>
            <section v-if="hasHardwareMetric(['qnap_pcie_gpu_temperature_celsius','qnap_pcie_sensor_temperature_celsius'])" class="subpanel"><div class="panel-title"><h3>PCIe 设备温度</h3></div><div ref="realtimePcieTemperatureEl" class="chart compact-chart"></div></section>
            <section v-if="hasHardwareMetric('qnap_pcie_gpu_fan_percent')" class="subpanel"><div class="panel-title"><h3>GPU 风扇百分比</h3></div><div ref="realtimePcieFanEl" class="chart compact-chart"></div></section>
            <section v-if="hasHardwareMetric(['qnap_pcie_gpu_power_watts','qnap_pcie_sensor_power_watts'])" class="subpanel"><div class="panel-title"><h3>PCIe 设备功耗</h3></div><div ref="realtimePciePowerEl" class="chart compact-chart"></div></section>
            <section v-if="hasHardwareMetric(['qnap_pcie_nic_receive_bits_per_second','qnap_pcie_nic_transmit_bits_per_second'])" class="subpanel"><div class="panel-title"><h3>PCIe 网卡上传与下载</h3></div><div ref="realtimePcieNicEl" class="chart compact-chart"></div></section>
            <section v-if="hasHardwareMetric(['qnap_pcie_storage_read_bytes_per_second','qnap_pcie_storage_write_bytes_per_second'])" class="subpanel"><div class="panel-title"><h3>PCIe NVMe／存储设备读写</h3></div><div ref="realtimePcieStorageEl" class="chart compact-chart"></div></section>
          </div>

          <details v-if="summary?.hardware?.length" class="hardware-details"><summary>展开扩展硬件实时指标（{{ summary.hardware.length }}）</summary><div class="hardware-grid"><div class="hardware-item" v-for="(item, i) in summary.hardware" :key="i"><span>{{ metricLabel(item) }}</span><strong>{{ formatNumber(item.value, 2) }}</strong></div></div></details>
        </section>

        <section class="panel dashboard-section dashboard-section--collectors"><div class="panel-title"><h2>采集器状态</h2><span>{{ summary?.sample_metric_count || 0 }} 个实时指标</span></div>
          <div class="collector-grid desktop-only-detail"><div v-for="(state, name) in summary?.collectors || {}" :key="name" class="collector"><span class="status-dot" :class="state.ok ? 'recording':'error'"></span><div><strong>{{ collectorName(name) }}</strong><small v-if="state.ok">{{ state.sample_count }} metrics · {{ state.latency_ms }}ms</small><small v-else :title="state.last_error_detail || state.last_error">{{ state.last_error || '等待首次采集' }}</small></div></div></div>
          <details class="mobile-only-detail mobile-secondary-details mobile-collector-details">
            <summary>展开采集器状态</summary>
            <div class="collector-grid"><div v-for="(state, name) in summary?.collectors || {}" :key="`mobile-${name}`" class="collector"><span class="status-dot" :class="state.ok ? 'recording':'error'"></span><div><strong>{{ collectorName(name) }}</strong><small v-if="state.ok">{{ state.sample_count }} metrics · {{ state.latency_ms }}ms</small><small v-else :title="state.last_error_detail || state.last_error">{{ state.last_error || '等待首次采集' }}</small></div></div></div>
          </details>
        </section>
      </section>

      </div>
      <div class="home-pane home-pane--desktop">
        <ServiceDesktop :user="user" :home="homeInfo" :open-mode="openMode" @signed-out="user = null" />
      </div>
      </div>

      <section v-else-if="page==='history'" class="content history-content">
        <div class="panel history-head"><div><h2>历史分析</h2><p>{{ recording ? 'Full 正在持续写入历史数据。' : '当前为 Lite，已有历史仍可查看，但不会新增记录。' }}</p></div><div class="filters"><select v-model="historyRange"><option value="1h">1 小时</option><option value="6h">6 小时</option><option value="24h">24 小时</option><option value="7d">7 天</option><option value="30d">30 天</option></select></div></div>

        <section class="panel history-section history-section--cpu"><div class="panel-title"><h2>CPU 与内存使用率趋势</h2></div><div ref="historyCpuMemoryEl" class="chart history-chart"></div><div v-if="!historyHasData(historyDashboard?.groups?.cpu_memory)" class="empty overlay-empty">当前范围暂无历史数据</div></section>
        <div class="grid-2 history-section history-section--thermal">
          <section class="panel"><div class="panel-title"><h2>温度趋势</h2></div><div ref="historyTemperatureEl" class="chart history-chart compact"></div><div v-if="!historyHasData(historyDashboard?.groups?.temperatures)" class="empty overlay-empty">暂无温度历史</div></section>
          <section class="panel"><div class="panel-title"><h2>风扇转速趋势</h2></div><div ref="historyFanEl" class="chart history-chart compact"></div><div v-if="!historyHasData(historyDashboard?.groups?.fans)" class="empty overlay-empty">暂无风扇历史</div></section>
        </div>
        <section class="panel history-section history-section--network"><div class="panel-title"><h2>网络上传与下载趋势</h2></div><div ref="historyNetworkEl" class="chart history-chart"></div><div v-if="!historyHasData(historyDashboard?.groups?.network)" class="empty overlay-empty">暂无网络历史</div></section>
        <section class="panel history-section history-section--storage"><div class="panel-title"><h2>数据卷使用率趋势</h2><span>沿用 V8.17 shared-folder summary 口径</span></div><div ref="historyStorageEl" class="chart history-chart compact"></div><div v-if="!historyHasData(historyDashboard?.groups?.storage)" class="empty overlay-empty">暂无存储历史</div></section>

        <div v-if="historyHasData(historyDashboard?.groups?.pcie_gpu) || historyHasData(historyDashboard?.groups?.pcie_temperature) || historyHasData(historyDashboard?.groups?.pcie_fan_percent) || historyHasData(historyDashboard?.groups?.pcie_power) || historyHasData(historyDashboard?.groups?.pcie_nic) || historyHasData(historyDashboard?.groups?.pcie_storage)" class="section-label"><h2>PCIe 扩展设备历史</h2><span>仅显示当前 Full 历史中实际存在的能力</span></div>
        <div class="grid-2">
          <section v-if="historyHasData(historyDashboard?.groups?.pcie_gpu)" class="panel"><div class="panel-title"><h2>显卡／加速器负载与显存</h2></div><div ref="historyPcieGpuEl" class="chart history-chart compact"></div></section>
          <section v-if="historyHasData(historyDashboard?.groups?.pcie_temperature)" class="panel"><div class="panel-title"><h2>PCIe 设备温度</h2></div><div ref="historyPcieTemperatureEl" class="chart history-chart compact"></div></section>
          <section v-if="historyHasData(historyDashboard?.groups?.pcie_fan_percent)" class="panel"><div class="panel-title"><h2>GPU 风扇百分比</h2></div><div ref="historyPcieFanEl" class="chart history-chart compact"></div></section>
          <section v-if="historyHasData(historyDashboard?.groups?.pcie_power)" class="panel"><div class="panel-title"><h2>PCIe 设备功耗</h2></div><div ref="historyPciePowerEl" class="chart history-chart compact"></div></section>
          <section v-if="historyHasData(historyDashboard?.groups?.pcie_nic)" class="panel"><div class="panel-title"><h2>PCIe 网卡上传与下载</h2></div><div ref="historyPcieNicEl" class="chart history-chart compact"></div></section>
          <section v-if="historyHasData(historyDashboard?.groups?.pcie_storage)" class="panel"><div class="panel-title"><h2>PCIe NVMe／存储设备读写</h2></div><div ref="historyPcieStorageEl" class="chart history-chart compact"></div></section>
        </div>

        <div class="cards three"><article class="metric-card"><span>数据库</span><strong class="smaller">{{ systemStatus?.metrics_db?.exists ? '已创建' : '尚未创建' }}</strong></article><article class="metric-card"><span>Raw 样本</span><strong class="smaller">{{ systemStatus?.metrics_db?.raw_samples || 0 }}</strong></article><article class="metric-card"><span>数据库大小</span><strong class="smaller">{{ formatBytes(systemStatus?.metrics_db?.size_bytes || 0) }}</strong></article></div>
      </section>

      <aside v-if="settingsOpen" class="content settings-page home-settings-drawer" :class="{ embedded: embedSettings }" role="dialog" aria-label="首页设置">
        <div class="settings-center-head">
          <button v-if="!embedSettings" type="button" class="ghost settings-back" @click="closeSettings">关闭</button>
          <div class="settings-heading"><h2>首页设置</h2><p>改动会立即在后面的首页上看到。</p></div>
          <div class="settings-user"><strong>{{ user.username }}</strong><small>{{ roleName(user.role) }}</small></div>
        </div>

        <div class="settings-tabs">
          <button type="button" :class="{ active: settingsSection==='appearance' }" @click="settingsSection='appearance'"><strong>外观</strong><small>布局、标题、壁纸与配色</small></button>
          <button type="button" :class="{ active: settingsSection==='dashboard' }" @click="settingsSection='dashboard'"><strong>系统看板</strong><small>模板、组件与密度</small></button>
          <button v-if="canOperate" type="button" :class="{ active: settingsSection==='navigation' }" @click="settingsSection='navigation'"><strong>导航</strong><small>容器卡片、地址与隐藏</small></button>
          <button type="button" :class="{ active: settingsSection==='account' }" @click="settingsSection='account'"><strong>我的账号</strong><small>密码与退出登录</small></button>
          <button v-if="canOperate" type="button" :class="{ active: settingsSection==='system' }" @click="settingsSection='system'"><strong>设备与模式</strong><small>Lite / Full 与设备名</small></button>
          <button type="button" :class="{ active: settingsSection==='info' }" @click="settingsSection='info'"><strong>系统信息</strong><small>采集器与运行状态</small></button>
        </div>

        <div v-if="settingsSection==='appearance'" class="settings-stack">
          <section class="panel language-panel"><div class="panel-title"><h2>界面语言</h2><span>只影响这台设备上的这个浏览器</span></div><LanguageSwitch /></section>
          <section class="panel home-split-panel">
            <div class="panel-title"><h2>首页布局</h2><span>监控和服务卡片在同一屏</span></div>
            <p class="muted">在横屏的电脑和平板上，两边各自滚动；手机和竖屏平板始终上下排列。会同步到这个账号的所有设备。</p>
            <div class="settings-segmented home-split-options" role="group" aria-label="首页排列方向">
              <button v-for="item in HOME_DIRECTIONS" :key="item.id" type="button" :class="{ active: homeDirection===item.id }" :aria-pressed="homeDirection===item.id" @click="setHomeDirection(item.id)"><strong>{{ item.name }}</strong><small>{{ item.description }}</small></button>
            </div>
            <div class="settings-segmented home-split-options" role="group" aria-label="首页比例">
              <button v-for="item in HOME_SPLITS" :key="item.id" type="button" :class="{ active: homeSplit===item.id }" :aria-pressed="homeSplit===item.id" @click="setHomeSplit(item.id)"><strong>{{ item.name }}</strong><small>{{ item.description }}</small></button>
            </div>
            <label class="home-swap-toggle"><input type="checkbox" :checked="homeSwap" @change="setHomeSwap($event.target.checked)" /> {{ homeDirection === 'row' ? '交换两边：服务卡片放在左边' : '交换两边：服务卡片放在上面' }}</label>
          </section>
          <section class="panel open-mode-panel">
            <div class="panel-title"><h2>点卡片时怎么打开</h2><span>只影响你自己的账号</span></div>
            <div class="settings-choice-grid open-mode-grid">
              <button v-for="item in OPEN_MODES" :key="item.id" type="button" class="settings-choice-card" :class="{ active: openMode===item.id }" :aria-pressed="openMode===item.id" @click="setOpenMode(item.id)"><strong>{{ item.name }}</strong><small>{{ item.description }}</small></button>
            </div>
            <p class="muted">按住 Ctrl（Mac 上是 ⌘）点卡片，或用鼠标中键，总是在新标签页打开。右键卡片可以选择打开内网或外网地址。</p>
          </section>
          <section class="panel home-title-panel">
            <div class="panel-title"><h2>页面标题和标语</h2><span>所有人看到的都一样</span></div>
            <p class="muted">标题显示在首页左上角和浏览器标签上，留空就用设备名称；标语显示在标题下面。</p>
            <div class="form-grid home-title-form">
              <input v-model.trim="homeInfo.form.page_title" :disabled="!isAdmin" maxlength="40" placeholder="页面标题" aria-label="页面标题" />
              <input v-model.trim="homeInfo.form.slogan" :disabled="!isAdmin" maxlength="120" placeholder="标语" aria-label="标语" />
              <button v-if="isAdmin" type="button" class="primary" @click="saveHomeInfo">保存</button>
            </div>
            <p v-if="!isAdmin" class="muted">只有管理员可以修改。</p>
            <div v-if="isAdmin && homeInfo.docker_panel_profile" class="home-import-apply">
              <div><strong>从 Docker-Panel 导入的外观</strong><p class="muted">把导入的页面标题、标语、时间和搜索栏设置、搜索引擎、底部分组栏、电脑壁纸和卡片透明度用到首页。壁纸会成为你自己的首页壁纸，手机壁纸先保存在壁纸库里。</p></div>
              <button type="button" class="ghost" :disabled="homeInfo.applying" @click="applyDockerPanelAppearance">{{ homeInfo.applying ? '正在应用' : '一键应用' }}</button>
            </div>
          </section>
          <section class="panel home-hero-panel">
            <div class="panel-title"><h2>时间、搜索和分组栏</h2><span>所有人看到的都一样</span></div>
            <p class="muted">时间、日期和搜索栏显示在服务卡片上方；分组栏固定在服务卡片下方，点一下跳到对应分组。</p>
            <div class="hero-toggles">
              <label><input v-model="homeInfo.form.hero.time" type="checkbox" :disabled="!isAdmin" /> 时间</label>
              <label><input v-model="homeInfo.form.hero.seconds" type="checkbox" :disabled="!isAdmin || !homeInfo.form.hero.time" /> 显示秒</label>
              <label><input v-model="homeInfo.form.hero.date" type="checkbox" :disabled="!isAdmin" /> 日期</label>
              <label><input v-model="homeInfo.form.hero.search" type="checkbox" :disabled="!isAdmin" /> 搜索栏</label>
              <label><input v-model="homeInfo.form.hero.slogan" type="checkbox" :disabled="!isAdmin" /> 标题下的标语</label>
              <label><input v-model="homeInfo.form.group_bar" type="checkbox" :disabled="!isAdmin" /> 底部分组栏</label>
            </div>
            <div class="engine-list">
              <strong>搜索引擎</strong>
              <div v-for="(engine, index) in homeInfo.form.search_engines" :key="engine.id" class="engine-row">
                <label class="engine-default" title="设为默认"><input v-model="homeInfo.form.default_engine" type="radio" name="default-engine" :value="engine.id" :disabled="!isAdmin" :aria-label="`默认：${engine.name || index + 1}`" /></label>
                <input v-model="engine.name" :disabled="!isAdmin" maxlength="20" placeholder="名称" aria-label="名称" translate="no" />
                <input v-model="engine.url" :disabled="!isAdmin" maxlength="300" placeholder="https://example.com/search?q={query}" aria-label="搜索地址" translate="no" />
                <button v-if="isAdmin" type="button" class="ghost small" @click="removeSearchEngine(index)">删除</button>
              </div>
              <p class="muted">圆点选的是默认搜索引擎。地址里用 {query} 代表要搜索的文字，例如 https://www.bing.com/search?q={query}。</p>
            </div>
            <div v-if="isAdmin" class="hero-actions">
              <button type="button" class="ghost" :disabled="homeInfo.form.search_engines.length >= 10" @click="addSearchEngine">添加搜索引擎</button>
              <button type="button" class="primary" :disabled="homeInfo.savingOptions" @click="saveHomeOptions">{{ homeInfo.savingOptions ? '正在保存' : '保存' }}</button>
            </div>
            <p v-else class="muted">只有管理员可以修改。</p>
          </section>
          <ThemeEditor :can-admin="canOperate" />
          <section class="panel">
            <div class="panel-title"><h2>配色主题</h2><span>{{ currentSkin.name }}</span></div>
            <p class="muted">配色主题会同步到当前账号的电脑、手机和平板，不改变任何采集与历史数据。</p>
            <div class="settings-choice-grid">
              <button v-for="item in SKINS" :key="item.id" type="button" class="settings-choice-card" :class="{ active: skin===item.id }" @click="setSkin(item.id)">
                <span class="skin-preview large" :data-preview="item.id"></span>
                <span><strong>{{ item.name }}</strong><small>{{ item.description }}</small></span>
                <i>{{ skin===item.id ? '✓' : '' }}</i>
              </button>
            </div>
          </section>
          <section class="panel settings-reset-panel"><div><strong>恢复默认外观</strong><p class="muted">恢复经典深色、标准密度和自动平衡布局。</p></div><button type="button" class="ghost" @click="resetAppearance">{{ APPEARANCE_TEXT.reset }}</button></section>
        </div>

        <div v-else-if="settingsSection==='dashboard'" class="settings-stack">
          <section class="panel">
            <div class="dashboard-template-head">
              <div>
                <div class="panel-title"><h2>一键 Dashboard 模板</h2><span>{{ allDashboardTemplates.length }} 套</span></div>
                <p class="muted">P 系列是整套视觉方案，会同时切换配色、组件形态、密度与布局；D 系列只调整区块排列、组件形态和密度，保留你的皮肤、主题色和壁纸。</p>
              </div>
              <span class="dashboard-template-state" :class="{ dirty: dashboardTemplateDirty }"><span translate="no">{{ displayDashboardTemplate?.code }}</span> · <span>{{ displayDashboardTemplate?.name }}</span>{{ dashboardTemplateDirty ? ' · 已自定义' : '' }}</span>
            </div>
            <div class="dashboard-template-grid">
              <article v-for="item in allDashboardTemplates" :key="item.id" class="dashboard-template-card" :class="{ active: dashboardTemplate===item.id && !templatePreview, previewing: templatePreview===item.id }">
                <button type="button" class="dashboard-template-card__main" @click="previewDashboardTemplate(item.id)">
                  <span class="dashboard-template-preview" :data-template-preview="item.thumb ? item.code.toLowerCase() : (item.preview || 'custom')"><i v-for="n in 6" :key="n" :style="thumbStyle(item.thumb?.[n - 1])"></i></span>
                  <span class="dashboard-template-card__copy"><strong><span translate="no">{{ item.code }}</span> <span>{{ item.name }}</span></strong><small>{{ item.description }}</small></span>
                  <span class="dashboard-template-card__meta"><b>{{ item.custom ? '我的模板' : '内置模板' }}</b><span>{{ item.inspiration }}</span></span>
                </button>
                <div class="dashboard-template-card__actions">
                  <button type="button" class="primary" @click="applyDashboardTemplate(item.id)">一键应用</button>
                  <button v-if="item.custom" type="button" class="danger delete-template" @click="deleteCustomTemplate(item)">删除</button>
                </div>
              </article>
            </div>
            <div v-if="templatePreview" class="template-preview-actions"><span>当前只是预览 {{ displayDashboardTemplate?.name }}，未写入浏览器偏好。</span><button type="button" class="primary" @click="applyDashboardTemplate(templatePreview)">应用预览</button><button type="button" class="ghost" @click="cancelDashboardTemplatePreview">取消预览</button></div>
          </section>

          <section class="panel">
            <div class="panel-title"><h2>高级自定义</h2><span>基于 {{ currentDashboardTemplate.name }}</span></div>
            <p class="muted">从整套模板开始，再单独改 CPU、内存、温度、风扇、存储、网络和趋势图的表现方式。</p>
            <div class="dashboard-custom-grid">
              <label v-for="field in OVERVIEW_CUSTOM_FIELDS" :key="field.key" class="dashboard-custom-field"><span>{{ field.label }}</span><select :value="effectiveOverviewMode(field.key)" @change="setWidgetOverride(field.key, $event.target.value)"><option v-for="option in overviewOptionsFor(field.key)" :key="option.id" :value="option.id">{{ option.name }}</option></select></label>
              <label v-for="field in CHART_CUSTOM_FIELDS" :key="field.key" class="dashboard-custom-field"><span>{{ field.label }}</span><select :value="effectiveChartMode(field.key)" @change="setChartOverride(field.key, $event.target.value)"><option v-for="option in CHART_VISUAL_OPTIONS" :key="option.id" :value="option.id">{{ option.name }}</option></select></label>
            </div>
            <div class="dashboard-custom-actions"><button type="button" class="ghost" @click="restoreDashboardTemplateDefaults">恢复当前模板默认</button><button type="button" class="primary" @click="saveCurrentAsCustomTemplate">保存为我的模板</button></div>
          </section>

          <div class="settings-responsive-grid">
            <section class="panel"><div class="panel-title"><h2>信息密度</h2><span>{{ currentDensity.name }}</span></div><p class="muted">调整间距和信息容量，图表高度仍会根据屏幕流式计算。</p><div class="settings-segmented"><button v-for="item in DENSITIES" :key="item.id" type="button" :class="{ active: density===item.id }" @click="setDensity(item.id)">{{ item.name }}</button></div></section>
            <section class="panel"><div class="panel-title"><h2>布局方式</h2><span>{{ currentLayout.name }}</span></div><p class="muted">卡片列数不再写死，这里只调整自动排版的倾向。</p><div class="layout-choice-list"><button v-for="item in LAYOUTS" :key="item.id" type="button" :class="{ active: layout===item.id }" @click="setLayout(item.id)"><span><strong>{{ item.name }}</strong><small>{{ item.description }}</small></span><i>{{ layout===item.id ? '✓' : '' }}</i></button></div></section>
          </div>
        </div>

        <div v-else-if="settingsSection==='navigation' && canOperate" class="settings-stack">
          <HomeNavSettings :is-admin="isAdmin" />
        </div>

        <div v-else-if="settingsSection==='system' && canOperate" class="settings-stack">
          <div class="settings-responsive-grid">
            <section class="panel"><div class="panel-title"><h2>设备设置</h2></div><label>看板设备名称<input v-model.trim="settingsForm.device_name" /></label><button class="primary inline" @click="saveSettings">保存</button></section>
            <section class="panel"><div class="panel-title"><h2>运行模式</h2><span>{{ mode.toUpperCase() }}</span></div><p class="muted">Lite 与 Full 使用完全相同的 QNAP 采集器。Lite 只是不写历史；Full 才把同一批指标写入 SQLite 历史数据库。</p><div class="mode-switch large"><button :class="{selected: mode==='lite'}" @click="setMode('lite')">Lite</button><button :class="{selected: mode==='full'}" @click="setMode('full')">Full</button></div></section>
          </div>
          <section class="panel"><div class="panel-title"><h2>兼容原则</h2></div><p class="muted">不绑定具体 QNAP 型号，不写死硬盘、风扇、数据卷、PCIe 或 GPU 数量。QTS / QuTS hero 继续由原有脚本自动识别；设备不支持的指标自动留空或隐藏。</p></section>
          <section class="panel"><div class="panel-title"><h2>旧版数据</h2></div><p class="muted">V9 不再使用 Grafana / Prometheus，但升级不会自动删除旧数据，便于回滚。</p><div class="legacy"><span>/data/grafana：<b>{{ systemStatus?.legacy_data?.grafana_exists ? '存在' : '不存在' }}</b></span><span>/data/prometheus：<b>{{ systemStatus?.legacy_data?.prometheus_exists ? '存在' : '不存在' }}</b></span></div></section>
        </div>


        <div v-else-if="settingsSection==='account'" class="settings-stack">
          <section class="panel"><div class="panel-title"><h2>我的账号</h2><span>{{ roleName(user.role) }}</span></div><div class="account-summary"><strong>{{ user.username }}</strong><span>权限：{{ roleName(user.role) }}</span><span v-if="user.must_change_password" class="account-warning">当前密码需要修改</span></div></section>
          <section class="panel"><div class="panel-title"><h2>修改密码</h2></div><div class="form-grid password"><input v-model="passwordForm.current_password" type="password" placeholder="当前密码" /><input v-model="passwordForm.new_password" type="password" placeholder="新密码，至少 10 位" /><button class="primary" @click="changePassword">修改密码</button></div></section>
          <MySessions @signed-out="user = null" />
          <section class="panel settings-reset-panel"><div><strong>退出当前账号</strong><p class="muted">退出后需要重新输入用户名和密码。</p></div><button type="button" class="danger" @click="logout">退出登录</button></section>
        </div>

        <div v-else-if="settingsSection==='info'" class="settings-stack">
          <div class="cards three"><article class="metric-card"><span>运行模式</span><strong class="smaller">{{ mode.toUpperCase() }}</strong></article><article class="metric-card"><span>实时指标</span><strong class="smaller">{{ summary?.sample_metric_count || 0 }}</strong></article><article class="metric-card"><span>SQLite</span><strong class="smaller">{{ systemStatus?.metrics_db?.exists ? '已创建' : '尚未创建' }}</strong></article></div>
          <section class="panel"><div class="panel-title"><h2>采集器状态</h2><span>{{ summary?.sample_metric_count || 0 }} metrics</span></div><div class="collector-grid"><div v-for="(state, name) in summary?.collectors || {}" :key="name" class="collector"><span class="status-dot" :class="state.ok ? 'recording':'error'"></span><div><strong>{{ collectorName(name) }}</strong><small v-if="state.ok">{{ state.sample_count }} metrics · {{ state.latency_ms }}ms</small><small v-else :title="state.last_error_detail || state.last_error">{{ state.last_error || '等待首次采集' }}</small></div></div></div></section>
          <section class="panel"><div class="panel-title"><h2>自适应布局</h2></div><p class="muted">看板使用 ResizeObserver 监听图表容器尺寸变化，容器变宽、变窄或换行时，ECharts 会自动重新计算尺寸。</p></section>
        </div>
      </aside>
    </main>
    <!-- V10_UNIFIED_RESPONSIVE_NAV -->
    <nav class="mobile-bottom-nav" :class="{ 'has-admin-entry': canOperate }" aria-label="手机端主导航">
      <button type="button" :class="{ active: page==='home' }" @click="page='home'"><span class="mobile-nav-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10v10h13V10"/><path d="M10 20v-5h4v5"/></svg></span><span>首页</span></button>
      <button type="button" :class="{ active: page==='history' }" @click="page='history'"><span class="mobile-nav-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19V9"/><path d="M10 19V5"/><path d="M16 19v-7"/><path d="M22 19H2"/></svg></span><span>历史</span></button>
      <button v-if="canOperate" type="button" @click="$router.push('/admin')"><span class="mobile-nav-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg></span><span>管理</span></button>
      <button v-if="!user?.display" type="button" :class="{ active: settingsOpen }" @click="settingsOpen ? closeSettings() : openSettings('appearance')"><span class="mobile-nav-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1a1.7 1.7 0 0 0 1.9.3A1.7 1.7 0 0 0 10 3V2.8h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1z"/></svg></span><span>设置</span></button>
    </nav>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>
