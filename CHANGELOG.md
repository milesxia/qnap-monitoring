# Changelog / 版本记录

## 11.0.0-alpha.11

- Fix: integrations timed out although the address and key were right. The panel runs in a Docker network of its own, and QTS keeps it from the published ports of other containers. Connections to private addresses now leave from the NAS itself (the panel is privileged and has /proc mounted already, so the deployment file stays as it is), with the container's network as the second way. Loopback is never used this way. Applies to integrations, their posters, Lucky, notifications and the outbound proxy. `QNAP_HOST_NETWORK=false` switches it off. / 修复：地址和密钥都对，集成却一直超时。面板在自己单独的 Docker 网络里，QTS 会拦住它访问别的容器。现在改为从 NAS 本机的网络连接，部署文件不用改。
- The connection test says from where the service was reached, and the self-check has a row "Connecting to other containers". / 测试结果和自检会写明是从哪里连的。
- Phones: a "Single" button on the home page shows one part at a time, on the whole screen. Two tabs at the top, or a swipe sideways, change between the system and the containers; each tab carries the main figures of its part. "Split" goes back. Also under Edit and in Settings → Home page, with the choice of which part comes first. / 手机首页增加“单屏”按钮：一次只看一边，点标签或左右滑切换，标签上有另一边的关键数据；“分屏”按钮切回来。
- API: `GET /api/system/diagnostics` returns `host_network`; connection tests return `route`.

## 11.0.0-alpha.10

- Test a connection: every service has a "Test connection" button. It shows each step (address, port, answer, key, data), an error code such as CONN_REFUSED, TIMEOUT, HTTP_401 or NOT_API, and what to do. Nothing is stored. When the address is the trouble, the other addresses of the same container are tried, and one that works can be taken over with a click. The result can be copied without addresses. / 每个服务都有“测试连接”：逐步显示结果、错误码和处理办法；地址不对时自动找同一个容器能连上的地址，一键改用。
- Emby: asked at the documented /emby address first, then at the short one. Only the first question decides whether it connects; a library that is slow to count no longer fails the whole connection. / Emby 先用官方文档的 /emby 地址；媒体库统计慢不再导致整个连接失败。
- Addresses can be pasted as they are in the browser: a missing http://, /web/index.html#!/home and the like are sorted out. For containers on the host network the port they really listen on is suggested, and for containers with an address of their own, that address. / 地址可以从浏览器整段粘贴；host 网络的容器会按实际监听的端口填，有独立 IP 的容器填它自己的 IP。
- System side of the home page: every window is as high as its content and the next one moves up, so there are no more holes. "Edit" now covers this side too: drag windows, make them narrow, normal or full width, hide windows or single main figures. Computers and phones are saved separately. / 首页系统一侧按内容高度紧密排列，不再为对齐留空；点“编辑”可以拖动、选宽窄、隐藏，电脑和手机分开保存。
- Containers left and system right (or top and bottom) can be chosen in edit mode, with the button on the line between the two halves, or under Settings → Home page, separately for phones. / 系统和容器的位置可以在编辑时、用分隔线上的按钮、或在“设置 → 首页”里选，手机单独一项。
- Fixes: an unconnected network port showed its name and state the wrong way round; initials were off-centre in three designs. / 修复：未连接的网口名称和状态位置颠倒；三款设计里文字图标没有居中。
- API: new `POST /api/integrations/panels/test`; errors of integrations carry `error_code`.

## 11.0.0-alpha.9

