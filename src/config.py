"""LocalToast configuration: paths, constants, and security limits."""
import os

__version__ = "1.0.0"

# --- PATHS ---
# All paths are env-overridable for local development; the defaults match the
# in-container layout (see src/Dockerfile, which copies src/ to /app).
CONTENT_DIR = os.environ.get("CONTENT_DIR", "/app/site/content/recipes")
HUGO_CONFIG_PATH = os.environ.get("HUGO_CONFIG_PATH", "/app/site/config.toml")
DEFAULT_IMAGE_PATH = os.environ.get("DEFAULT_IMAGE_PATH", "/app/default.jpg")
TEMPLATES_DIR = os.environ.get("TEMPLATES_DIR", "templates")
# Reserved for future OCR model caching. If populated, mount a volume for this
# path in docker-compose.yml so models survive container rebuilds.
MODEL_DIR = os.environ.get("MODEL_DIR", "/app/models")

# Internal URL to check if Nginx has served the new build (Must match Nginx port)
HUGO_INTERNAL_URL = os.environ.get("HUGO_INTERNAL_URL", "http://127.0.0.1:8080")

# Host uvicorn binds to (hardcoded as --host in supervisord.conf). netguard
# always allowlists this host so the server can bind its own socket even when
# HUGO_INTERNAL_URL points somewhere else. If you change the bind host in
# supervisord.conf, set this env var to match — a mismatch fails loudly at
# startup with BlockedAddressError.
INGESTER_BIND_HOST = os.environ.get("INGESTER_BIND_HOST", "127.0.0.1")

# Browser headers to avoid 403 Forbidden on some recipe sites
FAKE_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

# --- SECURITY LIMITS ---
# Prevent decompression bombs (applied to Pillow on import in images.py)
IMAGE_MAX_PIXELS = 90_000_000
BATCH_TIMEOUT = 3600
# Total seconds allowed for one image fetch (requests path + curl fallback
# combined). Kept below nginx's default 60s proxy_read_timeout so browsers
# get a real error instead of a 504, and /save can still finish its Hugo
# wait inside the proxy window.
IMAGE_FETCH_BUDGET = float(os.environ.get("IMAGE_FETCH_BUDGET", "40"))
