# QNAP Monitoring 11

给威联通 NAS 用的自托管面板，一个容器搞定三件事：**实时硬件监控**、**网址和容器的首页**、**Docker 容器管理**。

> 社区项目，与威联通（QNAP Systems, Inc.）没有隶属或背书关系。QNAP、QTS、QuTS hero 是 QNAP Systems, Inc. 的商标。

| 标签 | 说明 |
|---|---|
| `11.0.0-alpha.11` | V11 第十一个预发布版，linux/amd64 + linux/arm64 |
| `11.0.0-alpha.10` | V11 第十个预发布版 |
| `11.0.0-alpha.9` | V11 第九个预发布版 |
| `11.0.0-alpha.8` | V11 第八个预发布版 |
| `11.0.0-alpha.7` | V11 第七个预发布版 |
| `11.0.0-alpha.6` | V11 第六个预发布版 |
| `11.0.0-alpha.5` | V11 第五个预发布版 |
| `11.0.0-alpha.4` | V11 第四个预发布版 |
| `11.0.0-alpha.3` | V11 第三个预发布版 |
| `11.0.0-alpha.2` | V11 第二个预发布版 |
| `11.0.0-alpha.1` | V11 第一个预发布版（2026-12-14） |
| `10.0.0-alpha.1` | V10，仍可拉取 |
| `9.0.0-alpha.*` | V9 历史版本 |

源码、英文说明和完整版本记录：<https://github.com/milesxia/qnap-monitoring>

## 11.0.0-alpha.11 新内容

- **修复集成连不上（TIMEOUT）**：面板在自己单独的 Docker 网络里，QTS 会拦住它访问别的容器，所以地址和密钥都对也会超时。现在改为从 NAS 本机的网络连接，部署文件不用改。集成、海报、Lucky、通知推送和代理都适用。
- **手机单屏**：首页上有“单屏”按钮，一次只看一边，占满整个屏幕。点标签或左右滑，在系统和容器之间切换；标签上带着 CPU、温度和容器数量。点“分屏”随时切回来。
- **自检**多了一行“连接其他容器”，写明面板能不能从 NAS 本机出去。

## 11.0.0-alpha.10 内容

- **测试连接**：每个服务都有“测试连接”按钮，逐步显示地址、端口、服务应答、密钥哪一步没通过，给出错误码（例如 `CONN_REFUSED`、`TIMEOUT`、`HTTP_401`）和处理办法。地址不对时，会自动找同一个容器能连上的地址，点一下就能改用。
- **Emby 更容易连上**：先用官方文档的地址；媒体库很大、统计很慢时不再整个判为连不上。地址可以从浏览器整段粘贴。
- **系统一侧不再留空**：每个窗口按内容高度紧密排列。点“编辑”可以拖动排序，选窄、标准或整宽，隐藏不看的窗口和数据。电脑和手机分开保存。
- **系统和容器的位置自己选**：编辑时、分隔线上的对调按钮，或“设置 → 首页”，都可以把容器放到左边。手机单独选谁在上面。

## 11.0.0-alpha.9 内容

- **首页直接操作容器**：右键（手机长按）容器，可以启动、停止、重启、看日志、看详情。停止和重启会先问一次，只有运维和管理员能操作。
- **看得到已停止的容器**：之前已停止的容器和 host 网络的容器不会出现在首页，已修复。没有网页的已停止容器列在首页最后，也能直接启动。
- **45 种服务面板，每种一个开关**：在“设置 → 集成”里打开，需要密钥或账号的旁边就能填，并写明在哪里找；连上了才保存。Emby、Jellyfin、Plex 看谁在播放和最近入库，MoviePilot 看订阅和入库，下载器看进度，还有音乐、相册、网盘、家居、广告过滤、反向代理、监控、AI 等。
- **CPU 和内存按 QTS 的算法算**：开了 SNMP 会自动核对；没开的话，在“监控 → 和 QTS 核对”里点一下和 QTS 一样的数字。
- **监控窗口补回来了**：温度逐项写明是 CPU、系统、显卡还是哪块硬盘；风扇一个一个列出；存储按卷显示实际用量；每张扩展卡一个窗口。没开 SNMP 时会尝试用 QTS 自带的工具读温度和风扇。
- **显卡**：NVIDIA 和 AMD 显示占用、显存、温度和功耗，其他品牌至少显示型号和驱动；没自动认出的卡可以手动勾选。
- **自检**：在“设置 → 系统”，逐项列出读到了什么、缺什么、怎么补，报告可以一键复制，里面没有地址、名称和密钥。

