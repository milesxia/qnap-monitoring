# QNAP Monitoring V10

QNAP Monitoring 是面向 **QNAP NAS 通用场景** 的单容器系统资源看板。目标不是针对某一台 NAS 做定制，而是在 QTS / QuTS hero、不同盘位、不同内存容量、不同网卡以及可选 PCIe / GPU / NVMe 硬件之间尽可能复用同一套采集与展示逻辑。

V10 使用 FastAPI + Vue 3 + ECharts 提供统一 Web 看板，彻底移除 Grafana / Prometheus Server。现有 QNAP Exporter、Host Exporter、Realtime Exporter、Process Exporter、PCIe Exporter、Fan Exporter 继续作为底层采集器。

## 10.0.0-alpha.2：Apple 风格 Liquid Glass 视觉与动效升级

- 导航栏、顶部工具栏和浮动控件增加克制的 Liquid Glass 材质，数据卡片保持清晰可读。
- 增加页面入场、卡片交互、按钮反馈和图表更新的统一动效规则。
- ECharts 使用短过渡动画，并遵循操作系统的减少动态效果设置。
- 增加减少透明度和高对比度回退方案。
- 保留现有五套主题、Dashboard 模板、账号外观同步、Lite / Full 逻辑和所有监控采集器。
- 不增加 UI 框架或运行时依赖。

## 10.0.0-alpha.1：统一桌面 / 手机 / 平板体验

V10 从 V9 Alpha.10 稳定采集基线继续演进，首版重点统一跨设备的视觉与交互：

- 同一账号的主题、密度、布局、Dashboard 模板和自定义组件设置写入 `/data/app.db`，电脑、手机和平板自动同步；浏览器 localStorage 仅作为缓存和 V9 升级兼容。
- 手机核心指标数值改为内容长度 + 容器宽度双重自适应，数值和单位分离显示，不再使用省略号截断。
- 手机端直接继承桌面端同一个 Dashboard 视觉模式（number / ring / gauge / bar / led / lcd），不再固定为另一套视觉。
- 新增独立 `mobile.css`，收敛 Alpha.10 多层移动端覆盖，增加 320px 手机、普通手机、横屏/平板的响应式中间态。
- 手机底部导航与刷新/设置图标统一为 SVG，并跟随主题 Token；浏览器 `theme-color` 与 light/dark color-scheme 自动跟随当前主题。
- Lite / Full 顶部切换继续常驻，Operator/Admin 可切换，Viewer 保持只读。

## 9.0.0-alpha.3：修复实时 CPU / 网络冻结并增加联动刷新

Alpha.3 延续 Alpha.2 的 V8.17 数据口径恢复，同时针对实机测试发现的 realtime exporter 缓存回归做专项修复：

- 修复 CPU、Load、Uptime、主网络上传/下载在 V9 中长期停留在首次采样值的问题。
- 根因是 V8.17 realtime exporter 只在 `User-Agent: Prometheus/*` 时重新采样；V9 已移除 Prometheus Server，Collector Manager 因此一直取得 `cached_payload`。
- Alpha.3 取消对 Prometheus User-Agent 的依赖；内部 `/metrics` 每次抓取都会继续使用原 `/proc`、`/sys` 方式生成新样本。
- 自动实时采集周期保持约 5 秒。
- 新增“刷新实时数据”按钮，一次联动 CPU、内存和主网络。
- CPU / 网络手动刷新仍通过原 realtime exporter 读取 `/proc` / `/sys`。
- 内存手动刷新直接调用原 `qnap-host-memory.sh`，继续使用 QTS / QuTS hero / ZFS ARC 原计算口径。
- Full 模式历史记录继续由常规采集链路写入；手动内存刷新只更新当前值，避免产生重复标签的历史序列。
- Alpha.2 已恢复的数据卷、共享文件夹、硬盘、温度、风扇、进程、PCIe / GPU / NVMe 逻辑全部保留。

## Lite / Full

Lite 与 Full 使用相同的实时采集链路和相同的 Dashboard。

- **Lite**：所有可采集的实时数据正常显示，但不新增监控历史。
- **Full**：实时显示不变，同时把允许持久化的指标写入 `/data/metrics.db`。

