"""FastAPI routes: health check, editor, staging, saving, bulk import, delete."""
import html
import os
import shutil
import time
import uuid

import requests
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from config import CONTENT_DIR, HUGO_INTERNAL_URL, TEMPLATES_DIR
from images import download_image_with_fallback
from models import BulkCommitPayload, RecipeDraft
from netguard import is_safe_url
from scraper import scrape_recipe_data
from storage import (
    cleanup_expired_batches,
    get_batch,
    get_cached_tags,
    load_existing_recipe,
    pop_batch,
    process_and_save_recipe,
    store_batch,
    trigger_hugo_rebuild,
    update_taxonomy_counters,
)
from utils import generate_slug, is_valid_slug

router = APIRouter()
templates = Jinja2Templates(directory=TEMPLATES_DIR)


@router.get("/")
def health_check():
    return {"status": "Ingester is running"}


@router.post("/check-title")
def check_title_availability(title: str = Form(...), original_slug: str = Form(None)):
    slug = generate_slug(title)
    if not slug:
        return {"exists": False}
    if original_slug and slug == original_slug:
        return {"exists": False}
    return {"exists": os.path.exists(os.path.join(CONTENT_DIR, slug))}


@router.post("/edit")
def edit_recipe(request: Request, slug: str = Form(None)):
    context = {"request": request, "known_tags": get_cached_tags(), "error": None}
    if slug:
        if not is_valid_slug(slug):
            context["error"] = f"Could not load recipe: {slug}"
        else:
            data = load_existing_recipe(slug)
            if data:
                context.update(data)
            else:
                context["error"] = f"Could not load recipe: {slug}"
    return templates.TemplateResponse(request=request, name="editor.html", context=context)


@router.post("/stage")
def stage_recipe(request: Request, url: str = Form(None)):
    if not url or not is_safe_url(url):
        return templates.TemplateResponse(
            request=request,
            name="editor.html",
            context={"known_tags": get_cached_tags(), "error": "Invalid URL"}
        )

    context = {"request": request, "known_tags": get_cached_tags(), "source_url": url, "error": None}
    try:
        scraped = scrape_recipe_data(url)
        # Convert lists to strings for the textarea inputs
        context.update({
            "title": scraped.title,
            "image_url": scraped.image_url,
            "source_url": scraped.source_url,
            "tags": ", ".join(scraped.tags),
            "ingredients": "\n".join(scraped.ingredients),
            "instructions": scraped.instructions,
        })
    except Exception as e:
        context["error"] = str(e)
    return templates.TemplateResponse(request=request, name="editor.html", context=context)


def _wait_for_hugo(check_urls, expect_status=200):
    """Blocks until every URL in ``check_urls`` serves ``expect_status``.

    Shared budget of ~10s (20 polls x 0.5s) so client redirects land on
    freshly rebuilt pages: /save and /bulk-commit wait for new recipe pages
    to appear (200); /delete waits for the removed page to disappear (404).
    Sync by design: /save invokes it via run_in_threadpool so the polling
    never blocks the event loop (the other routes are sync and already run
    off the loop).
    """
    pending = list(check_urls)
    for _ in range(20):
        remaining = []
        for url in pending:
            try:
                if requests.get(url, timeout=0.5).status_code != expect_status:
                    remaining.append(url)
            except requests.RequestException:
                remaining.append(url)
        if not remaining:
            return
        pending = remaining
        time.sleep(0.5)


@router.post("/save")
async def save_recipe(
    request: Request,
    title: str = Form(...),
    image_url: str = Form(None),
    file: UploadFile = File(None),
    existing_image: str = Form(None),
    source_url: str = Form(None),
    tags: str = Form(""),
    ingredients: str = Form(""),
    instructions: str = Form(""),
    original_slug: str = Form(None)
):
    # Validation
    if not ingredients.strip() or not instructions.strip():
        return JSONResponse(status_code=400, content={"success": False, "message": "Missing content."})
    if original_slug and not is_valid_slug(original_slug):
        return JSONResponse(status_code=400, content={"success": False, "message": "Invalid slug."})

    # Data Construction
    # is_safe_url performs blocking DNS resolution, so run it in the threadpool
    # to keep the event loop responsive.
    image_url_ok = bool(image_url) and await run_in_threadpool(is_safe_url, image_url)
    source_url_ok = bool(source_url) and await run_in_threadpool(is_safe_url, source_url)
    draft = RecipeDraft(
        title=title,
        image_url=image_url if image_url_ok else None,
        image_bytes=await file.read() if file and file.filename else None,
        existing_image=existing_image,
        source_url=source_url if source_url_ok else None,
        tags=[html.escape(t.strip()) for t in tags.split(',') if t.strip()],
        ingredients=[html.escape(l.strip()) for l in ingredients.split('\n') if l.strip()],
        instructions=html.escape(instructions)
    )

    # Read the old frontmatter BEFORE saving: the save overwrites index.md (same
    # slug) or deletes the old folder (renamed slug), after which the old tags
    # would be unrecoverable and stale entries would linger in the cache.
    # Disk-bound work runs in the threadpool so the event loop stays responsive;
    # cache mutations stay on the loop to keep Counter updates atomic.
    old_data = await run_in_threadpool(load_existing_recipe, original_slug) if original_slug else None

    # Save
    success, result_slug, saved_meta = await run_in_threadpool(process_and_save_recipe, draft, original_slug)

    if success:
        # Cleanup old folder if renamed
        if original_slug and result_slug != original_slug:
            await run_in_threadpool(shutil.rmtree, os.path.join(CONTENT_DIR, original_slug), ignore_errors=True)

        # Update Cache & Trigger Rebuild
        update_taxonomy_counters(
            old_tags=old_data['raw_tags_list'] if old_data else [],
            new_tags=saved_meta['tags']
        )
        trigger_hugo_rebuild()

        # Wait for Nginx/Hugo availability (blocking polls run off the loop)
        await run_in_threadpool(_wait_for_hugo, [f"{HUGO_INTERNAL_URL}/recipes/{result_slug}/"])

        return JSONResponse(content={"success": True, "redirect_url": f"/recipes/{result_slug}/"})
    else:
        return JSONResponse(status_code=400, content={"success": False, "message": result_slug})