## 11.0.0-alpha.8 内容

界面整个重做。

- **容器一个一格，自动归类**：有网页端口的容器各占一格，配好名称和图标，按影音、网盘与相册、家居、下载、网络、AI、工具、监控、数据库分组；认不出的放进它的 Compose 项目分组。之前自动生成、你没改过的卡片会重新归类一次。
- **首页分两边**：一边系统运行数据，一边网址和 Docker 项目，各滑各的，电脑和手机都一样。拖动中间的线调比例；系统数据可以放左、右、上、下。
- **六款设计语言**：清玻、彩块、大字、点阵、栅格、按键，每款都有浅色、深色和手机版。框、曲线、背景都有动态，只有正在工作的服务会动。原来的皮肤和模板已去掉。
- **入口合并**：顶部只有首页、监控、容器、节点、设置。原来的管理后台并进了设置，头像菜单里只放个人的东西。旧网址会自动跳转。
- **不再分 Lite 和 Full**：换成“保存历史数据”开关，默认打开，保留 30 天。
- **监控页**：实时、1 小时、6 小时、24 小时、7 天、30 天放在一页，可以导出 CSV。
- 新增动效（关闭、柔和、标准）、格子大小、四幅会动的风景壁纸。

## 11.0.0-alpha.7 内容

第二轮迭代：先重新评估 alpha.6，再修改。

- **提示都是中文了**：Docker、Compose、节点、集成、导入、备份等地方的 707 句英文提示和错误信息改成中文；英文界面仍显示英文。
- **采集器互不影响**：一个采集器出问题（比如团体名里有双引号、端口被占）不再让其他五个一起停；团体名、主机名带引号也能用。
- **更稳**：定时清理改成分批进行，不会长时间占住数据库。
- **镜像**：再去掉 Python 里用不到的 ensurepip 和 pydoc_data。

## 11.0.0-alpha.6 内容

这一版按对 alpha.5 的完整评估修改，方向是修缺陷、好用、变小、稳定。

- **镜像变小**：镜像里不再有 Telegraf（已发布镜像里它占 83.7 / 146.8 MB）。原来的配置文件改由面板自己的 Python 采集进程执行，指标名、标签和历史数据都不变。另外去掉了没用到的 bash、curl、pciutils、procps、util-linux 和 pip。
- **更省**：六个采集端口合在一个进程里（实测 28.6 MB），并且只在容器内部监听（需要从外面读可设 `QNAP_EXPORTER_BIND=0.0.0.0`）。
- **更稳**：后台任务遇到一次数据库错误不再永久停止；采集程序反复启动失败时一直重试；审计、通知发送记录、执行记录等按时清理，数据库不会一直变大（安全审计保留 365 天，清理后仍能校验）。
- **更清楚**：Docker 没开时后台只解释一次；首页采集器出错时用中文说明原因；通知发送出错会显示在通知页。
- **手机**：后台所有按钮至少 40 像素高。

## 11.0.0-alpha.5 内容

- **卡片看得到容器状态**：状态点（运行中、不健康、已暂停、已停止、容器已不在）和 CPU、内存，本机和 SSH、Agent 节点都支持；只在有人打开首页时采样。
- **卡片更好用**：文字图标；右键（手机长按）卡片可以打开或复制内网/外网地址、从自己的桌面隐藏；管理员右键空白处直接添加卡片。
- **首页顶部和底部**：时间、日期、搜索栏（先找卡片，回车用选好的搜索引擎搜网页，引擎可以增删）；底部分组栏，点一下跳到对应分组。
- **外观**：网址壁纸、手机单独壁纸、卡片圆角、图标形状；点卡片的打开方式（新标签页、当前页面、小窗口、内置浏览）；右上角深浅切换。Docker-Panel 的这些外观设置也能一键应用。
- **节点**：节点页“监控”页签有 CPU、内存和硬盘、网络图（1/6/24 小时）；可以把节点监控卡片加到首页；Agent 密钥用满 90/180/365 天前提醒轮换。远程 CPU 使用率和容器 CPU/内存需要 Agent 1.1.0。
- **Telegram 按钮和命令**：发“状态”“容器”“日志 名称”，启动/停止/重启要单独允许并逐次确认；不需要公网回调地址。新增“企业微信应用”渠道，可以通过加密回调发同样的命令。
- **新集成**：CloudDrive2、NextEmby、NovaEmby、哪吒监控、OpenList、群晖 DSM；qBittorrent 和 Transmission 的下载任务可以暂停、继续、校验、删除（删除只限管理员）。
- **更小更省**：首页脚本 1.28 MB → 242 KB（图表按需加载）；三个采集器合成一个进程，内存少约 37 MB。
- **修复**：Agent 上下线通知没有发出去；Agent 任务记录不清理导致数据库变大；qBittorrent 4.x 暂停/继续失败；通知发送程序要等有人打开通知页才启动；等等。

