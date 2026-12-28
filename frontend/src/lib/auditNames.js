// Words for the actions in the audit list. Anything missing here is shown as
// "其他操作" with its code in the tooltip.
export const AUDIT_NAMES = {
  login: '登录', login_failed: '登录失败', logout: '退出登录',
  change_password: '修改密码', change_password_failed: '修改密码时输错原密码',
  step_up: '再次验证密码', step_up_failed: '再次验证密码失败',
  revoke_session: '退出一台设备', revoke_other_sessions: '退出其他所有设备', revoke_user_sessions: '管理员强制下线',
  create_user: '新建用户', update_user: '修改用户', delete_user: '删除用户', reset_password: '重置密码',
  display_link_create: '新建展示链接', display_link_revoke: '吊销展示链接', display_claim: '展示屏启用',
  display_claim_failed: '展示链接无效', display_claim_rejected: '外网尝试使用展示链接',
  backup_download: '下载备份', backup_restore_scheduled: '安排恢复备份', clear_run_log: '清空运行日志',
  change_mode: '切换运行模式', change_history: '修改历史记录设置', update_settings: '修改系统设置', update_network_settings: '修改代理设置',
  update_theme: '修改壁纸', upload_wallpaper: '上传壁纸', delete_wallpaper: '删除壁纸',
  home_settings_update: '修改首页设置', home_settings_apply_docker_panel: '应用 Docker-Panel 外观',
  docker_task_cancel: '取消 Docker 任务', docker_container_remove: '删除容器', docker_image_prune: '清理镜像', docker_protected_containers: '修改受保护的容器',
  compose_project_create: '新建 Compose 项目', compose_takeover: '接管容器为 Compose 项目', compose_env_save: '修改 Compose 环境变量',
  navigation_auto_cards_settings: '修改自动容器卡片', navigation_import_credentials: '导入服务凭据',
  'navigation.card.create': '新建卡片', 'navigation.card.create_from_container': '从容器新建卡片', 'navigation.card.update': '修改卡片', 'navigation.card.delete': '删除卡片', 'navigation.card.icon.update': '更换卡片图标',
  'navigation.group.create': '新建分组', 'navigation.group.update': '修改分组', 'navigation.group.delete': '删除分组',
  'navigation.discovery.accept': '把容器加入首页', 'navigation.discovery.ignore': '忽略发现的容器', 'navigation.discovery.reopen': '恢复忽略的容器', 'navigation.discovery.reconcile': '扫描容器',
  'navigation.identity.bind': '卡片关联容器', 'navigation.identity.rebind': '卡片重新关联容器', 'navigation.identity.reconcile': '核对卡片与容器',
  'navigation.export': '导出卡片', 'navigation.import.commit': '导入卡片', 'navigation.address_policy.update': '修改自动地址', 'navigation.addressing.refresh_internal': '更新内网地址',
  'navigation.lucky.sync': '从 Lucky 同步地址', 'navigation.lucky.test': '测试 Lucky', 'navigation.lucky.mapping.set': '指定 Lucky 规则', 'navigation.lucky.mapping.delete': '取消指定 Lucky 规则',
  'navigation.icons.upload': '上传图标', 'navigation.icons.import.url': '从网址导入图标', 'navigation.icons.import.favicon': '读取网站图标', 'navigation.icons.import.iconify': '从图标库导入图标', 'navigation.icons.cache.delete': '清理图标缓存', 'navigation.icons.provider.update': '修改图标来源',
  'automation.schedule.create': '新建定时任务', 'automation.schedule.update': '修改定时任务', 'automation.schedule.delete': '删除定时任务',
  'automation.container_update.preview': '检查容器更新', 'automation.container_update.enqueue': '更新容器', 'automation.container_update.batch_enqueue': '批量更新容器',
  'automation.update_policy.save': '修改自动更新', 'automation.update_policy.delete': '取消自动更新', 'automation.update_policy.reset_circuit': '重新启用自动处理',
  'automation.registry_mirror.add': '添加加速源', 'automation.registry_mirror.delete': '删除加速源', 'automation.image.pull_with_mirror': '通过加速源拉取镜像',
  'integration.delete': '删除服务实例', 'dashboard.figures': '修改 CPU 和内存算法', 'dashboard.pcie_cards': '指定扩展卡',
}

export const auditName = (action) => AUDIT_NAMES[action] || '其他操作'

// Why the update service is not healthy.
const AUTOMATION_ERRORS = {
  docker_events_unavailable: '读取不到 Docker 事件，容器异常后的自动处理暂停，定时重启和更新不受影响。',
  automation_update_poll_failed: '这一轮检查没有完成，会自动重试，详情见运行日志。',
  interrupted_update_rollback_pending: '上次更新被中断，原来的容器还没有恢复，请到“更新记录”里处理。',
}
export const automationError = (code) => AUTOMATION_ERRORS[code] || `检查没有完成（${code}）。`
export const AUTOMATION_STATES = { running: '运行中', degraded: '部分可用', read_only: '只读', disabled: '未启用', recovery_blocked: '等待恢复', stopped: '已停止' }
