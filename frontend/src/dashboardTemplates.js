export const DEFAULT_TEMPLATE_ID = 'p03-classic-panel'

export const OVERVIEW_VISUAL_OPTIONS = [
  { id: 'number', name: '\u5927\u6570\u5b57' },
  { id: 'ring', name: '\u73af\u5f62\u8fdb\u5ea6' },
  { id: 'gauge', name: '\u4eea\u8868\u76d8' },
  { id: 'bar', name: '\u6c34\u5e73\u6027\u80fd\u6761' },
  { id: 'led', name: 'LED \u5206\u6bb5' },
  { id: 'lcd', name: 'LCD \u6570\u5b57\u5c4f' },
]

export const CHART_VISUAL_OPTIONS = [
  { id: 'line', name: '\u6298\u7ebf' },
  { id: 'area', name: '\u9762\u79ef' },
  { id: 'smooth', name: '\u5e73\u6ed1\u66f2\u7ebf' },
  { id: 'bar', name: '\u67f1\u72b6' },
  { id: 'step', name: '\u9636\u68af\u7ebf' },
]

export const DASHBOARD_TEMPLATES = [
  {
    id: 'p01-light-monitor', code: 'P01', name: '\u8f7b\u91cf\u76d1\u63a7',
    description: '\u53c2\u8003\u8f7b\u91cf\u670d\u52a1\u5668\u76d1\u63a7\u601d\u8def\uff0c\u5c0f\u5361\u7247\u3001\u5927\u6570\u5b57\u548c\u5fae\u8d8b\u52bf\u4e3a\u4e3b\u3002',
    inspiration: 'Beszel', preview: 'compact', skin: 'classic', density: 'compact', layout: 'auto',
    visuals: { cpu: 'number', memory: 'ring', temperature: 'number', fan: 'number', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'area', temperature: 'smooth', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'p02-system-detail', code: 'P02', name: '\u7cfb\u7edf\u8be6\u60c5',
    description: '\u8be6\u7ec6\u8d44\u6e90\u6982\u89c8\u4e0e\u8d8b\u52bf\u5e76\u91cd\uff0c\u9002\u5408\u957f\u65f6\u95f4\u67e5\u770b\u5355\u53f0 NAS\u3002',
    inspiration: 'Beszel System', preview: 'detail', skin: 'classic', density: 'standard', layout: 'focus',
    visuals: { cpu: 'bar', memory: 'bar', temperature: 'gauge', fan: 'number', storage: 'ring', network: 'lcd' },
    charts: { cpuMemory: 'area', temperature: 'line', fan: 'line', network: 'line', storage: 'line', pcie: 'line' },
  },
  {
    id: 'p03-classic-panel', code: 'P03', name: '\u7ecf\u5178\u9762\u677f',
    description: '\u4fdd\u7559 V9 \u539f\u6709\u4e13\u4e1a\u76d1\u63a7\u7ed3\u6784\uff0c\u8d44\u6e90\u6982\u89c8 + \u6807\u51c6\u8d8b\u52bf Panel\u3002',
    inspiration: 'Grafana Classic', preview: 'classic', skin: 'classic', density: 'standard', layout: 'auto',
    visuals: { cpu: 'number', memory: 'number', temperature: 'number', fan: 'number', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'area', temperature: 'line', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'p04-gauge-center', code: 'P04', name: '\u4eea\u8868\u4e2d\u5fc3',
    description: '\u6307\u9488\u4eea\u8868\u3001\u73af\u5f62\u6307\u6807\u548c Stat \u6570\u5b57\u4e3a\u6838\u5fc3\uff0c\u9002\u5408\u4e00\u773c\u5224\u65ad\u8d1f\u8f7d\u3002',
    inspiration: 'Grafana Gauge', preview: 'gauge', skin: 'tech', density: 'standard', layout: 'auto',
    visuals: { cpu: 'gauge', memory: 'ring', temperature: 'gauge', fan: 'gauge', storage: 'ring', network: 'lcd' },
    charts: { cpuMemory: 'smooth', temperature: 'smooth', fan: 'smooth', network: 'area', storage: 'smooth', pcie: 'smooth' },
  },
  {
    id: 'p05-ops-wallboard', code: 'P05', name: '\u8fd0\u7ef4\u5927\u5c4f',
    description: '\u9ad8\u5bf9\u6bd4\u3001\u5927\u5b57\u53f7\u3001LED \u72b6\u6001\u548c\u8d8b\u52bf\u7ec4\u5408\uff0c\u9002\u5408\u6302\u5899\u5927\u5c4f\u3002',
    inspiration: 'Grafana NOC', preview: 'wallboard', skin: 'wallboard', density: 'spacious', layout: 'wide',
    visuals: { cpu: 'led', memory: 'led', temperature: 'gauge', fan: 'lcd', storage: 'ring', network: 'lcd' },
    charts: { cpuMemory: 'area', temperature: 'line', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'p07-realtime-pulse', code: 'P07', name: '\u5b9e\u65f6\u8109\u640f',
    description: '\u9ad8\u9891\u66f2\u7ebf\u4e0e\u7d27\u51d1\u6570\u5b57\u7ec4\u5408\uff0c\u7a81\u51fa\u77ac\u65f6\u53d8\u5316\u548c\u6545\u969c\u6392\u67e5\u3002',
    inspiration: 'Netdata Realtime', preview: 'pulse', skin: 'tech', density: 'compact', layout: 'wide',
    visuals: { cpu: 'lcd', memory: 'led', temperature: 'lcd', fan: 'lcd', storage: 'bar', network: 'lcd' },
    charts: { cpuMemory: 'smooth', temperature: 'smooth', fan: 'smooth', network: 'area', storage: 'smooth', pcie: 'smooth' },
  },
  {
    id: 'p09-hardware-monitor', code: 'P09', name: '\u786c\u4ef6\u76d1\u63a7',
    description: '\u6e29\u5ea6\u3001\u98ce\u6247\u3001\u78c1\u76d8\u3001PCIe \u4f18\u5148\uff0c\u7ed9\u786c\u4ef6\u72b6\u6001\u66f4\u9ad8\u7684\u89c6\u89c9\u6743\u91cd\u3002',
    inspiration: 'Netdata Hardware', preview: 'hardware', skin: 'classic', density: 'standard', layout: 'auto',
    visuals: { cpu: 'bar', memory: 'bar', temperature: 'gauge', fan: 'gauge', storage: 'ring', network: 'number' },
    charts: { cpuMemory: 'line', temperature: 'smooth', fan: 'smooth', network: 'line', storage: 'smooth', pcie: 'smooth' },
  },
  {
    id: 'p10-server-console', code: 'P10', name: '\u670d\u52a1\u5668\u63a7\u5236\u53f0',
    description: '\u6d45\u8272\u4f01\u4e1a\u7ba1\u7406\u53f0\u98ce\u683c\uff0c\u5f3a\u8c03\u53ef\u8bfb\u6027\u3001\u72b6\u6001\u548c\u7a33\u5b9a\u4fe1\u606f\u5c42\u7ea7\u3002',
    inspiration: 'Cockpit Overview', preview: 'console', skin: 'light', density: 'standard', layout: 'focus',
    visuals: { cpu: 'bar', memory: 'bar', temperature: 'number', fan: 'number', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'line', temperature: 'line', fan: 'line', network: 'line', storage: 'line', pcie: 'line' },
  },
  {
    id: 'p12-network-center', code: 'P12', name: '\u7f51\u7edc\u4e2d\u5fc3',
    description: '\u4e3b\u901a\u8def\u3001Bond/Trunk\u3001Adapter \u548c\u4e0a\u4e0b\u884c\u901f\u7387\u4f18\u5148\u7684\u7f51\u7edc\u76d1\u63a7\u89c6\u56fe\u3002',
    inspiration: 'Cockpit Networking', preview: 'network', skin: 'tech', density: 'standard', layout: 'wide',
    visuals: { cpu: 'number', memory: 'number', temperature: 'number', fan: 'number', storage: 'bar', network: 'lcd' },
    charts: { cpuMemory: 'smooth', temperature: 'line', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'p15-homelab-cards', code: 'P15', name: 'Homelab \u5361\u7247',
    description: '\u6a21\u5757\u5316\u3001\u5927\u5706\u89d2\u548c\u81ea\u9002\u5e94 Widget \u7ec4\u5408\uff0c\u66f4\u504f\u73b0\u4ee3\u5bb6\u5ead\u5b9e\u9a8c\u5ba4\u3002',
    inspiration: 'Homepage Homelab', preview: 'homelab', skin: 'glass', density: 'standard', layout: 'auto',
    visuals: { cpu: 'ring', memory: 'ring', temperature: 'gauge', fan: 'number', storage: 'ring', network: 'number' },
    charts: { cpuMemory: 'smooth', temperature: 'smooth', fan: 'smooth', network: 'area', storage: 'smooth', pcie: 'smooth' },
  },
  {
    id: 'p17-nas-hardware', code: 'P17', name: 'NAS \u786c\u4ef6\u53f0',
    description: 'QNAP Monitoring \u81ea\u6709\u4e13\u9879\u6a21\u677f\uff0c\u7a81\u51fa\u786c\u76d8\u3001\u6e29\u5ea6\u3001\u98ce\u6247\u3001\u5b58\u50a8\u548c\u4e3b\u7f51\u7edc\u3002',
    inspiration: 'QNAP / NAS', preview: 'nas', skin: 'classic', density: 'standard', layout: 'auto',
    visuals: { cpu: 'gauge', memory: 'ring', temperature: 'gauge', fan: 'gauge', storage: 'ring', network: 'lcd' },
    charts: { cpuMemory: 'area', temperature: 'smooth', fan: 'smooth', network: 'area', storage: 'smooth', pcie: 'smooth' },
  },
  {
    id: 'p20-minimal-metrics', code: 'P20', name: '\u6781\u7b80\u6307\u6807',
    description: '\u6700\u5c11\u88c5\u9970\u3001\u66f4\u5927\u6570\u5b57\u4e0e\u66f4\u591a\u7559\u767d\uff0c\u9002\u5408\u53ea\u60f3\u5feb\u901f\u770b\u6838\u5fc3\u6570\u636e\u3002',
    inspiration: 'Minimal Metrics', preview: 'minimal', skin: 'light', density: 'spacious', layout: 'focus',
    visuals: { cpu: 'number', memory: 'number', temperature: 'number', fan: 'number', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'smooth', temperature: 'smooth', fan: 'line', network: 'smooth', storage: 'smooth', pcie: 'line' },
  },
]

// D series: layout-only templates. They arrange the realtime dashboard's
// blocks and choose component forms, but keep the user's skin, colours and
// wallpaper (no `skin` key). Arrangements live in dashboardLayouts.css.
// `thumb` places the six preview blocks: 'columns|rows', or '-' to hide one.
export const LAYOUT_TEMPLATES = [
  {
    id: 'd01-classic-stack', code: 'D01', name: '经典单列', layoutOnly: true,
    description: '所有区块从上到下排成一列，阅读顺序最清楚，适合窄屏和竖屏。',
    inspiration: '单列阅读', density: 'standard', layout: 'focus',
    thumb: ['1/7|1', '1/7|2', '1/7|3', '1/4|4', '4/7|4', '-'],
    visuals: { cpu: 'number', memory: 'number', temperature: 'number', fan: 'number', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'area', temperature: 'line', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'd02-two-column', code: 'D02', name: '双栏均衡', layoutOnly: true,
    description: '概览横跨整行，趋势图和明细两两并排，桌面浏览器的日常布局。',
    inspiration: '均衡双栏', density: 'standard', layout: 'auto',
    thumb: ['1/7|1', '1/4|2', '4/7|2', '1/7|3', '1/4|4', '4/7|4'],
    visuals: { cpu: 'ring', memory: 'ring', temperature: 'number', fan: 'number', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'area', temperature: 'smooth', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'd03-three-column', code: 'D03', name: '三栏宽屏', layoutOnly: true,
    description: '宽屏三栏：主要趋势占两栏，次要信息收在右侧，一屏看到更多。',
    inspiration: '宽屏工作台', density: 'compact', layout: 'wide',
    thumb: ['1/7|1', '1/5|2', '5/7|2', '1/7|3', '1/5|4', '5/7|4'],
    visuals: { cpu: 'bar', memory: 'bar', temperature: 'number', fan: 'number', storage: 'bar', network: 'lcd' },
    charts: { cpuMemory: 'area', temperature: 'line', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'd04-trends-first', code: 'D04', name: '趋势优先', layoutOnly: true,
    description: 'CPU、网络和温度趋势放在最前面，概览数字退到下方，适合排查波动。',
    inspiration: '实时排查', density: 'compact', layout: 'auto',
    thumb: ['1/4|1/3', '4/7|1/3', '1/7|3', '1/3|4', '3/5|4', '5/7|4'],
    visuals: { cpu: 'number', memory: 'number', temperature: 'number', fan: 'number', storage: 'number', network: 'number' },
    charts: { cpuMemory: 'smooth', temperature: 'smooth', fan: 'smooth', network: 'area', storage: 'line', pcie: 'smooth' },
  },
  {
    id: 'd05-storage-first', code: 'D05', name: '存储优先', layoutOnly: true,
    description: '硬盘、数据卷和共享文件夹紧跟概览，适合关心容量和硬盘健康的 NAS。',
    inspiration: '存储管理', density: 'standard', layout: 'auto',
    thumb: ['1/7|1', '1/5|2/4', '5/7|2', '5/7|3', '1/4|4', '4/7|4'],
    visuals: { cpu: 'number', memory: 'bar', temperature: 'number', fan: 'number', storage: 'ring', network: 'number' },
    charts: { cpuMemory: 'line', temperature: 'line', fan: 'line', network: 'line', storage: 'area', pcie: 'line' },
  },
  {
    id: 'd06-sidebar-overview', code: 'D06', name: '侧栏概览', layoutOnly: true,
    description: '概览卡片竖排固定在左侧，右侧滚动查看趋势和明细，宽屏上随时看到核心数字。',
    inspiration: '侧栏仪表', density: 'compact', layout: 'wide',
    thumb: ['1/3|1/5', '3/7|1', '3/7|2', '3/5|3', '5/7|3', '3/7|4'],
    visuals: { cpu: 'bar', memory: 'bar', temperature: 'number', fan: 'number', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'area', temperature: 'line', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'd07-network-focus', code: 'D07', name: '网络中心', layoutOnly: true,
    description: '网络趋势放大到整行并排在最前，适合下载机、旁路由和多网口 NAS。',
    inspiration: '流量观察', density: 'standard', layout: 'auto',
    thumb: ['1/7|1/3', '1/3|3', '3/5|3', '5/7|3', '1/4|4', '4/7|4'],
    visuals: { cpu: 'number', memory: 'number', temperature: 'number', fan: 'number', storage: 'bar', network: 'lcd' },
    charts: { cpuMemory: 'line', temperature: 'line', fan: 'line', network: 'area', storage: 'line', pcie: 'line' },
  },
  {
    id: 'd08-wallboard', code: 'D08', name: '墙面大屏', layoutOnly: true,
    description: '大号仪表和双栏趋势，隐藏进程、共享文件夹和采集器明细，适合挂墙常亮展示。',
    inspiration: '墙面展示', density: 'spacious', layout: 'wide',
    thumb: ['1/3|1', '3/5|1', '5/7|1', '1/4|2/4', '4/7|2/4', '-'],
    visuals: { cpu: 'gauge', memory: 'gauge', temperature: 'gauge', fan: 'lcd', storage: 'ring', network: 'lcd' },
    charts: { cpuMemory: 'area', temperature: 'smooth', fan: 'smooth', network: 'area', storage: 'smooth', pcie: 'smooth' },
  },
  {
    id: 'd09-minimal', code: 'D09', name: '极简', layoutOnly: true,
    description: '只留概览、CPU 与内存、网络和温度，其余明细全部收起，适合手机和小屏。',
    inspiration: '一眼看完', density: 'spacious', layout: 'focus',
    thumb: ['1/4|1/3', '4/7|1/3', '1/7|3/5', '-', '-', '-'],
    visuals: { cpu: 'ring', memory: 'ring', temperature: 'number', fan: 'number', storage: 'ring', network: 'number' },
    charts: { cpuMemory: 'smooth', temperature: 'smooth', fan: 'smooth', network: 'smooth', storage: 'smooth', pcie: 'smooth' },
  },
  {
    id: 'd10-hardware-check', code: 'D10', name: '硬件巡检', layoutOnly: true,
    description: '温度、风扇、PCIe 设备和硬盘排在前面，CPU 与网络放后，适合定期检查硬件状态。',
    inspiration: '硬件巡检', density: 'compact', layout: 'auto',
    thumb: ['1/7|1', '1/4|2/4', '4/7|2', '4/7|3', '1/7|4', '-'],
    visuals: { cpu: 'number', memory: 'number', temperature: 'gauge', fan: 'gauge', storage: 'bar', network: 'number' },
    charts: { cpuMemory: 'line', temperature: 'smooth', fan: 'step', network: 'line', storage: 'line', pcie: 'smooth' },
  },
]

DASHBOARD_TEMPLATES.push(...LAYOUT_TEMPLATES)

// Inline placement for one preview block of a D template.
export function thumbStyle(spec) {
  if (!spec) return null
  if (spec === '-') return { display: 'none' }
  const [columns, rows] = spec.split('|')
  return { gridColumn: columns.replace('/', ' / '), gridRow: rows.replace('/', ' / ') }
}
