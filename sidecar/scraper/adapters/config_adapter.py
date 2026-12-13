"""Config-driven SiteAdapter loaded from JSON/YAML files (no code changes needed).

Inspired by lightnovel-crawler's crawler model and WebToEpub's parser hooks:
* ``domains`` / ``url_patterns`` -> ``detect(url)``
* ``toc`` -> ``fetch_toc(url)`` (CSS link/container/volume/next-page/load-more/AJAX)
* ``metadata`` -> ``fetch_metadata(url)`` (title/author/cover selectors)
* ``chapter`` -> ``fetch_chapter(url)`` (content/title/next-page/junk-removal +
  fallback to ``trafilatura`` / ``readability-lxml``)
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, ClassVar, List, Optional
from urllib.parse import urljoin, urlsplit

import yaml
from pydantic import BaseModel, Field

from logging_config import get_logger
from scraper import http
from scraper.base import ChapterContent, ChapterPreview, NovelMeta, SiteAdapter
from scraper.cleaner import clean_text, html_to_lightweight_markup
from scraper.errors import ScrapeError, ScrapeErrorCode
from scraper.paths import data_dir
from scraper.quality import looks_like_teaser_or_locked
from scraper.toc import TocAnalysis, fetch_toc_robust, guess_novel_title, make_soup

logger = get_logger("sidecar.scraper.config_adapter")

__all__ = [
    "ChapterConfig",
    "ConfigSiteAdapter",
    "MetadataConfig",
    "SiteConfig",
    "TocConfig",
    "builtin_configs_dir",
    "load_config_adapters",
    "user_adapters_dir",
]


class TocConfig(BaseModel):
    link_selector: str = "a"
    container_selector: Optional[str] = None
    volume_selector: Optional[str] = None
    volume_title_selector: Optional[str] = None
    next_page_selector: Optional[str] = None
    load_more_selector: Optional[str] = None
    ajax_endpoint_selector: Optional[str] = None
    ajax_url_template: Optional[str] = None
    reverse_order: Optional[bool] = None
    max_pages: int = 100
    title_attr: Optional[str] = None


class MetadataConfig(BaseModel):
    title_selector: Optional[str] = None
    author_selector: Optional[str] = None
    cover_selector: Optional[str] = None


class ChapterConfig(BaseModel):
    title_selector: Optional[str] = None
    content_selector: str
    next_page_selector: Optional[str] = None
    next_page_url_pattern: Optional[str] = None
    remove_selectors: List[str] = Field(default_factory=list)
    strip_patterns: List[str] = Field(default_factory=list)
    locked_selectors: List[str] = Field(default_factory=list)
    locked_markers: List[str] = Field(default_factory=list)
    min_content_chars: int = 40
    max_next_pages: int = 20
    use_browser: bool = False


class SiteConfig(BaseModel):
    """Schema for a user-supplied JSON/YAML site adapter definition."""

    name: str
    domains: List[str] = Field(default_factory=list)
    url_patterns: List[str] = Field(default_factory=list)
    priority: int = 100
    toc: TocConfig = Field(default_factory=TocConfig)
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    chapter: ChapterConfig


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _resolve_href(href: object, base_url: str) -> Optional[str]:
    if not isinstance(href, str):
        return None
    href = href.strip()
    if not href or href.startswith("#"):
        return None
    if href.lower().startswith(("javascript:", "mailto:", "tel:", "data:")):
        return None
    resolved = urljoin(base_url, href).split("#", 1)[0]
    try:
        parts = urlsplit(resolved)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    return resolved


class ConfigSiteAdapter(SiteAdapter):
    """Generic config-driven adapter constructed from a ``SiteConfig``."""

    name: ClassVar[str] = "config"
    sites: ClassVar[tuple[str, ...]] = ()

    def __init__(
        self,
        config: SiteConfig,
        *,
        source_path: Optional[Path] = None,
    ) -> None:
        self.config = config
        self.name = config.name  # instance override for logging/UI
        self.sites = tuple(d.lower() for d in config.domains)
        self.source_path = source_path
        self.last_toc_analysis: Optional[TocAnalysis] = None
        self._compiled_url_patterns = [
            re.compile(p, re.IGNORECASE) for p in config.url_patterns if p
        ]
        self._compiled_next_pattern = (
            re.compile(config.chapter.next_page_url_pattern, re.IGNORECASE)
            if config.chapter.next_page_url_pattern
            else None
        )

    def detect(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        if parts.scheme.lower() not in ("http", "https"):
            return False
        host = (parts.hostname or "").lower()
        for domain in self.config.domains:
            d = domain.lower().lstrip(".")
            if host == d or host.endswith("." + d):
                return True
        return any(pat.search(url) for pat in self._compiled_url_patterns)

    def next_page_url(self, html: str, current_url: str) -> Optional[str]:
        sel = self.config.chapter.next_page_selector
        if not sel:
            return None
        soup = make_soup(html)
        node = soup.select_one(sel)
        if node is None:
            return None
        resolved = _resolve_href(node.get("href"), current_url)
        if resolved is None or resolved.rstrip("/") == current_url.rstrip("/"):
            return None
        if self._compiled_next_pattern and not self._compiled_next_pattern.search(resolved):
            return None
        return resolved

    async def _fetch_page_html(self, url: str) -> str:
        if self.config.chapter.use_browser:
            from scraper import browser

            return await browser.get_browser_session().render_html(url)
        try:
            return await http.fetch_html(url)
        except ScrapeError as exc:
            if exc.code in (ScrapeErrorCode.CLOUDFLARE_BLOCK, ScrapeErrorCode.HTTP_403):
                from scraper import browser

                return await browser.get_browser_session().render_html(url)
            raise

    async def fetch_toc(self, url: str) -> list[ChapterPreview]:
        from scraper import browser

        async def _browser_render(u: str) -> str:
            return await browser.get_browser_session().render_html(u)

        async def _browser_load_more(u: str, selector: str) -> str:
            return await browser.get_browser_session().render_with_load_more(
                u, load_more_selector=selector
            )

        toc_cfg = self.config.toc
        analysis = await fetch_toc_robust(
            url,
            fetch_fn=self._fetch_page_html,
            browser_render_fn=_browser_render,
            browser_load_more_fn=_browser_load_more if toc_cfg.load_more_selector else None,
            link_selector=toc_cfg.link_selector,
            container_selector=toc_cfg.container_selector,
            volume_selector=toc_cfg.volume_selector,
            volume_title_selector=toc_cfg.volume_title_selector,
            next_page_selector=toc_cfg.next_page_selector,
            load_more_selector=toc_cfg.load_more_selector,
            ajax_endpoint_selector=toc_cfg.ajax_endpoint_selector,
            ajax_url_template=toc_cfg.ajax_url_template,
            reverse_order=toc_cfg.reverse_order,
            max_pages=toc_cfg.max_pages,
            title_attr=toc_cfg.title_attr,
        )
        self.last_toc_analysis = analysis
        if not analysis.entries:
            raise ScrapeError(
                ScrapeErrorCode.PARSE_ERROR,
                f"no chapter links found using adapter '{self.config.name}'",
                url=url,
            )
        return analysis.entries

    def _extract_chapter_fragment(self, html: str) -> tuple[Optional[str], str, bool]:
        """Return ``(title, cleaned_text, locked_detected)`` for one page."""
        soup = make_soup(html)
        ch_cfg = self.config.chapter

        for locked_sel in ch_cfg.locked_selectors:
            if locked_sel and soup.select_one(locked_sel) is not None:
                return self._extract_title(soup), "", True

        title = self._extract_title(soup)
        for selector in [s.strip() for s in ch_cfg.content_selector.split(",") if s.strip()]:
            node = soup.select_one(selector)
            if node is None:
                continue
            cleaned = html_to_lightweight_markup(
                str(node),
                remove_selectors=ch_cfg.remove_selectors,
                strip_patterns=ch_cfg.strip_patterns,
            )
            if looks_like_teaser_or_locked(cleaned, extra_markers=ch_cfg.locked_markers):
                return title, cleaned, True
            if len(cleaned.strip()) >= ch_cfg.min_content_chars:
                return title, cleaned, False

        return title, "", False

    def _extract_title(self, soup) -> Optional[str]:
        if self.config.chapter.title_selector:
            node = soup.select_one(self.config.chapter.title_selector)
            if node is not None:
                txt = _collapse(node.get_text(" ", strip=True))
                if txt:
                    return txt
        h1 = soup.find("h1")
        if h1 is not None:
            txt = _collapse(h1.get_text(" ", strip=True))
            if txt:
                return txt
        meta = soup.find("meta", attrs={"property": "og:title"})
        if meta is not None and isinstance(meta.get("content"), str):
            txt = _collapse(meta["content"])
            if txt:
                return txt
        return None

    async def fetch_chapter(self, url: str) -> ChapterContent:
        from scraper import generic

        raw_pages: list[str] = []
        text_parts: list[str] = []
        visited: set[str] = set()
        current_url: Optional[str] = url
        title: Optional[str] = None

        for _ in range(self.config.chapter.max_next_pages):
            if current_url is None or current_url.rstrip("/") in visited:
                break
            visited.add(current_url.rstrip("/"))
            html = await self._fetch_page_html(current_url)
            raw_pages.append(html)

            page_title, part_text, is_locked = self._extract_chapter_fragment(html)
            if title is None and page_title:
                title = page_title

            if is_locked and len(text_parts) == 0:
                raise ScrapeError(
                    ScrapeErrorCode.EMPTY_CONTENT,
                    f"locked/premium chapter detected by '{self.config.name}'",
                    url=current_url,
                )

            if not part_text:
                # Fallback to trafilatura / readability on this page.
                extracted = await generic.extract_text(html)
                part_text = generic._promote_paragraphs(clean_text(extracted))
                if title is None:
                    title = generic.extract_title(html)

            if part_text.strip():
                text_parts.append(part_text.strip())

            next_url = self.next_page_url(html, current_url)
            if next_url and next_url.rstrip("/") not in visited:
                current_url = next_url
            else:
                break

        combined = "\n\n".join(text_parts).strip()
        if len(combined) < self.config.chapter.min_content_chars:
            raise ScrapeError(
                ScrapeErrorCode.EMPTY_CONTENT,
                f"extracted text too short (<{self.config.chapter.min_content_chars} chars)",
                url=url,
            )

        return ChapterContent(
            url=url,
            title=title,
            raw_html=raw_pages[0] if len(raw_pages) == 1 else "\n<!-- PAGE_BREAK -->\n".join(raw_pages),
            cleaned_text=combined,
        )

    async def fetch_metadata(self, url: str) -> Optional[NovelMeta]:
        try:
            html = await self._fetch_page_html(url)
        except ScrapeError:
            return None
        soup = make_soup(html)
        meta_cfg = self.config.metadata
        title: Optional[str] = None
        if meta_cfg.title_selector:
            node = soup.select_one(meta_cfg.title_selector)
            if node is not None:
                title = _collapse(node.get_text(" ", strip=True)) or None
        if title is None:
            title = guess_novel_title(html)

        author: Optional[str] = None
        if meta_cfg.author_selector:
            node = soup.select_one(meta_cfg.author_selector)
            if node is not None:
                author = _collapse(node.get_text(" ", strip=True)) or None

        cover_url: Optional[str] = None
        if meta_cfg.cover_selector:
            node = soup.select_one(meta_cfg.cover_selector)
            if node is not None:
                raw_src = node.get("src") or node.get("data-src") or node.get("content")
                cover_url = _resolve_href(raw_src, url)

        return NovelMeta(title=title, author=author, cover_url=cover_url)


def builtin_configs_dir() -> Path:
    """Built-in JSON/YAML adapter config directory."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", ""))
        return base / "scraper" / "adapters" / "configs"
    return Path(__file__).resolve().parent / "configs"


