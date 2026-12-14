"""Small shared helpers: slug generation and URL safety validation."""
import re
import socket
from urllib.parse import urlparse


def generate_slug(title):
    """Generates a URL-safe slug from a title."""
    if not title:
        return ""
    return re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')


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
        # block loopback/local
        if hostname in ['localhost', '127.0.0.1', '::1', '0.0.0.0']:
            return False
        try:
            ip = socket.gethostbyname(hostname)
        except Exception:
            return False
        # block private ranges
        ip_parts = [int(x) for x in ip.split('.')]
        if ip_parts[0] == 10:
            return False
        if ip_parts[0] == 192 and ip_parts[1] == 168:
            return False
        if ip_parts[0] == 172 and 16 <= ip_parts[1] <= 31:
            return False
        if ip_parts[0] == 127:
            return False
        return True
    except Exception:
        return False
