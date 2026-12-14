"""Offline smoke tests for the SSRF guard (netguard + utils).

Needs only ``requests`` (netguard's sole third-party dependency) plus pytest.
The tests avoid live DNS/HTTP by using IP literals and the pinned-IP
synthesis path, so they run identically offline and in CI.

Run from the repository root:

    pip install requests pytest
    python -m pytest tests/ -q
"""
import ipaddress
import socket
import sys
from pathlib import Path

import pytest

# App modules live in src/ and import each other by bare module name
# (uvicorn runs with /app as CWD), so mirror that layout here.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import netguard  # noqa: E402  (must come after the sys.path shim)
from netguard import BlockedURLError, pinned_host, resolve_public  # noqa: E402
from utils import is_blocked_ip, is_safe_url  # noqa: E402


# --- is_safe_url (UX-level check at route boundaries) ---

@pytest.mark.parametrize("url", [
    None, "", "   ",
    "ftp://example.com/recipe",
    "http://localhost/recipe",
    "http://127.0.0.1:8080/",
    "http://[::1]/",
    "http://10.0.0.5/",
    "http://192.168.1.1/",
    "http://172.16.0.1/",
    "http://169.254.169.254/latest/meta-data/",  # cloud metadata
    "http://100.64.0.1/",                        # CGNAT shared space
])
def test_is_safe_url_rejects_internal_or_invalid(url):
    assert is_safe_url(url) is False


def test_is_safe_url_accepts_public_ip_literals():
    assert is_safe_url("http://8.8.8.8/") is True
    assert is_safe_url("https://93.184.216.0/img.png") is True


def test_is_blocked_ip_classifications():
    assert is_blocked_ip(ipaddress.ip_address("127.0.0.1"))
    assert is_blocked_ip(ipaddress.ip_address("169.254.169.254"))
    assert is_blocked_ip(ipaddress.ip_address("100.64.0.1"))
    assert is_blocked_ip(ipaddress.ip_address("224.0.0.1"))   # multicast
    assert is_blocked_ip(ipaddress.ip_address("fc00::1"))     # IPv6 ULA
    assert not is_blocked_ip(ipaddress.ip_address("8.8.8.8"))
    assert not is_blocked_ip(
        ipaddress.ip_address("2606:2800:220:1:248:1893:25c8:1946")
    )


# --- netguard installation / allowlist ---

def test_getaddrinfo_wrapper_installed():
    assert getattr(socket.getaddrinfo, "_netguard_wrapped", False)


def test_internal_allowlist_covers_bind_and_hugo_hosts():
    # uvicorn binds INGESTER_BIND_HOST at startup; if the wrapper blocked it,
    # the server would fail to boot whenever HUGO_INTERNAL_URL points elsewhere.
    from config import INGESTER_BIND_HOST
    assert INGESTER_BIND_HOST.lower() in netguard._internal_hosts
    hugo_host = netguard.urlparse(netguard.HUGO_INTERNAL_URL).hostname
    assert hugo_host is None or hugo_host.lower() in netguard._internal_hosts


# --- resolve_public ---

def test_resolve_public_ip_literal():
    host, port, ip = resolve_public("http://8.8.8.8/some/path")
    assert (host, port, ip) == ("8.8.8.8", 80, "8.8.8.8")
    host, port, ip = resolve_public("https://93.184.216.0/")
    assert (host, port, ip) == ("93.184.216.0", 443, "93.184.216.0")


@pytest.mark.parametrize("url", [
    "ftp://8.8.8.8/",
    "http://127.0.0.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]/",
    "http://example.com:notaport/",   # malformed port -> BlockedURLError, not ValueError
])
def test_resolve_public_raises_blocked_urlerror(url):
    with pytest.raises(BlockedURLError):
        resolve_public(url)


# --- IP pinning ---

def test_pinned_host_forces_validated_ip(monkeypatch):
    # Stub the "real" resolver so the test never touches DNS and stays
    # deterministic: the pin must win even when DNS disagrees (the
    # rebinding case _pinned_results synthesizes for).
    def fake_resolver(host, port, family, socktype, proto, flags=0, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("9.9.9.9", port or 0))]

    monkeypatch.setattr(netguard, "_real_getaddrinfo", fake_resolver)
    with pinned_host("example.com", "1.2.3.4"):
        infos = socket.getaddrinfo("example.com", 80)
    assert infos, "expected at least one resolution result"
    assert all(i[4][0] == "1.2.3.4" for i in infos)


def test_pins_do_not_leak_after_context():
    with pinned_host("example.com", "1.2.3.4"):
        pass
    assert "example.com" not in netguard._pins()