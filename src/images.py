"""Image acquisition and processing: download, EXIF fix, WebP/JPG variants.

Future OCR image prep (deskew, contrast) belongs here as well; the OCR engine
itself should live in its own module.
"""
import math
import os
import subprocess
import tempfile
import time
from io import BytesIO
from urllib.parse import urljoin

from PIL import Image, ImageOps

from config import FAKE_BROWSER_HEADERS, IMAGE_FETCH_BUDGET, IMAGE_MAX_PIXELS
from netguard import resolve_public, safe_get

# Prevent decompression bombs
Image.MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS

# Cover image variants: (filename suffix, width, height, jpg quality, webp quality)
COVER_SIZES = [
    ("", 800, 600, 80, 80),
    ("_small", 400, 300, 50, 50),
]


def _curl_get(url, headers, max_redirects=5, deadline=None):
    """Downloads via system curl with --resolve pinning.

    Redirects are followed manually (no -L) so every hop goes through
    resolve_public again; `curl -L` would bypass the SSRF guard.
    ``--max-time`` is an absolute total-time cap per hop; when ``deadline``
    (a ``time.monotonic()`` timestamp) is set, it is clamped to the
    remaining budget and hops stop once the budget is spent.
    Returns the response body bytes, or None on failure.
    """
    # Forward every header except User-Agent (curl has a dedicated flag for
    # that one). Values containing CR/LF are skipped so a crafted header
    # value cannot smuggle extra arguments or headers into curl.
    extra_headers = []
    for name, value in headers.items():
        if name.lower() == "user-agent" or "\r" in value or "\n" in value:
            continue
        extra_headers.extend(["-H", f"{name}: {value}"])

    current = url
    for _ in range(max_redirects + 1):
        max_time = "15"
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None  # shared budget exhausted
            max_time = str(max(1, min(15, math.ceil(remaining))))
        host, port, ip = resolve_public(current)
        # curl parses --resolve entries as host:port:address; IPv6 literals
        # (urlparse strips the URL's brackets) must be re-bracketed or curl
        # rejects the entry with "(49) Could not parse CURLOPT_RESOLVE entry".
        resolve_host = f"[{host}]" if ":" in host else host
        resolve_addr = f"[{ip}]" if ":" in ip else ip
        with tempfile.NamedTemporaryFile(prefix="lt-curl-") as tmp:
            cmd = [
                "curl", "-sS", "-A", headers.get("User-Agent", ""),
                *extra_headers,
                "--max-time", max_time,
                "--resolve", f"{resolve_host}:{port}:{resolve_addr}",
                "-o", tmp.name,
                "-w", "%{http_code} %{redirect_url}",
                current,
            ]
            result = subprocess.run(cmd, capture_output=True)
            if result.returncode != 0:
                return None
            status, _, redirect_url = result.stdout.decode("ascii", "replace").rpartition(" ")
            if status.startswith("3") and redirect_url:
                current = urljoin(current, redirect_url)
                continue
            with open(tmp.name, "rb") as f:
                return f.read()
    return None


def download_image_with_fallback(image_url, source_url=None):
    """Attempts download via requests (netguard.safe_get), falls back to curl.

    Both paths validate and pin per redirect hop; see netguard for the
    SSRF guard details. A single monotonic deadline
    (config.IMAGE_FETCH_BUDGET) bounds the whole fetch — both methods share
    it — so worst-case latency stays well under nginx's default 60s
    proxy_read_timeout: slow-but-legit origins get the full budget, while
    blackholed or drip-feeding hosts fail fast instead of burning minutes.
    """
    if not image_url or not image_url.strip():
        return None

    headers = dict(FAKE_BROWSER_HEADERS)
    if source_url:
        headers["Referer"] = source_url
    deadline = time.monotonic() + IMAGE_FETCH_BUDGET

    # Method 1: Python Requests via safe_get (validated, pinned, redirect-checked).
    # (connect, read) timeouts: 5s fails blackholed hosts fast, 10s between
    # bytes is generous for slow or cold-cache origins; safe_get shrinks both
    # to the remaining budget on every hop.
    try:
        response = safe_get(image_url, timeout=(5, 10), headers=headers, deadline=deadline)
        if response.status_code == 200:
            return Image.open(BytesIO(response.content)).convert('RGB')
    except Exception:
        pass

    # Method 2: System Curl (often handles TLS/Headers better), pinned via --resolve
    try:
        data = _curl_get(image_url, headers, deadline=deadline)
        if data:
            return Image.open(BytesIO(data)).convert('RGB')
    except Exception as e:
        print(f"Curl failed: {e}")

    return None


def open_uploaded_image(image_bytes):
    """Opens and validates uploaded image bytes, fixing EXIF rotation.

    Returns an RGB Pillow Image, or None if the bytes are not a valid image.
    """
    if not image_bytes:
        return None
    try:
        img_stream = BytesIO(image_bytes)
        original_img = Image.open(img_stream)
        original_img.verify()
        img_stream.seek(0)
        original_img = Image.open(img_stream)
        original_img = ImageOps.exif_transpose(original_img)  # Fix rotation
        return original_img.convert('RGB')
    except Exception:
        return None


def save_image_variants(img, recipe_path):
    """Writes cover.jpg/cover.webp and cover_small.* into the recipe folder."""
    for suffix, w, h, q_jpg, q_webp in COVER_SIZES:
        resample = Image.Resampling.BICUBIC if suffix == "_small" else Image.Resampling.LANCZOS
        resized = ImageOps.fit(img, (w, h), method=resample, centering=(0.5, 0.5))
        resized.save(os.path.join(recipe_path, f"cover{suffix}.jpg"), "JPEG", quality=q_jpg, optimize=True)
        resized.save(os.path.join(recipe_path, f"cover{suffix}.webp"), "WEBP", quality=q_webp, method=6)
