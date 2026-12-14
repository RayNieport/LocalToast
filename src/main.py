"""LocalToast Ingester - application entrypoint.

Route handlers live in routes.py; ingestion in scraper.py; image processing in
images.py; persistence and caches in storage.py. See tools/context.md.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from config import __version__
from routes import router
from storage import rebuild_taxonomy_cache


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Rebuild the tag cloud from the markdown files on disk before serving.
    rebuild_taxonomy_cache()
    yield


app = FastAPI(
    title="LocalToast",
    version=__version__,
    lifespan=lifespan,
)
app.include_router(router)
