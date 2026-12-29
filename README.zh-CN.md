# QNAP Monitoring

给威联通 NAS 用的自托管面板，一个容器搞定三件事：实时硬件监控、网址和容器的首页、Docker 容器管理。

**[English →](README.md)**

> 这是社区项目，与威联通（QNAP Systems, Inc.）没有隶属或背书关系。QNAP、QTS、QuTS hero 是 QNAP Systems, Inc. 的商标。

当前版本：**11.0.0-alpha.11**（预发布版）。镜像 `milesxia/qnap-monitoring:11.0.0-alpha.11`（同时有 `latest`），支持 linux/amd64 和 linux/arm64。

## 功能

- **首页分两边**：一边是系统运行数据，另一边是网址和 Docker 项目，电脑和手机上都是各滑各的。拖动中间的线调整比例；系统数据可以放在左、右、上、下，手机单独选，也可以切换成单屏，一次看一边。系统窗口和容器格子都能拖动、改大小、隐藏。
- **一个容器一个格子，自动归类**：
  - 有网页端口的容器自动出现，配好名称、图标和内网地址，按用途分组（影音、下载、网络、家居等）；认不出的放进它的 Compose 项目分组。本机和 SSH、Agent 节点都支持。
  - 格子可以移动、改大小、隐藏，改过的不会再被动。
  - 格子上有运行状态、CPU 和内存；右键（手机长按）可以启动、停止、重启、看日志。已停止的容器也看得到。
- **45 种服务面板，每种一个开关**：谁在看什么、最近入库的海报、下载进度、订阅、相册、家居、广告过滤、反向代理、AI 等（Emby、Jellyfin、Plex、MoviePilot、*arr 系列、Navidrome、qBittorrent、Transmission、Immich、Home Assistant 等）。
- **六款设计语言**，每款都有浅色、深色和手机版：
  - 清玻（会动的风景，也可以换成自己的壁纸）、彩块、大字、点阵、栅格、按键。
  - 框、曲线和背景都有动态，只有正在工作的服务会动。动效可以调柔和或关闭，系统开了“减少动态效果”或标签页在后台时自动停止。
- **监控**：CPU、内存、温度、风扇、硬盘、存储与共享文件夹、网络（含链路聚合）、显卡和其他 PCIe 设备、占用最高的进程；看实时，或最近 1 小时到 30 天，可以导出 CSV。是否保存历史是一个开关。
- **容器**：
  - 容器、镜像、网络、数据卷：启动、停止、重启、更新、编辑、删除；非 Compose 容器可以一键生成 Compose 文件并接管。
  - Compose 项目：编辑 YAML 和 .env、保存并重建、拉取最新镜像、新建项目。
  - 定时重启。
- **节点**：通过 SSH 或小型 Agent 连接的远程主机，带网页终端、文件浏览和图表。
- **设置都在一处**：外观、首页、历史、镜像更新、代理与镜像源、挂载检查、集成、连接测试（带错误码）、自检（报告可以一键复制）、通知（Telegram 可开按钮和命令、企业微信、钉钉、飞书、邮件）、用户与角色、防篡改审计日志、加密备份、运行日志。
- **挂墙展示**：全屏、防息屏、按分组轮播；平板和电视可以用展示链接。
- **导入**：
  - 支持 Sun-Panel、Docker-Panel、Homepage、Dashy、Homarr（旧版 JSON）、Heimdall、Flame。
  - 默认只导入名称、地址、描述和图标；Docker-Panel 备份里的集成账号和密钥只有勾选后才导入，并加密保存。
- **中英双语界面**；通过 HTTPS 打开时可以“安装”成 App（PWA）。

## 在威联通 NAS 上安装

1. **在 QTS 里开启 SNMP**：控制台 → 网络和文件服务 → SNMP，勾选启用 SNMP 服务，选 SNMP V1/V2，设置一个 Community。
2. **创建应用程序**：
   - 在 Container Station 里选“创建 → 创建应用程序”，名称填 `qnap-monitoring`，粘贴 [`docker-compose.yml`](docker-compose.yml) 的内容。
   - 只需要改两项：`NAS_IP`（这台 NAS 的局域网 IP）和 `SNMP_COMMUNITY`（第 1 步设置的 Community）。
3. **登录**：
   - 打开 `http://NAS的IP:3300`，用户名是 `qnap`。
   - 首次启动会随机生成密码，在 Container Station 里查看这个容器的日志就能找到，也可以打开 `/share/Container/qnap-monitoring` 里的 `initial-admin-password.txt`。
   - 首次登录后必须修改密码，修改后这个文件会自动删除。

面板的所有数据都在 `/share/Container/qnap-monitoring`。建议定期在“设置 → 用户与安全 → 审计与备份”下载一份加密备份。

## 从外网访问

请用威联通自带的反向代理加 HTTPS 发布面板，不要直接把 3300 端口映射到外网。反向代理在 QTS 的“控制台 → 网络访问 → 反向代理”，证书可以用 myQNAPcloud 的，也可以用自己的。

通过 HTTPS 访问有这些好处：
- 可以把面板安装成 App。
- 墙上屏幕可以保持常亮。
- 登录 Cookie 会自动加上 secure 标记。

面板默认信任容器自身网关上的反向代理转发头。如果反向代理在别的地方，请设置 `QNAP_TRUSTED_PROXIES`。

