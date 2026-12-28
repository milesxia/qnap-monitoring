// The panel's modules by name, for the status overview.
export const ADMIN_MODULES = [
  { key: 'docker', title: '容器' },
  { key: 'compose', title: 'Compose' },
  { key: 'schedules', title: '定时重启' },
  { key: 'images', title: '镜像' },
  { key: 'networks', title: '网络与数据卷' },
  { key: 'nodes', title: '远程节点' },
  { key: 'navigation', title: '导航卡片' },
  { key: 'integrations', title: '集成中心' },
  { key: 'mounts', title: '挂载检查' },
  { key: 'proxy', title: '代理与镜像源' },
  { key: 'dockersettings', title: 'Docker 设置' },
  { key: 'security', title: '安全中心' },
  { key: 'notifications', title: '通知中心' },
  { key: 'users', title: '用户与权限' },
  { key: 'system', title: '系统设置' },
  { key: 'logs', title: '运行日志' },
]

// The overview's status rows (one per area that reports its own health).
export const OVERVIEW_GROUPS = [
  { title: '主机与容器', items: ['docker', 'compose', 'nodes'] },
  { title: '服务', items: ['integrations', 'navigation', 'schedules', 'notifications'] },
  { title: '安全与账户', items: ['security', 'users', 'system'] },
]

export const moduleByKey = Object.fromEntries(ADMIN_MODULES.map((module) => [module.key, module]))