账号、Session 和设置始终保存到 `/data/app.db`。

## 主要监控内容

实时看板覆盖：设备/采集状态、CPU、内存、网络、系统温度、CPU 温度、硬盘温度、系统/CPU/PCIe 风扇、数据卷容量与使用率、物理硬盘清单、共享文件夹占用、高负载进程，以及 NAS 实际存在的 PCIe / GPU / NVMe 数据。

Full 历史分析覆盖 V8.17 的主要趋势图：CPU 与内存使用率、温度、风扇转速、网络上传/下载、数据卷使用率。

## 一段 Docker Compose 部署

默认只需要修改 `NAS_IP`、`SNMP_COMMUNITY`，以及建议修改首次管理员密码：

```yaml
services:
  qnap-monitoring:
    image: milesxia/qnap-monitoring:10.0.0-alpha.2
    container_name: qnap-monitoring
    restart: unless-stopped
    privileged: true

    ports:
      - "3300:3000"

    volumes:
      - /share/Container/qnap-monitoring:/data
      - /share:/share:ro
      - /proc:/host-proc:ro
      - /sys:/host-sys:ro
      - /etc/config:/host-etc-config:ro

    environment:
      TZ: Asia/Shanghai
      NAS_IP: 192.168.1.100
      SNMP_COMMUNITY: public
      QNAP_HOSTNAME: QNAP-NAS

      QNAP_ADMIN_USER: qnap
      QNAP_ADMIN_PASSWORD: qnap1234

      QNAP_DEFAULT_MODE: lite
      QNAP_HISTORY_RETENTION_DAYS: "30"
      QNAP_RAW_RETENTION_HOURS: "24"
      QNAP_SESSION_HOURS: "12"
      QNAP_COOKIE_SECURE: "false"

      QNAP_SHARE_SCAN_INTERVAL: "21600"
      QNAP_DISK_SCAN_INTERVAL: "86400"
      QNAP_DISK_STARTUP_RETRY_SECONDS: "60"
      QNAP_SHARE_STARTUP_RETRY_SECONDS: "30"
      QNAP_PROCESS_SAMPLE_INTERVAL: "60"
      QNAP_PROCESS_TOP_N: "15"
      QNAP_PROCESS_COMMAND_LIMIT: "220"
      QNAP_PCIE_INCLUDE_BDFS: ""
      QNAP_PCIE_EXCLUDE_BDFS: ""
      QNAP_FAN_REFRESH_SECONDS: "10"
      QNAP_FAN_HTTP_TIMEOUT: "2"
      QNAP_FAN_HAL_TIMEOUT: "3"
      QNAP_FAN_HAL_MAX_INDEX: "16"
      QNAP_FAN_HAL_REFRESH_SECONDS: "600"

    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

访问：`http://NAS_IP:3300`

> QTS / QuTS hero 中需要开启 SNMP v2，并确保 Community 与 YAML 一致。共享文件夹首次扫描使用原 V8.17 `du` 逻辑，大容量 NAS 第一次生成存储统计可能需要一定时间；在扫描完成前 V9 会显示“检测中”，而不是把 0 当成真实容量。

## 通用兼容原则

V9 不根据某个测试机型写死盘位、风扇数、卷名或 PCIe 设备。QTS / QuTS hero、数据根目录、文件系统、共享目录、默认路由网卡和可选扩展硬件继续由现有采集脚本动态识别。无法采集或设备不存在的可选模块自动隐藏；基础采集器异常则在看板明确显示状态，而不是伪造 0 值。

## 数据目录

```text
/share/Container/qnap-monitoring/
├── app.db
├── metrics.db              # 第一次 Full 后创建
├── cache/
│   ├── host/
│   └── pcie/
├── grafana/                # 若从 V8 升级而来则保留，不再使用
└── prometheus/             # 若从 V8 升级而来则保留，不再使用
```

旧 Grafana / Prometheus 数据不会被 V9 自动删除。

## GitHub Actions

Workflow 使用手动 `workflow_dispatch`，同时构建 `linux/amd64` 与 `linux/arm64`。Alpha.3 测试发布建议：

```text
version = 9.0.0-alpha.3
also_latest = false
```

NAS 实测通过后再更新正式标签或 `latest`。
