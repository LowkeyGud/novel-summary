"""Adapter selection — user config files, built-in adapters, generic fallback.

Resolution order in ``resolve(url)``:
1. User config adapters loaded from ``<data_dir>/adapters/`` (JSON/YAML files
   dropped by the user — checked dynamically so no restart is required).
2. Built-in Python ``ADAPTER_CLASSES`` (RoyalRoad, NovelBin, WebNovel, FreeWebNovel).
3. Built-in config adapters from ``sidecar/scraper/adapters/configs/``.
4. ``GenericAdapter`` catch-all (robust TOC + trafilatura/readability + headed
   browser fallback on Cloudflare/403).
"""

from __future__ import annotations

from typing import ClassVar, List, Optional

from scraper import http
from scraper.adapters import (
    FreeWebNovelAdapter,
    NovelBinAdapter,
    RoyalRoadAdapter,
    WebNovelAdapter,
)
from scraper.adapters.config_adapter import (
    builtin_configs_dir,
    load_config_adapters,
    user_adapters_dir,
)
from scraper.base import ChapterContent, ChapterPreview, NovelAdapter, NovelMeta, SiteAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.toc import TocAnalysis, fetch_toc_robust, guess_novel_title

__all__ = [
    "ADAPTER_CLASSES",
    "GenericAdapter",
    "all_adapter_names",
    "list_adapters",
    "resolve",
]

ADAPTER_CLASSES: List[type[NovelAdapter]] = [
    RoyalRoadAdapter,
    NovelBinAdapter,
    WebNovelAdapter,
    FreeWebNovelAdapter,
]


def resolve(url: str) -> NovelAdapter:
    """Fresh adapter whose ``detect(url)``/``can_handle(url)`` matches; else ``GenericAdapter``."""
    for user_adapter in load_config_adapters([user_adapters_dir()]):
        if user_adapter.detect(url):
            return user_adapter

    for adapter_cls in ADAPTER_CLASSES:
        adapter = adapter_cls()
        if adapter.can_handle(url):
            return adapter

    for builtin_cfg in load_config_adapters([builtin_configs_dir()]):
        if builtin_cfg.detect(url):
            return builtin_cfg

    return GenericAdapter()


def all_adapter_names() -> List[str]:
    """Built-in Python adapter names in resolution order, ``generic`` last."""
    return [adapter_cls.name for adapter_cls in ADAPTER_CLASSES] + [GenericAdapter.name]


def list_adapters() -> List[dict]:
    """Return metadata for all active adapters (config + built-in + generic)."""
    items: List[dict] = []
    for cfg_adapter in load_config_adapters([user_adapters_dir()]):
        items.append(
            {
                "name": cfg_adapter.config.name,
                "kind": "config",
                "domains": list(cfg_adapter.config.domains),
                "source_path": str(cfg_adapter.source_path) if cfg_adapter.source_path else None,
            }
        )
    for cls in ADAPTER_CLASSES:
        items.append(
            {
                "name": cls.name,
                "kind": "builtin",
                "domains": list(cls.sites),
                "source_path": None,
            }
        )
    for cfg_adapter in load_config_adapters([builtin_configs_dir()]):
        items.append(
            {
                "name": cfg_adapter.config.name,
                "kind": "config",
                "domains": list(cfg_adapter.config.domains),
                "source_path": str(cfg_adapter.source_path) if cfg_adapter.source_path else None,
            }
        )
    items.append(
        {
            "name": GenericAdapter.name,
            "kind": "generic",
            "domains": [],
            "source_path": None,
        }
    )
    return items


class GenericAdapter(SiteAdapter):
    """Catch-all adapter for sites without a dedicated implementation."""

    name: ClassVar[str] = "generic"
    sites: ClassVar[tuple[str, ...]] = ()

    def __init__(self) -> None:
        self.last_toc_analysis: Optional[TocAnalysis] = None

    def detect(self, url: str) -> bool:
        return True

    async def _fetch_toc_html(self, url: str) -> str:
        try:
            return await http.fetch_html(url)
        except ScrapeError as exc:
            if exc.code in (ScrapeErrorCode.CLOUDFLARE_BLOCK, ScrapeErrorCode.HTTP_403):
                from scraper import browser

                return await browser.get_browser_session().render_html(url)
            raise

    async def fetch_toc(self, url: str) -> list[ChapterPreview]:
        analysis = await fetch_toc_robust(
            url,
            fetch_fn=self._fetch_toc_html,
        )
        self.last_toc_analysis = analysis
        if not analysis.entries:
            raise ScrapeError(
                ScrapeErrorCode.PARSE_ERROR,
                "no chapter links found on TOC page",
                url=url,
            )
        return analysis.entries

    async def fetch_chapter(self, url: str) -> ChapterContent:
        from scraper.generic import fetch_chapter_generic

        try:
            return await fetch_chapter_generic(url)
        except ScrapeError as exc:
            if exc.code in (ScrapeErrorCode.CLOUDFLARE_BLOCK, ScrapeErrorCode.HTTP_403):
                from scraper.playwright_scraper import render_and_extract

                return await render_and_extract(url)
            raise

    async def fetch_metadata(self, url: str) -> Optional[NovelMeta]:
        try:
            html = await http.fetch_html(url)
            return NovelMeta(title=guess_novel_title(html))
        except ScrapeError:
            return None
