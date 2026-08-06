# QNAP 统一监控 8.18.2-test

面向 QNAP NAS 的一体化监控容器。`8.18.2-test` 在原有 Grafana、Prometheus 与 QNAP 专用采集器基础上新增 **Lite / Full 双模式**，用于兼顾日常低占用实时查看和需要时的完整历史监控。

当前 `8.18.2-test` 是测试标签。测试期间不会覆盖 Docker Hub 的 `latest`；完成 NAS 实机验证后，正式发布 `8.18` 时会同时更新 `latest`。

## 镜像标签

测试版本：

```text
milesxia/qnap-monitoring:8.18.2-test
```

正式版本发布后：

```text
milesxia/qnap-monitoring:8.18.1
milesxia/qnap-monitoring:latest
```

## Lite / Full 双模式

容器每次创建或重启后默认进入 **Lite 轻量模式**。两种模式通过同一个 `3300` 页面顶部按钮切换，不需要重新创建容器，也不需要更换端口。

| 功能 | Lite 轻量模式 | Full 完整模式 |
|---|---|---|
| CPU、内存实时状态 | 支持 | 支持并记录历史 |
| 网络实时上传下载 | 支持 | 支持并记录历史 |
| NAS 存储容量 | 支持 | 支持并记录历史 |
| 系统、CPU、硬盘温度 | 支持 | 支持并记录历史 |
| 风扇转速 | 支持 | 支持并记录历史 |
| 当前高负载进程 | 前 8 名，实时刷新 | Prometheus 持续记录 |
| PCIe、GPU、网卡、NVMe | 不启动 | 完整采集 |
| Grafana | 停止 | 启动 |
| Prometheus | 停止 | 启动并写入历史 |
| 历史曲线 | 不产生新记录 | 完整支持 |
| 主要用途 | 日常查看、降低常驻资源 | 深度排查、趋势分析、完整记录 |

### Lite 模式

Lite 模式始终保留一个本地中文实时看板，直接读取宿主机 `/proc`、`/sys`、QNAP 数据卷与 SNMP 数据，不依赖 Grafana 或 Prometheus。

Lite 看板显示：

- NAS 主机名、型号、运行时间
- CPU 当前总占用
- 内存总量、已用量和占用率
- 主要网卡及实时下载、上传速度
- QTS / QuTS hero 数据卷总容量、已用量和剩余量
- 系统温度、CPU 温度、硬盘最高温度
- 系统风扇转速
- 当前 CPU 占用最高的前 8 个进程

Lite 模式不执行 PCIe 扫描，不启动 Grafana、Prometheus、Telegraf 和完整 exporter，不保存连续监控历史。

### Full 模式

Full 模式启动当前完整监控栈：

- Grafana 中文完整看板
- Prometheus 历史数据存储
- CPU、内存、网络历史曲线
- 系统、CPU、硬盘温度曲线
- 风扇转速曲线
- 高负载进程记录
- PCIe、GPU、扩展网卡、NVMe 和传感器监控
- QNAP SNMP 与宿主机专用指标

Full 模式保留 8.17 已完成的低资源修正，不恢复 HAL 每 2 秒扫描、PCIe 每 5 秒扫描等已知高负载行为。

## 访问地址

Lite 与 Full 共用唯一入口：

```text
http://自己的NAS_IP:3300
```

Lite 模式显示轻量实时看板。切换到 Full 后，同一个页面会直接载入 Grafana 完整看板，浏览器地址和端口都不改变。

Grafana 内部仍监听容器端口 `3001`，但该端口不会映射到 QNAP 宿主机，用户不需要也无法通过 `3301` 单独访问。

Prometheus 诊断地址：

```text
http://自己的NAS_IP:39090
```

## 模式切换说明

### 切换到 Full

在 Lite 页面点击“切换到完整模式”，确认后系统依次启动：

1. QNAP SNMP 采集器
2. 宿主机采集器
3. 实时 CPU 与网络采集器
4. 进程采集器
5. PCIe 采集器
6. 风扇采集器
7. 动态看板生成器
8. Prometheus
9. Grafana