登录失败会被限流，每个账号都必须先改掉初始密码。墙上屏幕用的展示链接只能在局域网里使用。

## 角色

| 角色 | 能做什么 |
|---|---|
| 查看者 | 看首页和监控 |
| 运维 | 另外还能启动、停止、重启和更新容器，管理 Compose 项目和远程主机 |
| 管理员 | 全部功能，包括用户、设置、网页终端、备份和导入 |

格子可以只给指定的人看，比如让孩子只看到影音类服务。

## 安全说明

- **`privileged: true` 和 Docker socket 等同于 NAS 的 root 权限。**
  - 只要能以运维或管理员身份控制面板，就能控制所有容器，请只把这两种角色给信任的人。
  - 不需要容器管理的话，删掉 `docker.sock` 那一行，并把 `QNAP_DOCKER_ENABLED` 设为 `"false"`。
- 网页终端只有管理员能用：打开前要再输一次密码，空闲 15 分钟后自动断开。
- 集成服务、通知渠道、远程主机的密码、密钥和令牌都加密保存，密钥在数据目录里。请保管好数据目录和备份文件。
- 面板从不修改 QTS 的任何设置，SSH 和 SNMP 检测都只读取信息。
- 管理员填写的局域网地址（集成、通知、代理）会从 NAS 本机的网络连接，因为 QTS 会隔开不同的 Docker 网络。只在 NAS 本机回环地址上监听的服务，面板仍然访问不到。把 `QNAP_HOST_NETWORK` 设为 `"false"`，就只从面板自己的 Docker 网络连接。
- 新版本提示只读取 Docker Hub 上这个镜像的公开版本列表，不发送任何关于你的设备的信息。把 `QNAP_UPDATE_CHECK` 设为 `"false"` 即可关闭。

## 常用设置

都在 `docker-compose.yml` 里：

| 变量 | 默认值 | 含义 |
|---|---|---|
| `NAS_IP` | — | 这台 NAS 的局域网 IP |
| `SNMP_COMMUNITY` | `public` | QTS 里设置的 SNMP V1/V2 Community |
| `QNAP_ADMIN_USER` / `QNAP_ADMIN_PASSWORD` | `qnap` / 随机 | 第一个管理员，只在首次创建数据库时生效 |
| `QNAP_HISTORY_RETENTION_DAYS` / `QNAP_RAW_RETENTION_HOURS` | `30` / `24` | 历史保留时长 |
| `QNAP_DOCKER_ENABLED` / `QNAP_DOCKER_MUTATIONS_ENABLED` | `true` / `true` | 容器管理，以及启动、停止等容器操作 |
| `QNAP_REMOTE_MUTATIONS_ENABLED` | `true` | 远程主机上的容器操作（每台主机还需单独允许） |
| `QNAP_COMPOSE_ROOTS` / `QNAP_COMPOSE_WRITABLE_ROOTS` | `/share/Container` 和 Container Station 应用目录 / 同前者 | 在哪里查找 Compose 项目 / 允许在哪里保存修改（还需要按原路径可写挂载） |
| `QNAP_TRUSTED_PROXIES` | 自动 | 信任哪些反向代理的转发头；`none` 表示都不信任 |
| `QNAP_ALLOWED_ORIGINS` | 空 | 额外允许的访问地址，例如 `https://nas.example.com`；一般不用填，操作时提示“请求来源不被允许”再填 |
| `QNAP_UPDATE_CHECK` | `true` | 后台的新版本提示 |
| `QNAP_HOST_NETWORK` | `true` | 从 NAS 本机的网络连接服务，这样能访问其他 Docker 网络里的容器 |

更多设置见 [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md)。

## 升级

在 Container Station 里改镜像版本号，然后重新创建容器即可。数据目录会保留，并自动迁移到新版本。升级前请先下载一份加密备份。

从 V10 升级时，还需要把 [`docker-compose.yml`](docker-compose.yml) 里新增的两部分加到你的应用程序里：Docker socket 挂载，以及新的环境变量。

从 11.0.0-alpha.3 到 alpha.6 升级只需改镜像版本；远程节点想看 CPU 使用率和容器 CPU/内存，把 Agent 更新到 1.1.0。alpha.6 起采集端口 9273–9278 只在容器内部监听，如果用 host 网络从外部读取，设 `QNAP_EXPORTER_BIND=0.0.0.0`。反向代理禁止嵌入时，后台“首页设置”会说明原因，并可在首页打开同一个设置。

从 11.0.0-alpha.1 或 alpha.2 升级时，要在面板里编辑 Compose 项目，还需要加上 `docker-compose.yml` 里的两行 Compose 目录挂载（`/share/Container` 和 Container Station 的应用目录，按原路径挂载），并更新 `QNAP_COMPOSE_ROOTS`。版本变化见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

```sh
python3 -m pip install -r requirements.txt pytest httpx
python3 -m pytest -q                                   # 后端
cd frontend && npm ci && npm test && npm run build     # 前端
```

界面文字用中文编写，英文界面来自翻译目录。改动文字后需要做三步：
1. 运行 `python3 scripts/i18n_extract.py`。
2. 用 `--list --missing` 列出还没有英文的条目。
3. 用 `scripts/i18n_add.py` 补上英文。

只要还有没翻译的文字，测试就会失败。

## 许可证

[MIT](LICENSE)
