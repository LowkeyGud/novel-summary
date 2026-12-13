"""Shared HTTP fetching for the scraping engine (httpx, rate-limited, tenacity).

All adapters and extractors fetch pages through ``fetch_html`` so that:

* every request honours the per-domain ``RateLimiter`` (2 s + jitter),
* transient failures (timeouts, transport errors, HTTP 429 and 5xx) retry
  with exponential backoff + jitter via ``tenacity``, honouring ``Retry-After``,
* permanent/challenge failures (HTTP 404, 403, Cloudflare/CAPTCHA) fail
  immediately with classified ``ScrapeError`` without wasting retries.

Tests monkeypatch ``scraper.http.fetch_html`` — adapters call it as
``await http.fetch_html(url)`` without extra keyword arguments so existing
test fakes stay compatible.
"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, Optional

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from logging_config import get_logger
from scraper.errors import (
    ScrapeError,
    ScrapeErrorCode,
    looks_like_captcha,
    looks_like_cloudflare,
)
from scraper.rate_limiter import RateLimiter, get_rate_limiter

logger = get_logger("sidecar.scraper.http")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

DEFAULT_TIMEOUT = 20.0
DEFAULT_MAX_RETRIES = 2  # 3 total attempts for transient failures

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _status_error(
    code: ScrapeErrorCode,
    exc: httpx.HTTPStatusError,
    url: str,
    *,
    retry_after: Optional[float] = None,
) -> ScrapeError:
    return ScrapeError(
        code,
        f"HTTP {exc.response.status_code}",
        url=url,
        status_code=exc.response.status_code,
        retry_after=retry_after,
    )


def _parse_retry_after(headers: dict) -> Optional[float]:
    for key, val in headers.items():
        if key.lower() == "retry-after":
            try:
                parsed = float(str(val).strip())
                return max(0.0, min(parsed, 120.0))
            except ValueError:
                return None
    return None


def _is_retryable_scrape_error(exc: BaseException) -> bool:
    if not isinstance(exc, ScrapeError):
        return False
    if exc.code in (ScrapeErrorCode.TIMEOUT, ScrapeErrorCode.NETWORK):
        return True
    if exc.code == ScrapeErrorCode.UNKNOWN and exc.status_code in _RETRYABLE_STATUS_CODES:
        return True
    return False


async def _single_fetch(
    url: str,
    *,
    timeout: float,
    client: Optional[httpx.AsyncClient],
    limiter: RateLimiter,
) -> str:
    await limiter.acquire(url)

    own_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            follow_redirects=True,
            headers=DEFAULT_HEADERS,
            timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)),
        )
    try:
        response = await client.get(url)
        response.raise_for_status()
        body = response.text
        headers = dict(response.headers)
        challenge = looks_like_captcha(body, headers)
        if challenge is not None:
            raise ScrapeError(
                ScrapeErrorCode.CLOUDFLARE_BLOCK,
                f"{challenge} challenge detected — solve it in the visible browser window, then resume",
                url=url,
                challenge_kind=challenge,
            )
        return body
    except ScrapeError:
        raise
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        headers = dict(exc.response.headers)
        retry_after = _parse_retry_after(headers)
        if retry_after:
            limiter.backoff_domain(url, retry_after)
        if status in (403, 503) and looks_like_cloudflare(None, headers):
            raise ScrapeError(
                ScrapeErrorCode.CLOUDFLARE_BLOCK,
                f"HTTP {status} from Cloudflare edge — solve it in the visible browser window, then resume",
                url=url,
                status_code=status,
                challenge_kind="cloudflare",
            ) from exc
        if status == 404:
            raise _status_error(ScrapeErrorCode.HTTP_404, exc, url) from exc
        if status == 403:
            raise _status_error(ScrapeErrorCode.HTTP_403, exc, url) from exc
        raise _status_error(ScrapeErrorCode.UNKNOWN, exc, url, retry_after=retry_after) from exc
    except httpx.TimeoutException as exc:
        raise ScrapeError(ScrapeErrorCode.TIMEOUT, f"request timed out after {timeout}s", url=url) from exc
    except httpx.TransportError as exc:
        raise ScrapeError(ScrapeErrorCode.NETWORK, f"connection failed: {exc}", url=url) from exc
    finally:
        if own_client:
            await client.aclose()


async def fetch_html(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    client: Optional[httpx.AsyncClient] = None,
    limiter: Optional[RateLimiter] = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_sleep: Optional[Callable[[float], Awaitable[None]]] = None,
) -> str:
    """Rate-limited GET with tenacity exponential backoff on transient failures."""
    active_limiter = limiter if limiter is not None else get_rate_limiter()
    attempts = max(1, 1 + max_retries)
    sleep_fn = retry_sleep if retry_sleep is not None else asyncio.sleep

    async for attempt in AsyncRetrying(
        retry=retry_if_exception(_is_retryable_scrape_error),
        stop=stop_after_attempt(attempts),
        wait=wait_exponential_jitter(initial=1.0, max=20.0, jitter=0.5),
        sleep=sleep_fn,
        reraise=True,
    ):
        with attempt:
            if attempt.retry_state.attempt_number > 1:
                logger.info(
                    "retrying HTTP fetch (attempt %d/%d) for %s",
                    attempt.retry_state.attempt_number,
                    attempts,
                    url,
                )
            return await _single_fetch(url, timeout=timeout, client=client, limiter=active_limiter)
    raise AssertionError("unreachable")  # pragma: no cover
