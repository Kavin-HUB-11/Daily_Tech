"""Hardened fetching for publisher pages and feed endpoints.

Every request made through this module passes four checks, in order:

1. URL policy. Only http and https. No embedded credentials. Ports 80 and 443 only.
   Every resolved address must be public: loopback, private, link-local (including the
   cloud metadata address 169.254.169.254), CGNAT, multicast, reserved and unspecified
   addresses are rejected. IPv4-mapped IPv6 addresses are unwrapped before the check.
2. robots.txt (RFC 9309 status semantics), per origin, cached. Checked before every
   request, including each redirect hop.
3. Redirects are followed manually: at most MAX_REDIRECTS, and every hop is re-validated.
4. Size. A response whose declared or streamed size exceeds the limit is rejected,
   not truncated.

Known gap: the address is checked before connecting. A DNS record that changes between
the check and the connection (DNS rebinding) is not prevented by this module.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib import robotparser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)

ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({80, 443})
BLOCKED_HOSTNAMES = frozenset({"localhost", "localhost.localdomain"})
MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 512 * 1024
MAX_ROBOTS_BYTES = 512 * 1024
ROBOTS_OK_TTL_SECONDS = 24 * 3600
ROBOTS_ERROR_TTL_SECONDS = 3600
ROBOT_AGENT = "TechRadar"  # matched against robots.txt User-agent groups
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

Resolver = Callable[[str], list[str]]


class FetchError(Exception):
    """Network failure, HTTP error, size or redirect violation."""


class UnsafeURLError(FetchError):
    """The URL was rejected by policy before any request was made."""


class BlockedByRobots(FetchError):
    """robots.txt disallows the URL for our user agent."""


def system_resolver(hostname: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"DNS lookup failed for {hostname}") from exc
    return sorted({info[4][0] for info in infos})


def is_public_address(text: str) -> bool:
    ip = ipaddress.ip_address(text)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def validate_url(url: str, resolver: Resolver | None = None) -> list[str]:
    """Raise UnsafeURLError unless the URL may be requested. Returns the public addresses
    that were checked. Makes no request itself."""
    parts = urlsplit(url)
    if (parts.scheme or "").lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError(f"scheme '{parts.scheme}' is not allowed")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURLError("URL contains credentials")
    host = (parts.hostname or "").strip(".").lower()
    if not host:
        raise UnsafeURLError("URL has no host")
    if host in BLOCKED_HOSTNAMES or host.endswith(".localhost"):
        raise UnsafeURLError("localhost is not allowed")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError("invalid port") from exc
    if port is not None and port not in ALLOWED_PORTS:
        raise UnsafeURLError(f"port {port} is not allowed")

    try:
        addresses = [str(ipaddress.ip_address(host))]  # literal IP: no DNS needed
    except ValueError:
        addresses = (resolver or system_resolver)(host)
    if not addresses:
        raise UnsafeURLError(f"{host} has no addresses")
    for address in addresses:
        if not is_public_address(address):
            raise UnsafeURLError(f"{host} resolves to a non-public address")
    return addresses


def pin_target(url: str, addresses: list[str]) -> tuple[str, dict[str, str], dict[str, str]]:
    """Connect to the exact address that was checked, not to the hostname.

    Closes the DNS rebinding gap: a name cannot resolve to a private address between the
    check and the connection, because the connection never looks the name up again. The Host
    header and TLS server name keep the original hostname, so virtual hosting and certificate
    checks still work. Literal IP URLs need no pinning.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
        return url, {}, {}
    except ValueError:
        pass
    address = addresses[0]
    ip_host = f"[{address}]" if ":" in address else address
    netloc = ip_host + (f":{parts.port}" if parts.port else "")
    target = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
    return target, {"Host": parts.netloc}, {"sni_hostname": host}


