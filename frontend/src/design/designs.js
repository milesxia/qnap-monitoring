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
export const DEFAULTS = { design: 'glass', scheme: 'auto', motion: 'full', tileSize: 'm', homeSplit: 34, phoneSplit: 40, homeDirection: 'row', homeSwap: false, openMode: 'tab', homeWindows: ['temps', 'fans', 'cards', 'storage', 'network', 'processes', 'device'] }

const has = (list, value) => list.some((item) => (Array.isArray(item) ? item[0] : item.id) === value)

export function clampSplit(value, fallback = DEFAULTS.homeSplit) {
  const number = Math.round(Number(value))
  return Number.isFinite(number) ? Math.max(SPLIT_MIN, Math.min(SPLIT_MAX, number)) : fallback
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
    openMode: has(OPEN_MODES, source.openMode) ? source.openMode : DEFAULTS.openMode,
    homeWindows: Array.isArray(source.homeWindows) ? [...new Set(source.homeWindows)].filter((id) => DEFAULTS.homeWindows.includes(id)) : [...DEFAULTS.homeWindows],
  }
}
