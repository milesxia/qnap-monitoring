"""Connections that leave from the NAS itself instead of from the panel's container.

The panel runs in a Docker network of its own. From there a published port of another container on the same NAS is
often out of reach: Docker keeps its networks apart, and QuFirewall may drop what comes from them. Such a connection
gets no answer at all. The NAS itself reaches every container, whatever network it is in.

A socket belongs to the network it was made in, wherever it is used afterwards. One thread therefore moves to the
NAS's network (the panel is privileged and sees the NAS's /proc) and does nothing but make sockets; the rest of the
panel stays where it is. Used only for private addresses, never for loopback: 127.0.0.1 stays the panel's own.
"""
from __future__ import annotations

import http.client
import ipaddress
import logging
import os
import queue
import socket
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

LOG = logging.getLogger("qnap.network")
CLONE_NEWNET = 0x40000000
RETRY_SECONDS = 300
REMEMBER_SECONDS = 600
FIRST_SHARE = 0.6  # of the time allowed, for the first of two ways


class _Workshop:
    """Makes sockets in the NAS's network."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._orders: queue.Queue = queue.Queue()
        self._state = ""  # "", "ready", "same" (the panel is on the NAS's network already) or "off"
        self._until = 0.0

    @staticmethod
    def _entrance() -> Path:
        return Path(os.environ.get("QNAP_HOST_PROC_ROOT", "/host-proc")) / "1" / "ns" / "net"

    def state(self) -> str:
        with self._lock:
            if self._state == "off" and time.monotonic() >= self._until:
                self._state = ""
            if not self._state:
                self._state = self._start()
                self._until = time.monotonic() + RETRY_SECONDS
            return self._state

    def _start(self) -> str:
        if os.environ.get("QNAP_HOST_NETWORK", "true").strip().lower() in {"0", "false", "no", "off"} or not hasattr(os, "setns"):
            return "off"
        try:
            entrance = os.open(self._entrance(), os.O_RDONLY | os.O_CLOEXEC)
        except OSError:
            return "off"
        try:
            here, there = os.stat("/proc/self/ns/net"), os.fstat(entrance)
            if (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino):
                return "same"
        except OSError:
            os.close(entrance)
            return "off"
        answer: queue.Queue = queue.Queue(1)
        # The thread gets a handle of its own and closes it.
        threading.Thread(target=self._work, args=(os.dup(entrance), answer), name="host-network", daemon=True).start()
        os.close(entrance)
        try:
            problem = answer.get(timeout=3)
        except queue.Empty:
            return "off"
        if problem is not None:
            LOG.info("The NAS's own network is not available to the panel: %s", problem)
            return "off"
        return "ready"

    def _work(self, entrance: int, answer: queue.Queue) -> None:
        try:
            os.setns(entrance, CLONE_NEWNET)  # moves this thread only
        except OSError as exc:
            answer.put(exc)
            return
        finally:
            os.close(entrance)
        answer.put(None)
        while True:
            kind, reply = self._orders.get()
            try:
                reply.put(socket.socket(*kind))
            except OSError as exc:
                reply.put(exc)

    def socket(self, family: int, kind: int, proto: int) -> socket.socket:
        reply: queue.Queue = queue.Queue(1)
        self._orders.put(((family, kind, proto), reply))
        try:
            made = reply.get(timeout=3)
        except queue.Empty as exc:
            raise OSError("no socket from the NAS's network") from exc
        if isinstance(made, OSError):
            raise made
        return made


_WORKSHOP = _Workshop()
_BEST: dict[tuple[str, int], tuple[float, str]] = {}


def state() -> str:
    """"ready": connections leave from the NAS; "same": the panel is on its network; "off": only from the container."""
    return _WORKSHOP.state()


def _eligible(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    return not (ip.is_global or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast)


def route_of(address: str, port: int) -> str:
    """Which way last worked for an address: "nas", "container" or "" when none has yet."""
    kept = _BEST.get((address, port))
    return kept[1] if kept and time.monotonic() - kept[0] < REMEMBER_SECONDS else ""


def connect(family: int, kind: int, proto: int, sockaddr: Any, timeout: float | None, source_address: Any = None) -> socket.socket:
    """A connected socket. Private addresses are reached from the NAS first, then from the container."""
    address, port = str(sockaddr[0]), int(sockaddr[1])
    ways = ["nas", "container"] if source_address is None and _eligible(address) and state() == "ready" else ["container"]
    if len(ways) == 2 and route_of(address, port) == "container":
        ways.reverse()
    end = None if timeout is None else time.monotonic() + timeout
    first: OSError | None = None
    for way in ways:
        connection = None
        try:
            left = None if end is None else end - time.monotonic()
            if left is not None and left <= 0:
                raise TimeoutError("connection deadline exceeded")
            if len(ways) == 2 and way == ways[0]:
                left = 10.0 if left is None else left * FIRST_SHARE
            connection = _WORKSHOP.socket(family, kind, proto) if way == "nas" else socket.socket(family, kind, proto)
            connection.settimeout(left)
            if source_address:
                connection.bind(source_address)
            connection.connect(sockaddr)
            connection.settimeout(None if end is None else max(0.05, end - time.monotonic()))
            if len(_BEST) > 500:
                _BEST.clear()
            _BEST[(address, port)] = (time.monotonic(), way)
            return connection
        except OSError as exc:
            if connection is not None:
                connection.close()
            first = first or exc
            _BEST.pop((address, port), None)
            if way == "nas" and isinstance(exc, ConnectionRefusedError):
                break  # the NAS knows its own ports; asking again from outside tells nothing new
    raise first or OSError("no way to the address")


def create_connection(address: tuple[str, int], timeout: Any = None, source_address: Any = None, **_: Any) -> socket.socket:
    """Like socket.create_connection, by the ways above."""
    limit = float(timeout) if isinstance(timeout, (int, float)) else socket.getdefaulttimeout()
    end = None if limit is None else time.monotonic() + limit
    last: OSError | None = None
    for family, kind, proto, _name, sockaddr in socket.getaddrinfo(address[0], address[1], type=socket.SOCK_STREAM):
        try:
            return connect(family, kind, proto, sockaddr, None if end is None else max(0.05, end - time.monotonic()), source_address)
        except OSError as exc:
            last = exc
    raise last or OSError("no usable addresses")


class _HTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args: Any, **options: Any) -> None:
        super().__init__(*args, **options)
        self._create_connection = create_connection


class _HTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args: Any, **options: Any) -> None:
        super().__init__(*args, **options)
        self._create_connection = create_connection


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_HTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_HTTPSConnection, req, context=self._context)


def handlers() -> tuple[urllib.request.BaseHandler, ...]:
    """For urllib openers whose target, or whose proxy, may be another container of this NAS."""
    return _HTTPHandler(), _HTTPSHandler()
