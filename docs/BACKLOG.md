# V11 待修问题与需求（用户 2026-12-14 反馈，下一段一起做）

## 1. Docker-Panel 备份无法导入（缺陷）

- 现象：导入 `docker-panel-backup-2026-12-14T05-57-28-494Z.json`（1.8 MB）提示
  “Only Docker-Panel v2.3.0/v2.3.1 backups with schemaVersion 4 are currently recognized.”
- 原因：文件是 Docker-Panel **v2.3.5**，schemaVersion 仍是 **4**；
  `app/services/security_center/docker_panel.py` 的 `parse_docker_panel` 只放行 v2.3.0/v2.3.1。
- 修法：按 schemaVersion 判断格式（v2.x + schemaVersion 4 都接受），版本号只作提示；
  未知字段忽略并给出警告，不要整份拒绝。
- v2.3.5 的结构（只记字段名，原文件含集成密码、API 密钥、Lucky OpenToken，**不能提交进仓库**）：
  - 顶层：`app`、`version`、`schemaVersion`、`exportedAt`、`data`、`uploads[11]{path, contentBase64}`
  - `data.settings`：72 个字段（internalBaseUrl、externalBaseUrl、autoDiscover、autoDiscoverGroupId、
    agentAutoDiscoverGroupId、scanIntervalSeconds、defaultGroupName、pageTitle、slogan、
    backgroundUrl、mobileBackgroundUrl、背景视频/模糊/遮罩、navMode 等）
  - `data.groups[5]`：groupType、icon、id、layoutJson、name、shortcuts、sortOrder
  - 卡片（groups[].shortcuts，共 52 张）：cardType、containerId、containerIdentity、containerName、image、
    nodeId、internalUrl、externalUrl、externalUrlSource、urlMode、openMode、isAutoDiscovered、
    isManuallyHidden、isPinned、isVisible、desktopVisible、mobileVisible、userEdited、
    integrationId、integrationType、luckyBindingJson、luckyIntegrationId、monitorCols/Rows、
    monitorWidgetsJson、bookmarkIcon*（Mode/Text/Color/Background）、icon、sortOrder 等
  - `data.integrations[5]`（含 apiKey/username/password）、`data.notifications[2]`（企业微信回调）、
    `data.nodes[1]`、`data.agentCredentials[0]`、`data.luckyIntegrations[1]`（含 openToken）
- 测试样本：用这份结构做一个**脱敏**夹具（所有字符串替换、uploads 换成 1×1 图片）。

## 2. 自动把已安装的容器加成导航卡片（需求）

- Docker-Panel 会自动扫描本机（和 Agent 节点）的容器，按节点放进默认分组，生成卡片；用户觉得很好用。
- 我们现在只有“候选”，需要手动添加。alpha.4 范围里已有“每个节点自动生成容器卡片和默认分组”，
  这一项提到 alpha.4 最前面做。
- 参考 Docker-Panel 的设置：autoDiscover、autoDiscoverGroupId、agentAutoDiscoverGroupId、
  scanIntervalSeconds、defaultGroupName；卡片的 isAutoDiscovered、isManuallyHidden、userEdited
  （用户改过或手动隐藏的卡片，扫描时不覆盖、不重新出现）。

## 3. 待用户说明

- “功能基本都是不可用状态”：用户当时运行的是 alpha.1（alpha.2 推送失败，alpha.3 还没运行）；
  alpha.3 已修好 Compose 只能查看等问题。需要用户在 alpha.3 上再列出仍不可用的功能。