- Home page: right-click (long-press on phones) a container to start, stop or restart it, open its logs or its details. Stopping and restarting ask first, and the tile says so while it happens. Operators and administrators only; the server checks it too. / 首页右键（手机长按）容器可以启动、停止、重启、看日志、看详情；停止和重启会先问一次。
- Fix: stopped containers and containers on the host network never got a tile, because Docker leaves their ports out of its list. Their ports are now read from the container's own settings. Stopped containers without a web page are listed at the end of the home page, where they can be started; the count under the clock opens the list of stopped containers. / 修复：已停止的容器和 host 网络的容器没有格子（Docker 的列表里不写它们的端口）。没有网页的已停止容器列在首页最后，也能直接启动。
- Service panels for 45 services with a switch each in Settings → Integrations: turn it on, enter the key or account if one is needed (each says where to find it), done. A connection is only stored once it works. New: Sonarr, Radarr, Lidarr, Readarr, Prowlarr, Jackett, Jellyseerr/Overseerr, Navidrome and other Subsonic servers, Audiobookshelf, Aria2, SABnzbd, NZBGet, MeTube, yt-dlp WebUI, Immich, OpenList, Syncthing, Nextcloud, Paperless-ngx, Home Assistant, Frigate, AdGuard Home, Pi-hole, Nginx Proxy Manager, Traefik, Lucky, Portainer, Uptime Kuma, Scrutiny, Gitea, n8n, Qinglong, Ollama; Emby, Jellyfin, Plex, MoviePilot, qBittorrent, Transmission, CloudDrive2 and Nezha show much more than before. / 45 种服务的面板，每种一个开关，需要密钥的旁边就能填，连上才保存。
- CPU and memory are counted the way QTS does: CPU is the average of the whole interval instead of a moment, memory is read live, and what counts as "in use" follows QTS. With SNMP the panel compares itself with QTS and picks the way of counting; without it an administrator can pick it on the monitor page. / CPU 和内存按 QTS 的算法计算；开了 SNMP 会自动核对，没开可以在监控页自己选。
- The windows for sensors are back, each with its name: CPU, system, graphics card and every disk; every fan; every volume with its real usage; processes. Which ones are shown can be chosen. / 温度逐项写明是谁的，风扇一个一个列出，存储按卷显示实际用量。
- Without SNMP the panel tries QTS's own sensor tool for temperatures and fans. / 没开 SNMP 时，会尝试用 QTS 自带的工具读温度和风扇。
- Expansion cards: every card gets a window. NVIDIA and AMD cards show load, memory, temperature and power; other cards at least their model and driver, and a card that was taken for a built-in one can be ticked by hand. / 每张扩展卡都有窗口，其他品牌的卡至少显示型号；没自动认出的可以手动勾选。
- Self-check in Settings → System: every reading, its source, what is missing and how to fix it, with a report to copy that holds no addresses, names or keys. / 设置 → 系统里新增自检，报告可以一键复制，不含地址、名称和密钥。
- Small tiles fill the space beside large panels; containers without a picture show their initials instead of the same drawing. / 小格子会填满大面板旁边的空位；没有图标的容器显示名称首字。
- API: new `GET/POST /api/integrations/panels`, `PUT /api/integrations/panels/{id}`, `POST /api/integrations/panels/{id}/switch`, `GET/PUT /api/dashboard/figures`, `GET/PUT /api/dashboard/pcie-cards`; `GET /api/desktop` also returns `others` and `operations`.

## 11.0.0-alpha.8

The interface is new. / 界面整个重做。

- One tile per container, sorted by purpose. Automatic cards recognise about 200 common apps and give them their name, icon and group (media, files and photos, smart home, downloads, network, AI, tools, monitoring, databases); the others go to a group named after their Compose project. Cards made automatically by earlier versions and never edited are sorted once. The grouping can be changed to Compose projects or a single group. / 容器一个一格，按用途自动分组；认识约 200 种常见应用；旧的自动卡片没改过的会重新归类一次。
- Home page in two parts, system data and websites with Docker projects, each scrolling on its own on computers, tablets and phones. The divider can be dragged (wide screens and phones remember their own size); system data can be left, right, on top or at the bottom. / 首页分两边，各自滑动，中间的线可以拖。
- Six design languages, each light and dark and laid out for phones: Clear glass, Blocks, Big type, Dot matrix, Grid, Keys. They replace the twelve skins and twenty templates. Frames, curves and backgrounds move; stopped containers stay still. Motion has three levels, follows the system's reduced-motion setting and stops in background tabs. Clear glass has four moving landscapes besides your own wallpaper. / 六款设计语言替代原来的 12 套皮肤和 20 套模板，有动态，可调可关。
- One set of places: Home, Monitor, Containers, Nodes, Settings. The admin area is part of Settings now, and each setting exists once; the account menu only holds personal things. Old addresses redirect. / 管理后台并进设置，每项设置只有一处；旧网址自动跳转。
- Lite and Full are gone; "Save history" is a switch, on by default (also after an update), 30 days unless changed. `QNAP_DEFAULT_MODE` is ignored. / 取消 Lite 和 Full，改为“保存历史数据”开关，默认开。
- Monitor page: live and 1 hour to 30 days in one place, with CSV export. The live curves are filled from the server when the page opens. / 监控页合并实时和历史。
- The container list shows the same icons as the home page. Audit entries and the state of the update service are written in words. / 容器列表用同样的图标；审计和更新状态不再显示英文代号。
- Fix: containers without a Compose working-directory label lost their project name. / 修复：部分容器读不到所属的 Compose 项目。
- API: `PUT /api/system/mode` is replaced by `PUT /api/system/history`; new `GET /api/dashboard/recent`.

