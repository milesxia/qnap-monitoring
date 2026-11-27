"""Bounded, SSRF-safe icon retrieval. No optional runtime dependencies.

External responses are untrusted. Connections use the exact validated DNS address,
TLS verifies the original hostname, and only a static SVG subset or bounded raster
images can leave this module. No proxy, redirect, cookie, or ambient auth support.
"""
from __future__ import annotations

import http.client
import io
import ipaddress
import json
import math
import re
import socket
import ssl
import struct
import threading
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit

MAX_ICON_BYTES = 512 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_HTML_BYTES = 256 * 1024
MAX_IMAGE_DIMENSION = 2048
MAX_IMAGE_PIXELS = 4 * 1024 * 1024
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_ICON_NAME = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*\Z")
_SAFE_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]{0,127}\Z")
_NUMBER = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?")
_DNS_SLOTS = threading.BoundedSemaphore(4)


class IconRemoteError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class FetchedResource:
    url: str
    body: bytes
    content_type: str


def _fail(code: str, message: str, status: int = 400):
    raise IconRemoteError(code, message, status)


def validate_remote_url(url: str) -> str:
    """Validate syntax only; DNS/public-address validation happens on every fetch."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        _fail("invalid_icon_url", "Icon URL must be a nonempty HTTP(S) URL of at most 2048 characters")
    if any(ord(c) <= 32 or ord(c) == 127 for c in url) or "\\" in url:
        _fail("invalid_icon_url", "Icon URL contains unsupported characters")
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname
        if parts.scheme.lower() not in {"http", "https"} or not host:
            raise ValueError()
        if parts.username is not None or parts.password is not None or parts.fragment:
            raise ValueError()
        if "%" in host or port is not None and not 1 <= port <= 65535:
            raise ValueError()
        host = host.rstrip(".").encode("idna").decode("ascii").lower()
        if not host or len(host) > 253:
            raise ValueError()
        if ":" not in host and not re.fullmatch(r"[a-z0-9.-]+", host):
            raise ValueError()
        if ":" in host:
            ipaddress.IPv6Address(host)
        authority = "[" + host + "]" if ":" in host else host
        if port is not None:
            authority += ":" + str(port)
        path = parts.path or "/"
        # The HTTP request target must be ASCII. Unicode URL path components are
        # percent-encoded; existing valid escape sequences remain untouched.
        path = quote(path, safe="/%:@!$&'()*+,;=-._~")
        query = quote(parts.query, safe="%:@!$&'()*+,;=/?-._~")
        return urlunsplit((parts.scheme.lower(), authority, path, query, ""))
    except (ValueError, UnicodeError):
        _fail("invalid_icon_url", "Icon URL must have HTTP(S), a valid host/port, and no credentials or fragment")


def _public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None or ip.sixtofour is not None or ip.teredo is not None:
            return False
        if ip in ipaddress.IPv6Network("64:ff9b::/96") or ip in ipaddress.IPv6Network("64:ff9b:1::/48"):
            return False
    return True


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        _fail("icon_remote_timeout", "Icon request exceeded its time limit", 504)
    return remaining


def _resolve(host: str, port: int, deadline: float, resolver: Callable, allowed_private_ips: set[str] | None = None) -> list[tuple]:
    """Bound DNS wait and concurrency, including resolvers that ignore timeouts."""
    if not _DNS_SLOTS.acquire(blocking=False):
        _fail("icon_dns_busy", "Icon DNS resolver is busy; try again later", 503)
    event = threading.Event()
    result: list[Any] = []

    def run():
        try:
            result.append(resolver(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM))
        except Exception as exc:
            result.append(exc)
        finally:
            event.set()
            _DNS_SLOTS.release()

    worker = threading.Thread(target=run, name="navigation-icon-dns", daemon=True)
    worker.start()
    if not event.wait(_remaining(deadline)):
        _fail("icon_remote_timeout", "Icon DNS lookup exceeded its time limit", 504)
    if not result or isinstance(result[0], Exception):
        _fail("icon_dns_failed", "Could not resolve icon provider", 502)
    answers = result[0]
    addresses: list[tuple] = []
    seen: set[tuple] = set()
    for answer in answers:
        try:
            family, kind, protocol, _, sockaddr = answer
            address = sockaddr[0]
            if family not in {socket.AF_INET, socket.AF_INET6} or kind != socket.SOCK_STREAM:
                continue
            # Public origins are always accepted. A private numeric endpoint is only
            # accepted when an administrator explicitly allowlisted that exact IP
            # for the configured Iconify provider. Loopback/link-local/special IPs
            # remain forbidden, and arbitrary DNS names can never use this bypass.
            allowed = False
            if allowed_private_ips:
                try:
                    parsed_ip = ipaddress.ip_address(address)
                    allowed = (
                        str(parsed_ip) in allowed_private_ips
                        and parsed_ip.is_private
                        and not parsed_ip.is_loopback
                        and not parsed_ip.is_link_local
                        and not parsed_ip.is_multicast
                        and not parsed_ip.is_reserved
                        and not parsed_ip.is_unspecified
                        and not (isinstance(parsed_ip, ipaddress.IPv6Address) and parsed_ip.ipv4_mapped is not None)
                    )
                except ValueError:
                    allowed = False
            if not _public_ip(address) and not allowed:
                _fail("icon_private_address", "External icons must use public addresses unless an exact private Iconify IP is explicitly allowlisted")
            item = (family, protocol, sockaddr)
            if item not in seen:
                addresses.append(item)
                seen.add(item)
        except IconRemoteError:
            raise
        except (ValueError, TypeError, IndexError):
            _fail("icon_dns_failed", "Icon provider returned an invalid DNS result", 502)
    if not addresses:
        _fail("icon_dns_failed", "Icon provider has no supported public address", 502)
    return addresses[:8]


class _DeadlineRaw(io.RawIOBase):
    def __init__(self, sock: socket.socket, source, deadline: float):
        super().__init__()
        self._sock = sock
        self._source = source
        self._deadline = deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        self._sock.settimeout(_remaining(self._deadline))
        return self._source.readinto(buffer)

    def close(self):
        try:
            self._source.close()
        finally:
            super().close()


class _DeadlineSocket:
    """Enforce a total deadline through HTTPResponse's buffered reads as well."""
    def __init__(self, sock: socket.socket, deadline: float):
        self._sock = sock
        self._deadline = deadline

    def makefile(self, mode, *args, **kwargs):
        if mode != "rb":
            raise ValueError("Only read-only HTTP response streams are supported")
        # socket.makefile retains its own socket I/O reference. HTTPConnection
        # may close its socket immediately after parsing Connection: close; the
        # response body must remain readable until this stream itself closes.
        source = self._sock.makefile("rb", buffering=0)
        return io.BufferedReader(_DeadlineRaw(self._sock, source, self._deadline))

    def sendall(self, data):
        self._sock.settimeout(_remaining(self._deadline))
        return self._sock.sendall(data)

    def close(self):
        return self._sock.close()


