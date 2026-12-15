"""Filesystem 'database' logic: recipe persistence, taxonomy cache, Hugo rebuild.

The filesystem (markdown files) is the absolute source of truth; the in-memory
caches below are derived state only and must be accessed through the functions
in this module.
"""
import glob
import os
import re
import shutil
import threading
import time
from collections import Counter
from datetime import datetime
from itertools import islice
from pathlib import Path

import yaml
from PIL import Image

from config import BATCH_TIMEOUT, CONTENT_DIR, DEFAULT_IMAGE_PATH, HUGO_CONFIG_PATH
from images import download_image_with_fallback, open_uploaded_image, save_image_variants
from models import RecipeDraft
from utils import generate_slug

# --- IN-MEMORY STATE ---
# Tag cloud cache, rebuilt from disk on startup.
TAXONOMY_CACHE = {"tags": Counter()}
# Staged bulk-import batches keyed by batch_id.
PENDING_BATCHES = {}
# Guards TAXONOMY_CACHE: it is mutated from the event loop (async /save) and
# from threadpool workers (sync /bulk-commit, /delete routes).
_CACHE_LOCK = threading.Lock()
# Guards PENDING_BATCHES for the same reason (/bulk inserts, /bulk-commit pops,
# expired-batch cleanup sweeps).
_BATCHES_LOCK = threading.Lock()


def trigger_hugo_rebuild():
    """Touches config.toml to force Hugo (running in watch mode) to rebuild."""
    try:
        if os.path.exists(HUGO_CONFIG_PATH):
            Path(HUGO_CONFIG_PATH).touch()
    except Exception as e:
        print(f"Warning: Failed to trigger Hugo rebuild: {e}")


def rebuild_taxonomy_cache():
    """Scans all recipe markdown files to rebuild the tag cloud."""
    print("Rebuilding Tag Cache...", flush=True)
    tag_counter = Counter()

    files = glob.glob(os.path.join(CONTENT_DIR, "*", "index.md"))
    for f in files:
        try:
            with open(f, 'r') as file:
                # Read only head to avoid loading full content (islice is safe
                # for files shorter than 20 lines, unlike repeated next())
                content = "".join(islice(file, 20))
                match = re.search(r'^---\n(.*?)\n---', content, re.DOTALL)
                if match:
                    data = yaml.safe_load(match.group(1))
                    if data and 'tags' in data:
                        for t in data['tags']:
                            if t:
                                tag_counter[str(t).strip().lower()] += 1
        except Exception:
            pass

    with _CACHE_LOCK:
        TAXONOMY_CACHE["tags"] = tag_counter


def update_taxonomy_counters(old_tags=None, new_tags=None):
    """Incrementally updates the in-memory tag cache (thread-safe)."""
    with _CACHE_LOCK:
        if old_tags:
            TAXONOMY_CACHE["tags"].subtract(old_tags)
        if new_tags:
            TAXONOMY_CACHE["tags"].update(new_tags)
        # Remove zero/negative counts
        TAXONOMY_CACHE["tags"] = +TAXONOMY_CACHE["tags"]


def get_cached_tags():
    """Returns tags sorted by popularity."""
    with _CACHE_LOCK:
        tag_items = [[k, v] for k, v in TAXONOMY_CACHE["tags"].items()]
    return sorted(tag_items, key=lambda x: (-x[1], x[0]))


def store_batch(batch_id, items):
    """Registers a staged bulk-import batch."""
    with _BATCHES_LOCK:
        PENDING_BATCHES[batch_id] = {"timestamp": time.time(), "items": items}


def get_batch(batch_id):
    """Returns a staged batch, or None if it does not exist."""
    with _BATCHES_LOCK:
        return PENDING_BATCHES.get(batch_id)


def pop_batch(batch_id):
    """Removes and returns a staged batch (None if missing)."""
    with _BATCHES_LOCK:
        return PENDING_BATCHES.pop(batch_id, None)


def cleanup_expired_batches():
    """Drops staged batches older than BATCH_TIMEOUT."""
    now = time.time()
    with _BATCHES_LOCK:
        expired_ids = [bid for bid, data in PENDING_BATCHES.items() if now - data['timestamp'] > BATCH_TIMEOUT]
        for bid in expired_ids:
            del PENDING_BATCHES[bid]


