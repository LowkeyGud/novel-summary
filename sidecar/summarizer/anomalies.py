"""Chat anomaly detection and cooldown timer parsing (Phase 2, Round 1 rework).

Round 1 (limit false-alarm fix): markers match with WORD BOUNDARIES, not
plain substrings — chapter prose inside the conversation ("slowed downhill")
must not match a "slow down" marker, and every scan honors a configurable
``ignore_patterns`` escape list. Callers no longer feed this module
page-wide text: region-scoped collectors (``summarizer.regions``) provide
banner text only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Sequence

DEFAULT_COOLDOWN_REGEX = (
    r"(?:try again|please wait|wait|available again|retry)\s+(?:in|after)?\s*"
    r"(?:(?P<hours>\d+)\s*(?:h(?:ours?)?|hrs?))?\s*"
    r"(?:(?P<minutes>\d+)\s*(?:m(?:in(?:utes?)?)?))?\s*"
    r"(?:(?P<seconds>\d+)\s*(?:s(?:ec(?:onds?)?)?))?"
)

_SIMPLE_UNIT_RE = re.compile(
    r"(?:in|wait|after)\s+(\d+)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b",
    re.IGNORECASE,
)

DEFAULT_NETWORK_ERROR_MARKERS: tuple[str, ...] = (
    "network error",
    "error in body stream",
    "something went wrong",
    "connection lost",
    "failed to fetch",
    "unable to load",
    "stream interrupted",
)

DEFAULT_QUOTA_MARKERS: tuple[str, ...] = (
    "quota exceeded",
    "daily limit",
    "daily message limit",
    "usage limit",
    "usage cap",
    "you've reached your",
    "limit reached",
)

DEFAULT_RATE_LIMIT_MARKERS: tuple[str, ...] = (
    "rate limit",
    "too many requests",
    "try again in",
    "please wait",
    "slow down",
)


@dataclass
class AnomalyReport:
    """Detected chat anomaly classification."""

    kind: str  # "quota" | "rate_limit" | "network_error"
    message: str
    marker: Optional[str] = None
    cooldown_seconds: Optional[float] = None
    can_regenerate: bool = False


def marker_regex(marker: str) -> "re.Pattern[str]":
    """Case-insensitive word-boundary pattern for one marker phrase.

    A ``re:``-prefixed marker is an advanced raw regex (compiled as-is).
    Everything else is escaped text wrapped in ``\\b`` boundaries — but only
    at ends that are word characters, so markers starting/ending with
    punctuation still work.
    """
    source = marker[3:] if marker.startswith("re:") else re.escape(marker.strip())
    if source and re.match(r"\w", source[0]):
        source = r"\b" + source
    if source and re.match(r"\w", source[-1]):
        source = source + r"\b"
    return re.compile(source, re.IGNORECASE)


def marker_matches(text: str, marker: str) -> bool:
    """Whether ``text`` contains ``marker`` as a word-bounded match."""
    if not text or not marker:
        return False
    try:
        return marker_regex(marker).search(text) is not None
    except re.error:
        return marker.lower() in text.lower()


def first_matching_marker(
    text: str,
    markers: Sequence[str],
    *,
    ignore_patterns: Sequence[str] = (),
) -> Optional[str]:
    """First marker matching ``text`` (None when clean or ignored).

    ``ignore_patterns`` (same word-boundary semantics) suppress markers:
    a pattern matching the text anywhere hides ALL marker hits for that
    text — the one-click "this was a false alarm" escape.
    """
    if not text:
        return None
    for pattern in ignore_patterns:
        if pattern and marker_matches(text, pattern):
            return None
    for marker in markers:
        if marker and marker_matches(text, marker):
            return marker
    return None


def parse_cooldown_seconds(text: str, custom_regex: Optional[str] = None) -> Optional[float]:
    """Parse 'try again in X' durations from visible banner text into seconds."""
    if not text:
        return None
    if custom_regex:
        try:
            m = re.search(custom_regex, text, re.IGNORECASE)
            if m and any(m.groups()):
                nums = [int(g or 0) for g in m.groups()[:3]]
                if len(nums) == 3:
                    total = nums[0] * 3600 + nums[1] * 60 + nums[2]
                    if total > 0:
                        return float(total)
        except re.error:
            pass

    m = re.search(DEFAULT_COOLDOWN_REGEX, text, re.IGNORECASE)
    if m:
        hours = int(m.group("hours") or 0)
        minutes = int(m.group("minutes") or 0)
        seconds = int(m.group("seconds") or 0)
        total = hours * 3600 + minutes * 60 + seconds
        if total > 0:
            return float(total)

    m2 = _SIMPLE_UNIT_RE.search(text)
    if m2:
        val = int(m2.group(1))
        unit = m2.group(2).lower()
        if unit.startswith("h"):
            return float(val * 3600)
        if unit.startswith("m"):
            return float(val * 60)
        return float(val)
    return None


def classify_anomaly_text(
    text: str,
    *,
    regenerate_visible: bool = False,
    quota_banner_visible: bool = False,
    error_banner_visible: bool = False,
    custom_quota_markers: Sequence[str] = (),
    cooldown_regex: Optional[str] = None,
    ignore_patterns: Sequence[str] = (),
) -> Optional[AnomalyReport]:
    """Inspect REGION text (never page-wide) for rate-limit/quota/network walls.

    Markers match with word boundaries; ``ignore_patterns`` suppress a
    matched region wholesale (the one-click false-alarm escape). A visible
    ``quota_banner_visible`` region without a timed cooldown still counts —
    the caller correlated the element with a configured quota indicator.
    """
    text = text or ""

    # An ignored region text is FULLY ignored: "this was a false alarm"
    # suppresses every marker, the cooldown timer and banner-visibility
    # verdicts for that text in one stroke.
    if any(p and marker_matches(text, p) for p in ignore_patterns):
        return None

    cooldown_s = parse_cooldown_seconds(text, cooldown_regex)

    if quota_banner_visible and cooldown_s is None:
        return AnomalyReport(
            kind="quota",
            message="AI site quota banner is visible",
            marker="quota_indicator",
        )

    if cooldown_s is not None:
        rate_marker = first_matching_marker(text, DEFAULT_RATE_LIMIT_MARKERS)
        return AnomalyReport(
            kind="rate_limit",
            message=f"rate-limit cooldown detected ({int(cooldown_s)}s)",
            marker=rate_marker or "cooldown_timer",
            cooldown_seconds=cooldown_s,
        )

    quota_marker = first_matching_marker(
        text, list(custom_quota_markers) + list(DEFAULT_QUOTA_MARKERS)
    )
    if quota_marker is not None:
        return AnomalyReport(
            kind="quota",
            message=f"AI site quota reached (matched: {quota_marker!r})",
            marker=quota_marker,
        )

    rate_marker = first_matching_marker(text, DEFAULT_RATE_LIMIT_MARKERS)
    if rate_marker is not None:
        return AnomalyReport(
            kind="rate_limit",
            message=f"rate-limit banner detected (matched: {rate_marker!r})",
            marker=rate_marker,
            cooldown_seconds=None,
        )

    net_marker = first_matching_marker(text, DEFAULT_NETWORK_ERROR_MARKERS)
    if net_marker is not None or error_banner_visible:
        return AnomalyReport(
            kind="network_error",
            message=f"chat stream error detected ({net_marker or 'error_banner'})",
            marker=net_marker or "error_banner",
            can_regenerate=regenerate_visible,
        )

    return None