@router.post("/bulk")
def bulk_import(request: Request, urls: str = Form(None)):
    cleanup_expired_batches()
    if not urls:
        return RedirectResponse(url="/add", status_code=303)

    batch_id = str(uuid.uuid4())
    staged_items = []

    for idx, url in enumerate(urls.split('\n')):
        url = url.strip()
        if not url:
            continue

        if not is_safe_url(url):
            staged_items.append({"id": idx, "success": False, "url": url, "message": "Unsafe URL"})
            continue

        try:
            draft = scrape_recipe_data(url)
            slug = generate_slug(draft.title)
            staged_items.append({
                "id": idx, "success": True, "title": draft.title, "url": url,
                "proposed_slug": slug, "is_duplicate": os.path.exists(os.path.join(CONTENT_DIR, slug)),
                "tags": ", ".join(draft.tags),
                "data": draft
            })
        except Exception as e:
            staged_items.append({"id": idx, "success": False, "url": url, "message": str(e)})

    store_batch(batch_id, staged_items)
    return templates.TemplateResponse(
        request=request,
        name="bulk_results.html",
        context={"results": staged_items, "batch_id": batch_id, "known_tags": get_cached_tags()}
    )


@router.post("/bulk-commit")
def bulk_commit(payload: BulkCommitPayload):
    batch = get_batch(payload.batch_id)
    if batch is None:
        return JSONResponse(status_code=404, content={"success": False, "message": "Batch expired."})

    updates_map = {item.id: item.tags for item in payload.items}
    saved_slugs = []

    for item in batch["items"]:
        if not item.get("success") or item.get("is_duplicate"):
            continue

        draft = item['data']
        if item['id'] in updates_map:
            # Apply user tag edits, normalized the same way as during scraping
            draft.tags = [t.strip().lower() for t in updates_map[item['id']].split(',') if t.strip()]

        success, saved_slug, saved_meta = process_and_save_recipe(draft)
        if success:
            saved_slugs.append(saved_slug)
            update_taxonomy_counters(new_tags=saved_meta['tags'])

    pop_batch(payload.batch_id)
    trigger_hugo_rebuild()
    _wait_for_hugo([f"{HUGO_INTERNAL_URL}/recipes/{slug}/" for slug in saved_slugs])
    return {"success": True}


@router.post("/bulk-cancel")
def cancel_batch(batch_id: str = Form(...)):
    """Drops a staged batch (fire-and-forget from the review page)."""
    pop_batch(batch_id)
    return {"success": True}


@router.post("/test-image")
def test_image_availability(url: str = Form(...), source_url: str = Form(None)):
    if not is_safe_url(url):
        return {"success": False}
    return {"success": bool(download_image_with_fallback(url, source_url))}


@router.post("/delete")
def delete_recipe(slug: str = Form(...)):
    if not is_valid_slug(slug):
        return HTMLResponse("Invalid slug", status_code=400)
    try:
        path = os.path.join(CONTENT_DIR, slug)
        if os.path.exists(path):
            old_data = load_existing_recipe(slug)
            shutil.rmtree(path)
            if old_data:
                update_taxonomy_counters(old_tags=old_data['raw_tags_list'])
            trigger_hugo_rebuild()
            # Wait until the removed page is gone from the static build so the
            # redirect doesn't land on a stale listing of deleted recipes.
            _wait_for_hugo([f"{HUGO_INTERNAL_URL}/recipes/{slug}/"], expect_status=404)
            return RedirectResponse(url="/", status_code=303)
        return HTMLResponse("Recipe not found", status_code=404)
    except Exception as e:
        return HTMLResponse(str(e), status_code=500)
