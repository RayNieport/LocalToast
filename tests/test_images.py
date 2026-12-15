"""Offline tests for image acquisition (curl fallback argv construction).

Needs Pillow (``images.py`` imports it at module level); no network is used.
The whole module skips itself when Pillow is missing, so the rest of the
suite stays runnable with only ``requests`` + ``pytest``.

Run from the repository root:

    pip install pytest pillow
    python -m pytest tests/ -q
"""
import sys
import time
from pathlib import Path

import pytest

# App modules live in src/ and import each other by bare module name
# (uvicorn runs with /app as CWD), so mirror that layout here.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

pytest.importorskip("PIL", reason="Pillow not installed; image tests are skipped")

import images  # noqa: E402  (must come after the sys.path shim and importorskip)


class _FakeCompletedProcess:
    def __init__(self, returncode=1, stdout=b""):
        self.returncode = returncode
        self.stdout = stdout


def _capture_curl(monkeypatch):
    """Runs one _curl_get hop with a stubbed subprocess.run; returns the capture dict."""
    captured = {}

    def fake_run(cmd, capture_output):
        captured["cmd"] = cmd
        return _FakeCompletedProcess(returncode=1)  # abort at hop 1; argv is what we check

    monkeypatch.setattr(images.subprocess, "run", fake_run)
    return captured


def test_curl_resolve_entry_brackets_ipv6_host(monkeypatch):
    captured = _capture_curl(monkeypatch)
    # 2606:2800::1 is a public IPv6 literal, so resolve_public accepts it
    # without DNS; urlparse strips the URL's brackets from the host.
    images._curl_get("http://[2606:2800::1]/img.png", {"User-Agent": "test-agent"})
    entry = captured["cmd"][captured["cmd"].index("--resolve") + 1]
    # The entry must be re-bracketed or curl rejects it with
    # "(49) Could not parse CURLOPT_RESOLVE entry".
    assert entry == "[2606:2800::1]:80:[2606:2800::1]"


def test_curl_resolve_entry_plain_hostname_unchanged(monkeypatch):
    captured = _capture_curl(monkeypatch)
    monkeypatch.setattr(images, "resolve_public", lambda url: ("example.com", 80, "93.184.216.0"))
    images._curl_get("http://example.com/img.png", {})
    entry = captured["cmd"][captured["cmd"].index("--resolve") + 1]
    assert entry == "example.com:80:93.184.216.0"


def test_curl_max_time_respects_deadline(monkeypatch):
    captured = _capture_curl(monkeypatch)
    monkeypatch.setattr(images, "resolve_public", lambda url: ("example.com", 80, "93.184.216.0"))
    images._curl_get("http://example.com/img.png", {}, deadline=time.monotonic() + 3)
    cmd = captured["cmd"]
    # --max-time is clamped to the remaining budget (ceil(~3)), not the 15s default.
    assert cmd[cmd.index("--max-time") + 1] == "3"


def test_curl_gives_up_when_budget_exhausted(monkeypatch):
    captured = _capture_curl(monkeypatch)
    result = images._curl_get("http://example.com/img.png", {}, deadline=time.monotonic() - 1)
    assert result is None
    # Deadline checked before resolve/subprocess: no DNS, no spawn.
    assert "cmd" not in captured