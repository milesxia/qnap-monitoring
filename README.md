# QNAP 统一监控 v8.16｜单容器版

本版本把原来的 9 个监控组件合并到一个 Docker 镜像中，通过 Supervisor 在同一容器内运行：

- QNAP SNMP Exporter
- QNAP Host Exporter
- QNAP Realtime Exporter
- QNAP Process Exporter
- QNAP PCIe Exporter
- QNAP Fan Exporter
- Dashboard Builder
- Prometheus
- Grafana

## 部署特点

- Docker Hub 只发布一个镜像：`milesxia/qnap-monitoring:8.16`
- `docker-compose.yml` 只定义一个服务、启动一个容器
- 所有用户设置直接写在 YAML 的 `environment` 中
- 不使用 `.env` 文件
- Grafana 使用内置 SQLite，不再启动 PostgreSQL 容器
- 所有持久化数据统一保存到 `/share/Container/qnap-monitoring`

## 使用

1. 在 GitHub Actions 运行 `Build and Push Unified Docker Image`，版本填写 `8.16`。
2. 在 QNAP Container Station 创建应用并粘贴 `docker-compose.yml`。
3. 修改 YAML 中的 NAS IP、SNMP Community、NAS 名称和 Grafana 密码。
4. 部署后打开 `http://NAS_IP:3300`。

Prometheus 地址：`http://NAS_IP:39090`
