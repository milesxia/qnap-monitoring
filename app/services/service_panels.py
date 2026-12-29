"""The panel switches in 设置 → 集成: which services run here, which of them show a panel, and where it goes.

A panel sits on the tile of its container. A service without a tile (it runs on another machine, or its tile is
hidden) gets a tile of its own while its panel is on.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from app.services import app_catalog
from app.services.auto_container_cards import HTTPS_PORTS, _make_url, pick_port
from app.services.integration_engine.catalog import get_provider
from app.services.integration_engine.panels import GROUPS, PANELS, ready

SECRET_FIELDS = {"api_key", "token", "password", "client_secret"}


def _settings(card: dict[str, Any]) -> dict[str, Any]:
    return card["settings"] if isinstance(card.get("settings"), dict) else {}


def container_name(card: dict[str, Any]) -> str:
    link = _settings(card).get("container")
    return str(link.get("name") or "") if isinstance(link, dict) else ""


def card_provider(card: dict[str, Any]) -> str | None:
    """The kind of service behind a container's card, when it is one that can show a panel."""
    settings = _settings(card)
    link = settings.get("container") if isinstance(settings.get("container"), dict) else {}
    if not (link or card.get("card_type") == "container"):
        return None
    auto = settings.get("auto") if isinstance(settings.get("auto"), dict) else {}
    return app_catalog.provider_of(link.get("name") or card.get("title"), auto.get("image") or link.get("image") or "")


def _address(url: Any) -> tuple[str, int | None]:
    try:
        parts = urlsplit(str(url or ""))
        return (parts.hostname or "").lower(), parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    except ValueError:
        return "", None


def links(cards: list[dict[str, Any]], instances: dict[str, dict[str, Any]]) -> dict[str, str]:
    """card -> connected service: what someone chose, then the container the switch belongs to, then the same
    address, then the one account that fits a well-known container."""
    result: dict[str, str] = {}
    for card in cards:
        chosen = _settings(card).get("integration_instance_id")
        if isinstance(chosen, str) and chosen:
            result[card["card_id"]] = chosen
    open_cards = [(card, card_provider(card)) for card in cards if card["card_id"] not in result]
    open_cards = [(card, provider) for card, provider in open_cards if provider]

    def fitting(provider: str) -> list[str]:
        return [key for key, item in instances.items() if item.get("provider_id") == provider and item.get("enabled") and key not in result.values()]

    def by_container(card: dict[str, Any], key: str) -> bool:
        return bool(container_name(card)) and (instances[key].get("settings") or {}).get("container") == container_name(card)

    def by_address(card: dict[str, Any], key: str) -> bool:
        return bool(card.get("internal_url")) and _address(card["internal_url"]) == _address(instances[key].get("base_url"))

    for same in (by_container, by_address):
        for card, provider in open_cards:
            found = [key for key in fitting(provider) if same(card, key)] if card["card_id"] not in result else []
            if found:
                result[card["card_id"]] = found[0]
    for card, provider in open_cards:
        found = fitting(provider) if card["card_id"] not in result else []
        if len(found) == 1:
            result[card["card_id"]] = found[0]
    return result


def _containers(engine: Any) -> list[dict[str, Any]]:
    """Containers of this NAS that can show a panel; an unavailable Docker is no reason to hide the switches."""
    try:
        items = engine.list_containers(200)["items"] if engine is not None else []
    except Exception:
        return []
    found = []
    for item in items:
        names = item.get("names") if isinstance(item.get("names"), list) else [item.get("name")]
        name = str(names[0] if names else "").lstrip("/")
        provider = app_catalog.provider_of(name, item.get("image") or "")
        if provider and name:
            # The engine names ports the way Docker does.
            ports = [{"private_port": port.get("PrivatePort"), "public_port": port.get("PublicPort"), "type": port.get("Type") or "tcp"} for port in item.get("ports") or [] if isinstance(port, dict)]
            found.append({"name": name, "provider_id": provider, "ports": ports, "state": str(item.get("state") or "")})
    return found


def suggested_url(container: dict[str, Any], host: str) -> str:
    """Where the service most likely answers: the port it is known for, then the port of its web page."""
    if not host:
        return ""
    default = get_provider(container["provider_id"]).default_port
    published = []
    for port in container["ports"]:
        try:
            if str(port.get("type", "tcp")).lower() == "tcp" and port.get("public_port"):
                published.append((int(port["public_port"]), int(port.get("private_port") or port["public_port"])))
        except (TypeError, ValueError):
            continue
    known = next((pair for pair in published if pair[1] == default), None) or pick_port(container["ports"])
    if known:
        return _make_url(host, known[0], known[1], "http" if known[1] == default and default not in HTTPS_PORTS else None)
    return _make_url(host, default, default) if default else ""


