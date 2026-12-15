# Contributing to LocalToast

Thank you for your interest in contributing! 🍞

LocalToast is not just another recipe manager; it is an exercise in **digital longevity**. Our primary goal is to ensure the application runs flawlessly on hardware that manufacturers have deemed "obsolete," specifically targeting the **iPad 2 (iOS 9)** and early Android tablets.

To achieve this, we enforce strict constraints on frontend code. Please review them carefully.

## ⚠️ The "Golden Rules" of Legacy Support

If your PR breaks the iPad 2, it will be rejected.

### 1. JavaScript: Strict ES5 Only
We support browsers that lack modern features (e.g., Safari 9). Do not use Babel or transpilations; we write raw, compatible code.

* ❌ **NO** `const` or `let`. Use `var` exclusively.
* ❌ **NO** Arrow functions `() => {}`. Use `function() {}`.
* ❌ **NO** Template literals (backticks). Use string concatenation (`'String ' + variable`).
* ❌ **NO** `fetch()` API. Use `XMLHttpRequest` for all AJAX calls.
* ❌ **NO** Async/Await. Use callbacks.

### 2. CSS: Flexbox Limitations
While iOS 9 supports Flexbox, it has partial implementation quirks.

* ❌ **NO** `gap` property. This is not supported in older flex implementations. Use `margin` on children instead.
* ✅ **DO** Use `-webkit-transform: translateZ(0)` on scrollable cards/elements. This triggers hardware acceleration on older mobile GPUs to prevent UI stutter.

### 3. Performance & Images
* **Images:** Must be heavily compressed. We serve WebP with JPG fallbacks.
* **Lighthouse:** We target a 100 Performance score. Avoid heavy libraries (no jQuery, no React, no Vue).

## 🛠️ Local Development

### Prerequisites
* Docker & Docker Compose

### Setup
1.  Clone the repo.
2.  Run `docker-compose up -d`.
3.  Access the site at `http://localhost:8001`.

### Scraper Updates
If you are working on the ingestion logic and need to pull the latest scrapers without rebuilding the image:
1.  Set `UPDATE_SCRAPERS=true` in `docker-compose.yml`.
2.  Restart the container.

### Tests
The SSRF guard (`src/netguard.py`), slug validation, and the image-download
plumbing have offline smoke tests that need nothing beyond `requests` and
`pytest` (Pillow is optional — `tests/test_images.py` skips itself without it):

```bash
python -m venv .venv && .venv/bin/pip install requests pytest pillow
.venv/bin/python -m pytest tests/ -q
```

They use IP literals, stubbed sessions, and the pinned-IP synthesis path, so they
pass with no network access and are safe to run anywhere. The `Tests` workflow
(`.github/workflows/test.yml`) runs them on every push and pull request.

## 🔐 Dependency & Image Patching

The image is rebuilt on a weekly schedule (`docker-publish.yml`), which is what keeps it
patched: `apt-get upgrade` pulls the newest Debian security releases, `pip` pulls the
newest `recipe_scrapers`, and Trivy reports whatever is left.

### Python (`src/requirements.txt`)
Every dependency is pinned with `==` so a rebuild is reproducible. When bumping a pin,
resolve the whole set first — the transitive constraints are tight (FastAPI pins
`starlette`, `pydantic` pins `pydantic_core`, `extruct` pins `lxml`/`rdflib`):

```bash
python -m venv .venv && .venv/bin/pip install -r src/requirements.txt   # resolution check
```

Then smoke-test the endpoints (`/check-title`, `/stage`, `/save`, `/bulk-commit`,
`/delete`) — image handling lives in Pillow, scraping in `recipe_scrapers`/`extruct`.

### Hugo
The version is pinned by `ARG HUGO_VER` in `src/Dockerfile` and the download is verified
against upstream's `hugo_<version>_checksums.txt`. Two things to know when bumping it:

* Hugo **>= 0.170 publishes no extended `arm64` `.deb`**, so the install uses the
  `.tar.gz` assets — they exist for both `amd64` and `arm64`.
* Hugo **0.158 deprecated `languageCode`** in favour of `locale` (used in
  `src/site/config.toml`). Keep `.github/workflows/demo.yml` on the same Hugo version as
  the image so the demo site renders identically.

### Trivy
The publish workflow scans the image: a **CRITICAL** finding blocks the release, and the
full report is uploaded to the repository's Security tab. Entries that cannot be fixed
(no upstream patch, or bundled inside `pip`/Debian tooling we cannot remove) are listed
with their justification in `src/.trivyignore` — keep the reasons current.