## 11.0.0-alpha.4 内容

- **Docker-Panel 备份能导入了**：2.x 的第 4 版备份格式（包括 2.3.5）都能导入；地址里带的密钥会被去掉、链接保留；读不出的图标跳过；再次导入会更新已有卡片，不会重复。
- **可选导入账号和密钥**：导入窗口里勾选后，Docker-Panel 的集成（威联通、Emby、Transmission、MoviePilot 等）变成集成实例并加密保存，对应卡片自动关联；Lucky 地址和令牌填进自动地址设置。预览、回执和审计日志里都不会出现密钥。
- **自动容器卡片**：和 Docker-Panel 一样，有网页端口的容器启动后几分钟内自动出现在“容器”分组，内网地址自动填好；SSH 和 Agent 节点上的容器各自一个分组。删掉的卡片不会再生成，容器没了会标出来，重建的容器沿用原卡片。
- **首页布局**：左右或上下，4:6 / 5:5 / 6:4，可以交换两边；手机始终上下排列。每个账号各自保存。
- **统一的“首页设置”**：首页右上角齿轮打开抽屉式设置，改动在后面的首页上实时生效；后台“首页内容 → 首页设置”是同一个面板。外观、系统看板、导航（自动卡片、自动地址与 Lucky、隐藏容器）、账号、设备、系统信息都在这里；首页标题和标语也在这里设置。Docker-Panel 的外观（标题、标语、壁纸、卡片透明度）可以一键应用。
- **修复**：展示屏和只读用户能在服务桌面看到受保护容器卡片的问题。

## 11.0.0-alpha.3 内容

- **后台按 Docker-Panel 的结构整理**：容器管理（容器、Compose、定时重启、镜像、网络与数据卷）、节点、首页内容、配置管理（挂载检查、代理与镜像源、Docker 设置、安全中心）、消息通知、账户与系统、运行日志。
- **容器卡片**：启动、停止、重启、更新、编辑、删除。不是用 Compose 创建的容器，点“编辑”会生成 Compose 文件并接管它，新容器跑起来后才删除旧容器。
- **Compose 能编辑了**：镜像里自带 Docker Compose；挂载 Container Station 的应用目录后，可以改 YAML 和 `.env`、保存并重建、拉取最新镜像更新、新建项目。
- **挂载检查**：列出面板的挂载，逐个检查 Compose 项目能否读写，缺什么直接给出要加的那一行。
- **代理与镜像源**：Telegram 和版本检查可以走 HTTP 代理；镜像源有“仅原生 / 失败兜底 / 强制使用”三种模式。
- **受保护容器**：只有管理员能看到，运维、只读用户和展示屏都看不到它和它的导航卡片。
- **运行日志**：筛选、搜索、导出、清空，重启后保留。
- **网页上恢复备份**：上传、核对校验值，面板自动重启并恢复，失败自动回滚。
- **镜像更小**：Telegraf 只编译面板用到的插件。

## V11 主要功能

- **首页**：系统数据和服务分两边，各自滑动；容器自动建格子、配图标、分组；格子显示状态、CPU、内存和 45 种服务面板的实时数据；每人、每类设备（电脑和手机分开）各有一份布局；挂墙展示时全屏、防息屏、按分组轮播。
- **监控**：CPU、内存、温度、风扇、硬盘、存储、网络、PCIe、显卡和进程，实时或最近 30 天。
- **容器和节点**：容器、镜像、网络、数据卷、Compose 项目、定时重启；远程主机（SSH 或 Agent，带网页终端和文件浏览）。
- **六款设计语言**，浅色和深色，动效可调；清玻可以用自己的图片或视频做壁纸。
- **通知**：Telegram、企业微信、钉钉、飞书、邮件。
- **导入**：Sun-Panel、Docker-Panel、Homepage、Dashy、Homarr（旧版 JSON）、Heimdall、Flame；默认只导入名称、地址、描述和图标。Docker-Panel 备份里的集成账号和密钥只有在你勾选后才导入，并加密保存。
- **中英双语界面**，按钮和标签在各种屏幕宽度下自适应。
- **可安装成 App（PWA）**：通过 HTTPS 打开时可用。
- **外网访问的安全加固**：首次启动随机生成管理员密码并强制修改、登录限流、打开网页终端和下载备份前再次输入密码、防篡改审计日志、加密备份。
- **新版本提示**：管理员在“设置 → 系统”能看到 Docker Hub 上是否有新版本（不会自动更新）。
- **默认开启容器管理**，只有运维和管理员能操作。

