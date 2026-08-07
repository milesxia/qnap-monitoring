# V9 Environment Variables

| 变量 | 默认值 | 说明 |
|---|---|---|
| TZ | Asia/Shanghai | 容器时区 |
| NAS_IP | 192.168.1.100 | QNAP NAS 局域网 IP |
| SNMP_COMMUNITY | public | QTS / QuTS hero SNMP v2 Community |
| QNAP_HOSTNAME | QNAP-NAS | 默认显示名；登录后可修改 |
| QNAP_ADMIN_USER | qnap | 首次初始化管理员 |
| QNAP_ADMIN_PASSWORD | qnap1234 | 首次初始化管理员密码 |
| QNAP_DEFAULT_MODE | lite | 第一次初始化运行模式 |
| QNAP_HISTORY_RETENTION_DAYS | 30 | 1 分钟历史保留天数 |
| QNAP_RAW_RETENTION_HOURS | 24 | Raw 历史保留小时数 |
| QNAP_SESSION_HOURS | 12 | Session 有效小时数 |
| QNAP_COOKIE_SECURE | false | 仅 HTTPS 环境改为 true |
| QNAP_SHARE_SCAN_INTERVAL | 21600 | 原共享目录深度扫描周期，秒 |
| QNAP_DISK_SCAN_INTERVAL | 86400 | 原物理硬盘清单刷新周期，秒 |
| QNAP_DISK_STARTUP_RETRY_SECONDS | 60 | 启动硬盘识别失败后的重试周期 |
| QNAP_SHARE_STARTUP_RETRY_SECONDS | 30 | 首次共享目录扫描失败后的重试周期 |
| QNAP_PROCESS_SAMPLE_INTERVAL | 60 | 高负载进程采样周期 |
| QNAP_PROCESS_TOP_N | 15 | 看板显示进程数量 |
| QNAP_PROCESS_COMMAND_LIMIT | 220 | 命令摘要最大长度 |
| QNAP_PCIE_INCLUDE_BDFS | 空 | 可选手动包含 PCIe BDF；默认自动识别 |
| QNAP_PCIE_EXCLUDE_BDFS | 空 | 可选手动排除 PCIe BDF |
| QNAP_FAN_REFRESH_SECONDS | 10 | 风扇刷新周期 |
| QNAP_FAN_HTTP_TIMEOUT | 2 | 风扇采集内部 HTTP 超时 |
| QNAP_FAN_HAL_TIMEOUT | 3 | QNAP HAL 风扇读取超时 |
| QNAP_FAN_HAL_MAX_INDEX | 16 | HAL 最大探测索引 |
| QNAP_FAN_HAL_REFRESH_SECONDS | 600 | HAL 能力刷新周期 |

V9 不再使用 `GF_*`、`GRAFANA_*`、`PROMETHEUS_*` 或 `QNAP_PROMETHEUS_URL`。

这些参数描述采集策略，不代表绑定某个 QNAP 型号。盘位、内存容量、数据根目录、风扇、网卡和 PCIe 设备均由原有采集器动态识别。
