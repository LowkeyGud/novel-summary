"""Line-based and HTML content cleaning pipeline for extracted chapter text.

Pipeline overview (zero AI calls):

1. ``html_to_lightweight_markup(html, ...)``:
   * Removes page chrome, ad slots, comment blocks, hidden watermark spans
     (``display:none``, ``font-size:0``, ``opacity:0``), scripts/styles, and
     any site-configured ``remove_selectors``.
   * Preserves paragraph breaks (``\\n\\n``), line breaks (``\\n``), and
     lightweight inline emphasis: ``*italic*`` and ``**bold**``.
   * Normalizes HTML scene breaks (``<hr>``, ``.scene-break``) to ``• • •``.
2. ``clean_text(text)``:
   * Unicode NFC normalization, zero-width watermark stripping, smart-quote
     and whitespace normalization.
   * Drops navigation lines, pure separator lines, URL/promo/watermark spam,
     comment section headers, and trailing author/translator notes.
   * Idempotent: ``clean_text(clean_text(x)) == clean_text(x)``.

``looks_like_locked`` is a separate paywall/teaser heuristic — kept distinct
from ``clean_text`` so callers can inspect or flag stub text cleanly.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional, Sequence

from bs4 import BeautifulSoup, NavigableString, Tag

__all__ = [
    "SCENE_BREAK_MARKER",
    "clean_text",
    "html_to_lightweight_markup",
    "looks_like_locked",
    "normalize_unicode_and_quotes",
]

SCENE_BREAK_MARKER = "• • •"

# --- step 1: unicode & quote normalization ---------------------------------

# Zero-width / invisible watermark characters commonly injected by scraper-trap
# novel sites to corrupt copy-paste or fingerprint text.
_INVISIBLE_CHARS_RE = re.compile("[\u200b\u200c\u200d\ufeff\u00ad\u2060\u180e]")
_NBSP_CHARS_RE = re.compile("[\u00a0\u2007\u2009\u202f]")
_HORIZONTAL_SPACE_RE = re.compile(r"[ \t]+")

_QUOTE_TABLE = str.maketrans(
    {
        "\u201c": '"',  # “
        "\u201d": '"',  # ”
        "\u201e": '"',  # „
        "\u201f": '"',  # ‟
        "\u2018": "'",  # ‘
        "\u2019": "'",  # ’
        "\u201a": "'",  # ‚
        "\u201b": "'",  # ‛
    }
)


def normalize_unicode_and_quotes(text: str) -> str:
    """Apply NFC normalization, strip invisible watermarks, and normalize quotes."""
    if not text:
        return ""
    text = unicodedata.normalize("NFC", text)
    text = _INVISIBLE_CHARS_RE.sub("", text)
    text = _NBSP_CHARS_RE.sub(" ", text)
    text = text.translate(_QUOTE_TABLE)
    return text


# --- step 2: navigation ----------------------------------------------------

_NAV_PHRASES = frozenset(
    {
        "previous chapter",
        "prev chapter",
        "next chapter",
        "table of contents",
        "back to contents",
        "chapter select",
        "chapter list",
        "index",
        "previous",
        "next",
        "leave a comment",
        "post a comment",
        "load comments",
        "view comments",
        "no comments yet",
        "comments",
        "join the discussion",
    }
)

# Decoration trimmed from line edges before the exact-ish nav comparison
# (arrows, brackets, pipes, bullets, dashes, quotes, guillemets, ...).
_NAV_EDGE_CHARS = (
    "\"'`“”‘’«»‹›<>→←|[](){}:;,.!?~*…·•—–\N{HORIZONTAL ELLIPSIS}-_=+\\/^ "
)


def _nav_key(line: str) -> str:
    """Normalized whole-line key for navigation comparison."""
    lowered = re.sub(r"\s+", " ", line.strip().lower())
    return lowered.strip(_NAV_EDGE_CHARS)


# --- step 3: separators ----------------------------------------------------

_SEPARATOR_CHARS = frozenset("-–—*=~_")


def _is_separator(line: str) -> bool:
    compact = re.sub(r"\s+", "", line)
    return len(compact) >= 3 and all(ch in _SEPARATOR_CHARS for ch in compact)


# --- step 4: ads / promos / watermarks -------------------------------------

_URL_RE = re.compile(r"(?:https?://|www\.)", re.IGNORECASE)

_AD_LINE_MAX_URL_WORDS = 12  # URL-bearing lines shorter than this are ads

_PROMO_PATTERNS = (
    "read more at",
    "read this novel at",
    "you can read the novel at",
    "this chapter is updated by",
    "find authorized novels",
    "if you find this translation",
    "latest chapters",
    "join our discord",
    "patreon",
    "ko-fi",
    "support the translation",
    "vote for",
    "power stones",
    "advertisement",
    "sponsored",
    "please rate",
)

_READ_AT_SPAM_RE = re.compile(
    r"\bread\s+(?:more\s+|latest\s+chapters?\s+|this\s+(?:novel|chapter)\s+)?(?:at|on)\s+"
    r"(?:https?://|www\.|[a-z0-9-]+\.(?:com|net|org|io|me|co|info|xyz))\b",
    re.IGNORECASE,
)


def _is_ad_line(line: str) -> bool:
    if _URL_RE.search(line) and len(line.split()) < _AD_LINE_MAX_URL_WORDS:
        return True
    if _READ_AT_SPAM_RE.search(line):
        return True
    lowered = line.lower()
    return any(pattern in lowered for pattern in _PROMO_PATTERNS)


# --- step 5: author notes + end-of-chapter tags ----------------------------

_NOTE_MARKER_RE = re.compile(
    r"^(?:translator|editor|author|gn|tl)\s*(?:['’]s)?\s*(?:notes?|thoughts?|rants?)\b"
    r"|^a/?n\b(?=\s*[:\-—–]|\s*$)"
    r"|^note\s*[:\-—–]"
    r"|^afterword\b"
    r"|^(?:editor|author)\s+speaks?\b",
    re.IGNORECASE,
)

_END_OF_CHAPTER_RE = re.compile(
    r"^[\W_]*(?:the\s+)?end\s+of\s+(?:the\s+)?chapter\s*\d*[\W_.!]*$",
    re.IGNORECASE,
)

_MIN_STORY_LINES_ABOVE_NOTE = 3


def _truncate_trailing_notes(lines: list[str]) -> list[str]:
    """Drop everything from the LAST note marker to the end, provided enough
    story lines remain above it (never eat the whole chapter)."""
    last_marker = -1
    for i, line in enumerate(lines):
        if line and _NOTE_MARKER_RE.match(line):
            last_marker = i
    if last_marker < 0:
        return lines
    story_above = sum(1 for line in lines[:last_marker] if line)
    if story_above < _MIN_STORY_LINES_ABOVE_NOTE:
        return lines
    return lines[:last_marker]


# --- step 6: blank collapsing ----------------------------------------------

# 4+ consecutive newlines = 3+ blank lines -> exactly one blank line.
_BLANK_RUN_RE = re.compile(r"\n{4,}")


def clean_text(text: str) -> str:
    """Normalize and strip navigation/ads/watermarks/notes from chapter text.

    Idempotent: ``clean_text(clean_text(x)) == clean_text(x)``.
    """
    if not text:
        return ""

    text = normalize_unicode_and_quotes(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = text.split("\n")

    kept: list[str] = []
    for raw in raw_lines:
        line = _HORIZONTAL_SPACE_RE.sub(" ", raw.strip())
        if not line:
            kept.append("")  # spacing placeholder, handled in step 6
            continue
        if _nav_key(line) in _NAV_PHRASES:
            continue
        if _is_separator(line):
            continue
        if _END_OF_CHAPTER_RE.match(line):
            continue
        if _is_ad_line(line):
            continue
        kept.append(line)

    kept = _truncate_trailing_notes(kept)

    joined = "\n".join(kept)
    joined = _BLANK_RUN_RE.sub("\n\n", joined)
    return joined.strip()


# --- HTML -> lightweight markup cleaner ------------------------------------

_DEFAULT_JUNK_SELECTORS = (
    "script",
    "style",
    "noscript",
    "iframe",
    "ins",
    ".ads",
    ".ad",
    ".ad-banner",
    ".advertisement",
    ".comments",
    "#comments",
    "#disqus_thread",
    ".comment-list",
    ".comment-section",
    ".nav-links",
    ".chapter-nav",
    ".top-nav",
    "[aria-hidden='true']",
    "[hidden]",
)

_HIDDEN_STYLE_RE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|em|rem)?\b|opacity\s*:\s*0(?:\.0+)?\s*(?:;|$)",
    re.IGNORECASE,
)

_BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "li"}
)


def _is_hidden_node(tag: Tag) -> bool:
    style = tag.get("style")
    return isinstance(style, str) and bool(_HIDDEN_STYLE_RE.search(style))


def _is_scene_break_tag(tag: Tag) -> bool:
    if tag.name == "hr":
        return True
    cls = tag.get("class")
    if not cls:
        return False
    joined = " ".join(cls) if isinstance(cls, list) else str(cls)
    return "scene-break" in joined.lower() or "scenebreak" in joined.lower()


def _render_inline_or_block(node, *, preserve_formatting: bool) -> str:
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag):
        return ""
    if node.name == "br":
        return "\n"
    if _is_scene_break_tag(node):
        return f"\n\n{SCENE_BREAK_MARKER}\n\n"

    inner = "".join(
        _render_inline_or_block(child, preserve_formatting=preserve_formatting)
        for child in node.children
    )
    if preserve_formatting:
        if node.name in ("em", "i"):
            stripped = inner.strip()
            if stripped and not (stripped.startswith("*") and stripped.endswith("*")):
                lead = inner[: len(inner) - len(inner.lstrip())]
                trail = inner[len(inner.rstrip()) :]
                return f"{lead}*{stripped}*{trail}"
        elif node.name in ("strong", "b"):
            stripped = inner.strip()
            if stripped and not (stripped.startswith("**") and stripped.endswith("**")):
                lead = inner[: len(inner) - len(inner.lstrip())]
                trail = inner[len(inner.rstrip()) :]
                return f"{lead}**{stripped}**{trail}"

    if node.name in _BLOCK_TAGS:
        return f"\n\n{inner.strip()}\n\n"
    return inner


def _make_clean_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def html_to_lightweight_markup(
    html: str,
    *,
    remove_selectors: Sequence[str] = (),
    strip_patterns: Sequence[str] = (),
    preserve_formatting: bool = True,
) -> str:
    """Convert a chapter HTML fragment to clean paragraph-separated text.

    Strips ads, hidden watermark spans, comments, nav chrome, and any
    ``remove_selectors``. Preserves paragraphs (``\\n\\n``), ``*italics*``,
    ``**bold**``, and normalized ``• • •`` scene breaks.
    """
    if not html or not html.strip():
        return ""

    soup = _make_clean_soup(html)
    for selector in (*_DEFAULT_JUNK_SELECTORS, *remove_selectors):
        if not selector or not selector.strip():
            continue
        try:
            for match in soup.select(selector):
                match.decompose()
        except Exception:
            continue

    for tag in list(soup.find_all(True)):
        if getattr(tag, "attrs", None) is None:
            continue
        if _is_hidden_node(tag):
            tag.decompose()

    root = soup.body if soup.body is not None else soup
    rendered = _render_inline_or_block(root, preserve_formatting=preserve_formatting)

    for pattern in strip_patterns:
        if pattern:
            rendered = re.sub(pattern, "", rendered, flags=re.IGNORECASE | re.MULTILINE)

    cleaned = clean_text(rendered)
    # Collapse any remaining 3+ newlines to double-newline paragraph breaks.
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


_LOCKED_MARKERS = (
    "please log in",
    "log in to continue",
    "sign in to continue",
    "sign up to continue",
    "register to continue",
    "subscribe to continue",
    "subscribe to read",
    "to continue reading",
    "unlock this chapter",
    "unlock the chapter",
    "chapter is locked",
    "locked chapter",
    "premium chapter",
    "members only",
    "members-only",
    "this content is locked",
    "purchase this chapter",
    "read the full chapter",
)


def looks_like_locked(text: str, extra_markers: Iterable[str] = ()) -> bool:
    """Best-effort paywall heuristic — is this text a locked-chapter stub?"""
    if not text:
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in _LOCKED_MARKERS):
        return True
    return any(m.lower() in lowered for m in extra_markers if m)