class SafeIconFetcher:
    def __init__(self, timeout_seconds: float = 8.0, *, resolver=None, socket_factory=None, ssl_context=None, allowed_private_ips=None):
        self.timeout_seconds = min(15.0, max(0.1, float(timeout_seconds)))
        self._resolver = resolver or socket.getaddrinfo
        self._socket_factory = socket_factory or socket.socket
        self._ssl_context = ssl_context or ssl.create_default_context()
        self.allowed_private_ips = set(allowed_private_ips or ())

    def fetch(self, url: str, *, max_bytes: int = MAX_ICON_BYTES, accepted_types=None) -> FetchedResource:
        url = validate_remote_url(url)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= MAX_JSON_BYTES:
            _fail("invalid_icon_limit", "Invalid icon response size limit")
        deadline = time.monotonic() + self.timeout_seconds
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == "https" else 80)
        addresses = _resolve(host, port, deadline, self._resolver, self.allowed_private_ips)
        sock = None
        conn = None
        response = None
        try:
            for family, protocol, sockaddr in addresses:
                try:
                    sock = self._socket_factory(family, socket.SOCK_STREAM, protocol)
                    sock.settimeout(_remaining(deadline))
                    # Numeric sockaddr from the exact validated DNS answer. Never
                    # socket.create_connection(host), urllib, or a second resolve.
                    sock.connect(sockaddr)
                    if parts.scheme == "https":
                        sock = self._ssl_context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
                        sock.settimeout(_remaining(deadline))
                        sock.do_handshake()
                    break
                except (OSError, ssl.SSLError):
                    if sock is not None:
                        sock.close()
                    sock = None
            if sock is None:
                _fail("icon_remote_unavailable", "Could not connect to icon provider", 502)
            conn = http.client.HTTPConnection(host, port, timeout=_remaining(deadline))
            conn.sock = _DeadlineSocket(sock, deadline)
            host_header = "[" + host + "]" if ":" in host else host
            if port != (443 if parts.scheme == "https" else 80):
                host_header += ":" + str(port)
            target = parts.path + ("?" + parts.query if parts.query else "")
            conn.request("GET", target, headers={
                "Host": host_header,
                "User-Agent": "QNAP-Monitoring/11 icon-cache",
                "Accept": ", ".join(accepted_types) if accepted_types else "image/*, application/json;q=0.9, text/html;q=0.5",
                "Accept-Encoding": "identity",
                "Connection": "close",
            })
            response = conn.getresponse()
            if 300 <= response.status <= 399:
                _fail("icon_redirect_blocked", "Icon redirects are disabled; provide the final public URL", 400)
            if response.status != 200:
                _fail("icon_remote_http_error", "Icon provider returned HTTP " + str(response.status), 502)
            if response.getheader("Content-Encoding", "identity").strip().lower() not in {"", "identity"}:
                _fail("icon_encoding_blocked", "Compressed icon responses are not accepted", 400)
            content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if accepted_types and content_type not in set(accepted_types):
                _fail("icon_content_type", "Icon provider returned an unsupported content type", 400)
            length = response.getheader("Content-Length")
            transfer = response.getheader("Transfer-Encoding")
            if transfer and transfer.lower().strip() != "chunked":
                _fail("icon_response_invalid", "Unsupported icon transfer encoding", 502)
            if transfer and length is not None:
                _fail("icon_response_invalid", "Ambiguous icon response length", 502)
            if length is not None:
                try:
                    declared = int(length)
                except ValueError:
                    _fail("icon_response_invalid", "Invalid icon response length", 502)
                if declared < 0:
                    _fail("icon_response_invalid", "Invalid icon response length", 502)
                if declared > max_bytes:
                    _fail("icon_too_large", "Icon response exceeds the size limit", 413)
            chunks = []
            total = 0
            while True:
                _remaining(deadline)
                chunk = response.read1(min(16384, max_bytes - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    _fail("icon_too_large", "Icon response exceeds the size limit", 413)
                chunks.append(chunk)
            if length is not None and total != declared:
                _fail("icon_response_invalid", "Incomplete icon response", 502)
            return FetchedResource(url, b"".join(chunks), content_type)
        except IconRemoteError:
            raise
        except (socket.timeout, TimeoutError):
            _fail("icon_remote_timeout", "Icon request exceeded its time limit", 504)
        except (OSError, ssl.SSLError, http.client.HTTPException, ValueError):
            _fail("icon_remote_unavailable", "Could not retrieve a valid icon response", 502)
        finally:
            if response is not None:
                response.close()
            if conn is not None:
                conn.close()
            elif sock is not None:
                sock.close()


def _dimensions(width: int | float, height: int | float):
    if not 0 < width <= MAX_IMAGE_DIMENSION or not 0 < height <= MAX_IMAGE_DIMENSION or width * height > MAX_IMAGE_PIXELS:
        _fail("icon_dimensions", "Icon dimensions exceed the supported limit")


_SVG_ELEMENTS = {"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "defs", "linearGradient", "radialGradient", "stop", "clipPath", "mask", "title", "desc"}
_SVG_ATTRS = {
    "id", "viewBox", "width", "height", "x", "y", "rx", "ry", "cx", "cy", "r", "fx", "fy", "fr", "x1", "x2", "y1", "y2", "d", "points", "pathLength",
    "fill", "fill-rule", "fill-opacity", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset", "stroke-opacity",
    "opacity", "transform", "clip-path", "clip-rule", "mask", "color", "vector-effect", "preserveAspectRatio", "gradientUnits", "gradientTransform", "spreadMethod", "offset", "stop-color", "stop-opacity", "clipPathUnits", "maskUnits", "maskContentUnits",
}
_SAFE_DECORATIVE = {"role", "aria-hidden", "aria-labelledby", "aria-label", "focusable", "version"}
_PAINT_ATTRS = {"fill", "stroke", "color", "stop-color"}
_REF_ATTRS = {"fill", "stroke", "clip-path", "mask"}
_NUMERIC_ATTRS = {"width", "height", "x", "y", "rx", "ry", "cx", "cy", "r", "fx", "fy", "fr", "x1", "x2", "y1", "y2", "pathLength", "fill-opacity", "stroke-width", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset", "stroke-opacity", "opacity", "offset", "stop-opacity"}


def _sanitize_svg(data: bytes) -> bytes:
    lower = data.lower()
    if b"<!doctype" in lower or b"<!entity" in lower or b"\x00" in data:
        _fail("unsafe_svg", "SVG document types, entities, and binary encodings are not allowed")
    # Reject processing instructions except a leading XML declaration.
    stripped = data.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"<?xml "):
        end = stripped.find(b"?>")
        if end < 0:
            _fail("unsafe_svg", "Invalid SVG XML declaration")
        stripped = stripped[end + 2:]
    if b"<?" in stripped:
        _fail("unsafe_svg", "SVG processing instructions are not allowed")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        _fail("invalid_svg", "Icon is not valid SVG XML")
    if root.tag not in {"svg", "{" + SVG_NS + "}svg"}:
        _fail("invalid_svg", "Icon root must be an SVG element")
    stack = [(root, 0, ())]
    count = 0
    ids: set[str] = set()
    references: set[str] = set()
    reference_graph: dict[str, set[str]] = {}
    while stack:
        element, depth, ancestors = stack.pop()
        element_refs: set[str] = set()
        count += 1
        if count > 4096 or depth > 32:
            _fail("icon_complexity", "SVG is too complex")
        if not isinstance(element.tag, str):
            _fail("unsafe_svg", "Unsupported SVG node")
        tag = element.tag
        if tag.startswith("{" + SVG_NS + "}"):
            tag = tag[len(SVG_NS) + 2:]
        if tag not in _SVG_ELEMENTS:
            _fail("unsafe_svg", "SVG contains an unsupported element")
        if tag == "svg" and element is not root:
            _fail("unsafe_svg", "Nested SVG elements are not supported")
        element.tag = "{" + SVG_NS + "}" + tag
        for attr, raw in list(element.attrib.items()):
            if attr in _SAFE_DECORATIVE:
                del element.attrib[attr]
                continue
            if attr not in _SVG_ATTRS or len(raw) > 262144:
                _fail("unsafe_svg", "SVG contains an unsupported attribute")
            value = raw.strip()
            if any(ord(c) < 32 and c not in "\t\r\n" for c in value) or "\\" in value or ";" in value or "@" in value:
                _fail("unsafe_svg", "SVG attribute contains unsupported syntax")
            if attr == "id":
                if not _SAFE_ID.fullmatch(value) or value in ids:
                    _fail("unsafe_svg", "SVG has an invalid or duplicate identifier")
                ids.add(value)
            elif attr in _REF_ATTRS and value.lower().startswith("url("):
                match = re.fullmatch(r"url\(#([A-Za-z_][A-Za-z0-9_.:-]{0,127})\)", value)
                if not match:
                    _fail("unsafe_svg", "SVG references must be local fragment references")
                references.add(match.group(1))
                element_refs.add(match.group(1))
            elif attr in _PAINT_ATTRS:
                if not re.fullmatch(r"(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]+|(?:rgb|rgba|hsl|hsla)\([0-9.,%+\- /]+\))", value):
                    _fail("unsafe_svg", "SVG contains an unsupported paint value")
            elif attr in {"d", "points", "viewBox", "transform", "gradientTransform"}:
                allowed = r"[-+0-9eE.,\sMmZzLlHhVvCcSsQqTtAa]*" if attr == "d" else r"[-+0-9eE.,\s]*"
                if attr in {"transform", "gradientTransform"}:
                    allowed = r"(?:\s*(?:matrix|translate|scale|rotate|skewX|skewY)\(\s*[-+0-9eE.,\s]+\)\s*)+"
                if not re.fullmatch(allowed, value):
                    _fail("unsafe_svg", "SVG geometry contains unsupported syntax")
                numbers = _NUMBER.findall(value)
                if any(not math.isfinite(float(n)) or abs(float(n)) > 1e7 for n in numbers):
                    _fail("icon_dimensions", "SVG coordinate is outside supported limits")
                if attr == "viewBox":
                    if len(numbers) != 4 or float(numbers[2]) <= 0 or float(numbers[3]) <= 0 or float(numbers[2]) > 16384 or float(numbers[3]) > 16384:
                        _fail("icon_dimensions", "SVG has an invalid viewBox")
            elif attr in _NUMERIC_ATTRS:
                if not re.fullmatch(r"(?:none|[-+0-9eE.,%\s]+(?:px|em)?)", value):
                    _fail("unsafe_svg", "SVG numeric attribute contains unsupported syntax")
                numbers = _NUMBER.findall(value)
                if any(not math.isfinite(float(n)) or abs(float(n)) > 1e7 for n in numbers):
                    _fail("icon_dimensions", "SVG coordinate is outside supported limits")
                if attr in {"width", "height"} and element is root and numbers:
                    numeric = float(numbers[0])
                    if numeric <= 0 or numeric > MAX_IMAGE_DIMENSION or value.endswith("em") and numeric > 128:
                        _fail("icon_dimensions", "SVG dimensions exceed supported limits")
            elif not re.fullmatch(r"[A-Za-z0-9_ .-]{1,128}", value):
                _fail("unsafe_svg", "SVG attribute contains unsupported syntax")
            element.attrib[attr] = value
        if element.text and tag not in {"title", "desc"} and element.text.strip():
            _fail("unsafe_svg", "Only SVG title and description may contain text")
        if element.text and len(element.text) > 1024:
            _fail("icon_complexity", "SVG text is too long")
        if element.tail and element.tail.strip():
            _fail("unsafe_svg", "Unsupported SVG text content")
        ancestry = ancestors + ((element.attrib["id"],) if "id" in element.attrib else ())
        for owner in ancestry:
            reference_graph.setdefault(owner, set()).update(element_refs)
        stack.extend((child, depth + 1, ancestry) for child in element)
    if not references.issubset(ids):
        _fail("unsafe_svg", "SVG references a missing local definition")
    visited: set[str] = set()
    for identifier in ids:
        if identifier in visited:
            continue
        visiting: set[str] = set()
        pending = [(identifier, False)]
        while pending:
            current, exiting = pending.pop()
            if exiting:
                visiting.discard(current)
                visited.add(current)
            elif current in visiting:
                _fail("unsafe_svg", "Cyclic SVG references are not supported")
            elif current not in visited:
                visiting.add(current)
                pending.append((current, True))
                pending.extend((target, False) for target in reference_graph.get(current, ()))
    # No use/image/filter/foreignObject/animation/style/href attributes exist in
    # this subset. A local paint/clip/mask reference cannot initiate a fetch.
    sanitized = ET.tostring(root, encoding="utf-8", xml_declaration=False)
    if len(sanitized) > MAX_ICON_BYTES:
        _fail("icon_too_large", "Sanitized SVG exceeds the size limit", 413)
    return sanitized


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 45 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        _fail("invalid_icon", "Invalid PNG icon")
    offset = 8
    dimensions = None
    has_data = False
    chunks = 0
    while offset + 12 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(data):
            _fail("invalid_icon", "Incomplete PNG chunk")
        body = data[offset + 8:offset + 8 + length]
        crc = struct.unpack_from(">I", data, offset + 8 + length)[0]
        if zlib.crc32(kind + body) & 0xffffffff != crc:
            _fail("invalid_icon", "Invalid PNG checksum")
        if chunks == 0:
            if kind != b"IHDR" or length != 13:
                _fail("invalid_icon", "PNG must start with IHDR")
            width, height, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", body)
            _dimensions(width, height)
            valid_depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
            if depth not in valid_depths.get(color, set()) or comp != 0 or filt != 0 or interlace not in {0, 1}:
                _fail("invalid_icon", "Unsupported PNG header")
            dimensions = (width, height)
        elif kind == b"IHDR":
            _fail("invalid_icon", "Duplicate PNG header")
        if kind == b"acTL":
            _fail("invalid_icon", "Animated icons are not supported")
        if kind == b"IDAT":
            has_data = True
        if kind == b"IEND":
            if length != 0 or end != len(data) or not has_data:
                _fail("invalid_icon", "Invalid PNG end marker")
            return dimensions
        offset = end
        chunks += 1
        if chunks > 4096:
            _fail("icon_complexity", "Too many PNG chunks")
    _fail("invalid_icon", "PNG is missing its end marker")


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 12 or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        _fail("invalid_icon", "Invalid JPEG icon")
    pos = 2
    dimensions = None
    scanning = False
    has_scan = False
    marker_count = 0
    while pos < len(data):
        if scanning:
            # Entropy bytes escape FF as FF00. Restart markers do not start a
            # new frame. Inspect all later segments so DNL or a second SOF
            # cannot replace small declared dimensions with an oversized frame.
            pos = data.find(b"\xff", pos)
            if pos < 0:
                break
        if data[pos] != 0xff:
            _fail("invalid_icon", "Invalid JPEG marker")
        while pos < len(data) and data[pos] == 0xff:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1
        if scanning and (marker == 0x00 or 0xd0 <= marker <= 0xd7):
            continue
        scanning = False
        marker_count += 1
        if marker_count > 4096:
            _fail("icon_complexity", "Too many JPEG segments")
        if marker == 0xd9:
            if pos != len(data) or dimensions is None or not has_scan:
                _fail("invalid_icon", "Invalid JPEG end marker")
            return dimensions
        if marker in {0xd8, 0x00, 0xdc, 0xde, 0xdf} or 0xd0 <= marker <= 0xd7:
            _fail("invalid_icon", "Unsupported JPEG marker")
        if pos + 2 > len(data):
            break
        length = struct.unpack_from(">H", data, pos)[0]
        if length < 2 or pos + length > len(data):
            _fail("invalid_icon", "Incomplete JPEG segment")
        body = data[pos + 2:pos + length]
        if marker in {0xc0, 0xc1, 0xc2}:
            if len(body) < 6 or dimensions is not None:
                _fail("invalid_icon", "Invalid JPEG dimensions")
            precision, height, width, components = struct.unpack_from(">BHHB", body)
            if precision != 8 or components not in {1, 3, 4} or len(body) != 6 + 3 * components:
                _fail("invalid_icon", "Unsupported JPEG frame")
            _dimensions(width, height)
            dimensions = (width, height)
        elif 0xc0 <= marker <= 0xcf and marker not in {0xc4, 0xc8, 0xcc}:
            _fail("invalid_icon", "Unsupported JPEG encoding")
        if marker == 0xda:
            if dimensions is None or len(body) < 4 or len(body) != 1 + 2 * body[0] + 3:
                _fail("invalid_icon", "JPEG has no valid frame")
            has_scan = scanning = True
        pos += length
    _fail("invalid_icon", "JPEG is missing image data")


def _webp_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP" or struct.unpack_from("<I", data, 4)[0] + 8 != len(data):
        _fail("invalid_icon", "Invalid WebP icon")
    pos = 12
    dimensions = None
    extended = None
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + size]
        if len(body) != size:
            _fail("invalid_icon", "Incomplete WebP chunk")
        if kind == b"VP8X":
            if len(body) != 10 or body[0] & 2:
                _fail("invalid_icon", "Animated or invalid WebP is not supported")
            extended = (int.from_bytes(body[4:7], "little") + 1, int.from_bytes(body[7:10], "little") + 1)
            _dimensions(*extended)
        elif kind == b"VP8L":
            if dimensions is not None or len(body) < 5 or body[0] != 0x2f:
                _fail("invalid_icon", "Invalid WebP lossless data")
            bits = int.from_bytes(body[1:5], "little")
            if bits >> 29:
                _fail("invalid_icon", "Unsupported WebP lossless version")
            dimensions = ((bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1)
        elif kind == b"VP8 ":
            if dimensions is not None or len(body) < 10 or body[3:6] != b"\x9d\x01\x2a" or body[0] & 1:
                _fail("invalid_icon", "Invalid WebP frame")
            dimensions = (struct.unpack_from("<H", body, 6)[0] & 0x3fff, struct.unpack_from("<H", body, 8)[0] & 0x3fff)
        elif kind in {b"ANIM", b"ANMF"}:
            _fail("invalid_icon", "Animated icons are not supported")
        pos += 8 + size + size % 2
    if pos != len(data) or dimensions is None or extended is not None and dimensions != extended:
        _fail("invalid_icon", "Invalid WebP image size")
    _dimensions(*dimensions)
    return dimensions


def _ico_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 22 or data[:4] != b"\x00\x00\x01\x00":
        _fail("invalid_icon", "Invalid ICO icon")
    count = struct.unpack_from("<H", data, 4)[0]
    if not 1 <= count <= 32 or len(data) < 6 + 16 * count:
        _fail("invalid_icon", "Invalid ICO directory")
    largest = (0, 0)
    regions = []
    for index in range(count):
        width, height, _, reserved, _, bpp, size, start = struct.unpack_from("<BBBBHHII", data, 6 + 16 * index)
        width, height = width or 256, height or 256
        if reserved != 0 or size < 12 or start < 6 + 16 * count or start + size > len(data):
            _fail("invalid_icon", "Invalid ICO image offset")
        if any(start < end and start + size > begin for begin, end in regions):
            _fail("invalid_icon", "Overlapping ICO images are not supported")
        regions.append((start, start + size))
        body = data[start:start + size]
        if body.startswith(b"\x89PNG\r\n\x1a\n"):
            actual = _png_dimensions(body)
            if actual != (width, height):
                _fail("invalid_icon", "ICO directory dimensions do not match its PNG")
        else:
            if len(body) < 40:
                _fail("invalid_icon", "Invalid ICO bitmap")
            header, dib_width, dib_height, planes, bits, compression = struct.unpack_from("<IiiHHI", body)
            if header != 40 or dib_width != width or dib_height != height * 2 or planes != 1 or bits not in {1, 4, 8, 24, 32} or compression != 0:
                _fail("invalid_icon", "Unsupported ICO bitmap")
            colors_used = struct.unpack_from("<I", body, 32)[0]
            palette = colors_used or (1 << bits if bits <= 8 else 0)
            if palette > 256:
                _fail("invalid_icon", "Invalid ICO palette")
            required = 40 + palette * 4 + ((width * bits + 31) // 32 * 4) * height + ((width + 31) // 32 * 4) * height
            if required > len(body):
                _fail("invalid_icon", "Incomplete ICO bitmap")
        if width * height > largest[0] * largest[1]:
            largest = (width, height)
    return largest


def sanitize_icon(data: bytes, content_type: str = "") -> tuple[bytes, str]:
    if not isinstance(data, bytes) or not data:
        _fail("invalid_icon", "Icon data must be nonempty bytes")
    if len(data) > MAX_ICON_BYTES:
        _fail("icon_too_large", "Icon exceeds the 512 KiB size limit", 413)
    declared = (content_type or "").split(";", 1)[0].strip().lower()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        _png_dimensions(data)
        actual = "image/png"
    elif data.startswith(b"\xff\xd8"):
        _jpeg_dimensions(data)
        actual = "image/jpeg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        _webp_dimensions(data)
        actual = "image/webp"
    elif data.startswith(b"\x00\x00\x01\x00"):
        _ico_dimensions(data)
        actual = "image/x-icon"
    elif data.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        data = _sanitize_svg(data)
        actual = "image/svg+xml"
    else:
        _fail("invalid_icon", "Only static SVG, PNG, JPEG, WebP, or ICO icons are supported")
    aliases = {"image/jpg": "image/jpeg", "image/vnd.microsoft.icon": "image/x-icon"}
    declared = aliases.get(declared, declared)
    if declared not in {"", "application/octet-stream", actual}:
        _fail("icon_content_type", "Declared icon type does not match its content")
    return data, actual


def _text(value, default="", maximum=256):
    return "".join(c for c in value[:maximum] if ord(c) >= 32 and ord(c) != 127) if isinstance(value, str) else default


def _metadata_url(value):
    if not isinstance(value, str):
        return ""
    try:
        return validate_remote_url(value)
    except IconRemoteError:
        return ""


def _info(value) -> dict[str, Any]:
    value = value if isinstance(value, dict) else {}
    author = value.get("author") if isinstance(value.get("author"), dict) else {}
    license_info = value.get("license") if isinstance(value.get("license"), dict) else {}
    return {
        "name": _text(value.get("name")),
        "author": {"name": _text(author.get("name")), "url": _metadata_url(author.get("url"))},
        "license": {"title": _text(license_info.get("title")), "spdx": _text(license_info.get("spdx"), maximum=128), "url": _metadata_url(license_info.get("url"))},
        "total": max(0, min(1000000, value.get("total", 0))) if type(value.get("total", 0)) is int else 0,
        "version": _text(value.get("version"), maximum=128),
    }


def _slug(value: str, *, name=False):
    if not isinstance(value, str) or len(value) > 128 or not (_ICON_NAME if name else _SLUG).fullmatch(value):
        _fail("invalid_icon_name", "Invalid icon collection or name")
    return value


class IconifyClient:
    def __init__(self, base_url: str = "https://api.iconify.design", fetcher: SafeIconFetcher | None = None):
        normalized = validate_remote_url(base_url)
        if urlsplit(normalized).query:
            _fail("invalid_icon_provider", "Icon provider base URL must not contain a query")
        self.base_url = normalized.rstrip("/")
        self.fetcher = fetcher or SafeIconFetcher()

    def _json(self, path: str, params=None):
        url = self.base_url + "/" + path + ("?" + urlencode(params) if params else "")
        response = self.fetcher.fetch(url, max_bytes=MAX_JSON_BYTES, accepted_types={"application/json"})
        try:
            value = json.loads(response.body)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            _fail("icon_provider_invalid", "Icon provider returned invalid JSON", 502)
        if not isinstance(value, dict):
            _fail("icon_provider_invalid", "Icon provider returned an invalid response shape", 502)
        return value

    def collections(self):
        raw = self._json("collections")
        return {prefix: _info(info) for prefix, info in raw.items() if isinstance(prefix, str) and len(prefix) <= 128 and _SLUG.fullmatch(prefix) and isinstance(info, dict)}

    def search(self, query: str, prefix: str | None = None, limit: int = 40):
        if not isinstance(query, str) or not query.strip() or len(query) > 128:
            _fail("invalid_icon_query", "Icon search query must contain 1 to 128 characters")
        if type(limit) is not int or not 1 <= limit <= 100:
            _fail("invalid_icon_limit", "Icon search limit must be from 1 to 100")
        params = {"query": query.strip(), "limit": max(32, limit)}
        if prefix is not None:
            params["prefix"] = _slug(prefix)
        raw = self._json("search", params)
        icons = raw.get("icons", [])
        if not isinstance(icons, list):
            _fail("icon_provider_invalid", "Icon provider returned an invalid icon list", 502)
        clean = []
        for item in icons:
            if isinstance(item, str) and item.count(":") == 1:
                icon_prefix, icon_name = item.split(":")
                if len(item) <= 257 and _SLUG.fullmatch(icon_prefix) and _ICON_NAME.fullmatch(icon_name) and (prefix is None or prefix == icon_prefix):
                    clean.append(item)
        collections = raw.get("collections", {})
        if not isinstance(collections, dict):
            collections = {}
        return {"icons": clean[:limit], "total": len(clean[:limit]), "limit": limit, "has_more": len(clean) >= limit,
                "collections": {key: _info(value) for key, value in collections.items() if isinstance(key, str) and len(key) <= 128 and _SLUG.fullmatch(key) and isinstance(value, dict)}}

    def collection(self, prefix: str):
        prefix = _slug(prefix)
        raw = self._json("collection", {"prefix": prefix, "info": "true"})
        if raw.get("prefix") != prefix:
            _fail("icon_provider_invalid", "Icon provider returned a different collection", 502)
        def names(items):
            return [item for item in items if isinstance(item, str) and len(item) <= 128 and _ICON_NAME.fullmatch(item)][:50000] if isinstance(items, list) else []
        categories = raw.get("categories", {})
        if not isinstance(categories, dict):
            categories = {}
        return {"prefix": prefix, "title": _text(raw.get("title")), "info": _info(raw.get("info")),
                "total": max(0, min(1000000, raw.get("total", 0))) if type(raw.get("total", 0)) is int else 0,
                "uncategorized": names(raw.get("uncategorized")),
                "categories": {str(key)[:128]: names(value) for key, value in list(categories.items())[:1000]}}

    def icon(self, prefix: str, name: str):
        prefix, name = _slug(prefix), _slug(name, name=True)
        raw = self._json("collections", {"prefix": prefix})
        info = _info(raw.get(prefix))
        response = self.fetcher.fetch(self.base_url + "/" + prefix + "/" + name + ".svg?height=128", max_bytes=MAX_ICON_BYTES)
        data, mime = sanitize_icon(response.body, response.content_type)
        if mime != "image/svg+xml":
            _fail("icon_provider_invalid", "Iconify provider must return an SVG icon", 502)
        return {"data": data, "mime": mime, "metadata": {"provider_url": self.base_url, "prefix": prefix, "name": name,
                "collection": info["name"] or prefix, "author": info["author"], "license": info["license"], "source_url": response.url}}


def fetch_icon_url(url: str, fetcher: SafeIconFetcher | None = None):
    response = (fetcher or SafeIconFetcher()).fetch(url, max_bytes=MAX_ICON_BYTES)
    data, mime = sanitize_icon(response.body, response.content_type)
    return {"data": data, "mime": mime, "metadata": {"source_url": response.url, "source": "url", "license": {"title": "Not provided by source", "spdx": "", "url": ""}}}


class _IconLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "link" or len(self.links) >= 8:
            return
        values = dict(attrs)
        rel = (values.get("rel") or "").lower().split()
        href = values.get("href")
        if ("icon" in rel or "apple-touch-icon" in rel) and isinstance(href, str) and href and len(href) <= 2048:
            self.links.append(href)


def discover_favicon(website_url: str, fetcher: SafeIconFetcher | None = None):
    """Fetch at most four bounded resources; never forward website credentials."""
    normalized = validate_remote_url(website_url)
    parts = urlsplit(normalized)
    origin = urlunsplit((parts.scheme, parts.netloc, "/", "", ""))
    fetcher = fetcher or SafeIconFetcher()
    try:
        result = fetch_icon_url(urljoin(origin, "favicon.ico"), fetcher)
        result["metadata"]["source"] = "favicon"
        result["metadata"]["website_url"] = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        return result
    except IconRemoteError as exc:
        if exc.code in {"icon_private_address", "invalid_icon_url", "icon_dns_busy"}:
            raise
    # Ignore query strings when looking for site metadata, so a URL pasted from
    # an authenticated page cannot send its query token to the discovery fetch.
    page_url = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    try:
        page = fetcher.fetch(page_url, max_bytes=MAX_HTML_BYTES, accepted_types={"text/html", "application/xhtml+xml"})
        parser = _IconLinks()
        parser.feed(page.body.decode("utf-8", errors="replace"))
    except IconRemoteError:
        _fail("favicon_unavailable", "No supported public website icon could be discovered", 404)
    tried = {urljoin(origin, "favicon.ico")}
    attempts = 0
    for href in parser.links:
        candidate = urljoin(page_url, href)
        if candidate in tried:
            continue
        tried.add(candidate)
        attempts += 1
        try:
            result = fetch_icon_url(candidate, fetcher)
            result["metadata"]["source"] = "favicon"
            result["metadata"]["website_url"] = page_url
            return result
        except IconRemoteError:
            if attempts >= 2:
                break
    _fail("favicon_unavailable", "No supported public website icon could be discovered", 404)
