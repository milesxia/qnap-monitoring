# QNAP 统一监控 8.17-test

面向 QNAP NAS 的一体化监控容器，将 Grafana、Prometheus 和多个 QNAP 数据采集器整合到一个 Docker 镜像中。

当前 `8.17-test` 为低占用测试版本，与 Docker Hub 中的 `latest` 正式标签相互独立，不会覆盖正式版本。

## 镜像标签

测试版本：

```text
milesxia/qnap-monitoring:8.17-test
```

正式版本：

```text
milesxia/qnap-monitoring:latest
```

## 主要功能

* QNAP CPU、系统和硬盘温度监控
* NAS CPU、内存、网络和磁盘状态监控
* 共享文件夹容量统计
* 高占用进程监控
* PCIe 设备与传感器监控
* 系统风扇与 CPU 风扇转速监控
* Grafana 中文监控看板
* Prometheus 历史数据存储
* 支持 amd64 与 arm64
* 单镜像、单容器部署

## 8.17-test 低占用优化

* 风扇采集周期调整为 10 秒
* QNAP HAL 风扇探测结果缓存 600 秒
* 进程采集周期调整为 60 秒
* 高占用进程数量调整为前 8 名
* 共享文件夹容量每 6 小时扫描一次
* Prometheus 默认保留 14 天数据
* Grafana 最低刷新周期调整为 10 秒
* 禁止自动安装当前看板不需要的 Grafana 插件
* Docker JSON 日志限制为单文件 10MB，保留 3 个文件

## 部署前必须完成

### 1. 填写自己的 NAS IP 地址

在 Compose 中找到：

```yaml
NAS_IP: 192.168.50.1
```

请把 `192.168.50.1` 改成实际部署该容器的 QNAP NAS 局域网 IP。

只填写 IP，不要添加 `http://`、`https://` 或端口。

NAS IP 填写错误时，容器和 Grafana 页面可能仍能打开，但 CPU 温度、系统温度、硬盘温度和风扇转速等 SNMP 数据将无法正常采集。

### 2. 在 QNAP 控制台开启 SNMP

进入：

```text
控制台 → 网络和文件服务 → SNMP
```

开启 SNMP 服务，建议使用 SNMP v2c。

### 3. 设置并填写 SNMP Community

在 QNAP SNMP 设置中创建或确认 Community 名称，然后在 Compose 中找到：

```yaml
SNMP_COMMUNITY: SNMP里设置的社区名称
```

将其修改为自己在 QNAP 控制台中设置的 Community 名称，两边必须完全一致。

### 4. 修改 Grafana 登录信息

部署前请检查：

```yaml
GF_SECURITY_ADMIN_USER: qnap
GF_SECURITY_ADMIN_PASSWORD: qnap1234
```

可按实际需要修改 Grafana 登录账号和密码。

## Docker Compose

下面是当前 `8.17-test` 测试版的完整部署配置：

