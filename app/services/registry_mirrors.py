from __future__ import annotations

import ipaddress
import socket
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from contextlib import closing
from urllib.parse import urlsplit
from typing import Any

from app.services import host_network


BUILTIN_MIRRORS = (
    {"id": "1ms", "name": "毫秒镜像", "url": "https://docker.1ms.run", "kind": "builtin", "scope": "Docker Hub", "note": "公共镜像；可用性随网络变化"},
    {"id": "daocloud", "name": "DaoCloud", "url": "https://docker.m.daocloud.io", "kind": "builtin", "scope": "Docker Hub", "note": "可能存在限速或白名单策略"},
    {"id": "dockerproxy", "name": "DockerProxy", "url": "https://dockerproxy.net", "kind": "builtin", "scope": "Docker Hub", "note": "第三方代理，按需实测"},
    {"id": "xuanyuan", "name": "轩辕镜像（免费入口）", "url": "https://docker.xuanyuan.me", "kind": "builtin", "scope": "Docker Hub", "note": "免费入口有频率和仓库范围限制"},
    {"id": "1panel", "name": "1Panel", "url": "https://docker.1panel.live", "kind": "builtin", "scope": "Docker Hub", "note": "部分网络环境可能较慢或不可达"},
)


class RegistryMirrorError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def normalize_mirror_url(value: str) -> str:
    raw = str(value or "").strip().rstrip("/")
    parsed = urlsplit(raw)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise RegistryMirrorError("invalid_mirror_url", "镜像地址必须是 HTTPS 域名，不能包含账号密码")
    if parsed.port not in (None, 443) or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise RegistryMirrorError("invalid_mirror_url", "镜像地址只能填写 HTTPS 根域名，不支持路径、端口、查询参数")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal", ".test")):
        raise RegistryMirrorError("unsafe_mirror_host", "不允许使用本地或内部域名作为镜像地址", 422)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (not ip.is_global):
        raise RegistryMirrorError("unsafe_mirror_host", "不允许使用非公网 IP 作为镜像地址", 422)
    return f"https://{host}"


def split_dockerhub_reference(reference: str) -> tuple[str, str]:
    """Return canonical Docker Hub repository and tag. Reject non-Docker-Hub registries."""
    value = str(reference or "").strip()
    if not value or len(value) > 512 or "@sha256:" in value:
        raise RegistryMirrorError("unsupported_image_reference", "镜像加速目前仅支持 Docker Hub 的 tag 引用，不支持 digest 或空引用", 422)
    last_slash = value.rfind("/")
    last_colon = value.rfind(":")
    if last_colon > last_slash:
        repo, tag = value[:last_colon], value[last_colon + 1:]
    else:
        repo, tag = value, "latest"
    parts = repo.split("/")
    first = parts[0].lower()
    if "." in first or ":" in first or first == "localhost":
        if first not in {"docker.io", "index.docker.io", "registry-1.docker.io"}:
            raise RegistryMirrorError("mirror_registry_unsupported", "内置加速地址仅用于 Docker Hub；GHCR、Quay 等仓库保持原地址", 422)
        parts = parts[1:]
    if not parts or any(not part or part in {".", ".."} for part in parts):
        raise RegistryMirrorError("invalid_image_reference", "镜像仓库名称无效", 422)
    if len(parts) == 1:
        parts.insert(0, "library")
    if not re_full_repo(parts) or not tag or len(tag) > 128:
        raise RegistryMirrorError("invalid_image_reference", "镜像仓库或 tag 格式无效", 422)
    return "/".join(parts), tag


