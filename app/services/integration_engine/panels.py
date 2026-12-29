"""Which services can show a panel on the home page, in the order the settings page lists them.

Only services with a stable interface and something worth looking at every day are here. A service that
would only say "online" is not: its container's tile already shows that.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PanelSpec:
    group: str
    help: str                          # where the key is found
    required: tuple[str, ...] = ()     # without these there is nothing to ask the service
    any_of: tuple[tuple[str, ...], ...] = ()  # or one of these sets
    app: str = ""                      # the keyword app_catalog knows it by, for the icon


GROUPS = (("media", "影音"), ("download", "下载"), ("files", "文件与照片"), ("home", "家居"), ("network", "网络"), ("tools", "监控与工具"))

PANELS: dict[str, PanelSpec] = {
    "emby": PanelSpec("media", "在 Emby 的“设置 → 高级 → API 密钥”里新建一个。", ("api_key",), app="emby"),
    "jellyfin": PanelSpec("media", "在 Jellyfin 的“控制台 → API 密钥”里新建一个。", ("api_key",), app="jellyfin"),
    "plex": PanelSpec("media", "令牌是 X-Plex-Token：在 Plex 网页里打开任意影片的“获取信息 → 查看 XML”，地址最后一段就是。", ("token",), app="plex"),
    "moviepilot_v3": PanelSpec("media", "在 MoviePilot 的“设定 → 系统”里，叫 API 令牌（API_TOKEN）。", ("api_key",), app="moviepilot"),
    "navidrome": PanelSpec("media", "填登录 Navidrome 的用户名和密码。", ("username", "password"), app="navidrome"),
    "subsonic": PanelSpec("media", "填登录这个音乐服务的用户名和密码。", ("username", "password"), app="qm-music"),
    "audiobookshelf": PanelSpec("media", "在 Audiobookshelf 的“设置 → API 密钥”里新建一个，用管理员账号。旧版本在“用户”里点开自己的账号可以看到令牌。", ("token",), app="audiobookshelf"),
    "sonarr": PanelSpec("media", "在 Sonarr 的“设置 → 通用 → 安全”里。", ("api_key",), app="sonarr"),
    "radarr": PanelSpec("media", "在 Radarr 的“设置 → 通用 → 安全”里。", ("api_key",), app="radarr"),
    "lidarr": PanelSpec("media", "在 Lidarr 的“设置 → 通用 → 安全”里。", ("api_key",), app="lidarr"),
    "readarr": PanelSpec("media", "在 Readarr 的“设置 → 通用 → 安全”里。", ("api_key",), app="readarr"),
    "prowlarr": PanelSpec("media", "在 Prowlarr 的“设置 → 通用 → 安全”里。", ("api_key",), app="prowlarr"),
    "jackett": PanelSpec("media", "在 Jackett 首页的右上角，叫 API Key。", ("api_key",), app="jackett"),
    "jellyseerr": PanelSpec("media", "在“设置 → 通用”里，叫 API 密钥。", ("api_key",), app="jellyseerr"),
    "overseerr": PanelSpec("media", "在“设置 → 通用”里，叫 API 密钥。", ("api_key",), app="overseerr"),
    "nextemby": PanelSpec("media", "填 Emby 的 API 密钥。", ("api_key",), app="nextemby"),
    "novaemby": PanelSpec("media", "填 Emby 的 API 密钥。", ("api_key",), app="novaemby"),
    "qbittorrent": PanelSpec("download", "填 qBittorrent 网页界面的用户名和密码。对局域网免登录的，可以都留空。", app="qbittorrent"),
    "transmission": PanelSpec("download", "填 Transmission 网页界面的用户名和密码，没有设置密码就留空。", app="transmission"),
    "aria2": PanelSpec("download", "填启动 Aria2 时设的 RPC 密钥，没有设就留空。", app="aria2"),
    "metube": PanelSpec("download", "MeTube 没有账号，直接打开就行。", app="metube"),
    "ytdlp_webui": PanelSpec("download", "没有给 yt-dlp WebUI 设密码的，直接打开就行；设了就填用户名和密码。", app="yt-dlp-webui"),
    "sabnzbd": PanelSpec("download", "在 SABnzbd 的“配置 → 常规”里，叫 API 密钥。", ("api_key",), app="sabnzbd"),
    "nzbget": PanelSpec("download", "填 NZBGet 的控制用户名和密码。", ("username", "password"), app="nzbget"),
    "openlist": PanelSpec("files", "填管理员的用户名和密码；或者填“管理 → 设置 → 其他”里的令牌。", any_of=(("token",), ("username", "password")), app="openlist"),
    "clouddrive2": PanelSpec("files", "在 CloudDrive2 的“设置 → API 令牌”里新建一个。", ("token",), app="clouddrive2"),
    "immich": PanelSpec("files", "在 Immich 的“账户设置 → API 密钥”里新建一个。用管理员的密钥可以看到全部用户的数量。", ("api_key",), app="immich"),
    "syncthing": PanelSpec("files", "在 Syncthing 的“操作 → 设置 → 常规”里，叫 API 密钥。", ("api_key",), app="syncthing"),
    "nextcloud": PanelSpec("files", "填管理员用户名和“设置 → 安全”里新建的应用密码。", any_of=(("token",), ("username", "password")), app="nextcloud"),
    "paperless_ngx": PanelSpec("files", "在 Paperless 右上角的“我的资料”里，叫 API 认证令牌。", ("token",), app="paperless-ngx"),
    "home_assistant": PanelSpec("home", "在 Home Assistant 左下角的个人资料里，“安全 → 长期访问令牌”新建一个。", ("token",), app="home-assistant"),
    "frigate": PanelSpec("home", "Frigate 的 5000 端口不用密码，直接打开就行。", app="frigate"),
    "adguard_home": PanelSpec("network", "填登录 AdGuard Home 的用户名和密码，没有设密码就留空。", app="adguardhome"),
    "pihole": PanelSpec("network", "6.x 填网页密码，或者“设置 → 网页界面”里的应用密码；5.x 填“设置 → API”里的令牌。", ("password",), app="pihole"),
    "lucky": PanelSpec("network", "在 Lucky 的“设置”里打开并复制 OpenToken。", ("token",), app="lucky"),
    "npm": PanelSpec("network", "填登录 Nginx Proxy Manager 的邮箱和密码。开了两步验证的账号不行，请另建一个只读账号。", ("username", "password"), app="nginx-proxy-manager"),
    "traefik": PanelSpec("network", "控制台没有设密码的，直接打开就行；设了就填用户名和密码。", app="traefik"),
    "uptime_kuma": PanelSpec("tools", "在 Uptime Kuma 的“设置 → API 密钥”里新建一个。", ("api_key",), app="uptime-kuma"),
    "scrutiny": PanelSpec("tools", "Scrutiny 没有账号，直接打开就行。", app="scrutiny"),
    "portainer": PanelSpec("tools", "在 Portainer 右上角“我的账户 → 访问令牌”里新建一个。", ("api_key",), app="portainer"),
    "nezha": PanelSpec("tools", "V1 填个人访问令牌（nzp_ 开头）或账号密码，V0 填 API Token。", any_of=(("token",), ("username", "password")), app="nezha"),
    "qinglong": PanelSpec("tools", "在青龙的“系统设置 → 应用设置”里新建应用，权限选“定时任务”。", ("client_id", "client_secret"), app="qinglong"),
    "gitea": PanelSpec("tools", "在“设置 → 应用 → 管理访问令牌”里新建一个，给仓库和通知的读取权限。", ("token",), app="gitea"),
    "n8n": PanelSpec("tools", "在 n8n 的“Settings → n8n API”里新建一个。", ("api_key",), app="n8n"),
    "ollama": PanelSpec("tools", "Ollama 没有账号，直接打开就行。", app="ollama"),
}


def ready(provider_id: str, credentials: dict) -> bool:
    """Whether everything the service must be told is there."""
    spec = PANELS.get(provider_id)
    if spec is None:
        return True

    def given(names: tuple[str, ...]) -> bool:
        return all(str(credentials.get(name) or "").strip() for name in names)

    return given(spec.required) and (not spec.any_of or any(given(names) for names in spec.any_of))
