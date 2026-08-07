# V9 Environment Variables

| 变量 | 默认值 | 说明 |
|---|---|---|
| TZ | Asia/Shanghai | 容器时区 |
| NAS_IP | 192.168.1.100 | QNAP NAS IP |
| SNMP_COMMUNITY | public | QNAP SNMP Community |
| QNAP_HOSTNAME | QNAP-NAS | Exporter 主机名 |
| QNAP_ADMIN_USER | qnap | 首次初始化管理员 |
| QNAP_ADMIN_PASSWORD | qnap1234 | 首次初始化管理员密码 |
| QNAP_DEFAULT_MODE | lite | 第一次初始化时的运行模式 |
| QNAP_HISTORY_RETENTION_DAYS | 30 | 1 分钟历史保留天数 |
| QNAP_RAW_RETENTION_HOURS | 24 | Raw 历史保留小时数 |
| QNAP_SESSION_HOURS | 12 | 登录 Session 有效小时数 |
| QNAP_COOKIE_SECURE | false | 仅 HTTPS 环境改为 true |
| QNAP_PROCESS_SAMPLE_INTERVAL | 60 | 高负载进程采样周期 |
| QNAP_PROCESS_TOP_N | 8 | 高负载进程显示数量 |
| QNAP_FAN_REFRESH_SECONDS | 10 | 风扇刷新周期 |

V9 不再使用任何 `GF_*`、`GRAFANA_*`、`PROMETHEUS_*` 或 `QNAP_PROMETHEUS_URL` 环境变量。
