# QNAP Monitoring V9

QNAP Monitoring V9 是面向 QNAP NAS 的单容器统一监控看板。

V9 彻底移除 Grafana 和 Prometheus 运行时，保留现有 QNAP Exporter / Host Exporter / Realtime Exporter / Process Exporter / PCIe Exporter / Fan Exporter 作为底层采集器，由 FastAPI 统一读取并向 Vue 看板提供实时数据。

## V9 核心变化

- 一个 Docker 镜像
- 一个 Web 入口：`http://NAS_IP:3300`
- 一个 Vue 3 + ECharts 看板
- Lite / Full 使用同一套 UI 和同一套采集器
- Lite：实时数据显示，不新增监控历史
- Full：实时数据显示，同时将监控指标写入 SQLite
- 自研账号体系：Viewer / Operator / Admin
- Grafana 完全移除
- Prometheus 完全移除
- 外部不再暴露 9273-9278 采集端口
- `/data/app.db` 保存账号和设置
- `/data/metrics.db` 保存 Full 历史指标

## Lite / Full

### Lite

Lite 是默认模式。

所有实时监控能力仍然运行，包括 CPU、内存、网络、数据卷、温度、硬盘、风扇、高负载进程、PCIe/GPU/NVMe 等现有采集能力。

Lite 不向 `metrics.db` 新增监控历史。浏览器中的实时曲线只保存在当前浏览器内存。

账号、密码、设备名称、运行模式等管理配置仍然写入 `/data/app.db`。

### Full

Full 使用和 Lite 完全相同的实时监控链路，并额外将允许的指标写入 `/data/metrics.db`。

历史数据分两层：

- Raw：默认保留 24 小时
- 1 分钟聚合：默认保留 30 天

切回 Lite 后停止新增监控历史，但不会删除已有 `metrics.db`，已有历史仍可查询。

## 账号权限

| 功能 | Viewer | Operator | Admin |
|---|---:|---:|---:|
| 实时监控 | ✅ | ✅ | ✅ |
| 历史查询 | ✅ | ✅ | ✅ |
| 修改设备名称 | ❌ | ✅ | ✅ |
| Lite / Full 切换 | ❌ | ✅ | ✅ |
| 账号管理 | ❌ | ❌ | ✅ |

首次创建 `/data/app.db` 时，系统使用环境变量 `QNAP_ADMIN_USER` 和 `QNAP_ADMIN_PASSWORD` 创建初始管理员，并标记为需要修改密码。数据库存在后，修改环境变量不会覆盖已有账号。

## 数据目录

```text
/data
├── app.db
├── app.db-wal
├── app.db-shm
├── metrics.db              # 第一次进入 Full 后创建
├── metrics.db-wal
├── metrics.db-shm
├── cache/
│   ├── host/
│   └── pcie/
├── grafana/                # 旧版数据，如原来存在则保留但 V9 不使用
└── prometheus/             # 旧版数据，如原来存在则保留但 V9 不使用
```

V9 的仓库清理脚本只清理 Git 仓库中的旧 Grafana/Prometheus 代码，不删除 NAS `/data` 下的旧运行数据。

当前 `9.0.0-alpha.1` 不自动导入旧 Prometheus TSDB 历史；旧数据仅保留用于回滚。V9 新历史从第一次开启 Full 后开始记录。

## Docker Compose

修改 `docker-compose.yml` 中至少这三项：

```yaml
NAS_IP: 192.168.100.138
SNMP_COMMUNITY: public
QNAP_HOSTNAME: QNAP-NAS
```

默认数据目录：

```text
/share/Container/qnap-monitoring
```

默认访问：

```text
http://NAS_IP:3300
```

## Codespaces 应用 V9 Overlay

将 `qnap-monitoring-v9-codespace-overlay.zip` 上传到当前 `qnap-monitoring` Codespace 仓库根目录，然后：

```bash
unzip -o qnap-monitoring-v9-codespace-overlay.zip -d .
chmod +x scripts/apply-v9.sh
./scripts/apply-v9.sh --check
```

确认预览只包含旧 Grafana/Prometheus/重复目录后执行：

```bash
./scripts/apply-v9.sh --apply
python3 -m pip install --user PyYAML
python3 scripts/validate_project.py
python3 -m unittest discover -s tests -v
```

查看变更：

```bash
git status --short
git diff --stat
```

建议创建 V9 分支：

```bash
git switch -c v9-unified-dashboard
```

然后提交：

```bash
git add -A
git commit -m "Refactor QNAP Monitoring V9 unified Lite Full dashboard"
git push -u origin v9-unified-dashboard
```

合并到 `main` 后，在 GitHub：

`Actions` → `Build and Push QNAP Monitoring V9` → `Run workflow`

输入版本，例如：

```text
9.0.0-alpha.1
```

首次测试不要勾选 `also_latest`。测试通过、正式发布时再决定是否同时更新 `latest`。

## GitHub Actions 配置

仓库需要：

Repository variable：

```text
DOCKERHUB_USERNAME
```

Repository secret：

```text
DOCKERHUB_TOKEN
```

Workflow 使用 Buildx 构建：

```text
linux/amd64
linux/arm64
```

并只在手动 `workflow_dispatch` 时推送。

## 安全说明

- 初始管理员首次登录后应立即修改密码。
- 密码使用 Argon2id 哈希保存，不保存明文。
- Session 使用服务端 SQLite + HttpOnly Cookie。
- 局域网 HTTP 部署时 `QNAP_COOKIE_SECURE=false`。
- 如果仅通过 HTTPS 反向代理访问，可设置 `QNAP_COOKIE_SECURE=true`。
- Exporter 端口不映射到宿主机。
- 不建议直接把 3300 暴露到公网；公网访问应使用 HTTPS 反向代理和额外访问控制。

## V9 Alpha 验收重点

1. 容器中不存在 Grafana / Prometheus 进程。
2. 外部只有 3300 端口。
3. Lite 下实时监控正常，`metrics.db` 不新增监控样本。
4. Full 下 `metrics.db` 开始增长。
5. Full → Lite 后停止新增样本，旧历史仍可查询。
6. Viewer 不能切换模式或管理账号。
7. Operator 可以切换模式和修改设备名称。
8. Admin 可以创建、禁用、改角色、重置密码和删除用户。
9. `/data/grafana`、`/data/prometheus` 如存在不会被 V9 自动删除。
10. amd64 / arm64 Workflow 均构建成功。