首次启动 Full 需要等待 Prometheus 和 Grafana 初始化。页面会持续显示启动进度；准备完成后，当前 `3300` 页面自动切换到 Grafana 完整看板。

### 切换回 Lite

点击“切换回轻量模式”后，系统会先正常停止 Grafana 和 Prometheus，再停止完整采集器。Prometheus 使用 `TERM` 优雅退出，已有数据不会删除。

### 历史数据规则

- Lite 期间不会写入 Prometheus。
- Lite 时间段在 Grafana 历史曲线中会显示空白。
- 从 Lite 再次进入 Full 后，会继续使用原有 Prometheus 数据目录。
- 模式切换不会删除 Grafana 配置、看板或 Prometheus 历史数据。
- 容器重启后默认回到 Lite，但已有数据仍然保留。

## 部署前必须完成

### 1. 填写 NAS IP

在 Compose 中找到：

```yaml
NAS_IP: 192.168.50.1
```

将 `192.168.50.1` 改成实际部署该容器的 QNAP NAS 局域网 IP。只填写 IP，不要添加 `http://`、`https://` 或端口。

### 2. 开启 QNAP SNMP

进入：

```text
控制台 → 网络和文件服务 → SNMP
```

开启 SNMP 服务，建议使用 SNMP v2c。

### 3. 填写 SNMP Community

在 Compose 中找到：

```yaml
SNMP_COMMUNITY: SNMP里设置的社区名称
```

将其修改为 QNAP 控制台内设置的 Community 名称，两边必须完全一致。

### 4. 设置统一入口初始账户

```yaml
GF_SECURITY_ADMIN_USER: qnap
GF_SECURITY_ADMIN_PASSWORD: qnap1234
```

首次启动时，这组环境变量会初始化 Lite 与 Full 共用的统一账户，并安全写入 `/data/state/auth.json`。之后可在任一模式顶部点击“账户设置”，输入当前密码后修改用户名和密码；保存后需要使用新账户重新登录。

运行中修改的密码使用 PBKDF2-HMAC-SHA256 加盐保存，不以明文写入数据目录。持久化账户存在后，以页面内修改结果为准；需要恢复环境变量初始值时，可停止容器并删除 `/share/Container/qnap-monitoring/state/auth.json` 后重建容器。


## 统一账户管理

Lite 与 Full 共用同一套身份验证。顶部工具栏在两种模式下始终保留“账户设置”按钮，因此无需退出 Full 看板即可修改账户。

修改账户时需要填写：

- 当前密码
- 新用户名
- 新密码
- 再次确认新密码

保存成功后，旧账户立即失效，浏览器会重新弹出登录验证。Grafana 通过容器内部 Auth Proxy 继承当前已验证用户名，不会出现第二套独立登录。

## QNAP EC / qnap8528 风扇读取

8.18.2-test 增加对 `qnap8528` Linux hwmon 接口的**只读兼容**。当宿主系统已经加载兼容驱动并出现 `/sys/class/hwmon/hwmon*/fan*_input` 时，Lite 与 Full 都会读取其 RPM：

- Lite 风扇卡片会标记 `QNAP EC / qnap8528`、通道和识别角色。
- Full 风扇 exporter 会输出 `qnap_fan_speed_rpm{source="qnap8528_hwmon"...}`。
- 如果 QNAP `model.conf` 明确声明 CPU 风扇数量，系统会在通道数量吻合时标记为“CPU 风扇”。
- 如果驱动只暴露 RPM、没有可靠角色标签，则显示为“QNAP EC 风扇（未分类）”，不会强行把系统风扇误报成 CPU 风扇。

本容器**不会编译、安装、加载或卸载 qnap8528 内核模块，也不会写入 PWM**。论坛教程面向刷入 fnOS 等非 QTS 系统，驱动必须由宿主机管理员按对应内核版本安装。原生 QTS / QuTS hero 上不建议从容器强行加载第三方 EC 驱动，以免与 QNAP HAL 的风扇管理发生冲突。

因此，这项功能能否读到额外风扇数据取决于宿主机是否已经提供 qnap8528/hwmon 接口；更新包负责自动发现和读取，但不会为了“读到数据”而修改 NAS 内核。