## 11.0.0-alpha.7

The second iteration: a fresh evaluation of alpha.6 first (docs/EVALUATION.md, second round), then the fixes. / 第二轮迭代：先重新评估 alpha.6，再修改。

- Messages are in Chinese: 707 English sentences the panel showed in the Chinese interface (errors from Docker, Compose, nodes, integrations, imports, backups and more) are now written in Chinese; the English interface still shows English through the translation catalogue. / 后端的提示和错误信息改成中文（707 句），英文界面仍是英文。
- One exporter's trouble no longer stops the others: since alpha.6 all six share one process, and a configuration that could not be read (a quote in `SNMP_COMMUNITY` was enough) or a taken port ended all of them. Each now starts on its own and is retried; quotes and backslashes in the community string and host name work. / 一个采集器出问题不再拖垮其他五个；团体名、主机名带引号也能用。
- The hourly clean-up deletes in batches so other writes never wait long. / 清理改成分批，不会长时间占住数据库。
- The image drops Python's ensurepip and pydoc_data, which nothing uses. / 镜像去掉用不到的 ensurepip 和 pydoc_data。

## 11.0.0-alpha.6

Built from a full evaluation of alpha.5 (docs/EVALUATION.md): defects, usability, image size and stability. / 按 alpha.5 的完整评估（docs/EVALUATION.md）修改：缺陷、易用性、镜像大小、稳定性。

- Telegraf is gone from the image. It was the largest layer of the published image (83.7 of 146.8 MB compressed) and ran as three processes, yet only read a few SNMP values and tables, ran five shell scripts and served the results. The same configuration files now run in the shared Python exporter process with Telegraf's naming rules, so metric names, labels and history stay the same; all six exporters use one process (28.6 MB measured) and listen on 127.0.0.1 only (`QNAP_EXPORTER_BIND=0.0.0.0` opens them again). / 镜像里不再有 Telegraf（已发布镜像的 57%）；同样的配置改由 Python 运行，指标名、标签和历史不变；六个采集端口一个进程，只听本机。
- Also removed from the image: bash, curl, pciutils, procps, util-linux and pip, none of which anything called; the health check uses Python. / 另外去掉了没用到的 bash、curl、pciutils、procps、util-linux 和 pip。
- Background work no longer stops for good after one database error (integration polling, the remote node monitor that drives Agent offline detection, credential reminders and the notification sender); the notification sender logs its failures and the channels page shows them. / 后台任务遇到一次数据库错误不再永久停止；通知发送出错会记日志并在通知页显示。
- Records that only ever grew are pruned hourly: audit log, notification deliveries, schedule and update runs (180 days), container identity history (200 per card) and the security audit (365 days, still verifiable: the chain records where it was cut). / 只增不删的记录按时清理，安全审计删除后仍可校验。
- A fresh install no longer starts with four database copies; each migration keeps its newest two. / 全新安装不再生成 4 个数据库备份，每种迁移备份只留最新 2 个。
- Exporters that keep failing at start are retried instead of given up after 20 tries. The release script checks all six exporter ports in the trial container. / 采集程序反复启动失败时一直重试；发布脚本检查六个采集端口。
- Clearer messages: with Docker switched off the admin pages explain it once instead of showing an English error and "no containers"; the dashboard's collector status says what is wrong in a sentence (the raw error is in the hover text). / Docker 没开时只解释一次；采集器出错用中文说明。
- On phones every admin button, tab and the language switch is at least 40px tall. / 手机上按钮至少 40 像素高。
- The admin Home settings page explains a blank preview (a reverse proxy forbidding framing) and offers the same settings on the home page. / 后台首页设置被禁止嵌入时会说明原因并提供“在首页打开设置”。

## 11.0.0-alpha.5