class OriginThrottle:
    """Minimum gap between requests to the same origin. The gap is the larger of the
    configured interval and the site's robots.txt Crawl-delay for our agent."""

    def __init__(self, min_interval: float | None = None, *,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.min_interval = settings.page_min_interval_seconds if min_interval is None else min_interval
        self.clock = clock
        self.sleep = sleep
        self._last: dict[str, float] = {}
        self.waits = 0

    def wait(self, url: str, crawl_delay: float | None = None) -> None:
        origin = _origin(url)
        interval = max(self.min_interval, crawl_delay or 0.0)
        last = self._last.get(origin)
        if last is not None:
            remaining = last + interval - self.clock()
            if remaining > 0:
                self.waits += 1
                self.sleep(remaining)
        self._last[origin] = self.clock()


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


@dataclass(frozen=True)
class FetchResult:
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    redirects: int


def _get(client: httpx.Client, url: str, *, permit: Callable[[str], bool] | None,
         resolver: Resolver | None, max_redirects: int, max_bytes: int,
         before_request: Callable[[str], None] | None = None) -> FetchResult:
    """One logical GET with manual redirects. Returns the final response, any status.

    Raises FetchError for network failures, too many redirects, oversized bodies and
    redirects without a Location header. Raises UnsafeURLError and BlockedByRobots
    before any request is made to a rejected URL.
    """
    current = url
    redirects = 0
    while True:
        addresses = validate_url(current, resolver)
        if permit is not None and not permit(current):
            raise BlockedByRobots(f"robots.txt disallows {current}")
        if before_request is not None:
            before_request(current)
        target, headers, extensions = pin_target(current, addresses)
        try:
            with client.stream("GET", target, headers=headers, extensions=extensions,
                               follow_redirects=False) as response:
                status = response.status_code
                if status in REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchError(f"HTTP {status} without Location header")
                    if redirects >= max_redirects:
                        raise FetchError(f"more than {max_redirects} redirects")
                    redirects += 1
                    current = urljoin(current, location)
                    continue

                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > max_bytes:
                    raise FetchError(f"response declares {declared} bytes, above the {max_bytes} limit")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise FetchError(f"response exceeds the {max_bytes} byte limit")
                return FetchResult(
                    final_url=current,
                    status_code=status,
                    content_type=response.headers.get("content-type", ""),
                    body=bytes(body),
                    redirects=redirects,
                )
        except httpx.HTTPError as exc:
            raise FetchError(f"{type(exc).__name__}: {exc}") from exc


@dataclass
class _RobotsEntry:
    kind: str  # rules | allow_all | deny_all
    parser: robotparser.RobotFileParser | None
    expires_at: float


class RobotsPolicy:
    """robots.txt per origin, following RFC 9309 status semantics:
    - 2xx: parse and apply the rules;
    - 4xx: the file is unavailable, so access is allowed;
    - 5xx or network failure: the site may be unreachable, so access is denied for a
      shorter period and retried later.
    """

    def __init__(self, client: httpx.Client, *, resolver: Resolver | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 throttle: OriginThrottle | None = None) -> None:
        self.client = client
        self.resolver = resolver
        self.clock = clock
        self.throttle = throttle or OriginThrottle(clock=clock)
        self._cache: dict[str, _RobotsEntry] = {}
        self.stats: Counter = Counter()

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme.lower()}://{parts.netloc.lower()}"
        entry = self._entry(origin)
        if entry.kind == "deny_all":
            return False
        if entry.kind == "allow_all" or entry.parser is None:
            return True
        return entry.parser.can_fetch(ROBOT_AGENT, url)

    def crawl_delay(self, url: str) -> float | None:
        entry = self._entry(_origin(url))
        if entry.kind != "rules" or entry.parser is None:
            return None
        delay = entry.parser.crawl_delay(ROBOT_AGENT)
        return float(delay) if delay is not None else None

    def _entry(self, origin: str) -> _RobotsEntry:
        now = self.clock()
        cached = self._cache.get(origin)
        if cached is not None and cached.expires_at > now:
            return cached
        entry = self._load(f"{origin}/robots.txt", now)
        self._cache[origin] = entry
        self.stats[f"robots_{entry.kind}"] += 1
        return entry

    def _load(self, robots_url: str, now: float) -> _RobotsEntry:
        try:
            result = _get(self.client, robots_url, permit=None, resolver=self.resolver,
                          max_redirects=MAX_REDIRECTS, max_bytes=MAX_ROBOTS_BYTES,
                          before_request=self.throttle.wait)
        except FetchError as exc:
            log.warning("robots_unreachable", extra={"robots_url": robots_url, "error": str(exc)})
            return _RobotsEntry("deny_all", None, now + ROBOTS_ERROR_TTL_SECONDS)

        status = result.status_code
        if 200 <= status < 300:
            if not result.body.strip():
                return _RobotsEntry("allow_all", None, now + ROBOTS_OK_TTL_SECONDS)
            parser = robotparser.RobotFileParser()
            parser.parse(result.body.decode("utf-8", "replace").splitlines())
            return _RobotsEntry("rules", parser, now + ROBOTS_OK_TTL_SECONDS)
        if 400 <= status < 500:
            return _RobotsEntry("allow_all", None, now + ROBOTS_OK_TTL_SECONDS)
        return _RobotsEntry("deny_all", None, now + ROBOTS_ERROR_TTL_SECONDS)


@dataclass(frozen=True)
class PageResult:
    status: str  # ok | blocked_robots | unsafe_url | failed
    final_url: str | None = None
    body: bytes = b""
    content_type: str = ""
    error: str | None = None


@dataclass
class PageFetcher:
    """Fetches publisher pages under the full policy. One instance per collection run,
    so the robots.txt cache is shared across sources."""

    client: httpx.Client
    resolver: Resolver | None = None
    max_redirects: int = MAX_REDIRECTS
    max_bytes: int = MAX_RESPONSE_BYTES
    robots: RobotsPolicy | None = None
    throttle: OriginThrottle | None = None
    stats: Counter = field(default_factory=Counter)

    def __post_init__(self) -> None:
        if self.throttle is None:
            self.throttle = OriginThrottle()
        if self.robots is None:
            self.robots = RobotsPolicy(self.client, resolver=self.resolver, throttle=self.throttle)

    def _pace(self, url: str) -> None:
        self.throttle.wait(url, self.robots.crawl_delay(url))

    def fetch(self, url: str) -> PageResult:
        try:
            result = _get(self.client, url, permit=self.robots.allowed, resolver=self.resolver,
                          max_redirects=self.max_redirects, max_bytes=self.max_bytes,
                          before_request=self._pace)
        except BlockedByRobots as exc:
            return self._outcome("blocked_robots", error=str(exc))
        except UnsafeURLError as exc:
            return self._outcome("unsafe_url", error=str(exc))
        except FetchError as exc:
            return self._outcome("failed", error=str(exc))

        if result.status_code >= 400:
            return self._outcome("failed", error=f"HTTP {result.status_code}")
        return self._outcome("ok", final_url=result.final_url, body=result.body,
                             content_type=result.content_type)

    def _outcome(self, status: str, **kwargs) -> PageResult:
        self.stats[status] += 1
        return PageResult(status=status, **kwargs)