def _row(provider_id: str, instance: dict[str, Any] | None, container: dict[str, Any] | None, host: str) -> dict[str, Any]:
    provider, spec = get_provider(provider_id), PANELS[provider_id]
    state = (instance or {}).get("snapshot_state") or {}
    error = ((state.get("snapshot") or {}).get("error") or {}).get("message")
    known = app_catalog.match(spec.app) or {}
    needed = set(spec.required) | {name for names in spec.any_of for name in names}
    return {
        "key": (instance or {}).get("instance_id") or (f"container:{container['name']}" if container else provider_id),
        "provider_id": provider_id, "provider_name": provider.name, "group": spec.group,
        "name": (instance or {}).get("name") or (container or {}).get("name") or provider.name, "description": provider.description, "help": spec.help,
        "fields": [{"key": name, "secret": name in SECRET_FIELDS, "required": name in needed} for name in provider.auth_fields],
        "look": app_catalog.look({"icon_ref": known.get("icon_ref"), "card_type": "container", "title": spec.app}),
        "instance_id": (instance or {}).get("instance_id"), "enabled": bool((instance or {}).get("enabled")), "known_fields": (instance or {}).get("credential_fields") or [],
        "url": (instance or {}).get("base_url") or (suggested_url(container, host) if container else ""), "verify_tls": ((instance or {}).get("settings") or {}).get("verify_tls", True),
        "entities": ((instance or {}).get("settings") or {}).get("entities", ""),
        "state": state.get("state") or "unknown", "error": error if state.get("state") == "offline" else None, "seen": state.get("last_success_at") or None,
        "container": (container or {}).get("name"), "running": container["state"] == "running" if container else None,
    }


def rows(manager: Any, engine: Any, host: str) -> dict[str, Any]:
    """Everything the page lists: connected services, recognised containers, then the rest that is supported."""
    containers = _containers(engine)
    instances = [item for item in manager.list_instances() if item.get("provider_id") in PANELS]
    taken: dict[str, dict[str, Any]] = {}

    def claim(matches: Any) -> None:
        for instance in instances:
            if instance["instance_id"] not in taken:
                found = next((item for item in containers if item["provider_id"] == instance["provider_id"] and item not in taken.values() and matches(instance, item)), None)
                if found:
                    taken[instance["instance_id"]] = found

    claim(lambda instance, item: (instance.get("settings") or {}).get("container") == item["name"])
    claim(lambda instance, item: _address(instance.get("base_url"))[1] in {port.get("public_port") for port in item["ports"]})
    claim(lambda instance, item: True)
    order = {provider: index for index, provider in enumerate(PANELS)}
    found = [_row(item["provider_id"], item, taken.get(item["instance_id"]), host) for item in instances]
    found += [_row(item["provider_id"], None, item, host) for item in containers if item not in taken.values()]
    found.sort(key=lambda row: (order[row["provider_id"]], row["instance_id"] is None, row["name"]))
    present = {row["provider_id"] for row in found}
    return {"items": found, "others": [_row(provider, None, None, host) for provider in PANELS if provider not in present],
            "groups": [{"id": key, "name": name} for key, name in GROUPS]}


def show_tile(navigation: Any, manager: Any, instance: dict[str, Any]) -> None:
    """Makes sure the panel has a tile to sit on."""
    cards = navigation.list_cards(True)
    own = next((card for card in cards if _settings(card).get("panel_tile") == instance["instance_id"]), None)
    if own:
        if own.get("hidden"):
            navigation.update_card(own["card_id"], {"hidden": False})
        return
    shown = {group["group_id"] for group in navigation.list_groups(False)}
    visible = [card for card in cards if not card.get("hidden") and (not card.get("group_id") or card["group_id"] in shown)]
    if instance["instance_id"] in links(visible, {item["instance_id"]: item for item in manager.list_instances()}).values():
        return
    known = app_catalog.match(PANELS[instance["provider_id"]].app) or {}
    name, order = app_catalog.purpose_group(known.get("purpose", ""))
    group = next((item for item in navigation.list_groups(True) if item["name"].casefold() == name.casefold()), None) or navigation.create_group(name, order, True)
    navigation.create_card({"card_type": "custom", "title": instance["name"][:120], "group_id": group["group_id"], "icon_ref": known.get("icon_ref"),
                            "internal_url": instance["base_url"], "settings": {"integration_instance_id": instance["instance_id"], "panel_tile": instance["instance_id"], "purpose": known.get("purpose")}})


def hide_tile(navigation: Any, instance_id: str, *, remove: bool = False) -> None:
    """A tile that only existed for the panel goes with it; it keeps its place for the next time."""
    for card in navigation.list_cards(True):
        if _settings(card).get("panel_tile") == instance_id:
            navigation.delete_card(card["card_id"]) if remove else navigation.update_card(card["card_id"], {"hidden": True})


__all__ = ["card_provider", "hide_tile", "links", "ready", "rows", "show_tile", "suggested_url"]
