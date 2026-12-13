"""Re-export ``SiteAdapter`` under ``sidecar/scraper/adapters/base.py``."""

from scraper.base import (
    ChapterContent,
    ChapterPreview,
    NovelAdapter,
    NovelMeta,
    SiteAdapter,
)

__all__ = [
    "ChapterContent",
    "ChapterPreview",
    "NovelAdapter",
    "NovelMeta",
    "SiteAdapter",
]
