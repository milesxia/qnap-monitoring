# QNAP Monitoring

给威联通 NAS 用的自托管看板，一个容器搞定三件事：实时硬件监控、按人定制的服务桌面、Docker 容器管理。

**[English →](README.md)**

> 这是社区项目，与威联通（QNAP Systems, Inc.）没有隶属或背书关系。QNAP、QTS、QuTS hero 是 QNAP Systems, Inc. 的商标。

当前版本：**11.0.0-alpha.6**（预发布版）。镜像 `milesxia/qnap-monitoring:11.0.0-alpha.6`（同时有 `latest`），支持 linux/amd64 和 linux/arm64。

## 功能

- **首页一屏看全**：实时监控和服务卡片左右或上下排列，两边各自滚动；比例可选 4:6、5:5、6:4，可以交换两边；手机和竖屏平板上下排列。右上角齿轮打开抽屉式“首页设置”，改动实时生效；后台也有同一个面板。
- **自动容器卡片**：有网页端口的容器自动生成卡片并填好内网地址，本机和 SSH、Agent 节点都支持；删掉的卡片不会再生成，容器没了会标出来。卡片上有容器状态点和 CPU、内存；右键卡片可以打开或复制内外网地址。
- **时间、搜索和分组栏**：卡片上方的时间、日期、搜索栏，下方的分组栏；文字图标、卡片圆角、图标形状、手机单独壁纸、深浅切换，点卡片可以选新标签页、当前页面、小窗口或内置浏览。
- **系统看板**：
  - 覆盖 CPU、内存、温度、风扇、硬盘与存储池和共享文件夹、网络（含链路聚合）、PCIe 设备和 NVIDIA GPU。
  - Lite 模式只看实时数据；Full 模式同时记录历史，供“历史分析”使用。
  - 12 套视觉风格加 10 套布局模板。
- **服务桌面**：
  - 把常用服务做成磁贴，每个人、每类设备（电脑和手机分开）有自己的布局。
  - 卡片上显示 70 多种集成服务的实时数据，例如下载工具、媒体服务器、*arr 系列、Home Assistant、CloudDrive2、OpenList、哪吒监控、群晖 DSM。
  - 10 套布局可选。
  - 展示模式给墙上平板或电视用：全屏、防息屏、按分组轮播。
- **管理后台**：
  - 容器、镜像、网络、数据卷：启动、停止、重启、更新、编辑、删除；非 Compose 容器可以一键生成 Compose 文件并接管。
  - Compose 项目：编辑 YAML 和 .env、保存并重建、拉取最新镜像、新建项目；挂载检查告诉你缺哪一行挂载。
  - 代理与镜像源（仅原生 / 失败兜底 / 强制使用）、受保护容器（只有管理员能看到）、运行日志。
  - 通过 SSH 或小型 Agent 连接的远程主机，带网页终端、文件浏览，以及 CPU、内存、硬盘、网络图表；节点监控卡片可以放到首页。
  - 定时重启和镜像更新。
  - 通知渠道：Telegram（可开按钮和命令）、企业微信（群机器人，或带命令的自建应用）、钉钉、飞书、邮件。
  - 用户与角色。
  - 安全中心：防篡改的审计日志和加密备份。
- **导入**：
  - 支持 Sun-Panel、Docker-Panel、Homepage、Dashy、Homarr（旧版 JSON）、Heimdall、Flame。
  - 默认只导入名称、地址、描述和图标；Docker-Panel 备份里的集成账号和密钥只有勾选后才导入，并加密保存。
- **主题与动态壁纸**、中英双语界面；通过 HTTPS 打开时可以“安装”成 App（PWA）。

## 在威联通 NAS 上安装

1. **在 QTS 里开启 SNMP**：控制台 → 网络和文件服务 → SNMP，勾选启用 SNMP 服务，选 SNMP V1/V2，设置一个 Community。
2. **创建应用程序**：
   - 在 Container Station 里选“创建 → 创建应用程序”，名称填 `qnap-monitoring`，粘贴 [`docker-compose.yml`](docker-compose.yml) 的内容。
   - 只需要改两项：`NAS_IP`（这台 NAS 的局域网 IP）和 `SNMP_COMMUNITY`（第 1 步设置的 Community）。
