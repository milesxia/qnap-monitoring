from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    value_type: str = "text"
    unit: str | None = None
    description: str = ""


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    category: str
    description: str
    adapter: str
    capability_level: str
    default_port: int | None = None
    auth_fields: tuple[str, ...] = ()
    fields: tuple[FieldSpec, ...] = ()
    actions: tuple[str, ...] = ()
    widgets: tuple[str, ...] = ("status",)
    docs_url: str | None = None

    def public_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["auth_fields"] = list(self.auth_fields)
        value["actions"] = list(self.actions)
        value["widgets"] = list(self.widgets)
        value["fields"] = [asdict(item) for item in self.fields]
        return value


COMMON_FIELDS = (
    FieldSpec("state", "连接状态", "status"),
    FieldSpec("latency_ms", "响应时间", "number", "ms"),
    FieldSpec("observed_at", "数据更新时间", "timestamp"),
)

PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec("qnap_local", "QNAP 本机 NAS", "nas", "复用当前 QNAP Monitoring 已有采集器，读取本机硬件、系统、存储和网络指标。", "qnap_local", "full", fields=(
        FieldSpec("model", "NAS 型号"), FieldSpec("firmware", "固件版本"), FieldSpec("cpu_percent", "CPU 使用率", "percent", "%"),
        FieldSpec("memory_percent", "内存使用率", "percent", "%"), FieldSpec("storage_used_percent", "存储使用率", "percent", "%"),
        FieldSpec("system_temperature", "系统温度", "number", "°C"), FieldSpec("uptime_seconds", "运行时间", "number", "s"),
    ), widgets=("status", "system", "storage", "network", "hardware")),
    ProviderSpec("qnap_snmp", "QNAP 远程 NAS（SNMP）", "nas", "通过 SNMPv3 或 SNMPv2c 读取远程 QNAP NAS 的标准系统信息及 QNAP 企业 OID。", "qnap_snmp", "partial", 161,
                 ("snmp_version", "username", "auth_protocol", "auth_password", "privacy_protocol", "privacy_password", "community"),
                 (FieldSpec("sys_name", "设备名称"), FieldSpec("sys_descr", "系统描述"), FieldSpec("uptime_ticks", "运行时间", "number", "ticks"), FieldSpec("qnap_oid_count", "QNAP OID 数量", "number")),
                 widgets=("status", "system", "hardware", "snmp"), docs_url="https://docs.qnap.com/operating-system/qts/5.0.x/en-us/downloading-the-snmp-mib-AAB5A006.html"),
    ProviderSpec("qnap_qts_api", "QNAP 远程 NAS（QTS API）", "nas", "通过 QNAP 官方 QTS Authentication 与 File Station HTTP API v5 读取系统设置及共享文件夹容量/RAID 摘要。", "qnap_qts_api", "partial", 443,
                 ("username", "password"),
                 (FieldSpec("qts_api_sys_version", "QTS API 系统标识"), FieldSpec("hbs3_enabled", "HBS 3 状态", "status"), FieldSpec("hbs3_version", "HBS 3 版本"), FieldSpec("qsync_version", "Qsync 版本"), FieldSpec("qvrpro_flag", "QVR Pro 标记"), FieldSpec("shared_folder_count", "共享文件夹数量", "number")),
                 widgets=("status", "system", "storage", "qnap_apps"), docs_url="https://download.qnap.com/dev/QNAP_QTS_File_Station_API_v5.pdf"),
    ProviderSpec("emby", "Emby", "media", "谁在看什么、最近入库的海报、电影和剧集数量。", "emby", "full", 8096, ("api_key",),
                 (FieldSpec("library_count", "媒体库数量", "number"), FieldSpec("active_sessions", "当前播放会话", "number"), FieldSpec("transcoding_sessions", "转码会话", "number")),
                 widgets=("status", "media_libraries", "playing_sessions"), docs_url="https://dev.emby.media/doc/restapi/index.html"),
    ProviderSpec("jellyfin", "Jellyfin", "media", "谁在看什么、最近入库的海报、电影和剧集数量。", "jellyfin", "full", 8096, ("api_key",),
                 (FieldSpec("library_count", "媒体库数量", "number"), FieldSpec("active_sessions", "当前播放会话", "number")), widgets=("status", "media_libraries", "playing_sessions")),
    ProviderSpec("plex", "Plex", "media", "谁在看什么、最近入库的海报、是否在转码。", "plex", "full", 32400, ("token",),
                 (FieldSpec("library_count", "媒体库数量", "number"), FieldSpec("active_sessions", "当前播放会话", "number")), widgets=("status", "media_libraries", "playing_sessions")),
    ProviderSpec("nextemby", "NextEmby", "media", "谁在看什么、最近入库的海报和数量，走 Emby 兼容接口。", "emby_compatible", "partial", 8091, ("api_key",),
                 (FieldSpec("version", "版本"), FieldSpec("active_sessions", "当前播放会话", "number"), FieldSpec("media_total_items", "媒体数量", "number")),
                 widgets=("status", "playing_sessions"), docs_url="https://wiki.nextemby.com/"),
    ProviderSpec("novaemby", "NovaEmby", "media", "谁在看什么、最近入库的海报和数量，走 Emby 兼容接口。", "emby_compatible", "partial", 8096, ("api_key",),
                 (FieldSpec("version", "版本"), FieldSpec("active_sessions", "当前播放会话", "number"), FieldSpec("media_total_items", "媒体数量", "number")),
                 widgets=("status", "playing_sessions")),
    ProviderSpec("audiobookshelf", "Audiobookshelf", "media", "有声书和播客：正在收听、最近添加、总时长。", "audiobookshelf", "full", 13378, ("token",),
                 (FieldSpec("library_count", "媒体库数量", "number"), FieldSpec("active_sessions", "正在播放", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("navidrome", "Navidrome", "media", "音乐库：正在播放、最近添加的专辑、歌曲和艺术家数量。", "subsonic", "full", 4533, ("username", "password"),
                 (FieldSpec("song_count", "歌曲", "number"), FieldSpec("active_sessions", "正在播放", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("subsonic", "Subsonic 兼容的音乐服务", "media", "QM-Music、Gonic、Airsonic 等支持 Subsonic 接口的音乐服务。", "subsonic", "full", 6688, ("username", "password"),
                 (FieldSpec("song_count", "歌曲", "number"), FieldSpec("active_sessions", "正在播放", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("qbittorrent", "qBittorrent", "download", "下载和做种速度、每个任务的进度，可以暂停和继续。", "qbittorrent", "full", 8080, ("username", "password"),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("upload_speed", "上传速度", "number", "B/s"), FieldSpec("torrent_count", "任务总数", "number"), FieldSpec("downloading_count", "下载中", "number"), FieldSpec("seeding_count", "做种中", "number")),
                 ("pause", "resume", "recheck", "delete"), ("status", "transfer", "torrent_queue"), "https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29"),
    ProviderSpec("transmission", "Transmission", "download", "下载和做种速度、每个任务的进度，可以暂停和继续。", "transmission", "full", 9091, ("username", "password"),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("upload_speed", "上传速度", "number", "B/s"), FieldSpec("torrent_count", "任务总数", "number")),
                 ("pause", "resume", "verify", "delete"), ("status", "transfer", "torrent_queue")),
    ProviderSpec("sabnzbd", "SABnzbd", "download", "Usenet 下载队列、速度和最近完成。", "sabnzbd", "full", 8080, ("api_key",),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("queue_count", "队列", "number")),
                 ("pause", "resume"), ("status", "panel")),
    ProviderSpec("nzbget", "NZBGet", "download", "NZBGet 下载队列、速度和剩余数据。", "nzbget", "full", 6789, ("username", "password"),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("queue_count", "队列", "number")),
                 ("pause", "resume"), ("status", "panel")),
    ProviderSpec("aria2", "Aria2", "download", "下载任务、速度和进度，可以暂停和继续。填 RPC 地址，不是 AriaNg 网页的地址。", "aria2", "full", 6800, ("token",),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("upload_speed", "上传速度", "number", "B/s"), FieldSpec("torrent_count", "任务总数", "number")),
                 ("pause", "resume"), ("status", "panel"), "https://aria2.github.io/manual/en/html/aria2c.html#rpc-interface"),
    ProviderSpec("metube", "MeTube", "download", "正在下载的视频、速度和最近完成。", "metube", "full", 8081, (),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("queue_count", "队列", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("ytdlp_webui", "yt-dlp WebUI", "download", "正在下载的视频、速度和最近完成。", "ytdlp_webui", "full", 3033, ("username", "password"),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("queue_count", "队列", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("moviepilot_v3", "MoviePilot", "media_automation", "下载进度、正在订阅、最近整理和媒体库空间。V2 和 V3 都可以。", "moviepilot_v3", "full", 3001, ("api_key",),
                 (FieldSpec("movie_count", "电影数量", "number"), FieldSpec("tv_count", "电视剧数量", "number"), FieldSpec("download_count", "下载任务", "number"), FieldSpec("subscribe_count", "订阅数量", "number"), FieldSpec("transfer_queue_count", "整理队列", "number")),
                 widgets=("status", "media_statistics", "download_queue", "subscriptions", "transfer_queue", "playing"), docs_url="https://api.movie-pilot.org/"),
    ProviderSpec("symedia", "Symedia", "media_automation", "Symedia 官方公开资料未提供可作为稳定监控契约的通用业务 API；本适配器提供可配置 HTTP 健康检查。", "health", "health", 8095, widgets=("status",), docs_url="https://wiki.symedia.top/"),
    ProviderSpec("sonarr", "Sonarr", "servarr", "剧集数量、下载队列、缺少的单集和接下来两周的播出。", "servarr", "full", 8989, ("api_key",),
                 (FieldSpec("queue_count", "下载中", "number"), FieldSpec("missing_count", "缺少", "number"), FieldSpec("library_count", "数量", "number"), FieldSpec("problem_count", "需要处理", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("radarr", "Radarr", "servarr", "电影数量、下载队列、缺少的电影和接下来两周的上映。", "servarr", "full", 7878, ("api_key",),
                 (FieldSpec("queue_count", "下载中", "number"), FieldSpec("missing_count", "缺少", "number"), FieldSpec("library_count", "数量", "number"), FieldSpec("problem_count", "需要处理", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("prowlarr", "Prowlarr", "servarr", "索引器数量、异常、查询和抓取次数。", "prowlarr", "full", 9696, ("api_key",),
                 (FieldSpec("library_count", "索引器", "number"), FieldSpec("problem_count", "异常", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("jackett", "Jackett", "servarr", "已配置的索引器。", "jackett", "full", 9117, ("api_key",),
                 (FieldSpec("library_count", "索引器", "number"),),
                 widgets=("status", "panel")),
    ProviderSpec("lidarr", "Lidarr", "servarr", "艺术家数量、下载队列和缺少的专辑。", "servarr", "full", 8686, ("api_key",),
                 (FieldSpec("queue_count", "下载中", "number"), FieldSpec("missing_count", "缺少", "number"), FieldSpec("library_count", "数量", "number"), FieldSpec("problem_count", "需要处理", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("readarr", "Readarr", "servarr", "作者数量、下载队列和缺少的图书。", "servarr", "full", 8787, ("api_key",),
                 (FieldSpec("queue_count", "下载中", "number"), FieldSpec("missing_count", "缺少", "number"), FieldSpec("library_count", "数量", "number"), FieldSpec("problem_count", "需要处理", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("bazarr", "Bazarr", "servarr", "字幕服务健康状态；按安装版本开放的 API 能力提供基础监控。", "health", "health", 6767, widgets=("status",)),
    ProviderSpec("jellyseerr", "Jellyseerr", "media_automation", "影片请求：待审批、处理中、已入库和最近的请求。", "jellyseerr", "full", 5055, ("api_key",),
                 (FieldSpec("pending_count", "待审批", "number"), FieldSpec("request_count", "全部请求", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("overseerr", "Overseerr", "media_automation", "影片请求：待审批、处理中、已入库和最近的请求。", "jellyseerr", "full", 5055, ("api_key",),
                 (FieldSpec("pending_count", "待审批", "number"), FieldSpec("request_count", "全部请求", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("immich", "Immich", "photo", "照片和视频数量、占用空间和每个人的用量。", "immich", "full", 2283, ("api_key",),
                 (FieldSpec("photo_count", "照片", "number"), FieldSpec("video_count", "视频", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("syncthing", "Syncthing", "file", "每个文件夹的同步进度和在线设备。", "syncthing", "full", 8384, ("api_key",),
                 (FieldSpec("connected_device_count", "在线设备", "number"), FieldSpec("device_count", "全部设备", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("nextcloud", "Nextcloud", "file", "文件、用户、分享数量和可用空间。填服务器信息令牌，或者管理员用户名和应用密码。", "nextcloud", "full", 80, ("token", "username", "password"),
                 (FieldSpec("file_count", "文件", "number"), FieldSpec("user_count", "用户", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("paperless_ngx", "Paperless-ngx", "file", "文档总数、收件箱和文件类型。", "paperless", "full", 8000, ("token",),
                 (FieldSpec("document_count", "文档", "number"), FieldSpec("inbox_count", "收件箱", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("clouddrive2", "CloudDrive2", "storage", "下载、上传和复制任务的数量。", "clouddrive2", "partial", 19798, ("token",),
                 (FieldSpec("version", "版本"), FieldSpec("download_count", "下载任务", "number"), FieldSpec("upload_count", "上传任务", "number"),
                  FieldSpec("copy_task_count", "复制任务", "number"), FieldSpec("has_update", "有新版本", "status")),
                 widgets=("status", "transfer"), docs_url="https://www.clouddrive2.com/api/"),
    ProviderSpec("openlist", "OpenList", "storage", "每个存储是否正常、网盘用量和进行中的任务。AList v3 也可以用。", "openlist", "full", 5244, ("token", "username", "password"),
                 (FieldSpec("version", "版本"), FieldSpec("storage_count", "存储数量", "number"), FieldSpec("storage_error_count", "异常存储", "number"),
                  FieldSpec("storage_disabled_count", "已停用存储", "number")),
                 widgets=("status", "storages"), docs_url="https://doc.oplist.org/"),
    ProviderSpec("synology_dsm", "群晖 DSM", "nas", "通过 DSM Web API 读取型号、系统版本、CPU、内存、网速、温度和存储空间。开启了两步验证的账号无法登录，请单独建一个只读管理员账号。", "synology_dsm", "full", 5001, ("username", "password"),
                 (FieldSpec("model", "型号"), FieldSpec("firmware", "系统版本"), FieldSpec("cpu_percent", "CPU 使用率", "percent", "%"),
                  FieldSpec("memory_percent", "内存使用率", "percent", "%"), FieldSpec("volume_used_percent", "存储使用率", "percent", "%"),
                  FieldSpec("volume_problem_count", "异常存储空间", "number"), FieldSpec("system_temperature", "系统温度", "number", "°C"),
                  FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("upload_speed", "上传速度", "number", "B/s")),
                 widgets=("status", "system", "storage", "network"), docs_url="https://global.download.synology.com/download/Document/Software/DeveloperGuide/Os/DSM/All/enu/DSM_Login_Web_API_Guide_enu.pdf"),
    ProviderSpec("nezha", "哪吒监控", "operations", "每台服务器是否在线、CPU 和总网速。V0 和 V1 都可以。", "nezha", "full", 8008, ("token", "username", "password"),
                 (FieldSpec("server_count", "服务器", "number"), FieldSpec("online_count", "在线", "number"), FieldSpec("offline_count", "离线", "number"),
                  FieldSpec("average_cpu", "平均 CPU", "percent", "%"), FieldSpec("net_in_speed", "总下行", "number", "B/s"), FieldSpec("net_out_speed", "总上行", "number", "B/s")),
                 widgets=("status", "servers"), docs_url="https://nezha.wiki/guide/api.html"),
    ProviderSpec("minio", "MinIO", "storage", "读取 MinIO Prometheus 集群指标端点。", "minio", "full", 9000, widgets=("status", "metrics")),
    ProviderSpec("adguard_home", "AdGuard Home", "network", "DNS 查询、拦截数量、拦截率和 24 小时走势。", "adguard", "full", 3000, ("username", "password"),
                 (FieldSpec("query_count", "查询", "number"), FieldSpec("blocked_count", "已拦截", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("pihole", "Pi-hole", "network", "DNS 查询、拦截数量和走势。6.x 填网页密码或应用密码，5.x 填 API 令牌。", "pihole", "full", 80, ("password",),
                 (FieldSpec("query_count", "查询", "number"), FieldSpec("blocked_count", "已拦截", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("npm", "Nginx Proxy Manager", "network", "反向代理数量、出错的代理和证书到期时间。", "npm", "full", 81, ("username", "password"),
                 (FieldSpec("host_count", "代理", "number"), FieldSpec("problem_count", "异常", "number"), FieldSpec("certificate_count", "证书", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("lucky", "Lucky", "network", "反向代理规则和启用的域名。", "lucky", "full", 16601, ("token",),
                 (FieldSpec("rule_count", "规则", "number"), FieldSpec("domain_count", "启用的域名", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("portainer", "Portainer", "operations", "每个环境的运行和停止容器数量。", "portainer", "full", 9000, ("api_key",),
                 (FieldSpec("endpoint_count", "环境", "number"),),
                 widgets=("status", "panel")),
    ProviderSpec("uptime_kuma", "Uptime Kuma", "operations", "每个监控项的状态和响应时间，离线的排在最前。", "uptime_kuma", "full", 3001, ("api_key",),
                 (FieldSpec("monitor_count", "监控项", "number"), FieldSpec("down_count", "离线", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("scrutiny", "Scrutiny", "operations", "每块硬盘的 SMART 状态和温度。", "scrutiny", "full", 8080, (),
                 (FieldSpec("disk_count", "硬盘", "number"), FieldSpec("problem_count", "有问题", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("qinglong", "青龙", "automation", "定时任务数量、正在运行和最近运行。在青龙的应用设置里新建一个有定时任务权限的应用。", "qinglong", "full", 5700, ("client_id", "client_secret"),
                 (FieldSpec("job_count", "定时任务", "number"), FieldSpec("running_count", "运行中", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("docker_panel", "Docker-Panel", "operations", "Docker-Panel 面板 HTTP 可达性监控。当前仅提供只读健康检查，不执行面板管理操作。", "health", "health", None, widgets=("status",)),
    ProviderSpec("home_assistant", "Home Assistant", "smart_home", "在家的人、开着的灯和选定的传感器。", "home_assistant", "full", 8123, ("token",),
                 (FieldSpec("entity_count", "实体", "number"), FieldSpec("lights_on", "开着的灯", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("frigate", "Frigate", "smart_home", "摄像头画面、识别速度、录像空间和最近的事件。", "frigate", "full", 5000, (),
                 (FieldSpec("camera_count", "摄像头", "number"), FieldSpec("camera_offline_count", "没有画面", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("n8n", "n8n", "automation", "工作流数量、最近运行和失败次数。", "n8n", "full", 5678, ("api_key",),
                 (FieldSpec("workflow_count", "工作流", "number"), FieldSpec("active_count", "启用", "number"), FieldSpec("failed_count", "最近失败", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("gitea", "Gitea", "development", "仓库数量、未读通知和最近更新。Forgejo 也可以用。", "gitea", "full", 3000, ("token",),
                 (FieldSpec("repository_count", "仓库", "number"),),
                 widgets=("status", "panel")),
    ProviderSpec("ollama", "Ollama", "ai", "模型清单、已载入的模型和占用的显存。", "ollama", "full", 11434, (),
                 (FieldSpec("model_count", "模型", "number"), FieldSpec("running_model_count", "已载入", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("open_webui", "Open WebUI", "ai", "Open WebUI HTTP 健康监控。", "health", "health", 8080, widgets=("status",)),
    ProviderSpec("anythingllm", "AnythingLLM", "ai", "AnythingLLM HTTP 健康监控。", "health", "health", 3001, widgets=("status",)),
    ProviderSpec("hbs3", "QNAP HBS 3", "qnap_apps", "QNAP HBS 3 应用入口健康监控；业务任务 API 以对应 QTS/应用版本的公开接口为准。", "health", "health", widgets=("status",)),
    ProviderSpec("qsync", "QNAP Qsync Central", "qnap_apps", "Qsync Central 应用入口健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("hybridmount", "QNAP HybridMount", "qnap_apps", "HybridMount 应用入口健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("qvpn", "QNAP QVPN Service", "qnap_apps", "QVPN Service 应用入口健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("qulog", "QNAP QuLog Center", "qnap_apps", "QuLog Center 应用入口健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("virtualization_station", "QNAP Virtualization Station", "qnap_apps", "Virtualization Station 应用入口健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("qvr", "QNAP QVR / Surveillance Station", "qnap_apps", "QVR 应用入口健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("qufirewall", "QNAP QuFirewall", "qnap_apps", "QuFirewall 应用入口健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("cloudflared", "Cloudflared", "network", "Cloudflare Tunnel 服务 HTTP 健康监控。", "health", "health", widgets=("status",)),
    ProviderSpec("traefik", "Traefik", "network", "路由、服务、中间件数量和出错的路由。", "traefik", "full", 8080, ("username", "password"),
                 (FieldSpec("router_count", "路由", "number"), FieldSpec("problem_count", "错误", "number")),
                 widgets=("status", "panel")),
    ProviderSpec("caddy", "Caddy", "network", "Caddy 管理端点或自定义健康地址监控。", "health", "health", 2019, widgets=("status",)),
    ProviderSpec("grafana", "Grafana", "operations", "Grafana 服务健康监控。", "health", "health", 3000, widgets=("status",)),
    ProviderSpec("prometheus", "Prometheus", "operations", "Prometheus 服务健康监控。", "health", "health", 9090, widgets=("status",)),
    ProviderSpec("netdata", "Netdata", "operations", "Netdata 服务健康监控。", "health", "health", 19999, widgets=("status",)),
    ProviderSpec("vaultwarden", "Vaultwarden", "security", "Vaultwarden 服务健康监控。", "health", "health", 80, widgets=("status",)),
    ProviderSpec("redis", "Redis", "database", "Redis HTTP Exporter 或自定义健康端点监控。", "health", "health", widgets=("status",)),
    ProviderSpec("postgresql", "PostgreSQL", "database", "PostgreSQL Exporter 或自定义健康端点监控。", "health", "health", widgets=("status",)),
    ProviderSpec("mariadb", "MariaDB", "database", "MariaDB Exporter 或自定义健康端点监控。", "health", "health", widgets=("status",)),
    ProviderSpec("mysql", "MySQL", "database", "MySQL Exporter 或自定义健康端点监控。", "health", "health", widgets=("status",)),
    ProviderSpec("komga", "Komga", "media", "漫画媒体库服务健康监控。", "health", "health", 25600, widgets=("status",)),
    ProviderSpec("kavita", "Kavita", "media", "漫画和电子书媒体库服务健康监控。", "health", "health", 5000, widgets=("status",)),
    ProviderSpec("calibre_web", "Calibre-Web", "media", "电子书管理服务健康监控。", "health", "health", 8083, widgets=("status",)),
    ProviderSpec("jellystat", "Jellystat", "media", "Jellyfin/Plex 使用统计服务健康监控。", "health", "health", 3000, widgets=("status",)),
    ProviderSpec("mealie", "Mealie", "home", "Mealie 服务健康监控。", "health", "health", 9000, widgets=("status",)),
    ProviderSpec("watchtower", "Watchtower", "operations", "Watchtower HTTP API 或自定义健康端点监控。", "health", "health", 8080, widgets=("status",)),
    ProviderSpec("code_server", "code-server", "development", "code-server 服务健康监控。", "health", "health", 8443, widgets=("status",)),
    ProviderSpec("homebridge", "Homebridge", "smart_home", "Homebridge 服务健康监控。", "health", "health", 8581, widgets=("status",)),
    ProviderSpec("node_red", "Node-RED", "automation", "Node-RED 服务健康监控。", "health", "health", 1880, widgets=("status",)),
    ProviderSpec("generic_http", "通用 HTTP 服务", "custom", "管理员配置 HTTP 健康地址和可选 JSON 数据地址，供未内置适配器的服务接入。", "health", "custom", auth_fields=("bearer_token", "username", "password"), widgets=("status", "custom_json")),
)

PROVIDER_BY_ID = {item.id: item for item in PROVIDERS}


def catalog_public() -> list[dict[str, Any]]:
    result = []
    for item in PROVIDERS:
        value = item.public_dict()
        existing = {field.get("key") for field in value.get("fields", [])}
        value["fields"] = [asdict(field) for field in COMMON_FIELDS if field.key not in existing] + value.get("fields", [])
        result.append(value)
    return result


def get_provider(provider_id: str) -> ProviderSpec:
    try:
        return PROVIDER_BY_ID[provider_id]
    except KeyError as exc:
        raise ValueError("unsupported_provider") from exc
