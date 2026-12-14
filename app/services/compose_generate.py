"""Write a Compose file that recreates an existing container exactly.

Containers started with `docker run` (or by tools that do not use Compose) have
no YAML to edit. This turns `docker inspect` into a docker-compose.yml so the
container can be taken over: from then on it is edited and rebuilt like every
other Compose project.

Data is never moved. Bind mounts keep their host paths, and named *and*
anonymous volumes are referenced as external volumes by their current names,
so the recreated container sees exactly the same data. Image defaults
(environment, command, labels, working directory, user, health check) are left
out so the file only shows what was set for this container.
"""
from __future__ import annotations

import re
from typing import Any

import yaml

DEFAULT_SHM_SIZE = 64 * 1024 * 1024
SERVICE_RE = re.compile(r"[^a-z0-9_-]+")
VOLUME_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,254}$")


class ComposeGenerateError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def service_name(container_name: str) -> str:
    name = SERVICE_RE.sub("-", container_name.lstrip("/").lower()).strip("-_")
    if not name or not name[0].isalnum():
        name = "app-" + name
    return name[:63]


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _ports(bindings: dict) -> list[str]:
    ports = []
    for container_port, hosts in sorted(bindings.items()):
        port, _, protocol = str(container_port).partition("/")
        for host in _list(hosts):
            host = _dict(host)
            host_port = str(host.get("HostPort") or "")
            host_ip = str(host.get("HostIp") or "")
            text = f"{host_port}:{port}" if host_port else port
            if host_ip and host_ip not in {"0.0.0.0", "::"} and host_port:
                text = f"{host_ip}:{text}"
            if protocol and protocol != "tcp":
                text += "/" + protocol
            if text not in ports:
                ports.append(text)
    return ports


def _changed(value: Any, image_value: Any) -> bool:
    return value not in (None, "", [], {}) and value != image_value


