# 原生备份与停机恢复

本模块处理 QNAP Monitoring 的配置和状态。实际媒体文件、下载目录、容器卷及其他业务数据继续由各业务系统的备份方案负责。

## 范围与密钥

| 项目 | 默认选择 | 说明 |
| --- | --- | --- |
| `app.db` | 包含 | 账户、会话、导航、图标 BLOB、已有自动化/通知/地址策略等实际存入该库的内容 |
| `integrations.db` | 存在时包含 | T07.1 实例、凭据密文与快照 |
| `security-center.db` | 存在时包含 | 审计与暂存状态 |
| `notifications.key`、`integrations.key`、`navigation.key`、`security-center.key` | 存在时包含 | 随整份档案加密；集成库与安全库必须伴随对应 key |
| `metrics.db` | 显式选择 | 历史采集数据可能显著扩大档案 |
| `icons / custom / uploads / navigation-icons` | 显式选择 | 仅这些应用资源目录，逐项限制路径与文件类型 |
| Compose YAML | 逐文件显式选择 | 全份档案加密；恢复时输出到受控目录 |
| `.env` | 逐文件显式选择 | 全份档案加密；恢复时输出到受控目录 |

如 Lucky 使用 `QNAP_NAVIGATION_ENCRYPTION_KEY`，档案记录这个外部依赖的名称，值不进入档案。恢复时需重新提供同一设置；仅凭变量存在无法证明值与源端一致。

档案使用 Scrypt 派生密钥与 AES-256-GCM 整体加密，manifest 和凭据 key 都在加密内容内。密码至少 12 个字符，最多 1024 个 UTF-8 字节。普通创建与恢复使用终端隐藏输入；自动化调用可用 `--password-env` 指定一个已经配置的环境变量名称，密码本身不作为命令参数。

## 维护环境

停止所有使用同一数据目录的 QNAP Monitoring 进程，再从安装了本包依赖的维护环境执行。应用生命周期持共享维护锁，维护命令持独占锁；锁冲突会拒绝操作。旧版本未接入维护锁，因此停机仍是必要条件。

下面使用容器内路径 `/data` 和已经创建的 `/backup` 输出目录。若从 Codespaces 直接执行，替换成其实际数据与输出目录。NAS 默认项目目录仍为 `/share/Container/<项目名>`；不能把容器内 `/data` 与 NAS 主机路径混为一谈。

查看范围：

```bash
python -m app.services.security_center.backup_cli --data-dir /data inventory
```

创建加密档案（同名输出已存在时会拒绝覆盖）：

```bash
python -m app.services.security_center.backup_cli --data-dir /data create --output /backup/qnap-monitoring-20261126.qmb
```

可选范围示意，文件必须在维护环境实际可见：

```bash
python -m app.services.security_center.backup_cli --data-dir /data create --output /backup/qnap-monitoring-with-config.qmb --include-metrics --compose-file /deployment/compose.yaml --env-file /deployment/.env
```

这些选项只决定本次范围。Compose YAML 和 `.env` 的选择没有被写成永久默认，也不会扫描整个 NAS 共享目录。

## 查看与恢复

读取档案的标识、文件范围和 SHA256：

```bash
python -m app.services.security_center.backup_cli inspect /backup/qnap-monitoring-20261126.qmb
```

确认具体档案后，将 `ARCHIVE_SHA256` 替换为返回的真实值：

```bash
python -m app.services.security_center.backup_cli --data-dir /data restore /backup/qnap-monitoring-20261126.qmb --confirm-sha256 ARCHIVE_SHA256 --confirm-offline-restore
```

恢复先保存当前文件的密码加密快照，再写恢复 journal，随后逐文件原子替换。发生普通异常时回滚；如果进程或设备中断，未完成的 journal 会阻止应用启动，先恢复到操作前状态。

```bash
python -m app.services.security_center.backup_cli --data-dir /data recover --transaction ACTUAL_TRANSACTION_ID
```

恢复只覆盖档案明确列出的允许文件，未列文件保留。多数据库恢复依靠 journal 和 before snapshot 提供可恢复性，它不是跨多个 SQLite 文件的单个原子事务。

Compose YAML / `.env` 恢复到：

```text
/data/.qnap-maintenance/exports/<transaction_id>/
```

维护者随后决定如何把这些文件放回对应部署项目。程序不会按来源档案的主机绝对路径写回 NAS。

## 导入前恢复点

导入和本模块的追加结构变化会保存单库 app.db 恢复点，保留相关通知/Lucky key，以现有 `security-center.key` 作为本地档案密码来源。必须保管这把 key；这类恢复点不等同于可独立携带的用户密码备份。

根据提交收据中的 `backup_id` 和 `sha256`，停机后执行：

```bash
python -m app.services.security_center.backup_cli --data-dir /data restore-prechange --backup-id ACTUAL_BACKUP_ID --confirm-sha256 ACTUAL_SHA256 --confirm-offline
```

此操作恢复完整 app.db，同时影响其中的其他同期设置。若这次本地恢复中断，使用：

```bash
python -m app.services.security_center.backup_cli --data-dir /data recover-local --transaction ACTUAL_TRANSACTION_ID
```

## 运行后果与容量

账号、会话、排队任务随数据库恢复。现阶段没有猜测旧表结构来自动撤销会话或冻结任务；启动后调度器可能继续库中排队工作。这项行为应在实际恢复前纳入操作安排。

档案上限 128 MiB，展开合计 256 MiB，单个普通资源 8 MiB，最多 4096 文件。一次性加密/解密所需内存随档案增长；历史库过大时，应缩小范围或后续扩展分块格式。容量超限会明确停止，不能把被遗漏的库写成已经备份。

原生档案、恢复前快照与 journal 保留供追溯，当前版本没有自动轮转删除策略。

实现依据：[SQLite Backup API](https://www.sqlite.org/backup.html)、[Python 3.13 sqlite3](https://docs.python.org/3.13/library/sqlite3.html)、[cryptography AEAD](https://cryptography.io/en/latest/hazmat/primitives/aead/)、[Scrypt](https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/#scrypt)。