def process_and_save_recipe(draft, original_slug=None):
    """Saves a RecipeDraft to disk, processing images and frontmatter.

    Returns (success, slug_or_error_message, {"tags": tags_list}).
    """
    try:
        title = draft.title
        slug = generate_slug(title)
        recipe_path = os.path.join(CONTENT_DIR, slug)

        # Duplicate protection
        if os.path.exists(recipe_path):
            if not original_slug or original_slug != slug:
                return False, f"Recipe '{title}' already exists.", None

        os.makedirs(recipe_path, exist_ok=True)

        # Image Processing: prefer uploaded bytes, fall back to remote URL
        original_img = open_uploaded_image(draft.image_bytes)
        if not original_img:
            original_img = download_image_with_fallback(draft.image_url, draft.source_url)

        # If we didn't upload/download a NEW image, but we are moving folders (renaming),
        # we must copy the old images to the new folder.
        if not original_img and original_slug and original_slug != slug:
            old_dir = os.path.join(CONTENT_DIR, original_slug)
            if os.path.exists(old_dir):
                # Look for cover.jpg, cover.webp, cover_small.jpg, etc.
                for img_file in glob.glob(os.path.join(old_dir, "cover*.*")):
                    try:
                        shutil.copy2(img_file, recipe_path)
                    except Exception as e:
                        print(f"Warning: Failed to copy image {img_file}: {e}")

        # Fallback to default if no image found/uploaded
        img_filename_jpg = "cover.jpg" if original_img else (draft.existing_image or "")
        if not img_filename_jpg and not original_img:
            try:
                original_img = Image.open(DEFAULT_IMAGE_PATH).convert('RGB')
                img_filename_jpg = "cover.jpg"
            except Exception:
                pass

        # Save Image Variants (WebP + JPG)
        if original_img:
            save_image_variants(original_img, recipe_path)

        # Save Markdown
        tags_list = draft.tags
        if isinstance(tags_list, str):
            # Defensive: tolerate legacy callers passing a comma-separated string
            # so the frontmatter always gets a YAML list (Hugo taxonomies).
            tags_list = [t.strip().lower() for t in tags_list.split(',') if t.strip()]

        frontmatter = {
            "title": title,
            "date": datetime.now().strftime("%Y-%m-%d"),
            "tags": tags_list,
            "image": img_filename_jpg,
            "source_url": draft.source_url
        }

        md_content = f"""---\n{yaml.dump(frontmatter)}\n---\n## Ingredients\n{chr(10).join([f'- {i}' for i in draft.ingredients])}\n\n## Instructions\n{draft.instructions}\n"""

        with open(os.path.join(recipe_path, "index.md"), "w") as f:
            f.write(md_content)
        return True, slug, {"tags": tags_list}

    except Exception as e:
        return False, str(e), None


def load_existing_recipe(slug):
    """Parses a stored recipe's index.md into a template-facing dict."""
    try:
        path = os.path.join(CONTENT_DIR, slug, "index.md")
        with open(path, 'r') as f:
            content = f.read()
        parts = content.split('---', 2)
        if len(parts) < 3:
            return None
        fm = yaml.safe_load(parts[1])
        body = parts[2]

        # Regex to extract sections
        ing_match = re.search(r'## Ingredients\n(.*?)\n## Instructions', body, re.DOTALL)
        ingredients = [line.lstrip('- ').strip() for line in ing_match.group(1).strip().split('\n')] if ing_match else []

        inst_match = re.search(r'## Instructions\n(.*)', body, re.DOTALL)
        instructions = inst_match.group(1).strip() if inst_match else ""

        return {
            "title": fm.get('title', ''),
            "slug": slug,
            "existing_image": fm.get('image', ''),
            "source_url": fm.get('source_url', ''),
            "tags": ", ".join(fm.get('tags', [])),
            "raw_tags_list": fm.get('tags', []),
            "ingredients": "\n".join(ingredients),
            "instructions": instructions
        }
    except Exception:
        return None
