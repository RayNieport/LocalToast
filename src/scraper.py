"""Recipe ingestion via the recipe-scrapers library."""
import re

from recipe_scrapers import scrape_me

from models import RecipeDraft
from netguard import pinned_for_url


def clean_ingredient(text):
    """Standardizes ingredient units and formatting."""
    # Add space between number and letter (1cup -> 1 cup)
    text = re.sub(r'(\d)([a-zA-Z])', r'\1 \2', text)

    # Unit normalization logic
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def scrape_recipe_data(url):
    """Scrapes a recipe URL and returns it as a RecipeDraft.

    The URL's host is pinned to its validated IP for this thread (netguard),
    so the library's internal fetch connects to the address that was checked;
    cross-host redirects fall through to netguard's connect-time enforcement.
    """
    with pinned_for_url(url):
        scraper = scrape_me(url)
        clean_ing = [clean_ingredient(i) for i in scraper.ingredients()]

        # Combine Host, Cuisine, and Category into Tags
        raw_tags = [scraper.host()]
        try:
            c = scraper.cuisine()
            if c:
                raw_tags.extend([x.strip() for x in c.split(',')] if "," in c else [c])
        except Exception:
            pass

        cat_raw = scraper.category()
        if cat_raw:
            raw_tags.extend([c.strip().lower() for c in cat_raw.split(',') if c.strip()])

        final_tags = list(dict.fromkeys([t.replace('-', ' ').strip().lower() for t in raw_tags if t]))

        return RecipeDraft(
            title=scraper.title(),
            image_url=scraper.image(),
            source_url=url,
            tags=final_tags,
            ingredients=clean_ing,
            instructions=scraper.instructions(),
        )
