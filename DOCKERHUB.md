# QNAP Monitoring 11

给威联通 NAS 用的自托管看板，一个容器搞定三件事：**实时硬件监控**、**按人定制的服务桌面**、**Docker 容器管理**。

> 社区项目，与威联通（QNAP Systems, Inc.）没有隶属或背书关系。QNAP、QTS、QuTS hero 是 QNAP Systems, Inc. 的商标。

| 标签 | 说明 |
|---|---|
| `11.0.0-alpha.2`、`latest` | V11 第二个预发布版，linux/amd64 + linux/arm64 |
| `11.0.0-alpha.1` | V11 第一个预发布版（2026-12-14） |
| `10.0.0-alpha.1` | V10，仍可拉取 |
| `9.0.0-alpha.*` | V9 历史版本 |

源码、英文说明和完整版本记录：<https://github.com/milesxia/qnap-monitoring>

## 11.0.0-alpha.2 新内容

- **首页一屏看全**：左边是实时监控（CPU、内存、温度、风扇、存储、网络），右边是服务卡片（Docker 容器、常用链接），两边各自滚动。左右比例在“设置 → 首页左右比例”里选 4:6、5:5 或 6:4；手机和竖屏平板上下排列；墙面展示模式同样分屏，轮播只切换右边的卡片分组。
- **通过 HTTPS 域名访问时可以正常操作**：修复经过威联通反向代理访问时，扫描容器等操作报 “The request origin is not allowed” 的问题。
- 容器日志第一行显示正在运行的版本；减少日志里的无关警告。

## V11 主要功能

- **管理后台**：容器、镜像、网络、数据卷、Compose 项目；远程主机（SSH 或 Agent，带网页终端和文件浏览）；导航、集成、自动化、通知、安全中心、用户与系统，每个模块一个页面。
- **服务桌面**：常用服务做成磁贴，每人、每类设备（电脑和手机分开）各有一份布局；卡片显示 70 种集成服务的实时数据；展示模式给墙上平板或电视用：全屏、防息屏、按分组轮播。
- **20 套布局模板**：看板 D01–D10、服务桌面 S01–S10。
- **主题与动态壁纸**：看板和后台分开设置；可上传图片或视频，或用内置的流动渐变、粒子、星空。
- **通知**：Telegram、企业微信、钉钉、飞书、邮件。
- **导入**：Sun-Panel、Docker-Panel、Homepage、Dashy、Homarr（旧版 JSON）、Heimdall、Flame；只导入名称、地址、描述和图标，不导入任何密码或 API 密钥。
- **中英双语界面**，按钮和标签在各种屏幕宽度下自适应。
- **可安装成 App（PWA）**：通过 HTTPS 打开时可用。
- **外网访问的安全加固**：首次启动随机生成管理员密码并强制修改、登录限流、打开网页终端和下载备份前再次输入密码、防篡改审计日志、加密备份。
- **新版本提示**：管理员在后台概览页能看到 Docker Hub 上是否有新版本（不会自动更新）。
- **默认开启容器管理**，只有运维和管理员能操作。

## 安装

1. **在 QTS 里开启 SNMP**：控制台 → 网络和文件服务 → SNMP，勾选启用 SNMP 服务，选 SNMP V1/V2，设置一个 Community。
2. **创建应用程序**：Container Station → 创建 → 创建应用程序，名称填 `qnap-monitoring`，粘贴下面的内容。只需要改 `NAS_IP` 和 `SNMP_COMMUNITY`。
3. **登录**：打开 `http://NAS的IP:3300`，用户名 `qnap`。首次启动随机生成的密码在 Container Station 里这个容器的日志中，也可以打开 `/share/Container/qnap-monitoring/initial-admin-password.txt`。首次登录后必须修改密码，修改后这个文件会自动删除。

```yaml
services:
  qnap-monitoring:
    image: milesxia/qnap-monitoring:11.0.0-alpha.2
    container_name: qnap-monitoring
    restart: unless-stopped
    # 读取硬盘、风扇、温度、PCIe 等硬件信息需要 privileged
    privileged: true

    ports:
      - "3300:3000"

    volumes:
      # 面板数据：账号、设置、导航、历史、壁纸
      - /share/Container/qnap-monitoring:/data
      # 只读读取宿主机信息
      - /share:/share:ro
      - /proc:/host-proc:ro
      - /sys:/host-sys:ro
      - /etc/config:/host-etc-config:ro
      # 容器管理。能访问 docker.sock 就等同于拥有 NAS 的 root 权限
      - /var/run/docker.sock:/var/run/docker.sock
      # Compose 项目（可编辑、重建，必须按原路径挂载）：自己的项目和 Container Station 的应用
      - /share/Container:/share/Container
      - /share/CACHEDEV1_DATA/.qpkg/container-station/data/application:/share/CACHEDEV1_DATA/.qpkg/container-station/data/application

    environment:
      TZ: Asia/Shanghai
      # 必改：这台 NAS 的局域网 IP，只填 IP
      NAS_IP: 192.168.1.100
      # 必改：与 QTS 的 SNMP Community 完全一致
      SNMP_COMMUNITY: public
      QNAP_HOSTNAME: QNAP-NAS

      # 不填密码时首次启动随机生成
      QNAP_ADMIN_USER: qnap

      # lite：只看实时；full：同时记录历史
      QNAP_DEFAULT_MODE: lite
      QNAP_HISTORY_RETENTION_DAYS: "30"
      QNAP_RAW_RETENTION_HOURS: "24"
      QNAP_SESSION_HOURS: "12"

      # 容器管理：运维和管理员可以启动、停止、重启和更新容器
      QNAP_DOCKER_ENABLED: "true"
      QNAP_DOCKER_MUTATIONS_ENABLED: "true"
      QNAP_REMOTE_MUTATIONS_ENABLED: "true"

      # Compose 项目所在目录（与上面两行挂载一致）
      QNAP_COMPOSE_ROOTS: /share/Container:/share/CACHEDEV1_DATA/.qpkg/container-station/data/application

      # 后台新版本提示；设为 "false" 关闭
      QNAP_UPDATE_CHECK: "true"

    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

带完整中英双语注释的版本（包括如何允许在面板里保存 Compose 修改）见 GitHub 仓库里的 [`docker-compose.yml`](https://github.com/milesxia/qnap-monitoring/blob/main/docker-compose.yml)。

## 从 11.0.0-alpha.1 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.2`，重新创建容器即可，其他不用改。

