// The six design languages. The look of each one lives in tokens.css, shell.css,
// home/home.css and its system panel; this list drives the picker.
export const DESIGNS = [
  { id: 'glass', name: '清玻', summary: '会动的风景，只有导航是玻璃' },
  { id: 'blocks', name: '彩块', summary: '每组一种颜色，形状会变化' },
  { id: 'type', name: '大字', summary: '一边看状态，一边点服务' },
  { id: 'dots', name: '点阵', summary: '黑白配色，用圆点画图' },
  { id: 'grid', name: '栅格', summary: '每格都有数据，信息最多' },
  { id: 'keys', name: '按键', summary: '像一台仪器：表盘、指针和按键' },
]
export const SCHEMES = [['auto', '跟随系统'], ['light', '浅色'], ['dark', '深色']]
export const MOTIONS = [['off', '关闭'], ['soft', '柔和'], ['full', '标准']]
export const TILE_SIZES = [['s', '小'], ['m', '中'], ['l', '大']]
export const OPEN_MODES = [
  ['tab', '新标签页', '保留当前页面'],
  ['same', '当前页面', '直接跳转，按返回回到首页'],
  ['window', '小窗口', '在居中的独立小窗口里打开'],
  ['viewer', '内置浏览', '在首页上叠一层打开，有些服务不允许'],
]
export const SPLIT_MIN = 22
export const SPLIT_MAX = 70
// The parts of the system side: the main figures of the design, then a window for each kind of reading.
export const WINDOW_IDS = ['main', 'temps', 'fans', 'cards', 'storage', 'network', 'processes', 'device']
export const FIGURES = ['time', 'cpu', 'memory', 'heat', 'storage', 'network']
export const DEFAULTS = { design: 'glass', scheme: 'auto', motion: 'full', tileSize: 'm', homeSplit: 34, phoneSplit: 40, homeDirection: 'row', homeSwap: false, phoneSwap: false, phoneView: 'split', openMode: 'tab', systemLayout: { wide: { order: [...WINDOW_IDS], sizes: {}, hidden: [] }, phone: null } }

const has = (list, value) => list.some((item) => (Array.isArray(item) ? item[0] : item.id) === value)

export function clampSplit(value, fallback = DEFAULTS.homeSplit) {
  const number = Math.round(Number(value))
  return Number.isFinite(number) ? Math.max(SPLIT_MIN, Math.min(SPLIT_MAX, number)) : fallback
}

function arrangement(raw) {
  if (!raw || typeof raw !== 'object' || !Array.isArray(raw.order)) return null
  const sizes = raw.sizes && typeof raw.sizes === 'object' ? raw.sizes : {}
  return {
    order: [...new Set(raw.order)].filter((id) => WINDOW_IDS.includes(id)),
    sizes: Object.fromEntries(WINDOW_IDS.filter((id) => ['narrow', 'wide'].includes(sizes[id])).map((id) => [id, sizes[id]])),
    hidden: FIGURES.filter((id) => Array.isArray(raw.hidden) && raw.hidden.includes(id)),
  }
}
export function normalizeSystemLayout(raw, windows) {
  // 11.0.0-alpha.9 kept only the order of the windows; the main figures always came first.
  const before = Array.isArray(windows) ? arrangement({ order: ['main', ...windows] }) : null
  return { wide: arrangement(raw?.wide) || before || arrangement({ order: WINDOW_IDS }), phone: arrangement(raw?.phone) }
}

// `homeSplit` is the system side's share next to or above the services on a wide
// screen; `phoneSplit` is the upper part's share on phones and upright tablets.
// Mirrors normalize_appearance_preferences on the server, which has the final say.
export function normalizeAppearance(raw) {
  const source = raw && typeof raw === 'object' ? raw : {}
  return {
    design: has(DESIGNS, source.design) ? source.design : DEFAULTS.design,
    scheme: has(SCHEMES, source.scheme) ? source.scheme : DEFAULTS.scheme,
    motion: has(MOTIONS, source.motion) ? source.motion : DEFAULTS.motion,
    tileSize: has(TILE_SIZES, source.tileSize) ? source.tileSize : DEFAULTS.tileSize,
    homeSplit: has(DESIGNS, source.design) ? clampSplit(source.homeSplit ?? DEFAULTS.homeSplit) : DEFAULTS.homeSplit,
    phoneSplit: clampSplit(source.phoneSplit ?? DEFAULTS.phoneSplit, DEFAULTS.phoneSplit),
    homeDirection: source.homeDirection === 'column' ? 'column' : 'row',
    homeSwap: source.homeSwap === true,
    phoneSwap: (source.phoneSwap ?? source.homeSwap) === true,
    phoneView: source.phoneView === 'single' ? 'single' : 'split',
    openMode: has(OPEN_MODES, source.openMode) ? source.openMode : DEFAULTS.openMode,
    systemLayout: normalizeSystemLayout(source.systemLayout, source.homeWindows),
  }
}
