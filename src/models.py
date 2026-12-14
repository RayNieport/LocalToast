"""Pydantic request payloads and the shared recipe data contract."""
from typing import List, Optional

from pydantic import BaseModel


class RecipeDraft(BaseModel):
    """The single contract shared by all ingestion paths (scraper, future OCR).

    Producers fill in whichever fields they have:
      - Web scraper:     title, ingredients, instructions, tags, image_url, source_url
      - OCR pipeline:    title, ingredients, instructions, tags, image_bytes
    ``existing_image`` is only set when re-saving an already-stored recipe.
    """
    title: str
    ingredients: List[str] = []
    instructions: str = ""
    tags: List[str] = []
    image_bytes: Optional[bytes] = None
    image_url: Optional[str] = None
    source_url: Optional[str] = None
    existing_image: Optional[str] = None


class BulkCommitItem(BaseModel):
    id: int
    tags: str


class BulkCommitPayload(BaseModel):
    batch_id: str
    items: List[BulkCommitItem]
