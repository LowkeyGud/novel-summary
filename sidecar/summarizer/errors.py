"""Stable error codes and the SummarizerError exception family (B3).

Two vocabularies live side by side, on purpose:

* **Job/guard-level codes** (this module, ``ErrorCode``) — stable strings
  surfaced to the UI through ``job_logs``, ``/api/summarizer/limits`` and
  error ``details``. They describe WHY an automation step failed at the
  browser/site level.
* **Chapter-level codes** (frozen, ``CHAPTER_ERROR_CODES``) — the exhaustive
  vocabulary that ``chapters.error_code`` accepts per
  ``contracts/batching-state-machine.md`` invariant 12: ``EXTRACT_EMPTY``,
  ``EXTRACT_TIMEOUT``, ``VALIDATION_LENGTH``, ``VALIDATION_ERROR_MARKER``.

When a guard-level error terminates a chapter, the batcher maps it onto the
frozen chapter vocabulary via :func:`chapter_error_code` and keeps the stable
code in the human-readable ``error_message`` (``"<stable_code>: ..."``).
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, Optional


class ErrorCode(str, Enum):
    """Stable guard/job-level error codes (never stored in chapters.error_code)."""

    LOGIN_REQUIRED = "login_required"
    CAPTCHA_REQUIRED = "captcha_required"
    ACCESS_BLOCKED = "access_blocked"
    SELECTORS_STALE = "selectors_stale"
    TIMEOUT = "timeout"
    EMPTY_RESPONSE = "empty_response"
    VALIDATION_FAILED = "validation_failed"
    QUOTA_EXCEEDED = "quota_exceeded"
    CIRCUIT_OPEN = "circuit_open"
    BROWSER_UNAVAILABLE = "browser_unavailable"
    BROWSER_CLOSED = "browser_closed"
    NETWORK_ERROR = "network_error"
    RATE_LIMITED = "rate_limited"


#: Frozen chapter-level vocabulary (contracts/batching-state-machine.md).
CHAPTER_EXTRACT_EMPTY = "EXTRACT_EMPTY"
CHAPTER_EXTRACT_TIMEOUT = "EXTRACT_TIMEOUT"
CHAPTER_VALIDATION_LENGTH = "VALIDATION_LENGTH"
CHAPTER_VALIDATION_ERROR_MARKER = "VALIDATION_ERROR_MARKER"

CHAPTER_ERROR_CODES = (
    CHAPTER_EXTRACT_EMPTY,
    CHAPTER_EXTRACT_TIMEOUT,
    CHAPTER_VALIDATION_LENGTH,
    CHAPTER_VALIDATION_ERROR_MARKER,
)

#: Guard-level codes that must stop the whole run immediately (human step
#: required). The guard never solves CAPTCHAs or retries around blocks.
FATAL_ERROR_CODES = frozenset(
    {ErrorCode.CAPTCHA_REQUIRED, ErrorCode.ACCESS_BLOCKED, ErrorCode.LOGIN_REQUIRED}
)


def chapter_error_code(stable_code: ErrorCode) -> str:
    """Map a stable guard-level code onto the frozen chapter vocabulary.

    The frozen vocabulary has no per-site nuance, so each stable code lands
    on the closest chapter-level cause:

    * ``empty_response`` / ``validation_failed`` → ``EXTRACT_EMPTY``
    * ``timeout`` / ``selectors_stale`` → ``EXTRACT_TIMEOUT`` (nothing usable
      could be extracted in time)

    Login/captcha/block codes never reach a chapter — they abort the run via
    :class:`FatalProviderError` before a chapter could be marked.
    """
    return {
        ErrorCode.EMPTY_RESPONSE: CHAPTER_EXTRACT_EMPTY,
        ErrorCode.VALIDATION_FAILED: CHAPTER_EXTRACT_EMPTY,
        ErrorCode.TIMEOUT: CHAPTER_EXTRACT_TIMEOUT,
        ErrorCode.SELECTORS_STALE: CHAPTER_EXTRACT_TIMEOUT,
    }.get(stable_code, CHAPTER_EXTRACT_TIMEOUT)


class SummarizerError(Exception):
    """Base class for every summarizer failure.

    Attributes:
        code:      stable :class:`ErrorCode` for the failure.
        message:   human-readable description.
        details:   structured extras (selector tried, elapsed ms, ...).
        artifact_path: optional path to a screenshot/HTML capture taken when
            the error happened (see ``selector_doctor.save_error_artifacts``).
    """

    code: ErrorCode = ErrorCode.TIMEOUT  # overridden per subclass

    def __init__(
        self,
        message: str,
        *,
        details: Optional[Dict[str, Any]] = None,
        artifact_path: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details: Dict[str, Any] = details or {}
        self.artifact_path = artifact_path

    def to_dict(self) -> Dict[str, Any]:
        """Wire-friendly representation used by logs and the doctor endpoint."""
        return {
            "code": self.code.value,
            "message": self.message,
            "details": self.details,
            "artifact_path": self.artifact_path,
        }


class LoginRequiredError(SummarizerError):
    code = ErrorCode.LOGIN_REQUIRED


class CaptchaRequiredError(SummarizerError):
    code = ErrorCode.CAPTCHA_REQUIRED


class AccessBlockedError(SummarizerError):
    code = ErrorCode.ACCESS_BLOCKED


class SelectorsStaleError(SummarizerError):
    code = ErrorCode.SELECTORS_STALE


class ResponseTimeoutError(SummarizerError):
    code = ErrorCode.TIMEOUT


class EmptyResponseError(SummarizerError):
    code = ErrorCode.EMPTY_RESPONSE


class ValidationError(SummarizerError):
    code = ErrorCode.VALIDATION_FAILED


class QuotaExhaustedError(SummarizerError):
    """Daily chat quota reached — the run must stop and the job must PAUSE."""

    code = ErrorCode.QUOTA_EXCEEDED


class CircuitOpenError(SummarizerError):
    """Circuit breaker open after repeated failures — pause and notify."""

    code = ErrorCode.CIRCUIT_OPEN


class BrowserUnavailableError(SummarizerError):
    """No system Edge/Chrome installation could be located."""

    code = ErrorCode.BROWSER_UNAVAILABLE


class BrowserClosedError(SummarizerError):
    """The headed browser window or tab was closed during automation."""

    code = ErrorCode.BROWSER_CLOSED


class ProfileLockedError(SummarizerError):
    """Another browser instance owns the profile directory (SingletonLock)."""

    code = ErrorCode.BROWSER_UNAVAILABLE

    def __init__(
        self,
        message: str = "Browser profile is locked by another running instance.",
        *,
        fix_hint: str = "Close the other Edge/Chrome window using this profile and retry.",
        details: Optional[Dict[str, Any]] = None,
        artifact_path: Optional[str] = None,
    ) -> None:
        merged_details = {**(details or {}), "fix_hint": fix_hint}
        super().__init__(f"{message} Hint: {fix_hint}", details=merged_details, artifact_path=artifact_path)
        self.fix_hint = fix_hint


class RateLimitCooldownError(SummarizerError):
    """Site showed a temporary rate-limit banner with a cooldown timer."""

    code = ErrorCode.RATE_LIMITED

    def __init__(
        self,
        message: str,
        *,
        cooldown_seconds: float = 0.0,
        details: Optional[Dict[str, Any]] = None,
        artifact_path: Optional[str] = None,
    ) -> None:
        super().__init__(message, details=details, artifact_path=artifact_path)
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))


class RecoverableAnomalyError(SummarizerError):
    """Transient chat anomaly (e.g. network error banner, regenerate prompt)."""

    code = ErrorCode.NETWORK_ERROR

    def __init__(
        self,
        message: str,
        *,
        kind: str = "network_error",
        can_regenerate: bool = False,
        details: Optional[Dict[str, Any]] = None,
        artifact_path: Optional[str] = None,
    ) -> None:
        super().__init__(message, details=details, artifact_path=artifact_path)
        self.kind = kind
        self.can_regenerate = can_regenerate


#: Errors that abort the entire run (human step required) — never retried,
#: never absorbed by the per-chapter retry.
FATAL_ERRORS = (LoginRequiredError, CaptchaRequiredError, AccessBlockedError)

#: Errors that fail the current chapter attempt (mapped onto the frozen
#: chapter vocabulary) but do not abort the run by themselves.
CHAPTER_ATTEMPT_ERRORS = (SelectorsStaleError, ResponseTimeoutError, EmptyResponseError)