## 8.18.2 移动端登录与 Netdata 风格界面

8.18.2 将浏览器 Basic Authentication 弹窗替换为独立中文登录页面：

- 未登录访问 `3300` 会跳转到 `/login`，不会再返回空白 401 或触发手机浏览器下载 `document.txt`。
- 登录成功后使用带签名的 `HttpOnly`、`SameSite=Lax` 会话 Cookie；HTTPS 反向代理下自动增加 `Secure`。
- 修改账户后旧会话全部失效，Lite 与 Full 继续共用同一账户。
- 连续登录失败会触发临时限制，日志只记录结果、IP 和用户名，不记录密码。
- `/grafana/api/live/ws` 使用真正的 WebSocket Upgrade 隧道，修复 Grafana Live 持续返回 400。

Lite 页面采用高数据密度的 Netdata 风格布局，并新增浏览器内近 2 分钟短期曲线。短期曲线不会写入 NAS 磁盘。设备名称可在页面中修改并保存到 `/data/state/settings.json`；型号优先通过 QNAP `getsysinfo model`、型号配置和 DMI 自动识别。

CPU 风扇读取顺序为 `qnap8528 hwmon → QNAP HAL → SNMP → 通用 hwmon`。Lite 模式加入 QNAP HAL 只读兜底和缓存诊断，不写 PWM，也不安装内核模块。

## Docker Compose

```yaml
services:
  qnap-monitoring:
    image: milesxia/qnap-monitoring:8.18.2-test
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

      # 看板中显示的 NAS 名称
      QNAP_HOSTNAME: QNAP-NAS

      # ======================================================
      # 必改：统一入口初始账户
      # 首次启动时写入 /data/state/auth.json
      # 后续可在 Lite 或 Full 顶部“账户设置”中修改
      # ======================================================

      GF_SECURITY_ADMIN_USER: qnap
      GF_SECURITY_ADMIN_PASSWORD: qnap1234

      # ---------- Grafana 设置 ----------
      GF_SERVER_HTTP_ADDR: 0.0.0.0
      GF_SERVER_HTTP_PORT: "3001"  # 仅容器内部使用，不映射到宿主机
      GF_SERVER_SERVE_FROM_SUB_PATH: "true"
      GF_SECURITY_ALLOW_EMBEDDING: "true"
      GF_AUTH_PROXY_ENABLED: "true"
      GF_AUTH_PROXY_HEADER_NAME: X-WEBAUTH-USER
      GF_AUTH_PROXY_HEADER_PROPERTY: username
      GF_AUTH_PROXY_AUTO_SIGN_UP: "true"
      GF_AUTH_PROXY_WHITELIST: 127.0.0.1
      GF_AUTH_PROXY_ENABLE_LOGIN_TOKEN: "true"
      GF_AUTH_DISABLE_LOGIN_FORM: "true"
      GF_AUTH_DISABLE_SIGNOUT_MENU: "true"
      GF_USERS_AUTO_ASSIGN_ORG_ROLE: Admin
      GF_USERS_ALLOW_SIGN_UP: "false"
      GF_USERS_DEFAULT_LANGUAGE: zh-Hans
      GF_DASHBOARDS_MIN_REFRESH_INTERVAL: 10s
      GF_PLUGINS_PREINSTALL_DISABLED: "true"
      GF_PLUGINS_PREINSTALL_AUTO_UPDATE: "false"

      # ---------- Lite 实时看板 ----------
      QNAP_CONTROL_PORT: "3000"
      QNAP_AUTH_FILE: /data/state/auth.json
      QNAP_EXTERNAL_PORT: "3300"
      QNAP_GRAFANA_HOST: 127.0.0.1
      QNAP_GRAFANA_PORT: "3001"
      QNAP_LITE_PROCESS_TOP_N: "8"

      # ---------- 看板和数据保留 ----------
      QNAP_DASHBOARD_TITLE: QNAP 统一监控
      PROMETHEUS_RETENTION: 14d

      # ---------- 共享文件夹和磁盘扫描 ----------
      QNAP_DATA_VOLUME_NAME: ""
      QNAP_SHARE_SCAN_INTERVAL: "21600"
      QNAP_DISK_SCAN_INTERVAL: "86400"
      QNAP_DISK_STARTUP_RETRY_SECONDS: "60"
      QNAP_SHARE_STARTUP_RETRY_SECONDS: "30"

      # ---------- Full 模式进程监控 ----------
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
      QNAP_MONITORING_VERSION: "8.18.2-test"
      QNAP_REALTIME_EXPORTER_VERSION: "8.18.2-test"
      QNAP_DASHBOARD_BUILDER_VERSION: "8.18.2-test"
      QNAP_DASHBOARD_SCHEMA_VERSION: "8.18.2-test"

      # ---------- 内部采集地址 ----------
      QNAP_SNMP_METRICS_URL: http://127.0.0.1:9273/metrics
      QNAP_PCIE_METRICS_URL: http://127.0.0.1:9275/metrics

    ports:
      # Lite 实时看板与模式控制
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
5. 修改 NAS IP、SNMP Community 和统一入口初始账户。
6. 点击创建并等待容器启动。
7. 打开 `http://自己的NAS_IP:3300`。