## 安装

1. **在 QTS 里开启 SNMP**：控制台 → 网络和文件服务 → SNMP，勾选启用 SNMP 服务，选 SNMP V1/V2，设置一个 Community。
2. **创建应用程序**：Container Station → 创建 → 创建应用程序，名称填 `qnap-monitoring`，粘贴下面的内容。只需要改 `NAS_IP` 和 `SNMP_COMMUNITY`。
3. **登录**：打开 `http://NAS的IP:3300`，用户名 `qnap`。首次启动随机生成的密码在 Container Station 里这个容器的日志中，也可以打开 `/share/Container/qnap-monitoring/initial-admin-password.txt`。首次登录后必须修改密码，修改后这个文件会自动删除。

```yaml
services:
  qnap-monitoring:
    image: milesxia/qnap-monitoring:11.0.0-alpha.11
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

      # 历史数据保留多久；是否保存在“设置 → 监控与历史”里开关（默认开）
      QNAP_HISTORY_RETENTION_DAYS: "30"
      QNAP_RAW_RETENTION_HOURS: "24"
      QNAP_SESSION_HOURS: "12"

      # 容器管理：运维和管理员可以启动、停止、重启和更新容器
      QNAP_DOCKER_ENABLED: "true"
      QNAP_DOCKER_MUTATIONS_ENABLED: "true"
      QNAP_REMOTE_MUTATIONS_ENABLED: "true"

      # Compose 项目所在目录（与上面两行挂载一致）
      QNAP_COMPOSE_ROOTS: /share/Container:/share/CACHEDEV1_DATA/.qpkg/container-station/data/application

      # 新版本提示；设为 "false" 关闭
      QNAP_UPDATE_CHECK: "true"

    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

带完整中英双语注释的版本见 GitHub 仓库里的 [`docker-compose.yml`](https://github.com/milesxia/qnap-monitoring/blob/main/docker-compose.yml)。

## 从 11.0.0-alpha.10 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.11`，重新创建容器即可，不用改挂载和环境变量。之前超时的集成会自己恢复，没有存下来的重新填一次密钥。

## 从 11.0.0-alpha.9 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.11`，重新创建容器即可，不用改挂载和环境变量。你在 alpha.9 里选的监控窗口和顺序会保留。

## 从 11.0.0-alpha.8 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.11`，重新创建容器即可，不用改挂载和环境变量。升级后几分钟内，已停止的容器和 host 网络的容器会补上格子；你改过名称、分组或隐藏过的卡片不变。CPU 和内存的数字会和以前不同，因为改成了 QTS 的算法。

## 从 11.0.0-alpha.7 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.11`，重新创建容器即可，不用改挂载和环境变量。`QNAP_DEFAULT_MODE` 已不再使用，留着也没有影响。升级后会有这些变化：

- 界面换成新的，默认是“清玻”，在“设置 → 外观”里换。原来选的皮肤和模板不再使用；卡片的顺序、分组和隐藏会保留。
- 历史数据默认保存，原来用 Lite 的也一样；不需要就在“设置 → 监控与历史”里关掉。
- 首次扫描容器时，自动生成的卡片会按用途重新归类，你改过的不动。不想按用途分，可以在“设置 → 首页 → 自动容器卡片”里改成按 Compose 项目或全部放一组，再点“立即扫描”。

## 从 11.0.0-alpha.5 或 alpha.6 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.11`，重新创建容器即可，不用改挂载和环境变量。采集端口 9273–9278 现在只在容器内部监听；如果你用 host 网络并从外部读取这些端口，加上 `QNAP_EXPORTER_BIND: 0.0.0.0`。

