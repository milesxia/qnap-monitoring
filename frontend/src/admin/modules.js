// Admin modules. Several modules are views of one page (`page` + `section`),
// laid out like Docker-Panel's admin: container management first, then nodes,
// home-page content, configuration, notifications, accounts.
export const ADMIN_MODULES = [
  { key: 'docker', path: 'docker', page: 'docker', section: 'containers', title: '容器', summary: '本机的容器：启动、停止、更新、编辑和删除。' },
  { key: 'compose', path: 'compose', title: 'Compose', summary: 'Compose 项目：部署、编辑 YAML 和 .env、新建项目。' },
  { key: 'schedules', path: 'schedules', page: 'automation', section: 'schedules', title: '定时重启', summary: '每天、每周或每隔几天重启容器。' },
  { key: 'images', path: 'images', page: 'docker', section: 'images', title: '镜像', summary: '拉取、删除和清理镜像。' },
  { key: 'networks', path: 'networks', page: 'docker', section: 'resources', title: '网络与数据卷', summary: 'Docker 网络和数据卷。' },
  { key: 'nodes', path: 'nodes', title: '远程节点', summary: '通过 SSH 或 Agent 接入的其他主机、终端和文件。' },
  { key: 'homesettings', path: 'home-settings', title: '首页设置', summary: '首页的外观、系统看板和导航设置，带实时预览。' },
  { key: 'navigation', path: 'navigation', title: '导航卡片', summary: '首页的服务卡片、分组、访问地址与图标。' },
  { key: 'integrations', path: 'integrations', title: '集成中心', summary: '首页卡片上显示数据的第三方服务。' },
  { key: 'mounts', path: 'mounts', title: '挂载检查', summary: '面板的挂载和每个 Compose 项目能否读写。' },
  { key: 'proxy', path: 'proxy', page: 'automation', section: 'mirrors', title: '代理与镜像源', summary: '更新检查和 Telegram 的代理，镜像拉取的加速源。' },
  { key: 'dockersettings', path: 'docker-settings', page: 'automation', section: 'updates', title: 'Docker 设置', summary: '更新检查、镜像自动升级和容器自动恢复。' },
  { key: 'security', path: 'security', title: '安全中心', summary: '审计记录、配置导入与备份。' },
  { key: 'notifications', path: 'notifications', title: '通知中心', summary: '通知渠道、规则与发送记录。' },
  { key: 'users', path: 'users', title: '用户与权限', summary: '账号、角色与密码。' },
  { key: 'system', path: 'system', title: '系统设置', summary: '运行模式、版本、采集状态与备份恢复。' },
  { key: 'logs', path: 'logs', title: '运行日志', summary: '面板的运行记录，可以筛选、搜索、导出和清空。' },
]

// Sidebar.
export const ADMIN_GROUPS = [
  { title: '容器管理', items: ['docker', 'compose', 'schedules', 'images', 'networks'] },
  { title: '节点', items: ['nodes'] },
  { title: '首页内容', items: ['homesettings', 'navigation', 'integrations'] },
  { title: '配置管理', items: ['mounts', 'proxy', 'dockersettings', 'security'] },
  { title: '消息通知', items: ['notifications'] },
  { title: '账户与系统', items: ['users', 'system', 'logs'] },
]

// The overview's status rows (one per area that reports its own health).
export const OVERVIEW_GROUPS = [
  { title: '主机与容器', items: ['docker', 'compose', 'nodes'] },
  { title: '服务', items: ['integrations', 'navigation', 'schedules', 'notifications'] },
  { title: '安全与账户', items: ['security', 'users', 'system'] },
]

export const moduleByKey = Object.fromEntries(ADMIN_MODULES.map((module) => [module.key, module]))
