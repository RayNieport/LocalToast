"""Small shared helpers: slug generation and URL safety validation."""
import ipaddress
import re
import socket
from urllib.parse import urlparse


def generate_slug(title):
    """Generates a URL-safe slug from a title."""
    if not title:
        return ""
    return re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')


def is_valid_slug(slug):
    """True if ``slug`` is safe as a single path component.

    Rejects empties, path separators, and ``.``/``..`` so user-supplied slugs
    cannot escape the recipes directory when joined onto CONTENT_DIR
    (``os.path.join`` also keeps an absolute second component as-is).
    """
    return bool(slug) and "/" not in slug and slug not in (".", "..")


# Hostnames that must never be treated as safe, even before resolution.
BLOCKED_HOSTNAMES = {'localhost', '127.0.0.1', '::1', '0.0.0.0'}


def is_blocked_ip(ip):
    """True for anything that is not a globally routable unicast address:
    loopback, private, CGNAT (100.64.0.0/10), link-local (incl. cloud
    metadata 169.254.169.254), multicast, reserved, or unspecified.

    Note: the positive is_global check is used because ipaddress.is_private
    does NOT classify CGNAT shared address space as private, and multicast
    addresses report is_global=True, so is_multicast is checked separately.
    """
    return (not ip.is_global) or ip.is_multicast


def is_safe_url(url):
    """Validates that a URL belongs to a public, non-local domain."""
    if not url or not url.strip():
        return False
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ['http', 'https']:
            return False
        hostname = parsed.hostname
        if not hostname:
            return False
        # block loopback/local literals
        if hostname in BLOCKED_HOSTNAMES:
            return False
        # Resolve to every address (IPv4 and IPv6) and reject if ANY is blocked
        try:
            addresses = [ipaddress.ip_address(hostname)]  # IP literal
        except ValueError:
            addresses = [
                ipaddress.ip_address(info[4][0])
                for info in socket.getaddrinfo(hostname, None)
            ]
        if not addresses:
            return False
        return not any(is_blocked_ip(addr) for addr in addresses)
    except Exception:
        return False