def user_adapters_dir() -> Path:
    """User-editable adapter config directory (``<data_dir>/adapters``)."""
    override = os.environ.get("NOVEL_SUMMARY_ADAPTERS_DIR")
    if override:
        return Path(override)
    return data_dir() / "adapters"


def _parse_config_file(path: Path) -> Optional[SiteConfig]:
    try:
        raw_text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            data: Any = json.loads(raw_text)
        else:
            data = yaml.safe_load(raw_text)
        if not isinstance(data, dict):
            logger.warning("ignoring adapter config %s: root must be an object", path)
            return None
        return SiteConfig.model_validate(data)
    except Exception as exc:
        logger.warning("failed to load adapter config %s: %s", path, exc)
        return None


def load_config_adapters(
    folders: Optional[List[Path]] = None,
) -> list[ConfigSiteAdapter]:
    """Load all ``.json`` / ``.yaml`` / ``.yml`` site adapters from configured folders."""
    dirs = folders if folders is not None else [user_adapters_dir(), builtin_configs_dir()]
    adapters: list[ConfigSiteAdapter] = []
    seen_names: set[str] = set()

    for folder in dirs:
        if not folder.is_dir():
            continue
        for entry in sorted(folder.iterdir()):
            if not entry.is_file():
                continue
            if entry.suffix.lower() not in (".json", ".yaml", ".yml"):
                continue
            cfg = _parse_config_file(entry)
            if cfg is None or cfg.name in seen_names:
                continue
            seen_names.add(cfg.name)
            adapters.append(ConfigSiteAdapter(cfg, source_path=entry))

    adapters.sort(key=lambda a: a.config.priority)
    return adapters
