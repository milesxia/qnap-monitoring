// Admin modules and their sidebar groups. Endpoint counts come from the
// backend route inventory (T08.1 review, 2026-11-27).
export const ADMIN_MODULES = [
  { key: 'docker', path: 'docker', title: 'Docker', summary: '本机的容器、镜像、网络与数据卷。', endpoints: 32 },
  { key: 'compose', path: 'compose', title: 'Compose 项目', summary: 'Compose 项目的发现、编辑、启停与日志。', endpoints: 15 },
  { key: 'nodes', path: 'nodes', title: '远程节点', summary: '通过 SSH 或 Agent 接入的其他主机。', endpoints: 26 },
  { key: 'integrations', path: 'integrations', title: '集成中心', summary: '第三方服务实例与它们的健康检查。', endpoints: 13 },
  { key: 'navigation', path: 'navigation', title: '导航卡片', summary: '服务卡片、分组、访问地址与图标。', endpoints: 52 },
  { key: 'automation', path: 'automation', title: '自动化', summary: '定时重启与镜像更新策略。', endpoints: 19 },
  { key: 'notifications', path: 'notifications', title: '通知', summary: '通知渠道、规则与投递记录。', endpoints: 10 },
  { key: 'security', path: 'security', title: '安全中心', summary: '审计记录、配置导入与备份。', endpoints: 15 },
  { key: 'users', path: 'users', title: '用户与权限', summary: '账号、角色与密码。', endpoints: 5, hint: '目前可在看板设置中的“用户与权限”里管理账号。' },
  { key: 'system', path: 'system', title: '系统', summary: '运行模式、版本与采集状态。', endpoints: 3, hint: '目前可在看板设置中查看系统信息。' },
]

export const ADMIN_GROUPS = [
  { title: '主机与容器', items: ['docker', 'compose', 'nodes'] },
  { title: '服务', items: ['integrations', 'navigation', 'automation', 'notifications'] },
  { title: '安全与账户', items: ['security', 'users', 'system'] },
]

export const moduleByKey = Object.fromEntries(ADMIN_MODULES.map((module) => [module.key, module]))
