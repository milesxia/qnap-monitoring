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
    ProviderSpec("emby", "Emby", "media", "媒体服务器状态、版本、媒体库数量和当前播放会话。", "emby", "full", 8096, ("api_key",),
                 (FieldSpec("library_count", "媒体库数量", "number"), FieldSpec("active_sessions", "当前播放会话", "number"), FieldSpec("transcoding_sessions", "转码会话", "number")),
                 widgets=("status", "media_libraries", "playing_sessions"), docs_url="https://dev.emby.media/doc/restapi/index.html"),
    ProviderSpec("jellyfin", "Jellyfin", "media", "媒体服务器状态、版本、媒体库数量和当前播放会话。", "jellyfin", "full", 8096, ("api_key",),
                 (FieldSpec("library_count", "媒体库数量", "number"), FieldSpec("active_sessions", "当前播放会话", "number")), widgets=("status", "media_libraries", "playing_sessions")),
    ProviderSpec("plex", "Plex", "media", "Plex Media Server 身份、媒体库和播放会话。", "plex", "full", 32400, ("token",),
                 (FieldSpec("library_count", "媒体库数量", "number"), FieldSpec("active_sessions", "当前播放会话", "number")), widgets=("status", "media_libraries", "playing_sessions")),
    ProviderSpec("nextemby", "NextEmby", "media", "通过 Emby 兼容接口读取版本、媒体数量和当前播放；NextEmby 自己的流量、秒传等数据没有公开接口，不读取。", "emby_compatible", "partial", 8091, ("api_key",),
                 (FieldSpec("version", "版本"), FieldSpec("active_sessions", "当前播放会话", "number"), FieldSpec("media_total_items", "媒体数量", "number")),
                 widgets=("status", "playing_sessions"), docs_url="https://wiki.nextemby.com/"),
    ProviderSpec("novaemby", "NovaEmby", "media", "通过 Emby 兼容接口读取版本、媒体数量和当前播放。", "emby_compatible", "partial", 8096, ("api_key",),
                 (FieldSpec("version", "版本"), FieldSpec("active_sessions", "当前播放会话", "number"), FieldSpec("media_total_items", "媒体数量", "number")),
                 widgets=("status", "playing_sessions")),
    ProviderSpec("audiobookshelf", "Audiobookshelf", "media", "有声书服务状态和媒体库概况。", "audiobookshelf", "full", 13378, ("token",), widgets=("status", "libraries")),
    ProviderSpec("navidrome", "Navidrome", "media", "音乐服务器健康状态和版本信息。", "health", "health", 4533, widgets=("status",)),
    ProviderSpec("qbittorrent", "qBittorrent", "download", "下载/做种速度、任务統計、任務列表及安全的单任务操作。", "qbittorrent", "full", 8080, ("username", "password"),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("upload_speed", "上传速度", "number", "B/s"), FieldSpec("torrent_count", "任务总数", "number"), FieldSpec("downloading_count", "下载中", "number"), FieldSpec("seeding_count", "做种中", "number")),
                 ("pause", "resume", "recheck", "delete"), ("status", "transfer", "torrent_queue"), "https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29"),
    ProviderSpec("transmission", "Transmission", "download", "下载/上传速率、任务状态及单任务启停和校验。", "transmission", "full", 9091, ("username", "password"),
                 (FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("upload_speed", "上传速度", "number", "B/s"), FieldSpec("torrent_count", "任务总数", "number")),
                 ("pause", "resume", "verify", "delete"), ("status", "transfer", "torrent_queue")),
    ProviderSpec("sabnzbd", "SABnzbd", "download", "Usenet 下载队列、速度和队列状态。", "sabnzbd", "full", 8080, ("api_key",), widgets=("status", "transfer", "queue")),
    ProviderSpec("nzbget", "NZBGet", "download", "NZBGet JSON-RPC 下载队列、速度和剩余数据。", "nzbget", "full", 6789, ("username", "password"), widgets=("status", "transfer", "queue")),
    ProviderSpec("moviepilot_v3", "MoviePilot", "media_automation", "媒体统计、存储、下载任务、订阅和整理记录；V2 和 V3 都可以，密钥是 MoviePilot 设置里的 API Token。", "moviepilot_v3", "full", 3001, ("api_key",),
                 (FieldSpec("movie_count", "电影数量", "number"), FieldSpec("tv_count", "电视剧数量", "number"), FieldSpec("download_count", "下载任务", "number"), FieldSpec("subscribe_count", "订阅数量", "number"), FieldSpec("transfer_queue_count", "整理队列", "number")),
                 widgets=("status", "media_statistics", "download_queue", "subscriptions", "transfer_queue", "playing"), docs_url="https://api.movie-pilot.org/"),
    ProviderSpec("symedia", "Symedia", "media_automation", "Symedia 官方公开资料未提供可作为稳定监控契约的通用业务 API；本适配器提供可配置 HTTP 健康检查。", "health", "health", 8095, widgets=("status",), docs_url="https://wiki.symedia.top/"),
    ProviderSpec("sonarr", "Sonarr", "servarr", "电视剧管理、队列和订阅统计。", "servarr", "full", 8989, ("api_key",), widgets=("status", "queue", "library")),
    ProviderSpec("radarr", "Radarr", "servarr", "电影管理、队列和媒体库统计。", "servarr", "full", 7878, ("api_key",), widgets=("status", "queue", "library")),
    ProviderSpec("prowlarr", "Prowlarr", "servarr", "索引器状态和系统状态。", "servarr", "full", 9696, ("api_key",), widgets=("status", "indexers")),
    ProviderSpec("lidarr", "Lidarr", "servarr", "音乐管理和下载队列。", "servarr", "full", 8686, ("api_key",), widgets=("status", "queue", "library")),
    ProviderSpec("readarr", "Readarr", "servarr", "图书管理和下载队列。", "servarr", "full", 8787, ("api_key",), widgets=("status", "queue", "library")),
    ProviderSpec("bazarr", "Bazarr", "servarr", "字幕服务健康状态；按安装版本开放的 API 能力提供基础监控。", "health", "health", 6767, widgets=("status",)),
    ProviderSpec("jellyseerr", "Jellyseerr", "media_automation", "媒体请求服务状态和请求统计。", "jellyseerr", "full", 5055, ("api_key",), widgets=("status", "requests")),
    ProviderSpec("overseerr", "Overseerr", "media_automation", "媒体请求服务状态和请求统计。", "jellyseerr", "full", 5055, ("api_key",), widgets=("status", "requests")),
    ProviderSpec("immich", "Immich", "photo", "照片服务状态、版本和服务器统计。", "immich", "full", 2283, ("api_key",), widgets=("status", "photo_statistics")),
    ProviderSpec("syncthing", "Syncthing", "file", "同步服务状态、设备连接和文件夹同步统计。", "syncthing", "full", 8384, ("api_key",), widgets=("status", "devices", "folders")),
    ProviderSpec("nextcloud", "Nextcloud", "file", "Nextcloud OCS Server Info 服务器概况。", "nextcloud", "full", 80, ("username", "password"), widgets=("status", "server_info")),
    ProviderSpec("paperless_ngx", "Paperless-ngx", "file", "文档管理服务状态和文档总数。", "paperless", "full", 8000, ("token",), widgets=("status", "documents")),
    ProviderSpec("clouddrive2", "CloudDrive2", "storage", "通过 CloudDrive2 的 gRPC 接口读取版本、上传下载和复制任务数量；需要在 CloudDrive2 设置里创建 API 令牌。", "clouddrive2", "partial", 19798, ("token",),
                 (FieldSpec("version", "版本"), FieldSpec("download_count", "下载任务", "number"), FieldSpec("upload_count", "上传任务", "number"),
                  FieldSpec("copy_task_count", "复制任务", "number"), FieldSpec("has_update", "有新版本", "status")),
                 widgets=("status", "transfer"), docs_url="https://www.clouddrive2.com/api/"),
    ProviderSpec("openlist", "OpenList", "storage", "OpenList（以及 AList v3）的版本；填管理员令牌或账号后还会检查每个存储是否正常。", "openlist", "full", 5244, ("token", "username", "password"),
                 (FieldSpec("version", "版本"), FieldSpec("storage_count", "存储数量", "number"), FieldSpec("storage_error_count", "异常存储", "number"),
                  FieldSpec("storage_disabled_count", "已停用存储", "number")),
                 widgets=("status", "storages"), docs_url="https://doc.oplist.org/"),
    ProviderSpec("synology_dsm", "群晖 DSM", "nas", "通过 DSM Web API 读取型号、系统版本、CPU、内存、网速、温度和存储空间。开启了两步验证的账号无法登录，请单独建一个只读管理员账号。", "synology_dsm", "full", 5001, ("username", "password"),
                 (FieldSpec("model", "型号"), FieldSpec("firmware", "系统版本"), FieldSpec("cpu_percent", "CPU 使用率", "percent", "%"),
                  FieldSpec("memory_percent", "内存使用率", "percent", "%"), FieldSpec("volume_used_percent", "存储使用率", "percent", "%"),
                  FieldSpec("volume_problem_count", "异常存储空间", "number"), FieldSpec("system_temperature", "系统温度", "number", "°C"),
                  FieldSpec("download_speed", "下载速度", "number", "B/s"), FieldSpec("upload_speed", "上传速度", "number", "B/s")),
                 widgets=("status", "system", "storage", "network"), docs_url="https://global.download.synology.com/download/Document/Software/DeveloperGuide/Os/DSM/All/enu/DSM_Login_Web_API_Guide_enu.pdf"),
    ProviderSpec("nezha", "哪吒监控", "operations", "哪吒监控面板里的服务器总数、在线数、平均 CPU 和总网速。V1 用个人访问令牌（nzp_ 开头）或账号密码，V0 用 API Token。", "nezha", "full", 8008, ("token", "username", "password"),
                 (FieldSpec("server_count", "服务器", "number"), FieldSpec("online_count", "在线", "number"), FieldSpec("offline_count", "离线", "number"),
                  FieldSpec("average_cpu", "平均 CPU", "percent", "%"), FieldSpec("net_in_speed", "总下行", "number", "B/s"), FieldSpec("net_out_speed", "总上行", "number", "B/s")),
                 widgets=("status", "servers"), docs_url="https://nezha.wiki/guide/api.html"),
    ProviderSpec("minio", "MinIO", "storage", "读取 MinIO Prometheus 集群指标端点。", "minio", "full", 9000, widgets=("status", "metrics")),
    ProviderSpec("adguard_home", "AdGuard Home", "network", "DNS 服务状态和统计信息。", "adguard", "full", 3000, ("username", "password"), widgets=("status", "dns_statistics")),
    ProviderSpec("pihole", "Pi-hole", "network", "Pi-hole 服务 HTTP 健康监控；API 认证按安装版本扩展。", "health", "health", 80, ("password",)),
    ProviderSpec("npm", "Nginx Proxy Manager", "network", "反向代理管理服务健康监控。", "health", "health", 81, widgets=("status",)),
    ProviderSpec("lucky", "Lucky", "network", "Lucky 反向代理服务健康监控。", "health", "health", 16601, widgets=("status",)),
    ProviderSpec("portainer", "Portainer", "operations", "Portainer 服务状态及端点数量。", "portainer", "full", 9000, ("api_key",), widgets=("status", "endpoints")),
    ProviderSpec("uptime_kuma", "Uptime Kuma", "operations", "Uptime Kuma HTTP 健康监控；Socket.IO 业务事件后续扩展。", "health", "health", 3001, widgets=("status",)),
    ProviderSpec("docker_panel", "Docker-Panel", "operations", "Docker-Panel 面板 HTTP 可达性监控。当前仅提供只读健康检查，不执行面板管理操作。", "health", "health", None, widgets=("status",)),
    ProviderSpec("home_assistant", "Home Assistant", "smart_home", "Home Assistant REST 状态和实体概况。", "home_assistant", "full", 8123, ("token",), widgets=("status", "entities")),
    ProviderSpec("frigate", "Frigate", "smart_home", "Frigate 版本、摄像头和检测统计。", "frigate", "full", 5000, widgets=("status", "cameras", "detectors")),
    ProviderSpec("n8n", "n8n", "automation", "工作流数量和启用状态。", "n8n", "full", 5678, ("api_key",), widgets=("status", "workflows")),
    ProviderSpec("gitea", "Gitea", "development", "Gitea 版本和基础服务状态。", "gitea", "full", 3000, ("token",), widgets=("status", "repositories")),
    ProviderSpec("ollama", "Ollama", "ai", "本地模型服务版本、模型清单和运行中模型。", "ollama", "full", 11434, widgets=("status", "models", "running_models")),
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
    ProviderSpec("traefik", "Traefik", "network", "Traefik Dashboard / Ping 健康监控。", "health", "health", 8080, widgets=("status",)),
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