def re_full_repo(parts: list[str]) -> bool:
    import re
    return all(re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", part) for part in parts)


def mirror_image_reference(reference: str, mirror_url: str) -> tuple[str, str, str]:
    repository, tag = split_dockerhub_reference(reference)
    base = normalize_mirror_url(mirror_url)
    host = urlsplit(base).hostname
    return f"{host}/{repository}:{tag}", repository, tag


class RegistryMirrorCatalog:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS registry_mirrors (
                mirror_id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
            )""")
            conn.commit()

    def list(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            rows = conn.execute("SELECT mirror_id,name,url,created_at,updated_at FROM registry_mirrors ORDER BY created_at").fetchall()
        custom = [{"id": r[0], "name": r[1], "url": r[2], "kind": "custom", "scope": "Docker Hub", "created_at": r[3], "updated_at": r[4]} for r in rows]
        return [dict(item) for item in BUILTIN_MIRRORS] + custom

    def get(self, mirror_id: str) -> dict[str, Any]:
        for item in self.list():
            if item["id"] == mirror_id:
                return item
        raise RegistryMirrorError("mirror_not_found", "镜像加速地址不存在", 404)

    def add(self, name: str, url: str) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name or len(clean_name) > 64:
            raise RegistryMirrorError("invalid_mirror_name", "自定义名称长度必须为 1～64 个字符", 422)
        clean_url = normalize_mirror_url(url)
        if any(item["url"] == clean_url for item in self.list()):
            raise RegistryMirrorError("mirror_already_exists", "该镜像地址已经存在", 409)
        mirror_id = "custom-" + str(uuid.uuid4())
        now = int(time.time())
        try:
            with closing(sqlite3.connect(self.db_path)) as conn:
                conn.execute("INSERT INTO registry_mirrors(mirror_id,name,url,created_at,updated_at) VALUES(?,?,?,?,?)", (mirror_id, clean_name, clean_url, now, now))
                conn.commit()
        except sqlite3.IntegrityError as exc:
            raise RegistryMirrorError("mirror_already_exists", "该镜像地址已经存在", 409) from exc
        return self.get(mirror_id)

    def delete(self, mirror_id: str) -> bool:
        if not str(mirror_id).startswith("custom-"):
            raise RegistryMirrorError("builtin_mirror_readonly", "内置镜像地址不能删除", 409)
        with closing(sqlite3.connect(self.db_path)) as conn:
            cursor = conn.execute("DELETE FROM registry_mirrors WHERE mirror_id=?", (mirror_id,))
            conn.commit()
        return cursor.rowcount == 1

    def probe(self, mirror_id: str) -> dict[str, Any]:
        item = self.get(mirror_id)
        url = normalize_mirror_url(item["url"]) + "/v2/"
        host = urlsplit(url).hostname
        try:
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            if not addresses:
                raise RegistryMirrorError("mirror_dns_failed", "镜像域名无法解析", 502)
            for address in addresses:
                ip = ipaddress.ip_address(address[4][0])
                if not ip.is_global:
                    raise RegistryMirrorError("unsafe_mirror_host", "镜像域名解析到非公网地址，已拒绝探测", 422)
        except RegistryMirrorError:
            raise
        except OSError as exc:
            raise RegistryMirrorError("mirror_dns_failed", "镜像域名解析失败", 502) from exc
        request = urllib.request.Request(url, headers={"User-Agent": "QNAP-Monitoring/11 registry-probe"})
        from app.services import outbound_proxy
        opener = urllib.request.build_opener(outbound_proxy.handler("mirror_probe"), _NoRedirect(), *host_network.handlers())
        started = time.monotonic()
        try:
            response = opener.open(request, timeout=5)
            status = int(response.status)
            response.close()
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
        except Exception as exc:
            return {"mirror_id": mirror_id, "reachable": False, "status": None, "latency_ms": round((time.monotonic()-started)*1000), "state": "unreachable", "error": type(exc).__name__}
        latency = round((time.monotonic() - started) * 1000)
        reachable = status in {200, 401, 403}
        return {"mirror_id": mirror_id, "reachable": reachable, "status": status, "latency_ms": latency, "state": "reachable" if status in {200,401} else "restricted" if status == 403 else "unexpected_status"}


def is_dockerhub_reference(reference: str) -> bool:
    try:
        split_dockerhub_reference(reference)
    except RegistryMirrorError:
        return False
    return True


def pull_with_policy(engine: Any, catalog: "RegistryMirrorCatalog | None", reference: str, mirror: dict[str, Any] | None, on_progress=None) -> dict[str, Any]:
    """Pull with an explicit mirror, or else by the panel's mirror mode
    (仅原生 / 失败兜底 / 强制使用). Only Docker Hub images go through a mirror."""
    if mirror is not None or catalog is None:
        return pull_via_mirror(engine, reference, mirror, on_progress=on_progress)
    from app.services import outbound_proxy
    mode, default_id = outbound_proxy.mirror_policy()
    default = None
    if mode != "native" and default_id and is_dockerhub_reference(reference):
        try:
            default = catalog.get(default_id)
        except RegistryMirrorError:
            default = None
    if mode == "force" and default is not None:
        return pull_via_mirror(engine, reference, default, on_progress=on_progress)
    try:
        return pull_via_mirror(engine, reference, None, on_progress=on_progress)
    except Exception:
        if mode != "fallback" or default is None:
            raise
    result = pull_via_mirror(engine, reference, default, on_progress=on_progress)
    result["fallback"] = True
    return result


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def pull_via_mirror(engine: Any, reference: str, mirror: dict[str, Any] | None, on_progress=None) -> dict[str, Any]:
    if mirror is None:
        # Direct mode preserves any registry (Docker Hub, GHCR, Quay, private registries).
        result = engine.pull_image(reference, None, on_progress=on_progress)
        details = engine.inspect_image(reference)
        return {"reference": reference, "image": details, "pull": result, "mirror": None}
    mirror_ref, repo, tag = mirror_image_reference(reference, mirror["url"])
    result = engine.pull_image(mirror_ref, None, on_progress=on_progress)
    if not callable(getattr(engine, "tag_image", None)):
        raise RegistryMirrorError("engine_tag_unavailable", "当前 Docker Engine 适配器不支持镜像重新标记，不能安全应用加速地址", 503)
    engine.tag_image(mirror_ref, repo, tag)
    details = engine.inspect_image(f"{repo}:{tag}")
    return {"reference": f"{repo}:{tag}", "image": details, "pull": result, "mirror": {"id": mirror["id"], "name": mirror["name"], "url": mirror["url"]}}