容器启动后只运行 Lite 服务。切换到 Full 后，Grafana 通过容器内部代理加载到同一个 `3300` 页面，不会再出现第二个访问端口。

## 数据保存目录

```text
/share/Container/qnap-monitoring
```

该目录保存 Grafana、Prometheus、看板、统一账户文件和必要缓存。更新或重建容器时，只要不删除该目录，已有历史数据就会保留。

## API

Lite 服务提供：

```text
GET  /api/health
GET  /api/status
GET  /api/metrics/current
POST /api/mode/full
POST /api/mode/lite
GET  /api/account
POST /api/account
```

`/api/health` 用于容器健康检查。其他接口需要 Lite 控制页账号密码。

## 更新 8.18.2-test

```sh
docker pull milesxia/qnap-monitoring:8.18.2-test
```

在 Container Station 更新应用时需要重新创建容器，不能只普通重启旧容器。

## 回退到 8.17-test

将 Compose 中镜像改回：

```yaml
image: milesxia/qnap-monitoring:8.17-test
```

然后重新创建容器。数据目录格式未被主动删除，但回退前仍建议备份：

```text
/share/Container/qnap-monitoring
```

## 8.18.1 测试重点

`8.18.2-test` 首次引入动态启停完整监控栈，需要重点验证：

- 容器启动后是否只进入 Lite
- CPU、内存、网络、存储、温度、风扇和进程是否正确
- Lite 切换 Full 是否能完整启动
- Full 准备完成后，Grafana 是否能在同一个 `3300` 页面内加载
- Prometheus 是否继续读取旧历史数据
- Full 切回 Lite 后 Grafana、Prometheus 和 exporter 是否全部停止
- 多次切换是否稳定
- Lite 与 Full 顶部账户设置是否都可使用
- 修改账户后旧密码是否立即失效，新密码是否可登录
- qnap8528 已由宿主机加载时，Lite 是否出现 QNAP EC 风扇卡片
- Full 指标中是否出现 source=\"qnap8528_hwmon\" 的风扇 RPM
- 不同 QTS / QuTS hero 机型的存储识别是否正确

## 正式发布与 latest

测试镜像验证通过后，维护者在 GitHub Actions 手动构建时填写：

```text
8.18.1
```

工作流会发布：

```text
milesxia/qnap-monitoring:8.18.1
milesxia/qnap-monitoring:latest
```

测试标签 `8.18.2-test` 本身不会更新 `latest`，防止未验证版本直接替换正式镜像。

## 注意事项

- 必须填写部署设备自己的 NAS IP。
- 必须先在 QNAP 控制台开启 SNMP。
- `SNMP_COMMUNITY` 必须与 QNAP 设置完全一致。
- 不建议将统一 `3300` 页面、Prometheus 和采集器诊断端口直接暴露到公网。Grafana 内部端口 `3001` 不应映射到宿主机。
- Lite 期间发生的瞬时问题不会被历史记录捕获。
- Full 模式仍保留 8.17 的采集节流与 HAL 缓存优化。
