"""SSRF-safe outbound fetching: validation, IP pinning, and connect-time enforcement.

Two layers of defense:

1. ``utils.is_safe_url`` — fast, UX-level rejection used at route boundaries.
2. This module — enforcement where it actually matters:
   - A process-wide ``socket.getaddrinfo`` wrapper that raises
     ``BlockedAddressError`` when any resolved address is not globally
     routable, so even redirects *inside* third-party libraries (e.g.
     recipe-scrapers) cannot reach internal targets.
   - Thread-local IP pins (``pinned_host``) so a validated hostname is
     connected to by the exact IP that was validated, closing the
     DNS-rebinding TOCTOU window between validation and connect.
   - ``safe_get`` re-validates and re-pins every redirect hop.

Hostnames on a small internal allowlist (default: the Hugo poll target from
``config.HUGO_INTERNAL_URL``) are exempt from the blocked-address check so
the ingester can still reach its own Nginx.

Known limitations: pins cover a single resolved address per host (if that
address is dead the fetch fails instead of trying a sibling); the wrapper is
process-wide, so any future code that legitimately needs internal addresses
must be added to the allowlist via ``allow_internal_host``.
"""
import ipaddress
import socket
import threading
from contextlib import contextmanager
from urllib.parse import urljoin, urlparse

import requests

from config import HUGO_INTERNAL_URL
from utils import BLOCKED_HOSTNAMES, is_blocked_ip


class BlockedURLError(Exception):
    """A URL was rejected by the SSRF guard."""


class BlockedAddressError(BlockedURLError):
    """DNS resolved to a non-public address (raised at connect time)."""


_tl = threading.local()
_install_lock = threading.Lock()

# Capture the pre-wrapper resolver once; the marker attribute keeps
# repeated imports (or module reloads) from double-wrapping.
_real_getaddrinfo = getattr(socket.getaddrinfo, "_netguard_real", socket.getaddrinfo)

# Hostnames exempt from the blocked-address check (our own Hugo poll target).
_internal_hosts = set()


def allow_internal_host(host):
    """Exempts a hostname from connect-time blocking (internal/test use)."""
    if host:
        _internal_hosts.add(host.lower().strip("[]"))


allow_internal_host(urlparse(HUGO_INTERNAL_URL).hostname)


def _pins():
    """Thread-local map of hostname -> pinned IP address string."""
    pins = getattr(_tl, "pins", None)
    if pins is None:
        pins = _tl.pins = {}
    return pins


@contextmanager
def pinned_host(host, ip):
    """Pins a hostname to a specific IP for the current thread only."""
    key = host.lower()
    pins = _pins()
    pins[key] = str(ip)
    try:
        yield
    finally:
        pins.pop(key, None)


@contextmanager
def pinned_for_url(url):
    """Resolves and pins the host of ``url`` for the current thread.

    Raises BlockedURLError if the URL or its resolution is not public.
    Use around third-party fetches (e.g. ``scrape_me``) so same-host
    redirects hit the validated IP; cross-host redirects fall through to
    the wrapper's connect-time enforcement.
    """
    host, _port, ip = resolve_public(url)
    with pinned_host(host, ip):
        yield


def _pinned_results(host, port, family, socktype, proto, pinned_ip):
    """Builds getaddrinfo-style results containing only the pinned address."""
    ip = ipaddress.ip_address(pinned_ip)
    af = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    if family in (0, -1, None):
        family = af
    socktype = socktype or socket.SOCK_STREAM
    # Prefer realistic results from the real resolver when it still agrees.
    try:
        infos = _real_getaddrinfo(host, port, family, socktype, proto, 0)
        matched = [i for i in infos if i[4][0] == pinned_ip]
        if matched:
            return matched
    except Exception:
        pass
    # DNS now answers differently (the rebinding case) — synthesize instead.
    addr = (pinned_ip, port or 0) if ip.version == 4 else (pinned_ip, port or 0, 0, 0)
    return [(family, socktype, proto, "", addr)]


def _guarded_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0, **kwargs):
    pins = getattr(_tl, "pins", None)
    if host and pins and host.lower() in pins:
        return _pinned_results(host, port, family, type, proto, pins[host.lower()])

    infos = _real_getaddrinfo(host, port, family, type, proto, flags, **kwargs)

    # Enforcement: never hand out (and thus never connect to) a non-public
    # address, unless the host is explicitly allowlisted for internal use.
    if host and host.lower() not in _internal_hosts:
        for info in infos:
            try:
                ip = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            if is_blocked_ip(ip):
                raise BlockedAddressError(f"Blocked non-public address for {host!r}: {ip}")
    return infos


def _install():
    """Wraps socket.getaddrinfo once (idempotent, re-import safe)."""
    with _install_lock:
        current = socket.getaddrinfo
        if getattr(current, "_netguard_wrapped", False):
            return
        wrapper = _guarded_getaddrinfo
        wrapper._netguard_wrapped = True
        wrapper._netguard_real = _real_getaddrinfo
        socket.getaddrinfo = wrapper


_install()


def resolve_public(url):
    """Validates and resolves a URL to a public ``(host, port, ip)`` triple.

    Raises BlockedURLError for non-http(s) schemes, blocked host literals,
    and any resolution that is not globally routable. Mirrors the wrapper's
    enforcement up front so callers get a clear error before connecting.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise BlockedURLError(f"Unsupported scheme: {url}")
    host = parsed.hostname
    if not host or host.lower() in BLOCKED_HOSTNAMES:
        raise BlockedURLError(f"Blocked host: {url}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        ip = ipaddress.ip_address(host)  # IP literal
    except ValueError:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM, 0, 0)  # wrapper-enforced
        if not infos:
            raise BlockedURLError(f"No addresses for {host}")
        ip = ipaddress.ip_address(infos[0][4][0])
    if is_blocked_ip(ip):
        raise BlockedURLError(f"Blocked non-public address for {url}: {ip}")
    return host, port, str(ip)


def safe_get(url, timeout=10, headers=None, referer=None, max_redirects=5):
    """GETs a URL with validation, IP pinning, and per-hop redirect checks.

    Every hop is re-validated and re-pinned; a redirect to a non-public
    target raises BlockedURLError instead of being followed.
    """
    hdrs = dict(headers or {})
    if referer:
        hdrs["Referer"] = referer
    current = url
    for _ in range(max_redirects + 1):
        host, _port, ip = resolve_public(current)
        with pinned_host(host, ip):
            response = requests.get(current, timeout=timeout, headers=hdrs, allow_redirects=False)
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location")
            if not location:
                return response
            current = urljoin(current, location)
            continue
        return response
    raise BlockedURLError(f"Too many redirects: {url}")