# LocalToast Architecture & Context

## Overview
LocalToast is a containerized, self-hosted recipe manager designed for extreme performance and digital longevity. It extracts recipes from URLs and stores them as flat Markdown files. There is NO database. The system is designed to run locally, without authentication, and must support legacy devices (e.g. iOS 9).

## The Stack (Single Docker Container)
* **Process Manager:** Supervisord (runs Nginx, FastAPI, and Hugo simultaneously).
* **Backend / Ingester:** Python 3.13 + FastAPI (Port 5000). Uses `recipe-scrapers` for ingestion and `Pillow` for image processing (WebP/JPG).
* **Frontend Generator:** Hugo Extended `0.152.2`. Runs in `--watch` mode, rebuilding the site when Markdown files change.
* **Web Server / Proxy:** Nginx (Port 8080). Serves Hugo's static output `/app/site/public`. Routes specific mutating endpoints (like `/save`, `/stage`, `/edit`) to the FastAPI backend.

## Directory Structure
```text
.
├── docker-compose.yml
├── recipes/                    # Mounted volume for user-owned markdown recipes
├── tests/                      # Offline smoke tests (netguard/utils/images)
└── src/
    ├── Dockerfile
    ├── main.py                 # FastAPI app entrypoint (lifespan + router wiring)
    ├── config.py               # Paths, constants, security limits (env-overridable)
    ├── models.py               # Pydantic payloads + shared RecipeDraft contract
    ├── routes.py               # FastAPI endpoints (APIRouter)
    ├── scraper.py              # recipe-scrapers ingestion (fetch pinned via netguard)
    ├── images.py               # Image download/processing (Pillow); future OCR prep
    ├── storage.py              # Filesystem 'database', taxonomy cache, Hugo rebuild
    ├── utils.py                # Slug generation + IP classification
    ├── netguard.py             # SSRF guard: URL validation (is_safe_url), IP pinning, connect-time blocking, safe_get
    ├── nginx.conf              # Reverse proxy and aggressive static caching rules
    ├── supervisord.conf        # Process manager config
    ├── templates/              # Jinja2 templates for backend forms (editor, bulk)
    └── site/                   # The Hugo project directory
        ├── config.toml
        ├── content/
        │   └── recipes/        # Symlinked/mounted recipe markdown files
        ├── layouts/
        │   ├── _default/       # Hugo HTML templates (list, single, baseof, etc.)
        │   └── partials/       # Shared snippets (recipe card, pagination)
        └── static/             # CSS, JS (shared ES5 helpers), and global assets

```

## Core Data Flow

1. **Add Recipe:** User submits URL -> Nginx proxies to FastAPI -> FastAPI scrapes data, downloads/optimizes images (WebP/JPG), and writes a `.md` file to `site/content/recipes/`.
2. **Rebuild:** Hugo detects the new `.md` file -> Instantly regenerates static HTML in `site/public/`.
3. **Serve:** Nginx serves the new static HTML. HTML is strictly *not* cached to ensure iOS PWAs update immediately. Assets (CSS/Images) are cached for 30 days.

## Data Structure (The "Database")

Recipes are saved as directories containing a Markdown file and images.
Example path: `/site/content/recipes/my-great-cookie/`
Files inside: `index.md`, `cover.jpg`, `cover_small.jpg`, `cover_small.webp`.

**Standard `index.md` YAML Frontmatter:**

```yaml
---
date: '2026-02-08'
image: cover.jpg
source_url: https://github.com/RayNieport/LocalToast
tags:
  - dessert
  - baking
title: "My Great Cookie"
---
## Ingredients
- 1 cup sugar
- 2 cups flour

## Instructions
1. Mix ingredients.
2. Bake at 350F for 15 mins.

```

## Strict AI Coding Conventions

1. **Legacy Support is Critical:** All JavaScript MUST be strictly ES5. No `let`, `const`, arrow functions, or modern APIs (like `fetch` without `XMLHttpRequest` fallbacks) unless heavily polyfilled.
2. **No Frontend Frameworks:** HTML must be generated via Hugo Go Templates (`layouts/`) or Jinja2 (`templates/` for backend forms).
3. **CSS Standards:** Pure CSS only. No preprocessors (SASS/LESS). Rely on standard flexbox; avoid modern CSS grids if it breaks older WebKit browsers.
4. **Immutability:** Do not introduce a database (SQLite, Postgres, etc.). The file system (`.md` files) is the absolute source of truth.
