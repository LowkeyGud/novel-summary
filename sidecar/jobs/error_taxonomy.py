"""Typed error taxonomy — one user-facing message and ONE fix per code.

The engine used to surface bare codes (``login_required`` …) in job logs and
chapter rows, leaving the UI to invent wording. This module is the single
table every code maps through, so the Queue view and the desktop
notifications render the SAME sentence and the SAME suggested fix.
Served verbatim by ``GET /api/errors/catalog``.

Vocabulary sources:

* the five pre-existing engine codes (``browser_unavailable``,
  ``login_required``, ``selectors_stale``, ``quota_exceeded``,
  ``circuit_open``) — extended, never renamed;
* the rest of ``summarizer.errors.ErrorCode`` (captcha, block, closed
  browser, network, rate limit);
* the engine-level additions this phase introduces (``interrupted``,
  ``scrape_failed``, ``export_failed``, ``unknown``).

Chapter-level codes stay the frozen four (``EXTRACT_EMPTY`` …) and are
mapped to a user-facing sentence too, so a failed chapter row also has a
fix. They are NOT redefined: the table merely describes them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from contracts.entities import ErrorInfo, JobLogLevel

__all__ = [
    "ERROR_TAXONOMY",
    "HUMAN_INPUT_CODES",
    "TIME_BOUND_CODES",
    "catalog",
    "code_from_message",
    "describe",
    "is_human_input",
    "is_time_bound",
]


@dataclass(frozen=True)
class ErrorSpec:
    """One taxonomy row. Frozen so the API can serve it directly."""

    code: str
    title: str
    message: str
    suggested_fix: str
    human_action_required: bool = False
    level: JobLogLevel = JobLogLevel.ERROR

    def to_model(self) -> ErrorInfo:
        return ErrorInfo(
            code=self.code,
            title=self.title,
            message=self.message,
            suggested_fix=self.suggested_fix,
            human_action_required=self.human_action_required,
            level=self.level,
        )


def _spec(
    code: str,
    title: str,
    message: str,
    suggested_fix: str,
    *,
    human: bool = False,
    level: JobLogLevel = JobLogLevel.ERROR,
) -> tuple[str, ErrorSpec]:
    return code, ErrorSpec(
        code=code,
        title=title,
        message=message,
        suggested_fix=suggested_fix,
        human_action_required=human,
        level=level,
    )


#: The whole table. Keys are the stable string codes written to job_logs,
#: ``chapters.error_code`` (chapter vocabulary) and API error details.
ERROR_TAXONOMY: Dict[str, ErrorSpec] = dict(
    [
        _spec(
            "browser_unavailable",
            "No supported browser found",
            "No installed Microsoft Edge or Google Chrome could be located, so "
            "the automation window could not be opened.",
            "Install Microsoft Edge or Google Chrome, then resume the job. "
            "The app never downloads its own browser.",
        ),
        _spec(
            "login_required",
            "Sign-in required",
            "The AI chat site is showing its logged-out state.",
            "Sign in inside the opened browser window, then resume the job.",
            human=True,
        ),
        _spec(
            "captcha_required",
            "CAPTCHA / human check",
            "The site is asking for a CAPTCHA or another human verification.",
            "Solve the check in the visible browser window, then resume the job.",
            human=True,
        ),
        _spec(
            "access_blocked",
            "Automation blocked",
            "The site refused automated access (bot protection or a block page).",
            "Open the browser window, clear the block manually, then resume. "
            "Do not retry in a loop — that deepens the block.",
            human=True,
        ),
        _spec(
            "selectors_stale",
            "Selectors no longer match",
            "A required selector (input box or response container) does not match "
            "the page any more — the site changed its layout.",
            "Run the selector doctor in Settings, inspect the saved screenshot/HTML "
            "artifacts, update the selectors, then resume the job.",
            human=True,
        ),
        _spec(
            "quota_exceeded",
            "Daily chat quota reached",
            "The provider's daily chat allowance is used up for today.",
            "Wait for the quota window to reset (the job resumes automatically "
            "while the app is open) or raise the provider's daily quota.",
        ),
        _spec(
            "circuit_open",
            "Circuit breaker tripped",
            "Too many consecutive failures (or one abuse signal) opened the "
            "circuit breaker, so sending was stopped on purpose.",
            "Read the last error, fix its cause, then use 'Reset circuit' in "
            "Settings and resume the job.",
        ),
        _spec(
            "browser_closed",
            "Browser window closed",
            "The automation browser window or its tab was closed while a chapter "
            "was in flight.",
            "Resume the job — it reopens the browser and continues from the exact "
            "chapter.",
            human=True,
        ),
        _spec(
            "network_error",
            "Network error",
            "The chat request failed at the network level (dropped connection or "
            "a site error banner).",
            "Check the internet connection, then resume the job.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "rate_limited",
            "Site rate limit",
            "The site applied its own temporary rate limit.",
            "Wait for the site's cooldown to finish; the job resumes automatically "
            "while the app is open.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "timeout",
            "Timed out",
            "A browser or page step did not finish in time.",
            "Resume the job; if it repeats on the same chapter, check the site in "
            "the browser window and rerun the selector doctor.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "empty_response",
            "Empty AI response",
            "The chat site returned a response container with no readable text.",
            "Retry the chapter; if it repeats, update the response-container selector "
            "with the selector doctor.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "validation_failed",
            "Reply failed validation",
            "The extracted reply did not pass the length or error-marker checks.",
            "Retry the chapter; if it repeats, adjust the summary style so replies fit "
            "the 80-2000 character bounds.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "interrupted",
            "Interrupted",
            "The sidecar stopped while this job was mid-run (crash, forced exit or "
            "app shutdown). Every completed chapter was saved.",
            "Resume the job — it continues from the exact chapter with no "
            "duplicate summaries.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "scrape_failed",
            "Chapter could not be scraped",
            "The source site could not be read for at least one chapter "
            "(404/403, timeout, empty content or a challenge page).",
            "Retry failed chapters; if it repeats for many chapters, open the "
            "novel's TOC check and confirm the site is reachable.",
        ),
        _spec(
            "export_failed",
            "Export failed",
            "The EPUB/PDF/TXT artifact could not be written.",
            "Check the export folder in Settings (and the GTK3 runtime for PDF), "
            "then retry the export.",
        ),
        _spec(
            "unknown",
            "Unexpected error",
            "The job failed for a reason the engine could not classify.",
            "Open the job's log drawer for the full message, then retry the job.",
        ),
        # Frozen chapter vocabulary — described, never redefined.
        _spec(
            "EXTRACT_EMPTY",
            "Empty AI response",
            "The AI reply contained no usable text.",
            "Retry the chapter; if it repeats, check the site in the browser window.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "EXTRACT_TIMEOUT",
            "AI response timed out",
            "No stable reply arrived before the timeout.",
            "Retry the chapter; if it repeats, raise the site's response timeout "
            "or check the selectors.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "VALIDATION_LENGTH",
            "Reply outside the length bounds",
            "The extracted summary was shorter than 80 or longer than 2000 "
            "characters.",
            "Retry the chapter with a style that fits those bounds (or a custom "
            "prompt), then resume.",
            level=JobLogLevel.WARN,
        ),
        _spec(
            "VALIDATION_ERROR_MARKER",
            "Reply looks like a refusal",
            "The reply contained a refusal or a site error message (rate limit, "
            "'I cannot…').",
            "Wait for the site to recover, then retry the chapter.",
            level=JobLogLevel.WARN,
        ),
    ]
)

CUSTOM = "custom"

#: Codes that pause on a HUMAN step (login, captcha, block, closed browser).
#: A job with ``run_when_away`` waits for the user on exactly these.
HUMAN_INPUT_CODES = frozenset(
    {"login_required", "captcha_required", "access_blocked", "browser_closed"}
)

#: Codes whose pause is time-bound and can auto-resume while the app is open.
TIME_BOUND_CODES = frozenset({"quota_exceeded", "rate_limited"})


def describe(code: Optional[str]) -> ErrorSpec:
    """The taxonomy row for ``code``; unknown/None degrade to ``unknown``.

    Never raises: an error path must not fail because of a stray code.
    """
    if code and code in ERROR_TAXONOMY:
        return ERROR_TAXONOMY[code]
    if code and code.startswith("custom"):
        return ERROR_TAXONOMY["unknown"]
    return ERROR_TAXONOMY["unknown"]


def catalog() -> List[ErrorInfo]:
    """Every row, in table order (stable for the UI and tests)."""
    return [spec.to_model() for spec in ERROR_TAXONOMY.values()]


def code_from_message(message: Optional[str]) -> Optional[str]:
    """Extract a taxonomy code from engine messages.

    The batcher writes ``"<code>: <detail>"`` (stable guard code first), the
    exporter and scraper write plainer text. This recovers the code so the UI
    can attach the right fix without re-parsing the sentence.
    """
    if not message:
        return None
    # Engine messages look like "<code>: detail" or "<code> — detail".
    head = message.strip()
    for separator in (":", "—", " - "):
        if separator in head:
            head = head.split(separator, 1)[0]
            break
    head = head.strip().lower()
    if head in ERROR_TAXONOMY:
        return head
    # Chapter codes are written in upper case; accept both spellings.
    upper = head.upper()
    if upper in ERROR_TAXONOMY:
        return upper
    return None


def is_human_input(code: Optional[str]) -> bool:
    return code in HUMAN_INPUT_CODES


def is_time_bound(code: Optional[str]) -> bool:
    return code in TIME_BOUND_CODES


def codes_for_catalog() -> Iterable[str]:
    """Codes in table order (test helper: proves coverage explicitly)."""
    return tuple(ERROR_TAXONOMY)
