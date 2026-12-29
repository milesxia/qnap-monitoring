"""Addresses the way people copy them, made into what a service is asked at."""
from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

HTTPS_PORTS = {443, 5001, 8443, 8920, 9443}
# Pages of the services' own web interfaces. What people copy from the browser ends in one of these.
_PAGES: dict[str, tuple[str, ...]] = {
    "emby": ("/web/index.html", "/web", "/emby"), "nextemby": ("/web/index.html", "/web", "/emby"), "novaemby": ("/web/index.html", "/web", "/emby"),
    "jellyfin": ("/web/index.html", "/web"), "plex": ("/web/index.html", "/web"), "transmission": ("/transmission/web/index.html", "/transmission/web", "/transmission/rpc", "/transmission"),
    "jackett": ("/ui/dashboard", "/ui/login"), "navidrome": ("/app",), "subsonic": ("/app",), "adguard_home": ("/login.html",), "pihole": ("/admin/index.php", "/admin/login.php", "/admin/login", "/admin"),
    "openlist": ("/@login", "/@manage"), "npm": ("/login", "/nginx/proxy"), "gitea": ("/user/login",), "uptime_kuma": ("/dashboard",), "home_assistant": ("/lovelace/0", "/lovelace", "/auth/authorize"),
    "immich": ("/auth/login", "/photos"), "n8n": ("/signin", "/home/workflows"), "traefik": ("/dashboard",), "nextcloud": ("/index.php/login", "/login", "/index.php"), "scrutiny": ("/web/dashboard", "/web"),
    "syncthing": (), "metube": (), "moviepilot_v3": ("/login",), "qbittorrent": (), "sabnzbd": (),
}
_WIDE = str.maketrans({"：": ":", "／": "/", "．": ".", "。": ".", "　": " "})


def tidy_address(provider_id: str, raw: str) -> str:
    """Adds a missing http://, drops #/… and ?…, and the name of the service's own start page."""
    text = str(raw or "").translate(_WIDE).strip().strip("\u200b\ufeff")
    if not text:
        return ""
    if "://" not in text:
        text = text.lstrip("/")
        port = re.match(r"[^/]*:(\d{1,5})(?:/|$)", text)
        text = ("https://" if port and int(port.group(1)) in HTTPS_PORTS else "http://") + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    if parts.scheme.lower() not in {"http", "https"} or "@" in parts.netloc:
        return text  # left for the checks that explain what is wrong
    path = parts.path.rstrip("/")
    pages = _PAGES.get(provider_id, ())
    changed = True
    while changed:
        changed = False
        for page in (*pages, "/index.html"):
            if path.lower().endswith(page):
                path, changed = path[:-len(page)].rstrip("/"), True
    return urlunsplit((parts.scheme.lower(), parts.netloc, path, "", ""))