3. **登录**：
   - 打开 `http://NAS的IP:3300`，用户名是 `qnap`。
   - 首次启动会随机生成密码，在 Container Station 里查看这个容器的日志就能找到，也可以打开 `/share/Container/qnap-monitoring` 里的 `initial-admin-password.txt`。
   - 首次登录后必须修改密码，修改后这个文件会自动删除。

面板的所有数据都在 `/share/Container/qnap-monitoring`。建议定期在“管理后台 → 安全中心”下载一份加密备份。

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
| 查看者 | 使用看板和服务桌面 |
| 运维 | 另外还能启动、停止、重启和更新容器，管理 Compose 项目和远程主机 |
| 管理员 | 全部功能，包括用户、设置、网页终端、备份和导入 |

服务桌面的卡片可以只给指定的人看，比如让孩子只看到影音类服务。

## 安全说明

- **`privileged: true` 和 Docker socket 等同于 NAS 的 root 权限。**
  - 只要能以运维或管理员身份控制面板，就能控制所有容器，请只把这两种角色给信任的人。
  - 不需要容器管理的话，删掉 `docker.sock` 那一行，并把 `QNAP_DOCKER_ENABLED` 设为 `"false"`。
- 网页终端只有管理员能用：打开前要再输一次密码，空闲 15 分钟后自动断开。
- 集成服务、通知渠道、远程主机的密码、密钥和令牌都加密保存，密钥在数据目录里。请保管好数据目录和备份文件。
- 面板从不修改 QTS 的任何设置，SSH 和 SNMP 检测都只读取信息。
- 新版本提示只读取 Docker Hub 上这个镜像的公开版本列表，不发送任何关于你的设备的信息。把 `QNAP_UPDATE_CHECK` 设为 `"false"` 即可关闭。

## 常用设置

都在 `docker-compose.yml` 里：

| 变量 | 默认值 | 含义 |
|---|---|---|
| `NAS_IP` | — | 这台 NAS 的局域网 IP |
| `SNMP_COMMUNITY` | `public` | QTS 里设置的 SNMP V1/V2 Community |
| `QNAP_ADMIN_USER` / `QNAP_ADMIN_PASSWORD` | `qnap` / 随机 | 第一个管理员，只在首次创建数据库时生效 |
| `QNAP_DEFAULT_MODE` | `lite` | `lite`（只看实时）或 `full`（同时记录历史） |
| `QNAP_HISTORY_RETENTION_DAYS` / `QNAP_RAW_RETENTION_HOURS` | `30` / `24` | 历史保留时长 |
| `QNAP_DOCKER_ENABLED` / `QNAP_DOCKER_MUTATIONS_ENABLED` | `true` / `true` | 容器管理，以及启动、停止等容器操作 |
| `QNAP_REMOTE_MUTATIONS_ENABLED` | `true` | 远程主机上的容器操作（每台主机还需单独允许） |
| `QNAP_COMPOSE_ROOTS` / `QNAP_COMPOSE_WRITABLE_ROOTS` | `/share/Container` 和 Container Station 应用目录 / 同前者 | 在哪里查找 Compose 项目 / 允许在哪里保存修改（还需要按原路径可写挂载） |
| `QNAP_TRUSTED_PROXIES` | 自动 | 信任哪些反向代理的转发头；`none` 表示都不信任 |
| `QNAP_ALLOWED_ORIGINS` | 空 | 额外允许的访问地址，例如 `https://nas.example.com`；一般不用填，操作时提示“请求来源不被允许”再填 |
| `QNAP_UPDATE_CHECK` | `true` | 后台的新版本提示 |

更多设置见 [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md)。

## 升级

在 Container Station 里改镜像版本号，然后重新创建容器即可。数据目录会保留，并自动迁移到新版本。升级前请先下载一份加密备份。

从 V10 升级时，还需要把 [`docker-compose.yml`](docker-compose.yml) 里新增的两部分加到你的应用程序里：Docker socket 挂载，以及新的环境变量。

从 11.0.0-alpha.3、alpha.4 或 alpha.5 升级只需改镜像版本；远程节点想看 CPU 使用率和容器 CPU/内存，把 Agent 更新到 1.1.0。alpha.6 起采集端口 9273–9278 只在容器内部监听，如果用 host 网络从外部读取，设 `QNAP_EXPORTER_BIND=0.0.0.0`。反向代理禁止嵌入时，后台“首页设置”会说明原因，并可在首页打开同一个设置。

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
