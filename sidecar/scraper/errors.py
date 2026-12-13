"""Error classification and challenge/CAPTCHA detection for Scraper v2.

``ScrapeErrorCode`` values are the vocabulary stored in
``chapters.error_code``. The six codes from the Phase 1-A spec are frozen:

    HTTP_404, HTTP_403, CLOUDFLARE_BLOCK, TIMEOUT, PARSE_ERROR, EMPTY_CONTENT

Two operational codes are additive: ``NETWORK`` and ``UNKNOWN``.
"""

from __future__ import annotations

import enum
import re
from typing import Optional

import httpx


class ScrapeErrorCode(str, enum.Enum):
    HTTP_404 = "HTTP_404"
    HTTP_403 = "HTTP_403"
    CLOUDFLARE_BLOCK = "CLOUDFLARE_BLOCK"
    TIMEOUT = "TIMEOUT"
    PARSE_ERROR = "PARSE_ERROR"
    EMPTY_CONTENT = "EMPTY_CONTENT"
    NETWORK = "NETWORK"          # additive: DNS/refused/TLS/connection errors
    UNKNOWN = "UNKNOWN"          # additive: unclassifiable (other HTTP statuses, bugs)


class ScrapeError(Exception):
    """Raised by fetchers and adapters; ``code`` lands in chapters.error_code."""

    def __init__(
        self,
        code: "ScrapeErrorCode | str",
        message: str,
        url: Optional[str] = None,
        *,
        status_code: Optional[int] = None,
        retry_after: Optional[float] = None,
        challenge_kind: Optional[str] = None,
    ) -> None:
        self.code = ScrapeErrorCode(code) if isinstance(code, str) else code
        self.message = message
        self.url = url
        self.status_code = status_code
        self.retry_after = retry_after
        self.challenge_kind = challenge_kind
        super().__init__(f"{self.code.value}: {message}" + (f" [{url}]" if url else ""))


#: Challenge plumbing that only exists on an actual interstitial. Cloudflare
#: also injects ``cdn-cgi/challenge-platform`` into ordinary pages, so script
#: paths are deliberately NOT matched.
_CLOUDFLARE_STRUCTURAL_MARKERS = (
    "cf-browser-verification",
    "_cf_chl_opt",
    "cf_chl_",
)

#: Interstitial copy. Story text can contain these phrases verbatim (a chapter
#: line like "In just a moment, those beasts collapsed"), so they only count on
#: a challenge <title> or on a page far too small to hold chapter content.
_CLOUDFLARE_PHRASE_MARKERS = (
    "just a moment",
    "checking your browser",
    "attention required! | cloudflare",
    "enable javascript and cookies to continue",
)

#: Upper bound for a real Cloudflare interstitial document.
_INTERSTITIAL_MAX_CHARS = 12_000

_TURNSTILE_MARKERS = (
    "cf-turnstile",
    "challenges.cloudflare.com/turnstile",
)

_RECAPTCHA_MARKERS = (
    "g-recaptcha",
    "recaptcha/api.js",
    "www.google.com/recaptcha",
)

_HCAPTCHA_MARKERS = (
    "h-captcha",
    "js.hcaptcha.com",
    "hcaptcha.com/1/api.js",
)

_GENERIC_CAPTCHA_PHRASES = (
    "verify you are human",
    "are you a robot",
    "complete the security check",
    "human verification",
    "please solve the captcha",
)

_SHORT_GATE_MAX_CHARS = 20_000
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def looks_like_cloudflare(html: Optional[str], headers: Optional[dict] = None) -> bool:
    """Heuristic Cloudflare challenge/interstitial detection.

    Matches the challenge *document*, never ordinary page text: prose can
    contain interstitial phrases verbatim, which used to flag healthy chapters
    as blocked and pause the job over a page that had rendered fine.
    """
    if headers:
        lowered = {k.lower() for k in headers}
        if "cf-mitigated" in lowered:
            return True
    if not html:
        return False
    head = html[:20000].lower()
    if any(marker in head for marker in _CLOUDFLARE_STRUCTURAL_MARKERS):
        return True
    title_match = _TITLE_RE.search(head)
    title_text = title_match.group(1) if title_match else ""
    if any(marker in title_text for marker in _CLOUDFLARE_PHRASE_MARKERS):
        return True
    if len(html) > _INTERSTITIAL_MAX_CHARS:
        return False
    return any(marker in head for marker in _CLOUDFLARE_PHRASE_MARKERS)


def looks_like_captcha(
    html: Optional[str],
    headers: Optional[dict] = None,
) -> Optional[str]:
    """Detect Cloudflare/Turnstile/reCAPTCHA/hCaptcha challenge pages.

    Returns a short challenge kind string (``"cloudflare"``, ``"turnstile"``,
    ``"recaptcha"``, ``"hcaptcha"``, ``"captcha"``) or ``None``.
    """
    if looks_like_cloudflare(html, headers):
        return "cloudflare"
    if not html:
        return None
    head = html[:30000].lower()
    if any(marker in head for marker in _TURNSTILE_MARKERS):
        return "turnstile"
    if any(marker in head for marker in _RECAPTCHA_MARKERS):
        return "recaptcha"
    if any(marker in head for marker in _HCAPTCHA_MARKERS):
        return "hcaptcha"

    title_match = _TITLE_RE.search(head)
    title_text = title_match.group(1) if title_match else ""
    if "captcha" in title_text or "attention required" in title_text:
        return "captcha"
    if len(html) <= _SHORT_GATE_MAX_CHARS:
        if any(phrase in head for phrase in _GENERIC_CAPTCHA_PHRASES):
            return "captcha"
    return None


def classify_exception(exc: BaseException) -> ScrapeErrorCode:
    """Map an arbitrary exception to the frozen error-code vocabulary."""
    if isinstance(exc, ScrapeError):
        return exc.code
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == 404:
            return ScrapeErrorCode.HTTP_404
        if status == 403:
            return ScrapeErrorCode.CLOUDFLARE_BLOCK if looks_like_cloudflare(
                None, dict(exc.response.headers)
            ) else ScrapeErrorCode.HTTP_403
        return ScrapeErrorCode.UNKNOWN
    if isinstance(exc, httpx.TimeoutException):
        return ScrapeErrorCode.TIMEOUT
    if isinstance(exc, httpx.TransportError):
        return ScrapeErrorCode.NETWORK
    return ScrapeErrorCode.UNKNOWN
