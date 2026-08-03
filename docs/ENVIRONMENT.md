# 环境变量说明

## 必须修改

| 变量 | 作用 | 示例 |
|---|---|---|
| `DOCKERHUB_USERNAME` | Docker Hub 用户名/命名空间 | `milesxia` |
| `NAS_IP` | 被监控 QNAP NAS 地址 | `192.168.2.210` |
| `SNMP_COMMUNITY` | QNAP SNMP v2c 团体名称 | `public` |
| `GRAFANA_ADMIN_PASSWORD` | Grafana 管理员密码 | 使用强密码 |
| `DATABASE_PASSWORD` | PostgreSQL 密码 | 使用强密码 |

## 常用设置

| 变量 | 默认值 | 说明 |
|---|---:|---|
| `GRAFANA_PORT` | `3300` | Grafana 外部端口 |
| `PROMETHEUS_PORT` | `39090` | Prometheus 外部端口 |
| `QNAP_MONITORING_DATA_ROOT` | `/share/Container/qnap-monitoring` | 持久化数据根目录 |
| `PROMETHEUS_RETENTION` | `30d` | 监控历史保留时长 |
| `QNAP_SHARE_SCAN_INTERVAL` | `3600` | 共享文件夹深度扫描周期，秒 |
| `QNAP_DISK_SCAN_INTERVAL` | `86400` | 硬盘清单刷新周期，秒 |
| `QNAP_PROCESS_TOP_N` | `15` | 高负载进程显示数量 |
| `QNAP_DASHBOARD_REFRESH_SECONDS` | `60` | 动态看板能力检测周期，秒 |

## 外部端口

所有 Exporter 的外部端口都可以修改，但容器内部端口保持固定，因此不需要改 Prometheus 或 Grafana 后台配置。