```yaml
services:
  qnap-monitoring:
    image: milesxia/qnap-monitoring:8.17-test
    container_name: qnap-monitoring
    restart: unless-stopped
    privileged: true

    environment:
      # ======================================================
      # 必改：NAS 基本信息
      # ======================================================

      # 时区
      # 中国大陆使用 Asia/Shanghai
      # 台湾地区使用 Asia/Taipei
      TZ: Asia/Shanghai

      # QNAP NAS 局域网 IP
      # 只填写 IP，不要带 http、https 或端口
      NAS_IP: 192.168.50.1

      # 必须与 QNAP 控制台中的 SNMP Community 完全一致
      SNMP_COMMUNITY: SNMP里设置的社区名称

      # Grafana 看板中显示的 NAS 名称
      QNAP_HOSTNAME: QNAP-NAS

      # ======================================================
      # 必改：Grafana 登录信息
      # ======================================================

      GF_SECURITY_ADMIN_USER: qnap
      GF_SECURITY_ADMIN_PASSWORD: qnap1234

      # ---------- Grafana 设置 ----------
      GF_USERS_ALLOW_SIGN_UP: "false"
      GF_USERS_DEFAULT_LANGUAGE: zh-Hans
      GF_DASHBOARDS_MIN_REFRESH_INTERVAL: 10s
      GF_PLUGINS_PREINSTALL_DISABLED: "true"
      GF_PLUGINS_PREINSTALL_AUTO_UPDATE: "false"

      # ---------- 看板和数据保留 ----------
      QNAP_DASHBOARD_TITLE: QNAP 统一监控
      PROMETHEUS_RETENTION: 14d

      # ---------- 共享文件夹和磁盘扫描 ----------
      QNAP_DATA_VOLUME_NAME: ""
      QNAP_SHARE_SCAN_INTERVAL: "21600"
      QNAP_DISK_SCAN_INTERVAL: "86400"
      QNAP_DISK_STARTUP_RETRY_SECONDS: "60"
      QNAP_SHARE_STARTUP_RETRY_SECONDS: "30"

      # ---------- 进程监控 ----------
      QNAP_PROCESS_SAMPLE_INTERVAL: "60"
      QNAP_PROCESS_TOP_N: "8"
      QNAP_PROCESS_COMMAND_LIMIT: "100"

      # ---------- PCIe 设备过滤 ----------
      QNAP_PCIE_INCLUDE_BDFS: ""
      QNAP_PCIE_EXCLUDE_BDFS: ""

      # ---------- 风扇监控 ----------
      QNAP_FAN_REFRESH_SECONDS: "10"
      QNAP_FAN_HTTP_TIMEOUT: "2"
      QNAP_FAN_HAL_TIMEOUT: "3"
      QNAP_FAN_HAL_MAX_INDEX: "16"
      QNAP_FAN_HAL_REFRESH_SECONDS: "600"

      # ---------- 版本信息 ----------
      QNAP_MONITORING_VERSION: "8.17-test"
      QNAP_REALTIME_EXPORTER_VERSION: "8.17-test"
      QNAP_DASHBOARD_BUILDER_VERSION: "8.17-test"
      QNAP_DASHBOARD_SCHEMA_VERSION: "8.17-test"

      # ---------- 内部采集地址 ----------
      QNAP_SNMP_METRICS_URL: http://127.0.0.1:9273/metrics
      QNAP_PCIE_METRICS_URL: http://127.0.0.1:9275/metrics

    ports:
      # Grafana
      - "3300:3000"

      # Prometheus
      - "39090:9090"

      # 采集器诊断端口
      - "39273:9273"
      - "39274:9274"
      - "39275:9275"
      - "39276:9276"
      - "39277:9277"
      - "39278:9278"

    volumes:
      # Grafana、Prometheus 和缓存数据
      - /share/Container/qnap-monitoring:/data

      # 只读获取 NAS 宿主机信息
      - /share:/share:ro
      - /proc:/host-proc:ro
      - /sys:/host-sys:ro
      - /etc/config:/host-etc-config:ro

    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

## QNAP Container Station 部署

1. 打开 Container Station。
2. 进入“应用程序”。
3. 点击“创建”。
4. 粘贴上面的完整 Compose。
5. 修改自己的 NAS IP、SNMP Community、NAS 显示名称和 Grafana 登录信息。
6. 点击创建并等待容器启动。

Grafana 地址：

```text
http://自己的NAS_IP:3300
```

Prometheus 地址：

```text
http://自己的NAS_IP:39090
```

## 数据保存目录

Grafana、Prometheus 和采集器缓存数据默认保存在：

```text
/share/Container/qnap-monitoring
```

更新或重建容器时，只要不删除该目录，已有监控数据和 Grafana 配置就会保留。

## 更新测试镜像

```sh
docker pull milesxia/qnap-monitoring:8.17-test
```

在 Container Station 中更新应用时，需要重新创建容器，不能只执行普通重启。

## 注意事项

* 必须填写部署设备自己的 NAS IP。
* 必须先在 QNAP 控制台开启 SNMP。
* `SNMP_COMMUNITY` 必须与 QNAP 控制台设置的 Community 名称完全一致。
* 不建议将 Grafana、Prometheus 和采集器诊断端口直接暴露到公网。
* `8.17-test` 是测试标签，不会覆盖 `latest` 正式版本。
