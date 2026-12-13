"""Summary validation (B2) — the frozen rules of
``contracts/batching-state-machine.md`` ("Validation of an extracted
summary"), applied to the extracted plain text, in order:

1. **Non-empty** after trimming → else ``EXTRACT_EMPTY``.
2. **Length bounds 80–2000 characters** (frozen defaults, made module
   constants here) → else ``VALIDATION_LENGTH``.
3. **No error markers**, case-insensitive: model refusals and site/rate-limit
   error text → else ``VALIDATION_ERROR_MARKER``. Round 1: ``site_*`` marker
   phrases that ALSO occur in the chapter text are story vocabulary, not
   errors — a narrative summary (≥ 240 chars) discussing a story about rate
   limits is never rejected for saying "rate limit".
4. **Echo guard** — the summary must not be the chapter text parroted back
   (also ``VALIDATION_ERROR_MARKER``; the frozen chapter vocabulary has no
   dedicated echo code, and a raw echo means the model ignored the
   instruction, which is marker-class behavior).

A stability timeout before any usable response is ``EXTRACT_TIMEOUT`` and is
raised by the extractor, not validated here.

Passing text is saved VERBATIM as ``summary_text`` — no rewriting, no
markdown post-processing in Phase 1 (frozen contract; supersedes the B2
sketch's "strip markdown artifacts").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional, Tuple

# --- frozen bounds (module constants, per the contract's allowance) --------
MIN_SUMMARY_CHARS = 80
MAX_SUMMARY_CHARS = 2000

# --- error markers ----------------------------------------------------------
# (pattern, compiled-once). Short generic words use word boundaries to avoid
# false positives ("terror" must not trip "error"); phrases match as
# substrings. Matching is case-insensitive on the normalized text.
_MARKER_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = tuple(
    (name, re.compile(regex, re.IGNORECASE))
    for name, regex in (
        # model refusals
        ("refusal_i_cannot", r"\bi cannot\b"),
        ("refusal_i_cant", r"\bi can'?t\b"),
        ("refusal_sorry", r"\bi'?m sorry,? but\b"),
        ("refusal_as_an_ai", r"\bas an ai\b"),
        ("refusal_language_model", r"\bas a language model\b"),
        ("refusal_assistant", r"\bi am (?:an|the) ai assistant\b"),
        ("refusal_cannot_assist", r"\bcannot assist with\b"),
        ("refusal_not_appropriate", r"\bnot appropriate for me\b"),
        # site / rate-limit / infra errors
        ("site_rate_limit", r"\brate limit"),
        ("site_too_many_requests", r"\btoo many requests\b"),
        ("site_http_429", r"\b429\b"),
        ("site_error_word", r"\berror\b"),
        ("site_error_message", r"\ban error (?:occurred|has occurred)\b"),
        ("site_server_error", r"\bserver error\b"),
        ("site_network_error", r"\bnetwork error\b"),
        ("site_quota", r"\bquota (?:exceeded|exhausted)\b"),
        ("site_usage_limit", r"\busage limit\b"),
        # access / abuse walls
        ("site_unauthorized", r"\bunauthorized\b"),
        ("site_access_denied", r"\baccess denied\b"),
        ("site_blocked", r"\b(?:you are|we'?ve)?\s?blocked\b"),
        ("site_captcha", r"\bcaptchas?\b"),
        ("site_verify_human", r"\bverify (?:that )?you are (?:a )?human\b"),
        ("site_unusual_activity", r"\bunusual activity\b"),
        ("site_please_log_in", r"\bplease log ?in\b"),
        ("site_sign_in", r"\bsign in to continue\b"),
        ("site_cloudflare", r"\bcloudflare\b"),
        ("site_just_a_moment", r"\bjust a moment\.\.\.\b"),
    )
)

# --- echo guard knobs -------------------------------------------------------
#: Window length of chapter text used for containment probes.
_ECHO_WINDOW_CHARS = 200
#: SequenceMatcher ratio above which a summary counts as an echo.
_ECHO_SIMILARITY_THRESHOLD = 0.80

# --- chapter-vocabulary exemption (Round 1 false-alarm audit) ---------------
#: A summary at least this long whose site-marker phrase also occurs in the
#: CHAPTER text is narrative, not a site error: the chapter's own words can
#: never be an error signal (the "rate limit" quota false-alarm incident
#: family). Short replies stay fully scanned — real banners are short.
_CHAPTER_VOCAB_MIN_CHARS = 240


@dataclass
class ValidationResult:
    """Outcome of :func:`validate_summary`."""

    ok: bool
    error_code: Optional[str] = None      # frozen chapter vocabulary when not ok
    error_message: Optional[str] = None   # human-readable cause when not ok
    text: str = ""                        # the validated (verbatim) text when ok


def normalize_for_comparison(text: str) -> str:
    """Lowercase + collapse whitespace — comparisons only, never saved."""
    return re.sub(r"\s+", " ", text).strip().lower()


def _find_error_marker(
    text: str, chapter_norm: Optional[str] = None
) -> Optional[str]:
    """First error marker in ``text``, skipping story vocabulary.

    Round 1 audit: a summary discussing a story that is ABOUT rate limits /
    errors / captchas must not fail ``VALIDATION_ERROR_MARKER`` because the
    phrase came from the chapter. Site/infra markers (``site_*`` families)
    are skipped when the matched phrase occurs in the chapter text too and
    the reply is long enough to be narrative (banners are short). Refusal
    markers always apply.
    """
    for name, pattern in _MARKER_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        if (
            name.startswith("site_")
            and chapter_norm
            and len(text) >= _CHAPTER_VOCAB_MIN_CHARS
        ):
            phrase = match.group(0)
            if re.search(
                r"\b" + re.escape(phrase.strip()) + r"\b", chapter_norm, re.IGNORECASE
            ):
                continue  # chapter vocabulary — narrative, not a site error
        return name
    return None


def _is_echo(summary_norm: str, chapter_text: Optional[str]) -> bool:
    """Detect the AI echoing the chapter instead of summarizing it.

    Cheap two-probe check on normalized text:

    1. Containment of a 200-char window from the chapter (head + middle)
       inside the summary — a verbatim copy always contains its own head.
    2. ``SequenceMatcher`` similarity of the truncated texts above 0.80 —
       catches near-copies with light rewording.

    Short chapters (< 2× window) skip probe 1; the similarity probe still
    applies.
    """
    if not chapter_text:
        return False
    chapter_norm = normalize_for_comparison(chapter_text)
    if not chapter_norm:
        return False

    # Probe 1: containment windows.
    if len(chapter_norm) >= 2 * _ECHO_WINDOW_CHARS:
        head = chapter_norm[:_ECHO_WINDOW_CHARS]
        middle_start = max(0, len(chapter_norm) // 2 - _ECHO_WINDOW_CHARS // 2)
        middle = chapter_norm[middle_start:middle_start + _ECHO_WINDOW_CHARS]
        if head in summary_norm or middle in summary_norm:
            return True

    # Probe 2: similarity on bounded slices (SequenceMatcher is O(n*m)).
    probe_summary = summary_norm[:1500]
    probe_chapter = chapter_norm[:3000]
    if abs(len(probe_summary) - len(probe_chapter)) > 4000:
        return False
    ratio = SequenceMatcher(None, probe_summary, probe_chapter).ratio()
    return ratio >= _ECHO_SIMILARITY_THRESHOLD


def validate_summary(
    text: str,
    chapter_text: Optional[str] = None,
    *,
    enforce_length: bool = True,
    enforce_echo: bool = True,
) -> ValidationResult:
    """Apply the frozen validation rules to an extracted summary text.

    Returns a :class:`ValidationResult`; on failure ``error_code`` uses the
    frozen chapter vocabulary (``EXTRACT_EMPTY`` / ``VALIDATION_LENGTH`` /
    ``VALIDATION_ERROR_MARKER``).

    ``enforce_length`` / ``enforce_echo`` are cleared for the CUSTOM prompt
    style ("no limits of word or letters, no guards"): length bounds and the
    echo check do not apply, while the non-empty rule and the error-marker
    scan stay on — they catch infrastructure garbage ("Unable to connect"),
    not style.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return ValidationResult(
            ok=False,
            error_code="EXTRACT_EMPTY",
            error_message="extracted response was empty after trimming",
        )

    if enforce_length and not (MIN_SUMMARY_CHARS <= len(cleaned) <= MAX_SUMMARY_CHARS):
        return ValidationResult(
            ok=False,
            error_code="VALIDATION_LENGTH",
            error_message=(
                f"summary length {len(cleaned)} outside bounds "
                f"[{MIN_SUMMARY_CHARS}, {MAX_SUMMARY_CHARS}]"
            ),
        )

    normalized = normalize_for_comparison(cleaned)
    chapter_norm = normalize_for_comparison(chapter_text) if chapter_text else None
    marker = _find_error_marker(normalized, chapter_norm)
    if marker is not None:
        return ValidationResult(
            ok=False,
            error_code="VALIDATION_ERROR_MARKER",
            error_message=f"error marker matched: {marker}",
        )

    if enforce_echo and _is_echo(normalized, chapter_text):
        return ValidationResult(
            ok=False,
            error_code="VALIDATION_ERROR_MARKER",
            error_message="summary echoes the chapter text instead of summarizing it",
        )

    return ValidationResult(ok=True, text=cleaned)