## 从 11.0.0-alpha.4 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.11`，重新创建容器即可，不用改挂载和环境变量。远程节点想看 CPU 使用率和容器的 CPU/内存，把 Agent 更新到 1.1.0（旧版 Agent 仍能用，只是少这两项）。同一个 Telegram 机器人如果还被 Docker-Panel 用来收消息，面板里会显示“另一个程序正在用这个机器人接收消息”，二选一即可。

## 从 11.0.0-alpha.3 升级

在 Container Station 里把镜像版本改为 `11.0.0-alpha.11`，重新创建容器即可，不用改挂载和环境变量。

## 从 11.0.0-alpha.1 或 alpha.2 升级

1. 在 Container Station 里编辑应用程序，把镜像版本改为 `11.0.0-alpha.11`。
2. 要在面板里编辑 Compose 项目，在 `volumes` 里加上这两行（必须按原路径挂载）：
   ```yaml
   - /share/Container:/share/Container
   - /share/CACHEDEV1_DATA/.qpkg/container-station/data/application:/share/CACHEDEV1_DATA/.qpkg/container-station/data/application
   ```
   并把 `environment` 里的 `QNAP_COMPOSE_ROOTS` 改成上面示例里的值。不加也能正常使用，只是 Compose 项目只能查看。
3. 重新创建容器。升级后可以在“设置 → 容器与更新 → 挂载检查”确认每个项目都能读写。

## 从 V10 升级

1. 先在旧版里备份 `/share/Container/qnap-monitoring` 文件夹。
2. 在 Container Station 里编辑应用程序：
   - 镜像改为 `milesxia/qnap-monitoring:11.0.0-alpha.11`；
   - `volumes` 里加上 `- /var/run/docker.sock:/var/run/docker.sock`；
   - `volumes` 里加上上面示例中的两行 Compose 目录挂载；
   - `environment` 里加上 `QNAP_DOCKER_ENABLED`、`QNAP_DOCKER_MUTATIONS_ENABLED`、`QNAP_REMOTE_MUTATIONS_ENABLED`、`QNAP_COMPOSE_ROOTS`、`QNAP_UPDATE_CHECK` 五项（值见上面）。
3. 重新创建容器。数据目录会保留并自动迁移，原有账号和密码不变。

V10 里其余的环境变量可以原样保留。

## 从外网访问

请用威联通自带的反向代理加 HTTPS 发布面板（控制台 → 网络访问 → 反向代理），不要直接把 3300 端口映射到外网。通过 HTTPS 访问时可以把面板安装成 App，墙上屏幕可以保持常亮，登录 Cookie 也会自动加上 secure 标记。

面板默认信任容器自身网关上的反向代理转发头；如果反向代理在别的地方，请设置 `QNAP_TRUSTED_PROXIES`。如果操作时提示“请求来源不被允许”，在 `environment` 里加上 `QNAP_ALLOWED_ORIGINS: https://你的域名`。墙上屏幕用的展示链接只能在局域网里使用。

## 角色

| 角色 | 能做什么 |
|---|---|
| 查看者 | 看首页和监控 |
| 运维 | 另外还能启动、停止、重启和更新容器，管理 Compose 项目和远程主机 |
| 管理员 | 全部功能，包括用户、设置、网页终端、备份和导入 |

格子可以只给指定的人看。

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
| `app.db` | 账号、设置、卡片、首页布局 |
| `metrics.db` | 历史监控数据 |
| `integrations.db` | 集成服务配置 |
| `security-center.db` | 审计日志、导入记录 |
| `remote-nodes/` | 远程主机的连接信息（加密保存） |
| `*.key` | 加密密钥，和数据库一起备份 |
| `initial-admin-password.txt` | 首次启动的随机密码，修改密码后自动删除 |

建议定期在“设置 → 用户与安全 → 审计与备份”下载一份加密备份。从 V8 升级而来的 `grafana/`、`prometheus/` 目录不再使用，也不会被自动删除。

## English

Self-hosted dashboard for QNAP NAS: live hardware monitoring, a home page for websites and containers, and Docker management in one container (linux/amd64 and linux/arm64). Deploy the Compose file above in Container Station, change `NAS_IP` and `SNMP_COMMUNITY`, then open `http://<NAS IP>:3300` and sign in as `qnap` with the random password from the container log. English documentation: <https://github.com/milesxia/qnap-monitoring>. Community project, not affiliated with or endorsed by QNAP. Licensed under MIT.
