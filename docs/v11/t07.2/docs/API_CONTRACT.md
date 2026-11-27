# T07.2 API 契约

统一前缀 `/api/security`，沿用 `qnap_session` 与项目服务端角色鉴权。服务运行状态在 `/capabilities` 返回，前端不能用隐藏按钮代替角色限制。

| 方法 | 相对路径 | 权限 | 返回或用途 |
| --- | --- | --- | --- |
| GET | `/capabilities` | Viewer | 模块可用性、导入格式能力、审计与维护边界 |
| GET | `/audit?limit=100&before=…` | Admin | 按 sequence 倒序翻页，1～500 条 |
| POST | `/imports/batches` | Admin | 创建当前账户批次；201 |
| GET | `/imports/batches/{batch_id}` | Admin | 自己批次的文件状态与提示 |
| POST | `/imports/batches/{batch_id}/files?filename=…` | Admin | 直接上传原始文件字节；201 |
| DELETE | `/imports/batches/{batch_id}/files/{file_id}` | Admin | 删除暂存文件并使旧预览失效 |
| POST | `/imports/batches/{batch_id}/preview` | Admin | 对整批文件生成统一预览 |
| POST | `/imports/previews/{preview_id}/commit` | Admin | 提交已确认且仍有效的完整预览 |
| GET | `/navigation/export` | Admin | QNAP 导航交换格式 JSON |
| GET | `/backups/inventory` | Admin | 备份范围与恢复 journal 元数据 |

## 导入流程

1. 创建批次，得到 `batch_id`。批次归属持久用户 ID，角色相同不意味着能读取对方批次。
2. 将所有需要一起合并的文件上传到这个批次。上传请求正文是文件原字节，Content-Type 可为 `application/octet-stream`，不用 multipart。
3. 调用 preview，初次正文为 `{"decisions":{}}`。
4. 依据返回 `conflicts[].options[].id` 选择，每个决定填写为 `decisions[conflict_id]=choice_id`，再次生成预览。
5. 返回 `ready=true` 后，使用这个预览的 ID、digest 和确认文字提交。

文件上传先后不会决定字段胜负。来源身份、标准化 URL 可以形成直接匹配；只按名称推断出的匹配会进入明确选择。两个来源同名而地址不同的服务，可以选择合并或保留为两个实例。

预览正文示意，真实 ID 取自接口返回：

```json
{
  "decisions": {
    "CONFLICT_ID_FROM_PREVIEW": "CHOICE_ID_FROM_OPTIONS"
  }
}
```

提交正文：

```json
{
  "preview_digest": "ACTUAL_64_CHARACTER_SHA256_FROM_PREVIEW",
  "confirmation": "IMPORT ACTUAL_PREVIEW_ID"
}
```

提交绑定账户、暂存 revision、最新预览 ID、预览摘要、到期时间以及当前导航内容指纹。新增上传、删除文件、替换预览或修改现有导航后，旧预览不能写回。

## 合并规则

- 相同名称的分组保留已有分组 ID、顺序与可见性；新分组按确定顺序追加。已手动改名的既有导入分组出现身份碰撞时提供明确选择。
- 标准化 URL 只处理协议/主机/默认端口等确定因素，保留可能影响路由的路径、查询参数顺序与 fragment。
- 已有手工地址、现有非空图标、名称、分组和布局得到保护；不同非空值显示冲突，不以文件后到覆盖先到。
- 现有布局不因导入重排。新卡片可以带入已经保存的布局数据，布局的交互与字段解释属于 T08。
- 新卡片为 custom 导航卡片，保留服务入口而不凭源容器 ID 接管 Docker 对象。现有容器绑定不被重写。
- 更新既有卡片某个地址时，使用 T05 的字段级 `addressing.internal_url_source` / `external_url_source` 标记；另一地址的原有 Lucky/自动规则保持其独立来源。
- 已缓存图标按内容摘要复用；嵌入图片使用 T05 现有图片处理模块后再写入同一事务。远程 URL 只保留引用，尚未下载的图标会明确提示。
- 不支持的来源文件必须在预览中明确选择 skip，或从批次删除；不会默默丢弃后显示整个文件迁移成功。

## 提交与恢复点

实际写入前保存一份本地加密 app.db 快照；分组、卡片、内嵌图标、来源映射和提交收据在同一 app.db 事务中完成。失败时事务回滚。收据保存源文件 SHA256、明确忽略文件 SHA256 与冲突选择，可在暂存过期后继续追溯。

同一 `preview_id + actor + digest` 再次提交返回原收据并置 `replayed=true`。这是处理网络中断后重复点击的机制，不会再创建一批卡片。

导入前快照可用停机 `restore-prechange` 命令恢复；它恢复整个 app.db，不能描述为仅撤销这一批次的行级改动。恢复说明见 `BACKUP_RECOVERY.md`。

## 资源上限

单文件 20 MiB，单批次最多 8 文件/64 MiB 上传，最多 5000 张来源卡片；暂存有效期 24 小时，预览有效期 15 分钟，最多同时保留 32 个有效批次。

单个内嵌图标 512 KiB，单文件内嵌图标合计 12 MiB；当前图标库和新增图标合计不超过 64 MiB，超出时保留现有资源并返回容量错误。来源 ZIP 最多 512 条目、展开 64 MiB、压缩比 100；路径穿越、重复路径、符号链接、特殊文件与嵌套压缩会被拒绝。

## 审计语义

写请求先记录 `started`，随后记录 `accepted / http_success / denied / rejected / failed / interrupted`。202 对应 accepted，其他 2xx 对应 http_success；它们没有代替后台任务终态。

日志使用服务器生成的 request ID、路由模板及安全目标 ID。后台调度器最终结果、正文中才出现的远程节点 ID、无会话登录的实际账户归属仍属于后续明确接线项。本地 HMAC 链提供本地关联信息，外部保留与存证尚未配置。