- Cards show the state of their container (running, unhealthy, paused, stopped, gone) with CPU and memory, for this NAS and for SSH and Agent nodes; sampling only runs while someone has the home page open. / 卡片显示容器状态点和 CPU、内存（本机和远程节点），只在有人打开首页时采样。
- Text icons; right-click (long-press) a card to open or copy its internal or external address or hide it; administrators right-click empty space to add a card. / 文字图标；右键卡片打开或复制内外网地址、隐藏；管理员右键空白处添加卡片。
- Above the cards: time, date and a search bar that finds cards and searches the web with chosen engines; below: a group bar. / 卡片上方的时间、日期和搜索栏（先找卡片，回车搜网页，引擎可增删），下方的分组栏。
- Wallpaper from a picture address, a separate phone wallpaper, card corners and icon shape; cards open in a new tab, this page, a small window or a built-in viewer; a light/dark switch. / 网址壁纸、手机单独壁纸、卡片圆角、图标形状；打开方式；深浅切换。
- Docker-Panel appearance also brings its clock, search bar, engines, bottom navigation, icon shape, corners and phone wallpaper. / Docker-Panel 外观一键应用的内容更多了。
- Nodes: a Monitor tab with CPU, memory and disk, and network charts (1, 6 or 24 hours), node monitor cards for the home page, and reminders to rotate Agent secrets (90, 180 or 365 days). Agent 1.1.0 reports CPU usage and container CPU/memory. / 节点监控图表、节点监控卡片、Agent 密钥轮换提醒；Agent 1.1.0。
- Telegram buttons and commands (status, containers, logs, start/stop/restart with confirmation) without a public webhook; a new WeCom app channel with an encrypted callback for the same commands. / Telegram 按钮和命令；企业微信应用渠道和加密回调。
- Integrations: CloudDrive2, NextEmby, NovaEmby, Nezha, OpenList, Synology DSM; a download task list for qBittorrent and Transmission with pause, resume, check and delete. / 新集成和下载任务列表。
- Smaller and lighter: the dashboard script is 242 KB instead of 1.28 MB (charts load on demand), and the realtime, process and fan exporters share one process (about 37 MB less memory). / 首页脚本 1.28 MB → 242 KB；三个采集器合成一个进程。
- Fixes: Agent online/offline notifications were never sent; old Agent jobs were never deleted and polled container lists grew the database; routine Agent reads filled the audit log; the Agent ignored a custom docker path for container lists; qBittorrent 4.x pause/resume used 5.x endpoint names; the notification sender only started after the notifications page was opened. / 修复：Agent 上下线通知没发出、Agent 任务记录不清理、例行读取刷审计日志、Agent 不认自定义 docker 路径、qBittorrent 4.x 暂停继续失败、通知发送程序要等打开通知页才启动。

## 11.0.0-alpha.4

- Docker-Panel backups import again: every 2.x release that writes backup format 4 (including 2.3.5) is accepted. Keys hidden in a card's address are removed and the link is kept; an unreadable icon is skipped instead of stopping the import; earlier Docker-Panel imports are recognised, so importing again updates them instead of duplicating. / Docker-Panel 备份又能导入了（2.x 的第 4 版格式，包括 2.3.5）；地址里的密钥会被去掉、链接保留；读不出的图标跳过；再次导入会更新而不是重复。
- Optionally bring the backup's accounts and keys along: tick the box in the import window and the Docker-Panel integrations (QNAP, Emby, Transmission, MoviePilot and so on) become integration instances with their credentials stored encrypted, the matching cards are linked to them, and the Lucky address and token fill in the automatic address settings if none were set. Nothing secret is shown in the preview, the receipt or the audit log. / 导入窗口里可以勾选“同时导入账号和密钥”：集成实例加密保存并和卡片关联，Lucky 地址和令牌自动填好；预览、回执和审计日志里都不显示密钥。
- Automatic container cards, like Docker-Panel: every container with a web port gets a card in the "容器" group, with its internal address filled in, a few minutes after it starts; containers on SSH and Agent nodes get their own groups. A card you delete is not recreated; a card whose container is gone is marked; a re-created container keeps its card. Settings (on/off, interval, group name, remote nodes) and "scan now" are in Navigation → Discovery and in Home settings. / 自动容器卡片：有网页端口的容器自动生成卡片（本机和远程节点），删掉的不再生成，容器没了会标出来。
- Home layout: left/right or top/bottom, 4:6 / 5:5 / 6:4, swap the two sides; phones always stack. Saved per account. / 首页可选左右或上下、三种比例、交换两边，手机始终上下。
- One "Home settings" panel: the gear on the home page opens it as a drawer over the live page (changes show immediately), and Admin → Home content → Home settings shows the same panel. Tabs: Appearance (language, layout, page title and slogan, theme and wallpaper, one-click Docker-Panel appearance), System dashboard, Navigation (automatic cards, automatic addresses and Lucky, hidden containers), My account, Device and mode, System info. User management stays in the admin area. / 统一的“首页设置”：首页齿轮打开抽屉式面板，后台“首页设置”是同一个面板。
- Page title and slogan for the home page and the browser tab. / 首页标题和标语。
- Fix: wall screens and viewers could see cards of protected containers through the service desktop. / 修复：展示屏和只读用户能在服务桌面看到受保护容器的卡片。
- The panel may now be framed by its own pages only (`X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`), which the admin Home settings page needs. If your reverse proxy adds `X-Frame-Options: DENY`, that page stays blank; use the gear on the home page instead or relax the proxy rule. / 面板允许被自己的页面嵌入；反向代理若强制 DENY，后台“首页设置”会空白，可用首页齿轮代替。