## 从 V10 升级

1. 先在旧版里备份 `/share/Container/qnap-monitoring` 文件夹。
2. 在 Container Station 里编辑应用程序：
   - 镜像改为 `milesxia/qnap-monitoring:11.0.0-alpha.2`；
   - `volumes` 里加上 `- /var/run/docker.sock:/var/run/docker.sock`；
   - `environment` 里加上 `QNAP_DOCKER_ENABLED`、`QNAP_DOCKER_MUTATIONS_ENABLED`、`QNAP_REMOTE_MUTATIONS_ENABLED`、`QNAP_COMPOSE_ROOTS`、`QNAP_UPDATE_CHECK` 五项（值见上面）。
3. 重新创建容器。数据目录会保留并自动迁移，原有账号和密码不变。

V10 里其余的环境变量可以原样保留。

## 从外网访问

请用威联通自带的反向代理加 HTTPS 发布面板（控制台 → 网络访问 → 反向代理），不要直接把 3300 端口映射到外网。通过 HTTPS 访问时可以把面板安装成 App，墙上屏幕可以保持常亮，登录 Cookie 也会自动加上 secure 标记。

面板默认信任容器自身网关上的反向代理转发头；如果反向代理在别的地方，请设置 `QNAP_TRUSTED_PROXIES`。如果操作时提示“请求来源不被允许”，在 `environment` 里加上 `QNAP_ALLOWED_ORIGINS: https://你的域名`。墙上屏幕用的展示链接只能在局域网里使用。

## 角色

| 角色 | 能做什么 |
|---|---|
| 查看者 | 使用看板和服务桌面 |
| 运维 | 另外还能启动、停止、重启和更新容器，管理 Compose 项目和远程主机 |
| 管理员 | 全部功能，包括用户、设置、网页终端、备份和导入 |

服务桌面的卡片可以只给指定的人看。

## 安全说明

- **`privileged: true` 和 Docker socket 等同于 NAS 的 root 权限。** 能以运维或管理员身份控制面板，就能控制所有容器，请只把这两种角色给信任的人。不需要容器管理的话，删掉 `docker.sock` 那一行，并把 `QNAP_DOCKER_ENABLED` 设为 `"false"`。
- 网页终端只有管理员能用，打开前要再输一次密码，空闲 15 分钟后自动断开。
- 集成服务、通知渠道、远程主机的密码和令牌都加密保存，密钥在数据目录里。请保管好数据目录和备份文件。
- 面板不修改 QTS 的任何设置，SSH 和 SNMP 检测都只读取信息。
- 新版本提示只读取这个镜像在 Docker Hub 上的公开版本列表，不发送任何关于你设备的信息。

## 数据目录

所有数据都在 `/share/Container/qnap-monitoring`：

| 文件 | 内容 |
|---|---|
| `app.db` | 账号、设置、导航、服务桌面布局 |
| `metrics.db` | Full 模式的历史数据 |
| `integrations.db` | 集成服务配置 |
| `security-center.db` | 审计日志、导入记录 |
| `remote-nodes/` | 远程主机的连接信息（加密保存） |
| `*.key` | 加密密钥，和数据库一起备份 |
| `initial-admin-password.txt` | 首次启动的随机密码，修改密码后自动删除 |

建议定期在“管理后台 → 安全中心”下载一份加密备份。从 V8 升级而来的 `grafana/`、`prometheus/` 目录不再使用，也不会被自动删除。

## English

Self-hosted dashboard for QNAP NAS: live hardware monitoring, a personal service desktop and Docker management in one container (linux/amd64 and linux/arm64). Deploy the Compose file above in Container Station, change `NAS_IP` and `SNMP_COMMUNITY`, then open `http://<NAS IP>:3300` and sign in as `qnap` with the random password from the container log. English documentation: <https://github.com/milesxia/qnap-monitoring>. Community project, not affiliated with or endorsed by QNAP. Licensed under MIT.
