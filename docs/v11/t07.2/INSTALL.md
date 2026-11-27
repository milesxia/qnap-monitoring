# T07.2 安装、接续与代码回退

## 前置条件

沿用 `/workspaces/qnap-monitoring` 与 `v11-alpha1-integration`。先保留并依次应用既有 T01～T06.3、`T07.1-AF-1.0.0`，再应用本包。现有依赖中的 `cryptography`、FastAPI、Pydantic 与 Python 标准库足以支撑本包。

本包 ZIP 根目录独立，解压不会把通用 `README.md`、`payload/` 写到仓库顶层。保留完整包目录后执行：

```bash
cd /workspaces/qnap-monitoring
python qnap-monitoring-v11-t07.2-security-backup-import/install_t072.py --repo /workspaces/qnap-monitoring
```

用户计划先收齐模块再依次上传；以上命令供届时使用。

## 安装行为

安装器读取 `PACKAGE.json` 与 `SHA256SUMS.json`，建立完整改动计划。六个 T07.1 文件只接受对应的已知旧摘要或本包相同内容；新文件若已存在且内容不属于本包，停止并报告其路径。

`app/main.py` 采用明确入口追加：新路由位于现有 SPA catch-all 之前，安全运行锁包装在 T07.1 最终生命周期之外。既有主程序其他代码保持原文。

源码备份与 journal 放在：

```text
.qnap-monitoring-backups/T07.2/<installation_id>/
```

全部原件准备完毕后才开始替换，主程序最后写入。同一源码包重复执行返回 `already_installed`。发生普通失败时自动回退本次已经改动的文件；如果存在并发人工修改，则保留现场并报告恢复 ID。

## 代码回退与中断恢复

下面的 `INSTALLATION_ID` 替换为安装器实际返回的值：

```bash
python qnap-monitoring-v11-t07.2-security-backup-import/install_t072.py --repo /workspaces/qnap-monitoring --rollback INSTALLATION_ID
```

如果上次安装中断：

```bash
python qnap-monitoring-v11-t07.2-security-backup-import/install_t072.py --repo /workspaces/qnap-monitoring --recover INSTALLATION_ID
```

回退先确认所有涉及文件仍为该次安装后的内容或原内容。发现后续编辑时会停止，避免覆盖用户工作。因此多包回退采用后装先退的顺序。

这些命令回退源码；运行时数据库、备份与用户配置独立保留。数据恢复使用 `docs/BACKUP_RECOVERY.md` 中的停机维护命令。

## 运行时配置

`QNAP_DATA_DIR` 继续使用项目既有 `/data` 配置。必要时可设置完整来源地址列表：

```text
QNAP_SECURITY_ALLOWED_ORIGINS=https://nas.example.com,https://panel.example.com
```

该列表接受完整 HTTP(S) origin，不接受路径或通配符。普通同源访问无需新增该配置。反向代理应提供正确的有效协议和主机；源配置有误时，接口会返回明确的来源错误代码。

安装 T07.2 后，原生维护工具与应用通过同一 `/data/.qnap-maintenance.lock` 协调。运行旧版本或手动绕过本包生命周期的程序不会自动获得这项协调能力；停机维护时必须实际停止所有使用这份数据目录的应用进程。

## 错误回执

后续在 Codespaces 出错时，保留：执行命令、包版本、首个异常及其前后必要上下文、涉及文件路径、安装器返回的 installation ID。回执应隐藏 cookie、token、密码和私钥。以这份事实定位问题，并在当前包链上提供增量修正。
