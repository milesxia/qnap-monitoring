from __future__ import annotations

import ipaddress
import json
import re
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from app.storage.address_policy_db import AddressPolicyError, AddressPolicyStore
from app.storage.navigation_db import NavigationError, NavigationStore, validate_http_url


class LuckyClientError(Exception):
    def __init__(self, code: str, status_code: int = 502):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _value(obj: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in obj:
            return obj[key]
    lower = {str(key).lower(): value for key, value in obj.items()}
    for key in keys:
        if key.lower() in lower:
            return lower[key.lower()]
    return default


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _empty_rule_list_present(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    for key, child in value.items():
        if str(key).lower() in {"reverseproxyrules", "reverseproxyrulelist", "rules", "data", "list"}:
            if isinstance(child, list) and not child:
                return True
            if isinstance(child, dict) and _empty_rule_list_present(child):
                return True
    return False


def _rule_lists(value: Any) -> list[list[dict[str, Any]]]:
    found: list[list[dict[str, Any]]] = []
    if isinstance(value, list):
        if value and all(isinstance(item, dict) for item in value):
            if any(_value(item, "RuleKey", "rule_key", "RuleName", "rule_name") is not None for item in value):
                found.append(value)
        for item in value:
            found.extend(_rule_lists(item))
    elif isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in {"reverseproxyrules", "reverseproxyrulelist", "rules", "data", "list"}:
                found.extend(_rule_lists(child))
            else:
                found.extend(_rule_lists(child))
    return found


def _domain_url(domain_value: Any, tls_enabled: bool, listen_port: int) -> tuple[str, str] | None:
    if not isinstance(domain_value, str):
        return None
    text = domain_value.strip()
    if not text or len(text) > 255 or any(ch in text for ch in "@?#\\"):
        return None
    try:
        if "://" in text:
            parsed = urlsplit(text)
            scheme = parsed.scheme.lower()
            if scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.path not in {"", "/"}:
                return None
            host = parsed.hostname.encode("idna").decode("ascii").lower()
            port = parsed.port or listen_port
        else:
            parsed = urlsplit("//" + text)
            if not parsed.hostname or parsed.path not in {"", "/"}:
                return None
            host = parsed.hostname.encode("idna").decode("ascii").lower()
            port = parsed.port or listen_port
            scheme = "https" if tls_enabled else "http"
    except (ValueError, UnicodeError):
        return None
    if not re.fullmatch(r"[a-z0-9.-]{1,253}", host) or host.startswith(".") or host.endswith(".") or ".." in host:
        return None
    authority = f"[{host}]" if ":" in host else host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        authority += f":{port}"
    url = f"{scheme}://{authority}"
    try:
        valid = validate_http_url(url, "lucky_url")
    except NavigationError:
        return None
    return host, valid or url


class LuckyClient:
    """Read-only client for Lucky's OpenToken-protected reverse proxy inventory."""

    MAX_RESPONSE_BYTES = 2 * 1024 * 1024

    def __init__(self, base_url: str, token: str, timeout: float = 5.0):
        self.base_url = AddressPolicyStore.validate_lucky_base_url(base_url) or ""
        if not token or any(ch.isspace() for ch in token):
            raise LuckyClientError("lucky_token_invalid", 422)
        self.token = token
        self.timeout = max(1.0, min(float(timeout), 8.0))
        self._opener = urllib.request.build_opener(_NoRedirect())

    def _get_json(self, path: str) -> Any:
        url = self.base_url + path
        request = urllib.request.Request(
            url,
            headers={"Authorization": self.token, "Accept": "application/json", "User-Agent": "QNAP-Monitoring-V11"},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status < 200 or response.status >= 300:
                    raise LuckyClientError("lucky_http_status_" + str(response.status), 502)
                raw = response.read(self.MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            code = "lucky_auth_failed" if exc.code in {401, 403} else "lucky_http_status_" + str(exc.code)
            raise LuckyClientError(code, 502) from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", None)
            code = "lucky_timeout" if isinstance(reason, TimeoutError) else "lucky_unreachable"
            raise LuckyClientError(code, 502) from exc
        except TimeoutError as exc:
            raise LuckyClientError("lucky_timeout", 504) from exc
        except LuckyClientError:
            raise
        except Exception as exc:
            raise LuckyClientError("lucky_request_failed", 502) from exc
        if len(raw) > self.MAX_RESPONSE_BYTES:
            raise LuckyClientError("lucky_response_too_large", 502)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LuckyClientError("lucky_invalid_json", 502) from exc
        if isinstance(payload, dict) and "ret" in payload:
            try:
                ret = int(payload.get("ret", 0))
            except (TypeError, ValueError):
                ret = -1
            if ret != 0:
                code = "lucky_auth_failed" if ret == -1 else "lucky_api_rejected_request"
                raise LuckyClientError(code, 401 if ret == -1 else 502)
        return payload

    def test(self) -> dict[str, Any]:
        payload = self._get_json("/api/test")
        return {"ok": True, "service": "Lucky", "response": "authenticated" if isinstance(payload, dict) else "reachable"}

    def fetch_rules(self) -> list[dict[str, Any]]:
        payload = self._get_json("/api/reverseproxyrules")
        candidates = _rule_lists(payload)
        if not candidates:
            if _empty_rule_list_present(payload):
                return []
            raise LuckyClientError("lucky_reverse_proxy_rules_shape_unknown", 502)
        source = max(candidates, key=len)
        result: list[dict[str, Any]] = []
        for rule in source:
            rule_key = str(_value(rule, "RuleKey", "rule_key", "Key", default="") or "").strip()
            if not rule_key or len(rule_key) > 255 or any(ord(ch) < 33 for ch in rule_key):
                continue
            raw_name = str(_value(rule, "RuleName", "rule_name", "Name", default=rule_key) or rule_key)
            rule_name = "".join(ch for ch in raw_name if ord(ch) >= 32)[:120]
            rule_enabled = _truthy(_value(rule, "Enable", "enabled", default=False))
            tls_enabled = _truthy(_value(rule, "EnableTLS", "enable_tls", default=False))
            try:
                listen_port = int(_value(rule, "ListenPort", "listen_port", default=0) or 0)
            except (TypeError, ValueError):
                listen_port = 0
            proxies = _value(rule, "ProxyList", "proxy_list", default=[])
            if not isinstance(proxies, list):
                continue
            for proxy in proxies:
                if not isinstance(proxy, dict):
                    continue
                proxy_key = str(_value(proxy, "Key", "key", "ProxyKey", "proxy_key", default="") or "").strip()
                if not proxy_key or len(proxy_key) > 255 or any(ord(ch) < 33 for ch in proxy_key):
                    continue
                proxy_enabled = _truthy(_value(proxy, "Enable", "enabled", default=False))
                domains = _value(proxy, "Domains", "domains", default=[])
                if isinstance(domains, str):
                    domains = [domains]
                if not isinstance(domains, list):
                    continue
                for domain_value in domains:
                    parsed = _domain_url(domain_value, tls_enabled, listen_port)
                    if parsed is None:
                        continue
                    domain, url = parsed
                    result.append({
                        "rule_key": rule_key[:255],
                        "proxy_key": proxy_key[:255],
                        "domain": domain[:255],
                        "rule_name": rule_name,
                        "url": url,
                        "enabled": bool(rule_enabled and proxy_enabled),
                    })
        return result


class AddressPolicyService:
    def __init__(self, store: AddressPolicyStore, navigation: NavigationStore):
        self.store = store
        self.navigation = navigation

    def _lucky_client(self, node_id: str = "local") -> LuckyClient:
        policy = self.store.get_policy(node_id)
        if not policy["lucky_enabled"]:
            raise AddressPolicyError("lucky_not_enabled", "Lucky integration is not enabled", 409)
        if not policy["lucky_base_url"]:
            raise AddressPolicyError("lucky_base_url_missing", "Configure the Lucky base URL first", 409)
        token = self.store.get_lucky_token(node_id)
        if not token:
            raise AddressPolicyError("lucky_token_missing", "Configure the Lucky OpenToken first", 409)
        return LuckyClient(policy["lucky_base_url"], token)

    def test_lucky(self, node_id: str = "local") -> dict[str, Any]:
        try:
            return self._lucky_client(node_id).test()
        except LuckyClientError as exc:
            raise AddressPolicyError(exc.code, "Lucky connection test failed; check the connection and OpenToken", exc.status_code) from exc

    @staticmethod
    def _manual_external_override(card: dict[str, Any]) -> bool:
        if card.get("manual_lock"):
            return True
        if card.get("external_url") and card.get("url_source") == "manual":
            return True
        settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
        addressing = settings.get("addressing") if isinstance(settings.get("addressing"), dict) else {}
        return addressing.get("external_url_source") == "manual"

    def sync_lucky(self, *, apply: bool = False, node_id: str = "local") -> dict[str, Any]:
        policy = self.store.get_policy(node_id)
        if not policy["lucky_enabled"]:
            raise AddressPolicyError("lucky_not_enabled", "Lucky integration is not enabled", 409)
        self.store.claim_sync(node_id)
        try:
            rules = self._lucky_client(node_id).fetch_rules()
            self.store.replace_lucky_rules(rules, node_id)
            by_key = {(item["rule_key"], item["proxy_key"], item["domain"].lower()): item for item in rules}
            proposed: list[dict[str, Any]] = []
            updated = 0
            skipped_manual = 0
            skipped_missing = 0
            for mapping in self.store.list_mappings():
                if mapping["node_id"] != node_id:
                    continue
                rule = by_key.get((mapping["rule_key"], mapping["proxy_key"], mapping["domain"].lower()))
                if rule is None or not rule["enabled"]:
                    skipped_missing += 1
                    continue
                try:
                    card = self.navigation.get_card(mapping["card_id"])
                except NavigationError:
                    skipped_missing += 1
                    continue
                if self._manual_external_override(card):
                    skipped_manual += 1
                    continue
                proposed.append({"card_id": card["card_id"], "title": card["title"], "external_url": rule["url"], "rule_name": rule["rule_name"], "domain": rule["domain"]})
                if apply:
                    settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
                    settings = dict(settings)
                    addressing = settings.get("addressing") if isinstance(settings.get("addressing"), dict) else {}
                    addressing = dict(addressing)
                    addressing["external_url_source"] = "lucky"
                    addressing["lucky_rule_key"] = mapping["rule_key"]
                    addressing["lucky_proxy_key"] = mapping["proxy_key"]
                    settings["addressing"] = addressing
                    self.navigation.update_card(card["card_id"], {"external_url": rule["url"], "url_source": "lucky", "settings": settings})
                    updated += 1
            self.store.set_sync_result("success", None, node_id)
            return {
                "ok": True,
                "apply": bool(apply),
                "rules_received": len(rules),
                "updates_proposed": len(proposed),
                "updated": updated,
                "skipped_manual": skipped_manual,
                "skipped_missing_or_disabled": skipped_missing,
                "proposed_updates": proposed,
                "last_sync_at": self.store.get_policy(node_id)["lucky_last_sync_at"],
            }
        except LuckyClientError as exc:
            self.store.set_sync_result("error", exc.code, node_id)
            raise AddressPolicyError(exc.code, "Lucky request failed; check the connection, OpenToken and Lucky API availability", exc.status_code) from exc
        except AddressPolicyError as exc:
            self.store.set_sync_result("error", exc.code, node_id)
            raise
        except NavigationError as exc:
            self.store.set_sync_result("error", "navigation_card_update_failed", node_id)
            raise AddressPolicyError("navigation_card_update_failed", "A mapped navigation card could not be updated", 409) from exc
        except Exception:
            self.store.set_sync_result("error", "sync_processing_failed", node_id)
            raise

    @staticmethod
    def _labels(item: dict[str, Any]) -> dict[str, Any]:
        labels = item.get("labels")
        return labels if isinstance(labels, dict) else {}

    @staticmethod
    def _label(labels: dict[str, Any], suffix: str) -> Any:
        for key in ("qnap.monitoring." + suffix, "com.qnap-monitoring." + suffix):
            if key in labels:
                return labels[key]
        return None

    @staticmethod
    def _published_ports(item: dict[str, Any]) -> list[int]:
        ports = item.get("ports") if isinstance(item.get("ports"), list) else []
        result: list[int] = []
        for port in ports:
            if not isinstance(port, dict):
                continue
            proto = str(port.get("Type", port.get("type", port.get("protocol", "tcp")))).lower()
            if proto != "tcp":
                continue
            value = port.get("PublicPort", port.get("public_port", port.get("published", port.get("host_port"))))
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= 65535 and number not in result:
                result.append(number)
        return result

    @staticmethod
    def _make_internal_url(host: str, scheme: str, port: int) -> str:
        try:
            parsed_ip = ipaddress.ip_address(host)
            authority = f"[{host}]" if parsed_ip.version == 6 else host
        except ValueError:
            authority = host
        return f"{scheme}://{authority}:{port}"

    def refresh_internal_urls(self, engine: Any, *, apply: bool = False, node_id: str = "local") -> dict[str, Any]:
        policy = self.store.get_policy(node_id)
        if not policy["internal_host"]:
            raise AddressPolicyError("internal_host_missing", "Configure the NAS internal host or IP first", 409)
        if engine is None:
            raise AddressPolicyError("docker_engine_unavailable", "Docker Engine inventory is unavailable", 503)
        try:
            inventory = engine.list_containers(200)
        except Exception as exc:
            code = getattr(exc, "code", "docker_engine_unavailable")
            raise AddressPolicyError(str(code)[:80], "Docker Engine inventory is unavailable", 503) from exc
        items = inventory.get("items", []) if isinstance(inventory, dict) else []
        by_id = {str(item.get("id")): item for item in items if isinstance(item, dict) and item.get("id")}
        proposed: list[dict[str, Any]] = []
        updated = 0
        skipped = 0
        for card in self.navigation.list_cards(include_hidden=True):
            if card.get("node_id") != node_id or card.get("card_type") != "container" or not card.get("container_id"):
                continue
            if card.get("manual_lock") or (card.get("internal_url") and card.get("url_source") == "manual"):
                skipped += 1
                continue
            settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
            addressing = settings.get("addressing") if isinstance(settings.get("addressing"), dict) else {}
            if addressing.get("internal_url_source") == "manual":
                skipped += 1
                continue
            item = by_id.get(card["container_id"])
            if item is None:
                skipped += 1
                continue
            labels = self._labels(item)
            if str(self._label(labels, "web") or "").strip().lower() not in {"1", "true", "yes", "on"}:
                skipped += 1
                continue
            explicit_url = self._label(labels, "url")
            if isinstance(explicit_url, str) and explicit_url.strip():
                try:
                    target_url = validate_http_url(explicit_url.strip(), "internal_url")
                except NavigationError:
                    target_url = None
                if not target_url:
                    skipped += 1
                    continue
            else:
                ports = self._published_ports(item)
                selected = self._label(labels, "port")
                if selected is not None:
                    try:
                        selected_port = int(str(selected).strip())
                    except (TypeError, ValueError):
                        skipped += 1
                        continue
                    if selected_port not in ports:
                        skipped += 1
                        continue
                elif len(ports) == 1:
                    selected_port = ports[0]
                else:
                    skipped += 1
                    continue
                target_url = self._make_internal_url(policy["internal_host"], policy["internal_scheme"], selected_port)
            proposed.append({"card_id": card["card_id"], "title": card["title"], "internal_url": target_url})
            if apply:
                new_settings = dict(settings)
                new_addressing = dict(addressing)
                new_addressing["internal_url_source"] = "auto"
                new_settings["addressing"] = new_addressing
                changes: dict[str, Any] = {"internal_url": target_url, "settings": new_settings}
                if not card.get("external_url") and card.get("url_source") not in {"manual", "lucky"}:
                    changes["url_source"] = "auto"
                try:
                    self.navigation.update_card(card["card_id"], changes)
                except NavigationError as exc:
                    raise AddressPolicyError("navigation_card_update_failed", "A navigation card could not be updated", 409) from exc
                updated += 1
        return {"ok": True, "apply": bool(apply), "updates_proposed": len(proposed), "updated": updated, "skipped": skipped, "proposed_updates": proposed}

    @staticmethod
    def _ip_in_networks(value: str | None, networks: list[str]) -> bool:
        if not value:
            return False
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            return False
        for network_text in networks:
            try:
                if address in ipaddress.ip_network(network_text, strict=False):
                    return True
            except ValueError:
                continue
        return False

    def _client_ip(self, peer_ip: str | None, forwarded_for: str | None, trusted_proxy_cidrs: list[str]) -> tuple[str | None, str]:
        try:
            peer = str(ipaddress.ip_address(peer_ip)) if peer_ip else None
        except ValueError:
            peer = None
        if not peer or not self._ip_in_networks(peer, trusted_proxy_cidrs) or not forwarded_for:
            return peer, "server_peer_ip"
        chain: list[str] = []
        for value in forwarded_for.split(",")[:20]:
            try:
                chain.append(str(ipaddress.ip_address(value.strip())))
            except ValueError:
                continue
        for candidate in reversed(chain):
            if not self._ip_in_networks(candidate, trusted_proxy_cidrs):
                return candidate, "trusted_proxy_chain"
        return peer, "trusted_proxy_peer_fallback"

    def resolve_url(self, card_id: str, *, peer_ip: str | None, forwarded_for: str | None = None, node_id: str = "local") -> dict[str, Any]:
        try:
            card = self.navigation.get_card(card_id)
        except NavigationError as exc:
            raise AddressPolicyError("card_not_found", "Navigation card was not found", 404) from exc
        policy = self.store.get_policy(node_id)
        client_ip, ip_source = self._client_ip(peer_ip, forwarded_for, policy["trusted_proxy_cidrs"])
        selected_mode = policy["mode"]
        if selected_mode == "auto":
            selected_mode = "internal" if self._ip_in_networks(client_ip, policy["internal_cidrs"]) else "external"
        if selected_mode == "internal":
            url = card.get("internal_url")
            reason = None if url else "internal_url_unavailable"
        else:
            url = card.get("external_url")
            if not url and card.get("card_type") == "custom":
                url = policy.get("external_base_url")
            reason = None if url else "external_url_unavailable"
        return {
            "card_id": card_id,
            "mode": selected_mode,
            "url": url,
            "reason": reason,
            "client_ip_classification_source": ip_source,
            "manual_external_url_priority": True,
        }
