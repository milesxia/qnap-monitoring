"""Brute-force protection and client identification for sign-in.

Failed password checks are counted per account and per client network in a
sliding window. Crossing a limit blocks further attempts for a cool-down
that doubles on each repeat lock, up to a ceiling. State lives in memory: a
restart clears it, which suits the single-process deployment and avoids
writing attacker-chosen keys to disk.

X-Forwarded-For and X-Forwarded-Proto are honoured only when the direct peer
is listed in QNAP_TRUSTED_PROXIES, so clients cannot spoof their address.
"""
from __future__ import annotations

import ipaddress
import math
import os
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        value = default
    return max(low, min(high, value))


@lru_cache(maxsize=8)
def _trusted_networks(raw: str) -> tuple:
    networks = []
    for part in raw.split(','):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _parse_ip(value: str):
    try:
        return ipaddress.ip_address(value.strip().strip('[]'))
    except ValueError:
        return None


def _is_trusted(ip, networks) -> bool:
    return ip is not None and any(ip.version == network.version and ip in network for network in networks)


def _peer(request):
    peer = _parse_ip(request.client.host) if request.client else None
    networks = _trusted_networks(os.environ.get('QNAP_TRUSTED_PROXIES', ''))
    return peer, networks, _is_trusted(peer, networks)


def client_address(request) -> str:
    """Return the client's network key: its address, or its /64 for IPv6."""
    ip, networks, trusted = _peer(request)
    if trusted:
        hops = [_parse_ip(item) for item in request.headers.get('x-forwarded-for', '').split(',') if item.strip()]
        hops = [hop for hop in hops if hop is not None]
        untrusted = [hop for hop in hops if not _is_trusted(hop, networks)]
        if untrusted:
            ip = untrusted[-1]
        elif hops:
            ip = hops[0]
    if ip is None:
        return 'unknown'
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f'{ip}/64', strict=False))
    return str(ip)


def request_is_https(request) -> bool:
    if request.url.scheme == 'https':
        return True
    _, _, trusted = _peer(request)
    proto = request.headers.get('x-forwarded-proto', '').split(',')[0].strip().lower()
    return trusted and proto == 'https'


def describe_wait(seconds: int) -> str:
    return f'{max(1, math.ceil(seconds / 60))} 分钟'


@dataclass
class _Bucket:
    failures: list = field(default_factory=list)
    locked_until: float = 0.0
    lock_count: int = 0


class LoginGuard:
    def __init__(self, *, account_limit: int = 5, address_limit: int = 20, window: int = 900,
                 base_lock: int = 300, max_lock: int = 3600, clock=time.monotonic, max_keys: int = 20000):
        self.account_limit = account_limit
        self.address_limit = address_limit
        self.window = window
        self.base_lock = base_lock
        self.max_lock = max(max_lock, base_lock)
        self._clock = clock
        self._max_keys = max_keys
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> 'LoginGuard':
        return cls(
            account_limit=_int_env('QNAP_LOGIN_ACCOUNT_LIMIT', 5, 3, 100),
            address_limit=_int_env('QNAP_LOGIN_ADDRESS_LIMIT', 20, 5, 1000),
            window=_int_env('QNAP_LOGIN_WINDOW_SECONDS', 900, 60, 86400),
            base_lock=_int_env('QNAP_LOGIN_LOCK_SECONDS', 300, 30, 86400),
            max_lock=_int_env('QNAP_LOGIN_MAX_LOCK_SECONDS', 3600, 30, 604800),
        )

    @staticmethod
    def _account_key(username: str) -> str:
        return 'u:' + username.strip().casefold()[:64]

    def _keys(self, username: str, address: str):
        return ((self._account_key(username), self.account_limit), ('a:' + address, self.address_limit))

    def retry_after(self, username: str, address: str) -> int:
        now = self._clock()
        wait = 0.0
        with self._lock:
            for key, _ in self._keys(username, address):
                bucket = self._buckets.get(key)
                if bucket is not None and bucket.locked_until > now:
                    wait = max(wait, bucket.locked_until - now)
        return math.ceil(wait) if wait > 0 else 0

    def record_failure(self, username: str, address: str) -> int:
        """Count a failed check. Returns the lock length if a lock starts now."""
        now = self._clock()
        started = 0
        with self._lock:
            self._prune(now)
            for key, limit in self._keys(username, address):
                bucket = self._buckets.setdefault(key, _Bucket())
                if bucket.locked_until > now:
                    continue
                if bucket.lock_count and now - bucket.locked_until > self.window:
                    bucket.lock_count = 0
                bucket.failures = [moment for moment in bucket.failures if now - moment < self.window]
                bucket.failures.append(now)
                if len(bucket.failures) >= limit:
                    duration = min(self.max_lock, self.base_lock * (2 ** bucket.lock_count))
                    bucket.locked_until = now + duration
                    bucket.lock_count += 1
                    bucket.failures = []
                    started = max(started, duration)
        return int(started)

    def record_success(self, username: str) -> None:
        """Clear the account counter. The address counter keeps running."""
        with self._lock:
            self._buckets.pop(self._account_key(username), None)

    def clear_account(self, username: str) -> None:
        self.record_success(username)

    def _prune(self, now: float) -> None:
        if len(self._buckets) < self._max_keys:
            return
        idle = [key for key, bucket in self._buckets.items()
                if bucket.locked_until <= now and not any(now - moment < self.window for moment in bucket.failures)]
        for key in idle:
            del self._buckets[key]
        if len(self._buckets) >= self._max_keys:
            unlocked = [key for key, bucket in self._buckets.items() if bucket.locked_until <= now]
            for key in unlocked[: max(1, len(unlocked) // 2)]:
                del self._buckets[key]


_init_lock = threading.Lock()


def guard_for(app) -> LoginGuard:
    guard = getattr(app.state, 'login_guard', None)
    if guard is None:
        with _init_lock:
            guard = getattr(app.state, 'login_guard', None)
            if guard is None:
                guard = LoginGuard.from_env()
                app.state.login_guard = guard
    return guard
