"""Image acquisition and processing: download, EXIF fix, WebP/JPG variants.

Future OCR image prep (deskew, contrast) belongs here as well; the OCR engine
itself should live in its own module.
"""
import os
import subprocess
from io import BytesIO

import requests
from PIL import Image, ImageOps

from config import FAKE_BROWSER_HEADERS, IMAGE_MAX_PIXELS

# Prevent decompression bombs
Image.MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS

# Cover image variants: (filename suffix, width, height, jpg quality, webp quality)
COVER_SIZES = [
    ("", 800, 600, 80, 80),
    ("_small", 400, 300, 50, 50),
]


def download_image_with_fallback(image_url, source_url=None):
    """Attempts download via Requests, falls back to subprocess Curl."""
    if not image_url or not image_url.strip():
        return None

    # Method 1: Python Requests
    try:
        session = requests.Session()
        session.headers.update(FAKE_BROWSER_HEADERS)
        if source_url:
            session.headers.update({'Referer': source_url})
        response = session.get(image_url, timeout=10)
        if response.status_code == 200:
            return Image.open(BytesIO(response.content)).convert('RGB')
    except Exception:
        pass

    # Method 2: System Curl (often handles TLS/Headers better)
    try:
        cmd = ["curl", "-L", "-A", FAKE_BROWSER_HEADERS["User-Agent"], "--max-time", "15", image_url]
        if source_url:
            cmd.extend(["-e", source_url])
        result = subprocess.run(cmd, capture_output=True)
        if result.returncode == 0 and len(result.stdout) > 0:
            return Image.open(BytesIO(result.stdout)).convert('RGB')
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