def generate(inspect: dict[str, Any], image: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return {"yaml", "service", "warnings"} for one container's inspect document."""
    config = _dict(inspect.get("Config"))
    host = _dict(inspect.get("HostConfig"))
    image_config = _dict(_dict(image).get("Config"))
    name = str(inspect.get("Name", "")).lstrip("/")
    if not name:
        raise ComposeGenerateError("container_name_missing", "The container has no name")
    labels = _dict(config.get("Labels"))
    if labels.get("com.docker.compose.project"):
        raise ComposeGenerateError("already_compose", "This container already belongs to a Compose project; edit that project instead")

    warnings: list[str] = []
    service: dict[str, Any] = {"image": str(config.get("Image", "")), "container_name": name}

    restart = _dict(host.get("RestartPolicy"))
    policy = str(restart.get("Name") or "no")
    if policy == "on-failure" and int(restart.get("MaximumRetryCount") or 0) > 0:
        policy = f"on-failure:{int(restart['MaximumRetryCount'])}"
    if policy not in {"", "no"}:
        service["restart"] = policy

    top_networks: dict[str, Any] = {}
    network_mode = str(host.get("NetworkMode") or "default")
    if network_mode.startswith("container:"):
        raise ComposeGenerateError("network_mode_container", "Containers that share another container's network cannot be taken over")
    if network_mode in {"host", "none"}:
        service["network_mode"] = network_mode
    elif network_mode in {"default", "bridge"}:
        # Stay on Docker's default bridge instead of a new project network.
        service["network_mode"] = "bridge"
    else:
        attached = _dict(_dict(inspect.get("NetworkSettings")).get("Networks")) or {network_mode: {}}
        networks: dict[str, Any] = {}
        for net_name, settings in attached.items():
            ipam = _dict(_dict(settings).get("IPAMConfig"))
            entry: dict[str, Any] = {}
            if ipam.get("IPv4Address"):
                entry["ipv4_address"] = ipam["IPv4Address"]
            networks[net_name] = entry or None
            top_networks[net_name] = {"external": True}
        service["networks"] = networks

    if service.get("network_mode") != "host":
        ports = _ports(_dict(host.get("PortBindings")))
        if ports:
            service["ports"] = ports

    volumes: list[str] = []
    top_volumes: dict[str, Any] = {}
    for mount in _list(inspect.get("Mounts")):
        mount = _dict(mount)
        destination = str(mount.get("Destination") or "")
        suffix = "" if mount.get("RW", True) else ":ro"
        if mount.get("Type") == "bind" and mount.get("Source"):
            volumes.append(f"{mount['Source']}:{destination}{suffix}")
        elif mount.get("Type") == "volume" and VOLUME_NAME_RE.fullmatch(str(mount.get("Name") or "")):
            volume = str(mount["Name"])
            volumes.append(f"{volume}:{destination}{suffix}")
            top_volumes[volume] = {"external": True}
        elif destination:
            warnings.append(f"mount_skipped:{destination}")
    if volumes:
        service["volumes"] = volumes
    tmpfs = _dict(host.get("Tmpfs"))
    if tmpfs:
        service["tmpfs"] = [f"{path}:{options}" if options else path for path, options in tmpfs.items()]

    image_env = set(_list(image_config.get("Env")))
    environment = [item for item in _list(config.get("Env")) if isinstance(item, str) and item not in image_env]
    if environment:
        service["environment"] = environment

    for key, compose_key in (("Entrypoint", "entrypoint"), ("Cmd", "command"), ("WorkingDir", "working_dir"), ("User", "user"), ("Healthcheck", "healthcheck")):
        if _changed(config.get(key), image_config.get(key)):
            value = config.get(key)
            if key == "Healthcheck":
                value = {
                    "test": value.get("Test"),
                    **({"interval": f"{int(value['Interval']) // 1_000_000}ms"} if value.get("Interval") else {}),
                    **({"timeout": f"{int(value['Timeout']) // 1_000_000}ms"} if value.get("Timeout") else {}),
                    **({"retries": int(value["Retries"])} if value.get("Retries") else {}),
                    **({"start_period": f"{int(value['StartPeriod']) // 1_000_000}ms"} if value.get("StartPeriod") else {}),
                }
            service[compose_key] = value

    container_id = str(inspect.get("Id", ""))
    hostname = str(config.get("Hostname") or "")
    if hostname and not container_id.startswith(hostname) and service.get("network_mode") != "host":
        service["hostname"] = hostname

    image_labels = _dict(image_config.get("Labels"))
    own_labels = {key: value for key, value in labels.items() if image_labels.get(key) != value and not key.startswith("com.docker.compose.")}
    if own_labels:
        service["labels"] = own_labels

    if host.get("Privileged"):
        service["privileged"] = True
    for key, compose_key in (("CapAdd", "cap_add"), ("CapDrop", "cap_drop"), ("Dns", "dns"), ("DnsSearch", "dns_search"),
                             ("ExtraHosts", "extra_hosts"), ("SecurityOpt", "security_opt"), ("GroupAdd", "group_add")):
        if _list(host.get(key)):
            service[compose_key] = list(host[key])
    devices = [f"{item.get('PathOnHost')}:{item.get('PathInContainer')}:{item.get('CgroupPermissions') or 'rwm'}"
               for item in (_dict(d) for d in _list(host.get("Devices"))) if item.get("PathOnHost")]
    if devices:
        service["devices"] = devices
    if _dict(host.get("Sysctls")):
        service["sysctls"] = dict(host["Sysctls"])
    if host.get("Init"):
        service["init"] = True
    if host.get("PidMode") == "host":
        service["pid"] = "host"
    if host.get("IpcMode") == "host":
        service["ipc"] = "host"
    if str(host.get("Runtime") or "runc") not in {"runc", ""}:
        service["runtime"] = host["Runtime"]
    shm = int(host.get("ShmSize") or 0)
    if shm and shm != DEFAULT_SHM_SIZE:
        service["shm_size"] = shm
    if int(host.get("Memory") or 0) > 0:
        service["mem_limit"] = int(host["Memory"])
    if int(host.get("NanoCpus") or 0) > 0:
        service["cpus"] = round(int(host["NanoCpus"]) / 1e9, 3)
    log = _dict(host.get("LogConfig"))
    if log.get("Type") and (log.get("Type") != "json-file" or _dict(log.get("Config"))):
        service["logging"] = {"driver": log["Type"], **({"options": dict(log["Config"])} if _dict(log.get("Config")) else {})}
    gpu = [item for item in (_dict(d) for d in _list(host.get("DeviceRequests"))) if item.get("Driver") or item.get("Capabilities")]
    if gpu:
        service["deploy"] = {"resources": {"reservations": {"devices": [
            {key: value for key, value in (("driver", item.get("Driver")), ("count", "all" if item.get("Count") == -1 else item.get("Count")),
                                           ("device_ids", item.get("DeviceIDs")), ("capabilities", (item.get("Capabilities") or [[]])[0]))
             if value not in (None, "", [])}
            for item in gpu]}}}

    key = service_name(name)
    document: dict[str, Any] = {"services": {key: service}}
    if top_networks:
        document["networks"] = top_networks
    if top_volumes:
        document["volumes"] = top_volumes
    header = (f"# Generated by QNAP Monitoring from the running container \"{name}\".\n"
              "# Volumes and folders are the same ones the container used before.\n")
    text = header + yaml.safe_dump(document, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)
    return {"yaml": text, "service": key, "container_name": name, "warnings": warnings}
