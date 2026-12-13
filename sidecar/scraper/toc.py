"""Robust TOC parsing, pagination, AJAX, load-more, and structural analysis.

Keeps ``parse_toc_html``, ``guess_novel_title``, and ``make_soup`` compatible
with Phase 1-A callers while adding Scraper v2 capabilities:

* **Volume grouping** (explicit ``volume_selector`` or heading detection).
* **Pagination** (``next_page_selector`` / ``rel=next`` / ``data-total-page``).
* **Load-more buttons** (headed Playwright click loop via ``BrowserSession``).
* **AJAX TOCs** (JSON array/object payloads or HTML fragments).
* **Reverse ordering detection** (newest-first lists automatically flipped).
* **Split chapter preservation** (``Chapter 12 (1)``, ``Chapter 12 (2)``,
  ``Chapter 12 Part 2``, ``12.2`` kept distinct with different URLs).
* **Gap & renumbering detection** (reports missing numbers and volume resets).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from scraper.base import ChapterPreview

__all__ = [
    "TocAnalysis",
    "analyze_and_normalize_toc",
    "extract_ajax_toc_url",
    "extract_chapter_number_and_part",
    "find_next_toc_page",
    "guess_novel_title",
    "make_soup",
    "parse_ajax_toc_payload",
    "parse_toc_html",
    "parse_toc_with_selectors",
]


def make_soup(html: str) -> BeautifulSoup:
    """Parse HTML with lxml when available, html.parser otherwise."""
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def _collapse(text: str) -> str:
    return " ".join(text.split())


# ---------------------------------------------------------------------------
# Chapter-link recognition
# ---------------------------------------------------------------------------

_DIGIT_PATH_BLACKLIST = frozenset(
    {
        "toc", "table-of-contents", "index", "page", "pages", "category",
        "categories", "tag", "tags", "author", "authors", "profile", "user",
        "users", "login", "register", "signin", "signup", "search", "bookmark",
        "bookmarks", "library", "settings", "account", "contact", "about",
        "privacy", "privacy-policy", "terms", "dmca", "discord", "forum",
        "forums", "wiki", "review", "reviews", "rankings", "ranking", "genres",
        "genre", "latest", "popular", "completed", "ongoing",
    }
)

_TOC_INDEX_RE = re.compile(r"/chapters?/?$")

_CH_RULES = (
    re.compile(r"/ch[-_/]\d"),
    re.compile(r"/chap[-_/]\d"),
)


def _looks_like_chapter(path: str) -> bool:
    lowered = path.lower()
    if _TOC_INDEX_RE.search(lowered):
        return False
    if "chapter" in lowered:
        return True
    if any(rule.search(lowered) for rule in _CH_RULES):
        return True
    segments = [seg for seg in lowered.split("/") if seg]
    if len(segments) >= 2:
        last = segments[-1]
        if last.endswith((".html", ".htm")):
            last = last.rsplit(".", 1)[0]
        if last.isdigit() and not any(seg in _DIGIT_PATH_BLACKLIST for seg in segments):
            return True
    return False


# ---------------------------------------------------------------------------
# Anchor collection (Phase 1-A core)
# ---------------------------------------------------------------------------

_CONTAINER_HINT_RE = re.compile(r"chapter|chap|list|menu", re.IGNORECASE)
_PLAIN_LIST_TAGS = frozenset({"ol", "ul", "table"})
_HINTED_LIST_TAGS = frozenset({"div", "nav", "section", "aside"})
_ALL_LIST_TAGS = list(_PLAIN_LIST_TAGS | _HINTED_LIST_TAGS)


def _has_chapter_hint(tag: Tag) -> bool:
    bits: list[str] = []
    cls = tag.get("class")
    if isinstance(cls, str):
        bits.append(cls)
    elif cls:
        bits.extend(str(c) for c in cls)
    ident = tag.get("id")
    if isinstance(ident, str):
        bits.append(ident)
    return bool(_CONTAINER_HINT_RE.search(" ".join(bits)))


def _anchor_title(anchor: Tag, title_attr: Optional[str] = None) -> Optional[str]:
    if title_attr:
        raw = anchor.get(title_attr)
        if isinstance(raw, str):
            collapsed = _collapse(raw)
            if collapsed:
                return collapsed
    text = _collapse(anchor.get_text(" ", strip=True))
    return text or None


def _normalized_path(url: str) -> str:
    try:
        path = urlsplit(url).path or "/"
    except ValueError:
        return "/"
    return path.rstrip("/").lower() or "/"


def _resolve_candidate_href(href: object, base_url: str) -> Optional[str]:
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


def _collect_chapter_anchors(scope: Tag, base_url: str) -> list[ChapterPreview]:
    entries: list[ChapterPreview] = []
    seen: set[str] = set()
    base_path = _normalized_path(base_url)
    for anchor in scope.find_all("a"):
        resolved = _resolve_candidate_href(anchor.get("href"), base_url)
        if resolved is None:
            continue
        parts = urlsplit(resolved)
        path = parts.path or "/"
        norm_path = path.rstrip("/").lower() or "/"
        if norm_path == "/" or norm_path == base_path:
            continue
        if not _looks_like_chapter(path):
            continue
        key = resolved.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        title = _anchor_title(anchor)
        num, part = extract_chapter_number_and_part(title, resolved)
        entries.append(
            ChapterPreview(
                chapter_index=len(entries) + 1,
                title=title,
                url=resolved,
                source_chapter_num=num,
                part_label=part,
            )
        )
    return entries


def parse_toc_html(html: str, base_url: str) -> list[ChapterPreview]:
    """Best-effort TOC extraction for sites without a dedicated adapter."""
    soup = make_soup(html)
    best: list[ChapterPreview] = []
    for container in soup.find_all(_ALL_LIST_TAGS):
        if container.name in _HINTED_LIST_TAGS and not _has_chapter_hint(container):
            continue
        found = _collect_chapter_anchors(container, base_url)
        if len(found) > len(best):
            best = found
    if not best:
        best = _collect_chapter_anchors(soup, base_url)
    return best


def _strip_site_suffix(text: str) -> str:
    for sep in ("|", "–"):
        idx = text.find(sep)
        if idx != -1:
            return text[:idx]
    return text


def guess_novel_title(html: str) -> Optional[str]:
    """Best-effort novel title: og:title meta, then first h1, then <title>."""
    try:
        soup = make_soup(html)
    except Exception:
        return None
    candidates: list[str] = []
    meta = soup.find("meta", attrs={"property": "og:title"})
    if meta is not None:
        content = meta.get("content")
        if isinstance(content, str):
            candidates.append(content)
    h1 = soup.find("h1")
    if h1 is not None:
        candidates.append(h1.get_text(" ", strip=True))
    title_tag = soup.find("title")
    if title_tag is not None:
        candidates.append(title_tag.get_text(" ", strip=True))
    for candidate in candidates:
        cleaned = _collapse(_strip_site_suffix(candidate))
        if cleaned:
            return cleaned
    return None


# ---------------------------------------------------------------------------
# Scraper v2: chapter numbering, split chapters, volumes, and TOC analysis
# ---------------------------------------------------------------------------

_SPLIT_TITLE_RE = re.compile(
    r"\b(?:ch(?:ap(?:ter)?)?\.?|ep(?:isode)?\.?)\s*(\d+)\s*"
    r"(?:\((\d+)\)|part\s*(\d+)|\.(\d+)|[-–]\s*(\d+)|([a-z])\b)",
    re.IGNORECASE,
)
_CHAPTER_TITLE_NUM_RE = re.compile(
    r"\b(?:ch(?:ap(?:ter)?)?\.?|ep(?:isode)?\.?)\s*(\d+)\b",
    re.IGNORECASE,
)
_LEADING_NUM_RE = re.compile(r"^\s*(\d+)\s*[\.:\-–]\s+")
_SPLIT_URL_RE = re.compile(r"/chap(?:ter)?[-_/](\d+)[-_](\d+)/?(?:[?#].*)?$", re.IGNORECASE)
_URL_NUM_RE = re.compile(r"/chap(?:ter)?[-_/](\d+)/?(?:[?#].*)?$", re.IGNORECASE)
_GOOD_CHAPTER_TITLE_RE = re.compile(r"^(?:chapter|ch\.?|prologue|epilogue)\b", re.IGNORECASE)


def extract_chapter_number_and_part(
    title: Optional[str], url: str
) -> tuple[Optional[int], Optional[str]]:
    """Extract ``(chapter_num, part_label)`` from a title or URL.

    Recognizes split chapters such as ``"Chapter 12 (2)"``,
    ``"Chapter 12 Part 2"``, ``"Chapter 12.2"``, ``"Chapter 12b"``, or
    ``"/chapter-12-2"``.
    """
    if title:
        m = _SPLIT_TITLE_RE.search(title)
        if m:
            num = int(m.group(1))
            part = next((g for g in m.groups()[1:] if g is not None), None)
            return num, part
        m2 = _CHAPTER_TITLE_NUM_RE.search(title)
        if m2:
            return int(m2.group(1)), None
        m3 = _LEADING_NUM_RE.match(title)
        if m3:
            return int(m3.group(1)), None

    try:
        path = urlsplit(url).path or ""
    except ValueError:
        path = url
    um_split = _SPLIT_URL_RE.search(path)
    if um_split:
        return int(um_split.group(1)), um_split.group(2)
    um = _URL_NUM_RE.search(path)
    if um:
        return int(um.group(1)), None
    return None, None


@dataclass
class TocAnalysis:
    entries: list[ChapterPreview]
    volumes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    reversed_corrected: bool = False
    duplicates_removed: int = 0
    split_chapters_count: int = 0
    gaps: list[tuple[int, int]] = field(default_factory=list)
    renumbering_points: list[int] = field(default_factory=list)


def _prefer_better_title(candidate: Optional[str], existing: Optional[str]) -> bool:
    if not candidate:
        return False
    if not existing:
        return True
    if _GOOD_CHAPTER_TITLE_RE.match(candidate) and not _GOOD_CHAPTER_TITLE_RE.match(existing):
        return True
    return False


def _detect_reverse_order(entries: Sequence[ChapterPreview]) -> bool:
    nums = [e.source_chapter_num for e in entries if e.source_chapter_num is not None]
    if len(nums) < 3:
        return False
    if nums[0] <= nums[-1]:
        return False
    desc = sum(1 for a, b in zip(nums, nums[1:]) if a > b)
    asc = sum(1 for a, b in zip(nums, nums[1:]) if a < b)
    total = desc + asc
    if total == 0:
        return False
    return (desc / total) >= 0.7


def analyze_and_normalize_toc(
    raw_entries: Sequence[ChapterPreview],
    *,
    reverse_order: Optional[bool] = None,
) -> TocAnalysis:
    """Deduplicate, orient, detect splits/gaps/renumbering, and re-index 1..N."""
    deduped: list[ChapterPreview] = []
    seen_index: dict[str, int] = {}
    duplicates_removed = 0

    for entry in raw_entries:
        key = entry.url.rstrip("/")
        num, part = (
            (entry.source_chapter_num, entry.part_label)
            if entry.source_chapter_num is not None
            else extract_chapter_number_and_part(entry.title, entry.url)
        )
        enriched = entry.model_copy(
            update={"source_chapter_num": num, "part_label": part}
        )
        if key in seen_index:
            duplicates_removed += 1
            idx = seen_index[key]
            existing = deduped[idx]
            if _prefer_better_title(enriched.title, existing.title):
                deduped[idx] = existing.model_copy(update={"title": enriched.title})
            if enriched.volume and not existing.volume:
                deduped[idx] = deduped[idx].model_copy(update={"volume": enriched.volume})
            continue
        seen_index[key] = len(deduped)
        deduped.append(enriched)

    reversed_corrected = False
    if reverse_order is True or (reverse_order is None and _detect_reverse_order(deduped)):
        deduped.reverse()
        reversed_corrected = True

    warnings: list[str] = []
    if reversed_corrected:
        warnings.append("Reversed TOC order detected and normalized to ascending order")
    if duplicates_removed:
        warnings.append(f"Removed {duplicates_removed} duplicate chapter URL(s)")

    gaps: list[tuple[int, int]] = []
    renumbering_points: list[int] = []
    split_chapters_count = sum(1 for e in deduped if e.part_label is not None)
    if split_chapters_count:
        warnings.append(f"Detected {split_chapters_count} split chapter part(s)")

    volumes: list[str] = []
    seen_vol: set[str] = set()
    prev_num: Optional[int] = None
    prev_vol: Optional[str] = None
    seen_nums_in_vol: set[int] = set()

    normalized: list[ChapterPreview] = []
    for idx, entry in enumerate(deduped, start=1):
        if entry.volume and entry.volume not in seen_vol:
            seen_vol.add(entry.volume)
            volumes.append(entry.volume)
        if entry.volume != prev_vol:
            seen_nums_in_vol = set()
            if prev_num is not None and entry.source_chapter_num is not None and entry.source_chapter_num < prev_num:
                renumbering_points.append(idx)
                warnings.append(
                    f"Volume renumbering at chapter #{idx} ({entry.volume or 'next volume'} starts at {entry.source_chapter_num})"
                )
            prev_num = None
            prev_vol = entry.volume

        num = entry.source_chapter_num
        if num is not None:
            if prev_num is not None:
                if num < prev_num and idx not in renumbering_points:
                    renumbering_points.append(idx)
                    warnings.append(
                        f"Renumbering detected at chapter #{idx}: {prev_num} -> {num}"
                    )
                    seen_nums_in_vol.clear()
                elif num > prev_num + 1:
                    gaps.append((prev_num + 1, num - 1))
                    warnings.append(
                        f"Chapter gap detected between {prev_num} and {num}"
                    )
                elif num == prev_num and entry.part_label is None and num in seen_nums_in_vol:
                    warnings.append(
                        f"Duplicate chapter number {num} with distinct URL at #{idx}"
                    )
            seen_nums_in_vol.add(num)
            prev_num = num

        normalized.append(entry.model_copy(update={"chapter_index": idx}))

    return TocAnalysis(
        entries=normalized,
        volumes=volumes,
        warnings=warnings,
        reversed_corrected=reversed_corrected,
        duplicates_removed=duplicates_removed,
        split_chapters_count=split_chapters_count,
        gaps=gaps,
        renumbering_points=renumbering_points,
    )


# ---------------------------------------------------------------------------
# Selector-driven & volume-aware TOC parsing, pagination, AJAX
# ---------------------------------------------------------------------------

_DEFAULT_VOLUME_HEADING_RE = re.compile(
    r"^(?:volume|vol\.?|book|arc|part)\s+\d+", re.IGNORECASE
)


def parse_toc_with_selectors(
    html: str,
    base_url: str,
    *,
    link_selector: Optional[str] = None,
    container_selector: Optional[str] = None,
    volume_selector: Optional[str] = None,
    volume_title_selector: Optional[str] = None,
    title_attr: Optional[str] = None,
) -> list[ChapterPreview]:
    """Parse one TOC HTML page with optional CSS selectors and volume grouping."""
    soup = make_soup(html)
    root: Tag | BeautifulSoup = soup
    if container_selector:
        matched_container = soup.select_one(container_selector)
        if matched_container is not None:
            root = matched_container

    base_path = _normalized_path(base_url)
    entries: list[ChapterPreview] = []
    seen: set[str] = set()

    def _add_anchor(anchor: Tag, volume_name: Optional[str]) -> None:
        resolved = _resolve_candidate_href(anchor.get("href"), base_url)
        if resolved is None:
            return
        parts = urlsplit(resolved)
        norm_path = (parts.path or "/").rstrip("/").lower() or "/"
        if norm_path == "/" or norm_path == base_path:
            return
        if not link_selector and not _looks_like_chapter(parts.path or "/"):
            return
        key = resolved.rstrip("/")
        if key in seen:
            return
        seen.add(key)
        title = _anchor_title(anchor, title_attr=title_attr)
        num, part = extract_chapter_number_and_part(title, resolved)
        entries.append(
            ChapterPreview(
                chapter_index=len(entries) + 1,
                title=title,
                url=resolved,
                volume=volume_name,
                source_chapter_num=num,
                part_label=part,
            )
        )

    # 1. Explicit volume blocks
    if volume_selector:
        vol_nodes = root.select(volume_selector)
        if vol_nodes:
            for vol_node in vol_nodes:
                vol_name: Optional[str] = None
                if volume_title_selector:
                    t_node = vol_node.select_one(volume_title_selector)
                    if t_node is not None:
                        vol_name = _collapse(t_node.get_text(" ", strip=True)) or None
                if vol_name is None:
                    heading = vol_node.find(["h1", "h2", "h3", "h4", "summary", "header"])
                    if heading is not None:
                        vol_name = _collapse(heading.get_text(" ", strip=True)) or None
                anchors = (
                    vol_node.select(link_selector) if link_selector else vol_node.find_all("a")
                )
                for anchor in anchors:
                    _add_anchor(anchor, vol_name)
            if entries:
                return entries

    # 2. Flat DOM scan tracking heading-based volumes when present
    if link_selector:
        current_vol: Optional[str] = None
        for tag in root.descendants:
            if not isinstance(tag, Tag):
                continue
            if tag.name in ("h2", "h3", "h4"):
                txt = _collapse(tag.get_text(" ", strip=True))
                if txt and _DEFAULT_VOLUME_HEADING_RE.match(txt):
                    current_vol = txt
        # Select anchors in DOM order; associate with nearest preceding volume heading if any.
        anchors = root.select(link_selector)
        if current_vol is not None:
            anchor_set = {id(a) for a in anchors}
            running_vol: Optional[str] = None
            for node in root.descendants:
                if not isinstance(node, Tag):
                    continue
                if node.name in ("h2", "h3", "h4"):
                    txt = _collapse(node.get_text(" ", strip=True))
                    if txt and _DEFAULT_VOLUME_HEADING_RE.match(txt):
                        running_vol = txt
                elif id(node) in anchor_set:
                    _add_anchor(node, running_vol)
        else:
            for anchor in anchors:
                _add_anchor(anchor, None)
        return entries

    # 3. Auto-detect volume containers or headings without link_selector
    vol_containers = [
        tag
        for tag in root.find_all(["div", "section"])
        if any(
            "volume" in str(c).lower()
            for c in (tag.get("class") if isinstance(tag.get("class"), list) else [tag.get("class") or ""])
        )
    ]
    if vol_containers:
        for vc in vol_containers:
            heading = vc.find(["h2", "h3", "h4", "summary", "header", "span"])
            vol_name = _collapse(heading.get_text(" ", strip=True)) if heading else None
            for anchor in vc.find_all("a"):
                _add_anchor(anchor, vol_name or None)
        if entries:
            return entries

    return parse_toc_html(html, base_url)


def find_next_toc_page(
    html: str,
    current_url: str,
    *,
    next_page_selector: Optional[str] = None,
) -> Optional[str]:
    """Find the URL of the next TOC pagination page, if any."""
    soup = make_soup(html)
    current_norm = current_url.rstrip("/")

    selectors: list[str] = []
    if next_page_selector:
        selectors.append(next_page_selector)
    selectors.extend(
        [
            'link[rel="next"]',
            'a[rel="next"]',
            ".pagination a.next",
            "a.next-page",
            "a.next",
        ]
    )
    for selector in selectors:
        try:
            node = soup.select_one(selector)
        except Exception:
            node = None
        if node is None:
            continue
        resolved = _resolve_candidate_href(node.get("href"), current_url)
        if resolved and resolved.rstrip("/") != current_norm:
            return resolved

    # Fallback: text-based "Next" link inside pagination/nav
    for nav in soup.select("nav, .pagination, .pager"):
        for anchor in nav.find_all("a"):
            txt = _collapse(anchor.get_text(" ", strip=True)).lower()
            if txt in ("next", "next page", "›", "»", ">"):
                resolved = _resolve_candidate_href(anchor.get("href"), current_url)
                if resolved and resolved.rstrip("/") != current_norm:
                    return resolved
    return None


def extract_ajax_toc_url(
    html: str,
    base_url: str,
    *,
    ajax_endpoint_selector: Optional[str] = None,
    ajax_url_template: Optional[str] = None,
) -> Optional[str]:
    """Resolve an AJAX/XHR TOC endpoint URL from HTML attributes or template."""
    soup = make_soup(html)
    if ajax_url_template:
        novel_id_el = soup.select_one("[data-novel-id], [data-article-id], [data-book-id]")
        novel_id = ""
        if novel_id_el is not None:
            for attr in ("data-novel-id", "data-article-id", "data-book-id"):
                val = novel_id_el.get(attr)
                if isinstance(val, str) and val.strip():
                    novel_id = val.strip()
                    break
        rendered = ajax_url_template.replace("{novel_id}", novel_id).replace("{url}", base_url)
        return _resolve_candidate_href(rendered, base_url)

    selectors = [ajax_endpoint_selector] if ajax_endpoint_selector else []
    selectors.extend(["[data-toc-url]", "[data-ajax-url]", "[data-chapters-url]"])
    for sel in selectors:
        if not sel:
            continue
        node = soup.select_one(sel)
        if node is None:
            continue
        for attr in ("data-toc-url", "data-ajax-url", "data-chapters-url", "href", "data-url"):
            raw = node.get(attr)
            if isinstance(raw, str) and raw.strip():
                resolved = _resolve_candidate_href(raw.strip(), base_url)
                if resolved:
                    return resolved
    return None


def _extract_json_chapters(data: Any, base_url: str) -> list[ChapterPreview]:
    items: list[Any] = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("chapters", "data", "items", "list", "results"):
            val = data.get(key)
            if isinstance(val, list):
                items = val
                break
            if isinstance(val, dict) and isinstance(val.get("chapters"), list):
                items = val["chapters"]
                break
        if not items and isinstance(data.get("html"), str):
            return parse_toc_html(data["html"], base_url)

    out: list[ChapterPreview] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_url = item.get("url") or item.get("href") or item.get("link") or item.get("slug")
        if not isinstance(raw_url, str) or not raw_url.strip():
            continue
        resolved = _resolve_candidate_href(raw_url, base_url)
        if resolved is None:
            continue
        raw_title = item.get("title") or item.get("name") or item.get("chapter_title")
        title = _collapse(str(raw_title)) if raw_title is not None else None
        raw_vol = item.get("volume") or item.get("volume_name")
        vol = _collapse(str(raw_vol)) if raw_vol is not None else None
        num, part = extract_chapter_number_and_part(title, resolved)
        out.append(
            ChapterPreview(
                chapter_index=len(out) + 1,
                title=title or None,
                url=resolved,
                volume=vol or None,
                source_chapter_num=num,
                part_label=part,
            )
        )
    return out


def parse_ajax_toc_payload(
    payload_text: str,
    base_url: str,
    *,
    link_selector: Optional[str] = None,
    volume_selector: Optional[str] = None,
    volume_title_selector: Optional[str] = None,
) -> list[ChapterPreview]:
    """Parse an AJAX TOC response (either JSON or HTML fragment)."""
    stripped = (payload_text or "").lstrip()
    if stripped.startswith(("{", "[")):
        try:
            decoded = json.loads(stripped)
            entries = _extract_json_chapters(decoded, base_url)
            if entries:
                return entries
        except ValueError:
            pass
    return parse_toc_with_selectors(
        payload_text,
        base_url,
        link_selector=link_selector,
        volume_selector=volume_selector,
        volume_title_selector=volume_title_selector,
    )


async def fetch_toc_robust(
    url: str,
    *,
    fetch_fn: Callable[[str], Any],
    browser_render_fn: Optional[Callable[[str], Any]] = None,
    browser_load_more_fn: Optional[Callable[[str, str], Any]] = None,
    link_selector: Optional[str] = None,
    container_selector: Optional[str] = None,
    volume_selector: Optional[str] = None,
    volume_title_selector: Optional[str] = None,
    next_page_selector: Optional[str] = None,
    load_more_selector: Optional[str] = None,
    ajax_endpoint_selector: Optional[str] = None,
    ajax_url_template: Optional[str] = None,
    reverse_order: Optional[bool] = None,
    max_pages: int = 100,
    title_attr: Optional[str] = None,
) -> TocAnalysis:
    """Fetch a complete TOC supporting pagination, load-more, AJAX, volumes, and analysis."""
    collected: list[ChapterPreview] = []
    visited_pages: set[str] = set()
    current_url: Optional[str] = url
    first_html: Optional[str] = None

    for _ in range(max_pages):
        if current_url is None:
            break
        norm = current_url.rstrip("/")
        if norm in visited_pages:
            break
        visited_pages.add(norm)

        html = await fetch_fn(current_url)
        if first_html is None:
            first_html = html

        # If first page declares an AJAX TOC endpoint, fetch and parse it.
        if len(visited_pages) == 1:
            ajax_url = extract_ajax_toc_url(
                html,
                current_url,
                ajax_endpoint_selector=ajax_endpoint_selector,
                ajax_url_template=ajax_url_template,
            )
            if ajax_url and ajax_url.rstrip("/") not in visited_pages:
                ajax_payload = await fetch_fn(ajax_url)
                ajax_entries = parse_ajax_toc_payload(
                    ajax_payload,
                    current_url,
                    link_selector=link_selector,
                    volume_selector=volume_selector,
                    volume_title_selector=volume_title_selector,
                )
                if ajax_entries:
                    collected.extend(ajax_entries)
                    break

        # If load-more button is configured & browser helper provided on page 1
        if len(visited_pages) == 1 and load_more_selector and browser_load_more_fn is not None:
            soup = make_soup(html)
            if soup.select_one(load_more_selector) is not None:
                html = await browser_load_more_fn(current_url, load_more_selector)

        page_entries = parse_toc_with_selectors(
            html,
            current_url,
            link_selector=link_selector,
            container_selector=container_selector,
            volume_selector=volume_selector,
            volume_title_selector=volume_title_selector,
            title_attr=title_attr,
        )
        collected.extend(page_entries)

        next_url = find_next_toc_page(html, current_url, next_page_selector=next_page_selector)
        if next_url and next_url.rstrip("/") not in visited_pages:
            current_url = next_url
        else:
            break

    # Browser fallback if nothing found on static HTML and browser renderer available
    if not collected and browser_render_fn is not None:
        rendered_html = await browser_render_fn(url)
        collected = parse_toc_with_selectors(
            rendered_html,
            url,
            link_selector=link_selector,
            container_selector=container_selector,
            volume_selector=volume_selector,
            volume_title_selector=volume_title_selector,
            title_attr=title_attr,
        )

    return analyze_and_normalize_toc(collected, reverse_order=reverse_order)
