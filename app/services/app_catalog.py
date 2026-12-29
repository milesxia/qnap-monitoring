"""Recognises well-known container apps by image or name.

Automatic cards use it for three things: which group a container belongs to
(影音, 下载, ...), which icon to show, and how to spell the app's name. An
unknown container simply returns None and the caller falls back to the
Compose project name.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

# Purpose: (group name, position on the home page, fallback colour).
PURPOSES: dict[str, tuple[str, int, str]] = {
    "media": ("影音", 10, "#7b5bb5"),
    "cloud": ("网盘与相册", 20, "#2b7bb8"),
    "home": ("家居", 30, "#2d8fae"),
    "download": ("下载", 40, "#2f6fc0"),
    "network": ("网络", 50, "#4c7f5b"),
    "ai": ("AI", 60, "#8a5a9e"),
    "tools": ("工具", 70, "#4b6b8a"),
    "monitor": ("监控", 80, "#3c8f62"),
    "database": ("数据库", 90, "#66727b"),
}
OTHER_GROUP = ("其他", 200, "#5b6b78")

# (keyword, name to show, purpose, built-in icon or None). The keyword is
# matched against the last part of the image and against the container name;
# longer keywords win, so "nginx-proxy-manager" beats "nginx".
_APPS: tuple[tuple[str, str, str, str | None], ...] = (
    ("jellyfin", "Jellyfin", "media", "jellyfin"), ("emby", "Emby", "media", "emby"), ("embyserver", "Emby", "media", "emby"),
    ("nextemby", "NextEmby", "media", "emby"), ("novaemby", "NovaEmby", "media", "emby"), ("plex", "Plex", "media", "plex"), ("pms-docker", "Plex", "media", "plex"),
    ("sonarr", "Sonarr", "media", "sonarr"), ("radarr", "Radarr", "media", "radarr"), ("prowlarr", "Prowlarr", "media", "prowlarr"),
    ("lidarr", "Lidarr", "media", None), ("readarr", "Readarr", "media", None), ("bazarr", "Bazarr", "media", None), ("jackett", "Jackett", "media", None),
    ("jellyseerr", "Jellyseerr", "media", None), ("overseerr", "Overseerr", "media", None), ("jellystat", "Jellystat", "media", None), ("tautulli", "Tautulli", "media", None),
    ("moviepilot", "MoviePilot", "media", None), ("symedia", "Symedia", "media", None), ("nas-tools", "NAStool", "media", None), ("nastool", "NAStool", "media", None),
    ("navidrome", "Navidrome", "media", "navidrome"), ("qm-music", "QM-Music", "media", None), ("gonic", "Gonic", "media", None), ("airsonic", "Airsonic", "media", None), ("airsonic-advanced", "Airsonic", "media", None), ("seerr", "Seerr", "media", None), ("daoliyu-music", "道理鱼音乐", "media", None), ("solara-music", "Solara", "media", None), ("subgen", "Subgen", "media", None), ("lyricflow", "LyricFlow", "media", None), ("sqmusic", "SQMusic", "media", None), ("sqmusic-main", "SQMusic", "media", None), ("sqmusic-web", "SQMusic Web", "media", None), ("reader", "阅读", "media", None), ("readerwebview", "阅读 WebView", "media", None), ("audiobookshelf", "Audiobookshelf", "media", None), ("komga", "Komga", "media", None), ("kavita", "Kavita", "media", None),
    ("calibre-web", "Calibre-Web", "media", None), ("calibre", "Calibre", "media", None), ("music-tag", "音乐标签", "media", None), ("xiaomusic", "XiaoMusic", "media", None), ("tvheadend", "Tvheadend", "media", None),
    ("chinesesubfinder", "ChineseSubFinder", "media", None), ("metatube", "MetaTube", "media", None), ("tinymediamanager", "tinyMediaManager", "media", None), ("iyuuplus", "IYUU Plus", "media", None), ("cookiecloud", "CookieCloud", "media", None),
    ("qbittorrent", "qBittorrent", "download", "qbittorrent"), ("qbittorrent-nox", "qBittorrent", "download", "qbittorrent"), ("qbittorrentee", "qBittorrent", "download", "qbittorrent"), ("transmission", "Transmission", "download", "transmission"), ("transmission-openvpn", "Transmission", "download", "transmission"),
    ("metube", "MeTube", "download", None), ("playlistdl", "PlaylistDL", "download", None), ("yt-dlp-webui", "yt-dlp WebUI", "download", None), ("yt-dlp-web-ui", "yt-dlp WebUI", "download", None), ("telegram-media-downloader", "Telegram 下载", "download", None), ("aria2", "Aria2", "download", None), ("aria2-pro", "Aria2", "download", None), ("ariang", "AriaNg", "download", None), ("sabnzbd", "SABnzbd", "download", None), ("nzbget", "NZBGet", "download", None),
    ("thunder", "迅雷", "download", None), ("xunlei", "迅雷", "download", None), ("rutorrent", "ruTorrent", "download", None), ("deluge", "Deluge", "download", None), ("pyload", "pyLoad", "download", None), ("flaresolverr", "FlareSolverr", "download", None), ("vertex", "Vertex", "download", None), ("autobrr", "autobrr", "download", None),
    ("immich", "Immich", "cloud", "immich"), ("immich-server", "Immich", "cloud", "immich"), ("immich-machine-learning", "Immich 机器学习", "cloud", "immich"), ("photoprism", "PhotoPrism", "cloud", "photoprism"), ("mt-photos", "MT Photos", "cloud", None),
    ("nextcloud", "Nextcloud", "cloud", "nextcloud"), ("alist", "AList", "cloud", None), ("openlist", "OpenList", "cloud", None), ("clouddrive2", "CloudDrive2", "cloud", None), ("clouddrive", "CloudDrive2", "cloud", None),
    ("syncthing", "Syncthing", "cloud", "syncthing"), ("minio", "MinIO", "cloud", "minio"), ("filebrowser", "File Browser", "cloud", None), ("seafile", "Seafile", "cloud", None), ("resilio-sync", "Resilio Sync", "cloud", None), ("webdav", "WebDAV", "cloud", None), ("kodbox", "可道云", "cloud", None), ("cloudreve", "Cloudreve", "cloud", None), ("duplicati", "Duplicati", "cloud", None), ("verysync", "微力同步", "cloud", None), ("rclone", "Rclone", "cloud", None),
    ("home-assistant", "Home Assistant", "home", "home-assistant"), ("homeassistant", "Home Assistant", "home", "home-assistant"), ("node-red", "Node-RED", "home", "node-red"), ("homebridge", "Homebridge", "home", "homebridge"),
    ("frigate", "Frigate", "home", "frigate"), ("zigbee2mqtt", "Zigbee2MQTT", "home", None), ("eclipse-mosquitto", "Mosquitto", "home", None), ("mosquitto", "Mosquitto", "home", None), ("esphome", "ESPHome", "home", None), ("miloco", "Miloco", "home", None), ("scrypted", "Scrypted", "home", None),
    ("adguardhome", "AdGuard Home", "network", "adguard-home"), ("adguard", "AdGuard Home", "network", "adguard-home"), ("pihole", "Pi-hole", "network", "pi-hole"), ("pi-hole", "Pi-hole", "network", "pi-hole"), ("lucky", "Lucky", "network", "lucky"),
    ("nginx-proxy-manager", "Nginx Proxy Manager", "network", "nginx-proxy-manager"), ("nginx-ui", "Nginx UI", "network", "nginx"), ("nginx", "Nginx", "network", "nginx"), ("traefik", "Traefik", "network", "traefik"), ("caddy", "Caddy", "network", "caddy"), ("cloudflared", "Cloudflared", "network", "cloudflared"),
    ("ddns-go", "DDNS-GO", "network", None), ("frpc", "frpc", "network", None), ("frps", "frps", "network", None), ("tailscale", "Tailscale", "network", None), ("zerotier", "ZeroTier", "network", None), ("wg-easy", "WireGuard Easy", "network", None), ("wireguard", "WireGuard", "network", None), ("mosdns", "MosDNS", "network", None), ("smartdns", "SmartDNS", "network", None), ("natter", "Natter", "network", None), ("easytier", "EasyTier", "network", None), ("speedtest", "Speedtest", "network", None), ("librespeed", "LibreSpeed", "network", None),
    ("ollama", "Ollama", "ai", None), ("open-webui", "Open WebUI", "ai", None), ("anythingllm", "AnythingLLM", "ai", None), ("lobe-chat", "LobeChat", "ai", None), ("one-api", "One API", "ai", None), ("new-api", "New API", "ai", None), ("dify", "Dify", "ai", None), ("comfyui", "ComfyUI", "ai", None), ("stable-diffusion-webui", "Stable Diffusion", "ai", None), ("chatgpt-next-web", "NextChat", "ai", None),
    ("portainer", "Portainer", "tools", "portainer"), ("portainer-ce", "Portainer", "tools", "portainer"), ("docker-panel", "Docker-Panel", "tools", "docker"), ("dockge", "Dockge", "tools", "docker"), ("watchtower", "Watchtower", "tools", "watchtower"), ("vaultwarden", "Vaultwarden", "tools", "vaultwarden"), ("bitwarden", "Vaultwarden", "tools", "vaultwarden"),
    ("gitea", "Gitea", "tools", "gitea"), ("forgejo", "Forgejo", "tools", "gitea"), ("gitlab", "GitLab", "tools", "gitlab"), ("gitlab-ce", "GitLab", "tools", "gitlab"), ("code-server", "code-server", "tools", None), ("paperless-ngx", "Paperless", "tools", None), ("paperless", "Paperless", "tools", None), ("n8n", "n8n", "tools", None), ("memos", "Memos", "tools", None), ("trilium", "Trilium", "tools", None), ("joplin", "Joplin", "tools", None), ("siyuan", "思源笔记", "tools", None), ("wizserver", "为知笔记", "tools", None),
    ("sun-panel", "Sun-Panel", "tools", None), ("webssh", "WebSSH", "tools", None), ("homepage", "Homepage", "tools", None), ("homarr", "Homarr", "tools", None), ("heimdall", "Heimdall", "tools", None), ("qinglong", "青龙", "tools", None), ("changedetection.io", "changedetection.io", "tools", None), ("rsshub", "RSSHub", "tools", None), ("freshrss", "FreshRSS", "tools", None), ("miniflux", "Miniflux", "tools", None), ("wewe-rss", "WeWe RSS", "tools", None), ("it-tools", "IT Tools", "tools", None), ("stirling-pdf", "Stirling PDF", "tools", None), ("s-pdf", "Stirling PDF", "tools", None), ("excalidraw", "Excalidraw", "tools", None), ("drawio", "draw.io", "tools", None), ("halo", "Halo", "tools", None), ("wordpress", "WordPress", "tools", None), ("mealie", "Mealie", "tools", None), ("firefox", "Firefox", "tools", None), ("chromium", "Chromium", "tools", None), ("onlyoffice", "ONLYOFFICE", "tools", None), ("documentserver", "ONLYOFFICE", "tools", None), ("gotify", "Gotify", "tools", None), ("ntfy", "ntfy", "tools", None), ("vocechat-server", "VoceChat", "tools", None), ("actual-server", "Actual", "tools", None),
    ("uptime-kuma", "Uptime Kuma", "monitor", "uptime-kuma"), ("grafana", "Grafana", "monitor", "grafana"), ("prometheus", "Prometheus", "monitor", "prometheus"), ("netdata", "Netdata", "monitor", "netdata"), ("nezha", "哪吒监控", "monitor", None), ("beszel", "Beszel", "monitor", None), ("glances", "Glances", "monitor", None), ("dozzle", "Dozzle", "monitor", None), ("cadvisor", "cAdvisor", "monitor", None), ("scrutiny", "Scrutiny", "monitor", None), ("influxdb", "InfluxDB", "monitor", None),
    ("postgres", "PostgreSQL", "database", "postgresql"), ("postgresql", "PostgreSQL", "database", "postgresql"), ("mariadb", "MariaDB", "database", "mariadb"), ("mysql", "MySQL", "database", "mysql"), ("redis", "Redis", "database", "redis"), ("valkey", "Valkey", "database", "redis"), ("mongo", "MongoDB", "database", "mongodb"), ("mongodb", "MongoDB", "database", "mongodb"), ("phpmyadmin", "phpMyAdmin", "database", None), ("adminer", "Adminer", "database", None), ("pgadmin4", "pgAdmin", "database", None),
)
_BY_KEY = {key: (name, purpose, icon) for key, name, purpose, icon in _APPS}
_KEYS = sorted(_BY_KEY, key=len, reverse=True)
_WORD = {key: re.compile(rf"(?:^|[^a-z0-9]){re.escape(key)}(?:$|[^a-z])") for key in _KEYS}


# Apps whose own figures the panel can show: the title above -> the kind of connection.
PROVIDERS = {"Emby": "emby", "Jellyfin": "jellyfin", "Plex": "plex", "NextEmby": "nextemby", "NovaEmby": "novaemby", "MoviePilot": "moviepilot_v3",
             "Navidrome": "navidrome", "QM-Music": "subsonic", "Gonic": "subsonic", "Airsonic": "subsonic", "Audiobookshelf": "audiobookshelf",
             "Sonarr": "sonarr", "Radarr": "radarr", "Lidarr": "lidarr", "Readarr": "readarr", "Prowlarr": "prowlarr", "Jackett": "jackett",
             "Jellyseerr": "jellyseerr", "Overseerr": "overseerr", "Seerr": "jellyseerr", "qBittorrent": "qbittorrent", "Transmission": "transmission", "Aria2": "aria2",
             "MeTube": "metube", "yt-dlp WebUI": "ytdlp_webui", "SABnzbd": "sabnzbd", "NZBGet": "nzbget", "OpenList": "openlist", "AList": "openlist",
             "CloudDrive2": "clouddrive2", "Immich": "immich", "Syncthing": "syncthing", "Nextcloud": "nextcloud", "Paperless": "paperless_ngx",
             "Home Assistant": "home_assistant", "Frigate": "frigate", "AdGuard Home": "adguard_home", "Pi-hole": "pihole", "Lucky": "lucky",
             "Nginx Proxy Manager": "npm", "Traefik": "traefik", "Uptime Kuma": "uptime_kuma", "Scrutiny": "scrutiny", "Portainer": "portainer",
             "哪吒监控": "nezha", "青龙": "qinglong", "Gitea": "gitea", "Forgejo": "gitea", "n8n": "n8n", "Ollama": "ollama"}


def provider_of(name: Any, image: Any = "") -> str | None:
    return PROVIDERS.get((match(name, image) or {}).get("title", ""))


def image_repository(image: Any) -> str:
    """"ghcr.io/linuxserver/jellyfin:10.9@sha256:..." -> "ghcr.io/linuxserver/jellyfin"."""
    text = str(image or "").strip().lower().split("@", 1)[0]
    head, _, last = text.rpartition("/")
    last = last.split(":", 1)[0]
    return f"{head}/{last}" if head else last


def match(name: Any, image: Any = "") -> dict[str, Any] | None:
    """The known app behind a container, or None. The image is asked first:
    a container called "media" that runs jellyfin/jellyfin is Jellyfin."""
    repository = image_repository(image)
    last = repository.rpartition("/")[2]
    label = str(name or "").strip().lower().replace("_", "-").replace(" ", "-")
    found = None
    if last in _BY_KEY:
        found = last
    else:
        for text in (last, label):
            found = next((key for key in _KEYS if text and _WORD[key].search(text)), None)
            if found:
                break
    if not found:
        return None
    title, purpose, icon = _BY_KEY[found]
    return {"app": found, "title": title, "purpose": purpose, "icon_ref": f"builtin:{icon}" if icon else None}


def purpose_group(purpose: str) -> tuple[str, int]:
    name, order, _color = PURPOSES.get(purpose, OTHER_GROUP)
    return name, order


@lru_cache(maxsize=1)
def _icon_colors() -> dict[str, str]:
    path = Path(__file__).resolve().parents[1] / "assets" / "navigation-icons" / "catalog.json"
    try:
        icons = json.loads(path.read_text(encoding="utf-8"))["icons"]
    except (OSError, ValueError, KeyError):
        return {}
    return {str(item.get("id")): str(item.get("brand_color") or "") for item in icons}


def look(card: dict[str, Any]) -> dict[str, Any]:
    """How a card's icon is drawn: built-in icons are one-colour shapes shown
    on their brand colour; cards without an icon get a drawing for their purpose."""
    settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
    link = settings.get("container") if isinstance(settings.get("container"), dict) else {}
    auto = settings.get("auto") if isinstance(settings.get("auto"), dict) else {}
    reference = str(card.get("icon_ref") or "")
    if reference.startswith("builtin:"):
        color = _icon_colors().get(reference[8:]) or OTHER_GROUP[2]
        return {"shape": reference[8:], "color": color}
    is_container = card.get("card_type") == "container" or bool(link)
    known = match(link.get("name") or card.get("title"), auto.get("image") or "") if is_container else None
    purpose = auto.get("purpose") or settings.get("purpose") or (known or {}).get("purpose")
    if not is_container and not purpose:
        return {"glyph": "site", "color": "#4b5b6b"}
    color = PURPOSES.get(purpose, OTHER_GROUP)[2]
    return {"glyph": purpose if purpose in PURPOSES else "container", "color": color}


def container_look(container: dict[str, Any]) -> dict[str, Any]:
    """The same icon for a container in the container list as on the home page."""
    names = container.get("names")
    name = str(names[0] if isinstance(names, list) and names else container.get("name") or "").lstrip("/")
    known = match(name, container.get("image") or "") or {}
    if known.get("icon_ref"):
        return look({"icon_ref": known["icon_ref"]})
    return look({"card_type": "container", "title": name, "settings": {"auto": {"image": container.get("image") or ""}}})
