"""Chapter quality checks for Scraper v2.

Detects and flags chapters that are:
* ``EMPTY`` — blank or below ``MIN_CLEAN_CHARS`` (40 chars),
* ``TEASER_LOCKED`` — teaser/locked/premium paywall stubs,
* ``DUPLICATE`` — body identical (after normalization) to another chapter of
  the same novel,
* ``TOO_SHORT`` — extracted text is suspiciously short (default < 80 words)
  without being empty.
"""

from __future__ import annotations

import hashlib
import re
from typing import Dict, Iterable, Optional

from scraper.cleaner import looks_like_locked

__all__ = [
    "DEFAULT_MIN_WORDS",
    "QUALITY_DUPLICATE",
    "QUALITY_EMPTY",
    "QUALITY_TEASER_LOCKED",
    "QUALITY_TOO_SHORT",
    "TEASER_MAX_WORDS",
    "assess_chapter_quality",
    "content_hash",
    "looks_like_teaser_or_locked",
]

QUALITY_EMPTY = "EMPTY"
QUALITY_TOO_SHORT = "TOO_SHORT"
QUALITY_TEASER_LOCKED = "TEASER_LOCKED"
QUALITY_DUPLICATE = "DUPLICATE"

DEFAULT_MIN_CHARS = 40
DEFAULT_MIN_WORDS = 80
TEASER_MAX_WORDS = 350

_TEASER_MARKERS = (
    "preview ends here",
    "this is a teaser",
    "teaser chapter",
    "read the full chapter on",
    "early access on patreon",
    "become a patron to read",
    "buy coins",
    "unlock with coins",
    "vip chapter",
    "available to subscribers",
    "subscribe to unlock",
    "premium members only",
)

_WS_RE = re.compile(r"\s+")
_MARKDOWN_EMPHASIS_RE = re.compile(r"[*_]+")
_LEADING_CHAP_LINE_RE = re.compile(
    r"^\s*(?:chapter|ch\.?)\s*\d+[^\n]*(?:\n+|$)",
    re.IGNORECASE,
)


def content_hash(text: str) -> str:
    """Normalized SHA-256 digest of chapter body text for duplicate detection."""
    stripped = _LEADING_CHAP_LINE_RE.sub("", text or "", count=1)
    normalized = _MARKDOWN_EMPHASIS_RE.sub("", stripped).lower()
    normalized = _WS_RE.sub(" ", normalized).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def looks_like_teaser_or_locked(
    text: str,
    *,
    extra_markers: Iterable[str] = (),
    max_words: int = TEASER_MAX_WORDS,
) -> bool:
    """True when short text contains paywall/teaser/premium gate indicators."""
    if not text or not text.strip():
        return False
    words = text.split()
    if len(words) > max_words:
        return False
    if looks_like_locked(text, extra_markers=extra_markers):
        return True
    lowered = text.lower()
    return any(marker in lowered for marker in _TEASER_MARKERS)


def assess_chapter_quality(
    text: Optional[str],
    *,
    existing_hashes: Optional[Dict[str, int]] = None,
    current_index: Optional[int] = None,
    min_chars: int = DEFAULT_MIN_CHARS,
    min_words: int = DEFAULT_MIN_WORDS,
    extra_locked_markers: Iterable[str] = (),
) -> Optional[str]:
    """Return a quality flag string if the chapter looks defective, else None."""
    if not text or len(text.strip()) < min_chars:
        return QUALITY_EMPTY
    if looks_like_teaser_or_locked(text, extra_markers=extra_markers_or_empty(extra_locked_markers)):
        return QUALITY_TEASER_LOCKED
    if existing_hashes:
        digest = content_hash(text)
        other_idx = existing_hashes.get(digest)
        if other_idx is not None and other_idx != current_index:
            return f"{QUALITY_DUPLICATE}: matches chapter {other_idx}"
    if len(text.split()) < min_words:
        return QUALITY_TOO_SHORT
    return None


def extra_markers_or_empty(markers: Iterable[str]) -> tuple[str, ...]:
    return tuple(m for m in markers if m)
