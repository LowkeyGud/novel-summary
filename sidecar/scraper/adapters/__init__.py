"""SiteAdapter implementations and config-driven loader for Scraper v2."""

from __future__ import annotations

from scraper.adapters.base import (
    ChapterContent,
    ChapterPreview,
    NovelAdapter,
    NovelMeta,
    SiteAdapter,
)
from scraper.adapters.config_adapter import (
    ConfigSiteAdapter,
    SiteConfig,
    load_config_adapters,
    user_adapters_dir,
)
from scraper.adapters.freewebnovel import FreeWebNovelAdapter
from scraper.adapters.novelbin import NovelBinAdapter
from scraper.adapters.royalroad import RoyalRoadAdapter
from scraper.adapters.webnovel import WebNovelAdapter

ADAPTER: list[type] = [RoyalRoadAdapter, NovelBinAdapter, WebNovelAdapter, FreeWebNovelAdapter]

__all__ = [
    "ADAPTER",
    "ChapterContent",
    "ChapterPreview",
    "ConfigSiteAdapter",
    "FreeWebNovelAdapter",
    "NovelAdapter",
    "NovelBinAdapter",
    "NovelMeta",
    "RoyalRoadAdapter",
    "SiteAdapter",
    "SiteConfig",
    "WebNovelAdapter",
    "load_config_adapters",
    "user_adapters_dir",
]