## 11.0.0-alpha.3

- Admin area laid out like Docker-Panel: container management (containers, Compose, scheduled restarts, images, networks and volumes), nodes, home-page content, configuration (mount check, proxy and mirrors, Docker settings, security), notifications, accounts and the run log. / 后台按 Docker-Panel 的结构重新整理。
- Containers: tiles, task bar, card or list view; start, stop, restart, update, edit and delete on each card. Editing a container that was not started with Compose generates a Compose file for it and takes it over (the old container is kept until the new one runs). / 容器卡片可启动、停止、重启、更新、编辑和删除；非 Compose 容器可一键生成 Compose 文件并接管。
- Compose works on QNAP: the image now includes Docker Compose, Container Station's application folder is mounted, and projects with several files (`docker-compose.yml` + `docker-compose.resource.yml`) are handled. Project cards, a detail window with containers, logs, YAML (save and rebuild), `.env` and path; new projects; update pulls the latest images. / Compose 可以在威联通上编辑、重建、新建和更新。
- Mount check: shows the panel's mounts and, for every Compose project, whether its files can be read and saved, with the exact line to add. / 挂载检查，直接给出要加的挂载行。
- HTTP proxy for Telegram, the version check and mirror tests (stored encrypted); mirror modes "native only", "fallback" and "force" for every pull the panel makes. / 代理设置与三种镜像源模式。
- Protected containers: only administrators see them, their cards and their Compose entries. / 受保护容器只有管理员能看到。
- Run log: the panel's own records, kept across restarts; filter, search, export, clear. / 运行日志。
- Restore a backup from the browser: upload, check, confirm the checksum; the panel restarts and restores. / 网页上恢复备份。
- Smaller image: Telegraf is built with only the plugins the panel uses (falls back to the official build if that fails), supervisor comes from pip. / 镜像瘦身。
- Image cleanup and container deletion (data volumes are kept). / 清理镜像、删除容器。

## 11.0.0-alpha.2

- Home page puts live monitoring and the service cards on one screen: monitoring on the left, cards on the right, each side scrolling on its own; ratio 4:6, 5:5 or 6:4 in Settings; phones and portrait tablets stack them; wall-screen display mode keeps the split. / 首页左边实时监控、右边服务卡片，可选 4:6、5:5、6:4；手机和竖屏平板上下排列；墙面展示也分屏。
- Actions work when the panel is opened through the HTTPS reverse proxy (they failed with "The request origin is not allowed"); `QNAP_ALLOWED_ORIGINS` adds addresses by hand if ever needed. / 通过 HTTPS 反向代理访问时，扫描容器等操作不再报“请求来源不被允许”。
- The container log starts with the running version. / 容器日志第一行显示运行的版本。
- Fewer warnings in the container log and the image build. / 减少日志和构建中的无关警告。

## 11.0.0-alpha.1

First pre-release of V11. / V11 的第一个预发布版。

- Admin area with a page for every module: Docker, Compose projects, remote hosts (SSH and Agent, web terminal, file browser), navigation, integrations, automation, notifications, security centre, users and system. / 管理后台，每个模块一个页面。
- Service desktop with personal layouts per device, live data on tiles and a display mode for wall screens; display links that only work on the local network. / 服务桌面与墙面展示模式。
- Ten dashboard layout templates (D01–D10) and ten desktop templates (S01–S10). / 20 套布局模板。
- Themes per dashboard and admin area, uploaded or animated wallpapers. / 主题与动态壁纸。
- Notifications through Telegram, WeCom, DingTalk, Feishu and email. / 通知渠道。
- Imports from Sun-Panel, Docker-Panel, Homepage, Dashy, Homarr, Heimdall and Flame. / 导入其他导航面板。
- Chinese and English interface; labels adapt to any screen width. / 中英双语，标签自适应。
- Installable as an app over HTTPS (PWA). / 可安装为 App。
- Security for internet access: forced password change, sign-in throttling, password re-entry before the terminal and backups, tamper-evident audit log, encrypted online backups, a random first administrator password. / 外网访问的安全加固。
- New-version notice for administrators. / 后台新版本提示。
- Container management is on in the default deployment file (operators and administrators only). / 默认开启容器管理。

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


