"""Offline smoke tests for the SSRF guard (netguard + utils).

Needs only ``requests`` (netguard's sole third-party dependency) plus pytest.
The tests avoid live DNS/HTTP by using IP literals and the pinned-IP
synthesis path, so they run identically offline and in CI.

Run from the repository root:

    pip install requests pytest
    python -m pytest tests/ -q
"""
import ipaddress
import requests
import socket
import sys
import time
from pathlib import Path

import pytest

# App modules live in src/ and import each other by bare module name
# (uvicorn runs with /app as CWD), so mirror that layout here.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import netguard  # noqa: E402  (must come after the sys.path shim)
from netguard import BlockedAddressError, BlockedURLError, pinned_host, resolve_public  # noqa: E402
from utils import is_blocked_ip, is_safe_url, is_valid_slug  # noqa: E402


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


# --- safe_get redirect handling (stubbed session; no network) ---


class _FakeResponse:
    """Minimal stand-in for requests.Response (status + headers only)."""

    def __init__(self, status, location=None):
        self.status_code = status
        self.headers = {"Location": location} if location else {}


def _stub_redirect_session(monkeypatch, respond):
    """Installs a fake requests.Session that replays canned responses and records each request."""
    calls = []

    class FakeSession:
        def get(self, url, timeout=None, headers=None, allow_redirects=True):
            calls.append((url, dict(headers or {})))
            return respond(url)

        def close(self):
            pass

    monkeypatch.setattr(netguard.requests, "Session", FakeSession)
    return calls


@pytest.mark.parametrize("initial_referer", [None, "http://origin.example/page"])
def test_safe_get_refreshes_referer_per_hop(monkeypatch, initial_referer):
    def respond(url):
        if url.endswith("/a"):
            return _FakeResponse(302, "/b")  # relative Location, like real servers send
        return _FakeResponse(200)

    calls = _stub_redirect_session(monkeypatch, respond)
    monkeypatch.setattr(netguard, "resolve_public", lambda url: ("example.com", 80, "1.2.3.4"))

    headers = {"Referer": initial_referer} if initial_referer else None
    response = netguard.safe_get("http://example.com/a", headers=headers)

    assert response.status_code == 200
    assert len(calls) == 2
    # First hop carries the caller-supplied referer (or none at all)...
    if initial_referer:
        assert calls[0][1]["Referer"] == initial_referer
    else:
        assert "Referer" not in calls[0][1]
    # ...every later hop carries the URL that redirected us, like a browser.
    assert calls[1][0] == "http://example.com/b"
    assert calls[1][1]["Referer"] == "http://example.com/a"


def test_safe_get_blocks_redirect_to_internal_target(monkeypatch):
    calls = _stub_redirect_session(
        monkeypatch,
        lambda url: _FakeResponse(302, "http://169.254.169.254/latest/meta-data/"),
    )

    def fake_resolve(url):
        if url.startswith("http://example.com"):
            return ("example.com", 80, "1.2.3.4")
        raise BlockedURLError(f"blocked: {url}")

    monkeypatch.setattr(netguard, "resolve_public", fake_resolve)

    with pytest.raises(BlockedURLError):
        netguard.safe_get("http://example.com/a")
    assert len(calls) == 1  # the internal hop is never fetched


def test_safe_get_gives_up_after_max_redirects(monkeypatch):
    calls = _stub_redirect_session(monkeypatch, lambda url: _FakeResponse(302, "/loop"))
    monkeypatch.setattr(netguard, "resolve_public", lambda url: ("example.com", 80, "1.2.3.4"))

    with pytest.raises(BlockedURLError, match="Too many redirects"):
        netguard.safe_get("http://example.com/loop", max_redirects=3)
    assert len(calls) == 4  # initial request + 3 redirect hops


def test_safe_get_deadline_already_expired(monkeypatch):
    calls = _stub_redirect_session(monkeypatch, lambda url: _FakeResponse(200))
    monkeypatch.setattr(netguard, "resolve_public", lambda url: ("example.com", 80, "1.2.3.4"))

    with pytest.raises(requests.exceptions.Timeout):
        netguard.safe_get("http://example.com/a", deadline=time.monotonic() - 1)
    # Budget already spent: aborted before the first hop, no DNS or requests.
    assert calls == []


def test_safe_get_deadline_shrinks_hop_timeout(monkeypatch):
    seen = []

    class FakeSession:
        def get(self, url, timeout=None, headers=None, allow_redirects=True):
            seen.append(timeout)
            return _FakeResponse(200)

        def close(self):
            pass

    monkeypatch.setattr(netguard.requests, "Session", FakeSession)
    monkeypatch.setattr(netguard, "resolve_public", lambda url: ("example.com", 80, "1.2.3.4"))

    response = netguard.safe_get(
        "http://example.com/a", timeout=(5, 10), deadline=time.monotonic() + 2
    )
    assert response.status_code == 200
    assert len(seen) == 1
    connect, read = seen[0]
    # Both clamped to the ~2s remaining budget, well under the 5s/10s originals.
    assert 0 < connect <= 2.0 and connect < 5
    assert 0 < read <= 2.0 and read < 10


# --- resolver wrapper details ---


def test_pinned_results_forward_flags_and_kwargs(monkeypatch):
    seen = {}

    def fake_resolver(host, port, family, socktype, proto, flags=0, **kwargs):
        seen["flags"] = flags
        seen["kwargs"] = kwargs
        return []  # force the synthesized path

    monkeypatch.setattr(netguard, "_real_getaddrinfo", fake_resolver)

    with pinned_host("example.com", "1.2.3.4"):
        netguard._guarded_getaddrinfo("example.com", 80, flags=socket.AI_CANONNAME, foo="bar")

    assert seen["flags"] == socket.AI_CANONNAME
    assert seen["kwargs"] == {"foo": "bar"}


def test_resolve_public_blocked_address_stays_specific(monkeypatch):
    # A hostname whose (stubbed) resolution is non-public must raise the
    # specific BlockedAddressError, which is also a socket.gaierror so
    # library DNS-failure handlers still recognize it.
    def fake_resolver(host, port, family=0, type=0, proto=0, flags=0, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port or 0))]

    monkeypatch.setattr(netguard, "_real_getaddrinfo", fake_resolver)

    with pytest.raises(BlockedAddressError) as excinfo:
        resolve_public("http://internal.example.com/")

    assert isinstance(excinfo.value, socket.gaierror)
    assert isinstance(excinfo.value, BlockedURLError)


# --- slug validation ---


def test_is_valid_slug_rejects_traversal():
    assert is_valid_slug("welcome-to-localtoast")
    assert not is_valid_slug("")
    assert not is_valid_slug(None)
    assert not is_valid_slug(".")
    assert not is_valid_slug("..")
    assert not is_valid_slug("a/b")