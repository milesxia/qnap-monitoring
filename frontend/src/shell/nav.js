// Where everything is. Five places in the top bar; each setting has one home.
export const ICONS = {
  home: 'M4 11l8-7 8 7v9h-6v-6h-4v6H4z',
  monitor: 'M3 12h4l3-7 4 14 3-7h4',
  containers: 'M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8',
  nodes: 'M5 4h14v7H5zM5 13h14v7H5zM8 7.5h.01M8 16.5h.01',
  settings: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 4.500v5M9 14.500v5',
}

export const MAIN_NAV = [
  { key: 'home', to: '/', title: '首页' },
  { key: 'monitor', to: '/monitor', title: '监控' },
  { key: 'containers', to: '/containers', title: '容器', role: 'operator' },
  { key: 'nodes', to: '/nodes', title: '节点', role: 'operator' },
  { key: 'settings', to: '/settings', title: '设置' },
]

export const CONTAINER_PAGES = [
  { path: '', key: 'docker', title: '容器', page: 'docker', props: { section: 'containers' } },
  { path: 'compose', key: 'compose', title: 'Compose', page: 'compose' },
  { path: 'images', key: 'images', title: '镜像', page: 'docker', props: { section: 'images' } },
  { path: 'networks', key: 'networks', title: '网络与数据卷', page: 'docker', props: { section: 'resources' } },
  { path: 'schedules', key: 'schedules', title: '定时重启', page: 'automation', props: { section: 'schedules' } },
]

// Sections of 设置. One with several pages shows them as tabs.
export const SETTINGS = [
  { key: 'appearance', title: '外观', pages: [{ path: 'appearance', title: '外观', page: 'appearance' }] },
  { key: 'home', title: '首页', pages: [
    { path: 'home', title: '显示', page: 'homeOptions' },
    { path: 'cards', key: 'navigation', title: '网址与卡片', page: 'navigation', role: 'operator' },
    { path: 'auto-cards', title: '自动容器卡片', page: 'autoCards', role: 'admin' },
  ] },
  { key: 'history', title: '监控与历史', pages: [{ path: 'history', title: '监控与历史', page: 'history', role: 'operator' }] },
  { key: 'updates', title: '容器与更新', pages: [
    { path: 'updates', key: 'dockersettings', title: '更新与恢复', page: 'automation', props: { section: 'updates' }, role: 'operator' },
    { path: 'proxy', key: 'proxy', title: '代理与镜像源', page: 'automation', props: { section: 'mirrors' }, role: 'operator' },
    { path: 'mounts', key: 'mounts', title: '挂载检查', page: 'mounts', role: 'operator' },
  ] },
  { key: 'integrations', title: '集成', pages: [{ path: 'integrations', key: 'integrations', title: '集成', page: 'integrations', role: 'operator' }] },
  { key: 'notifications', title: '通知', pages: [{ path: 'notifications', key: 'notifications', title: '通知', page: 'notifications', role: 'operator' }] },
  { key: 'users', title: '用户与安全', pages: [
    { path: 'users', key: 'users', title: '用户', page: 'users', role: 'operator' },
    { path: 'security', key: 'security', title: '审计与备份', page: 'security', role: 'operator' },
  ] },
  { key: 'system', title: '系统', pages: [
    { path: 'system', key: 'system', title: '系统', page: 'system', role: 'operator' },
    { path: 'status', title: '运行状态', page: 'status', role: 'operator' },
    { path: 'logs', key: 'logs', title: '运行日志', page: 'logs', role: 'operator' },
  ] },
]

// Address of a module by its old admin key, for links and old bookmarks.
export const PATHS = {
  ...Object.fromEntries(CONTAINER_PAGES.map((item) => [item.key, `/containers${item.path ? `/${item.path}` : ''}`])),
  nodes: '/nodes',
  ...Object.fromEntries(SETTINGS.flatMap((section) => section.pages).filter((item) => item.key).map((item) => [item.key, `/settings/${item.path}`])),
}

// Addresses used up to 11.0.0-alpha.7.
export const OLD_ADDRESSES = {
  '/admin': '/settings/status', '/admin/docker': PATHS.docker, '/admin/compose': PATHS.compose, '/admin/schedules': PATHS.schedules,
  '/admin/images': PATHS.images, '/admin/networks': PATHS.networks, '/admin/nodes': PATHS.nodes, '/admin/home-settings': '/settings/home',
  '/admin/navigation': PATHS.navigation, '/admin/integrations': PATHS.integrations, '/admin/mounts': PATHS.mounts, '/admin/proxy': PATHS.proxy,
  '/admin/docker-settings': PATHS.dockersettings, '/admin/security': PATHS.security, '/admin/notifications': PATHS.notifications,
  '/admin/users': PATHS.users, '/admin/system': PATHS.system, '/admin/logs': PATHS.logs,
}
