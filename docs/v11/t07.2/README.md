# QNAP Monitoring V11 — T07.2 安全、备份与导入

版本：`T07.2-1.0.0`  
日期：2026-11-26（北京时间）  
目标分支：`v11-alpha1-integration`  
前置交付：`T07.1-AF-1.0.0`  
本包状态：离线源码已生成，等待按顺序导入 Codespaces。

## 本包交付了什么

| 能力 | 实现范围 |
| --- | --- |
| 服务端权限 | 新接口复用 Admin / Operator / Viewer；能力查询允许 Viewer，审计、迁移、备份信息接口要求 Admin |
| 请求审计 | 写请求开始记录、HTTP 结果记录、actor / role / node / action / target / request ID / 时间；本地 HMAC 链 |
| 请求来源保护 | 同源或显式允许的 Origin；处理 Fetch Metadata，不记录请求正文、查询串与凭据 |
| 原生备份 | 整份档案经密码加密；SQLite 一致快照；账号、导航、图标、集成与现有设置随数据库保存 |
| 停机恢复 | 维护锁、精确档案确认、恢复前加密快照、恢复 journal、失败回滚与中断恢复命令 |
| 导入合并 | 同批次多个文件、统一预览、来源指纹、稳定 ID / 标准化 URL 匹配、歧义确认、事务提交与重复提交收据 |
| 已支持的输入 | QNAP 导航交换格式 v1；Sun-Panel 官方配置结构 v1 JSON |
| 导出 | QNAP 导航 JSON，包含分组、卡片、内外网地址、可携带的图标以及已有布局数据 |
| 上一包修正 | T07.1 的轮询、Netdata 元数据、地址策略、DNS 连接绑定、JSON 大小处理、QNAP 脱敏、SNMP 输出等六个文件修正 |

Docker-Panel v2.3.0、Sun-Panel V2 分享 ZIP、Sun-Panel 完整备份 ZIP 的解析仍需要真实格式依据。上传入口可以给出安全读取结果和明确的未支持原因；它不会把文件名、通用 JSON 或某个数据库文件名当作兼容依据。详细边界见 `docs/IMPORT_FORMATS.md`。

## 交付顺序

```text
既有 T01～T06.3 → T07.1-AF-1.0.0 → T07.2-1.0.0 → T08.1 桌面效果图选择 → T08.1 实现
```

本包是增量包，前置 T07.1 仍需先安装。本包携带已列明的 T07.1 修正，不需要另拆一个修复包。

把整个 ZIP 解压到仓库根目录，会得到独立目录 `qnap-monitoring-v11-t07.2-security-backup-import/`。届时执行：

```bash
cd /workspaces/qnap-monitoring
python qnap-monitoring-v11-t07.2-security-backup-import/install_t072.py --repo /workspaces/qnap-monitoring
```

安装器保留将改动文件的原件与安装 journal，按前置文件摘要判断可覆盖范围，最后接入主程序。遇到已有人工修改或不匹配的前置版本时，在写入前停止并指出文件。完整说明在 `INSTALL.md`。

## 使用边界

服务管理与安全模块仍属后端阶段。组件选择、显示隐藏、拖拽缩放、分组、用户与设备布局归入 T08.1 / T08.2，按效果图选择后实现。

原生备份和恢复通过停机 CLI 执行。运行中的服务可查看备份范围，不能直接在线替换数据库。Docker 卷、bind mount 中的实际业务文件不属于面板配置档案；Compose YAML 和 `.env` 可逐项选择，恢复后放入受控恢复目录。

HTTP 审计中的 `accepted`、`http_success` 分别表示请求被接收和请求返回成功；后台任务最终完成事件仍需专门接入。当前本地 HMAC 链没有外部存证，不能表述成不可篡改日志。

## 项目状态

主路线总计 30 项，沿用交接中的 **23 / 30 项已验收**。T07.1 和本包分别是“已生成”的交付，尚未计入新的验收完成数；待验收主项仍为 7 项。Codespaces 负责统一执行并产生回执。

上一包服务目录的实际数量是 **69 种**，原文的 70 已在本包更正。服务类型数量与业务 API 深度分别记录，MoviePilot 固定为 **V3**。

主要文件：`STANDARD.md`（继续开发标准）、`MODULE_MAP.md`（模块归属）、`docs/API_CONTRACT.md`、`docs/BACKUP_RECOVERY.md`、`docs/IMPORT_FORMATS.md`、`docs/STATUS_AND_BACKLOG.md`、`docs/SOURCE_BASELINE.md`。
