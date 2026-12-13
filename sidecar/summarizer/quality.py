"""Cost-free quality guards for chapter summaries (Phase 4).

The frozen validator (``summarizer.validator``) owns the contract's four
rules: non-empty, 80-2000 characters, no refusal/error markers, no echo of the
chapter. Phase 4 adds checks that cost nothing and catch the remaining real
failures:

* ``wrong_chapter`` — the reply names a different chapter ("Chapter 12" while
  summarizing chapter 7), or it is plainly an answer to another prompt.
* ``instruction_summary`` — the model summarized the instructions instead of
  the story ("summarize the following chapter…", leftover ``<summary>`` tags,
  talk about "the prompt").
* ``continue_stub`` — "Continue", "To be continued", "…" instead of a summary.
* ``language_mismatch`` — the reply is not in the requested output language.
* ``summary_too_short`` / ``summary_too_long`` — the summary is far outside the
  length ratio expected for this chapter (also guards very short chapters).

Every issue maps to the FROZEN chapter vocabulary (``EXTRACT_EMPTY`` /
``VALIDATION_LENGTH`` / ``VALIDATION_ERROR_MARKER``) so the state machine and
existing UI keep working; the specific cause travels as a stable prefix in
``error_message`` (same convention as the runner's stable codes).

A failed check NEVER burns the chapter immediately: the batcher sends
:func:`build_corrective_prompt` back into the same chat, up to
``summarizer.quality_retries`` times.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from contracts.entities import SummarySections
from summarizer.output_parser import ParsedSummary
from summarizer.prompt_presets import OUTPUT_CONTRACT
from summarizer.validator import MIN_SUMMARY_CHARS, validate_summary

#: Stable codes (prefix of ``chapters.error_message``) this module can emit.
WRONG_CHAPTER = "wrong_chapter"
INSTRUCTION_SUMMARY = "instruction_summary"
CONTINUE_STUB = "continue_stub"
LANGUAGE_MISMATCH = "language_mismatch"
EMPTY_SUMMARY = "empty_summary"
SUMMARY_TOO_SHORT = "summary_too_short"
SUMMARY_TOO_LONG = "summary_too_long"
ERROR_MARKER = "error_marker"

#: Only an OPENING chapter heading counts as evidence of a wrong chapter:
#: a legitimate summary may say "the letter from chapter 3" mid-sentence.
_OPENING_CHAPTER_RE = re.compile(
    r"^[\s*_>#-]*(?:summary\s*[:—-]\s*)?(?:chapter|ch\.?)\s*(\d{1,4})\b",
    re.IGNORECASE,
)
_CONTINUE_STUB_RE = re.compile(
    r"^\s*(?:\[?\s*(?:to be )?continued\s*\]?|continue(?: the (?:story|chapter))?|\.\.\.|…)\s*[.!…]*\s*$",
    re.IGNORECASE,
)
_INSTRUCTION_MARKERS = (
    "summarize the following",
    "the following chapter",
    "the chapter text",
    "your summary",
    "the output format",
    "output format",
    "the prompt",
    "these instructions",
    "<summary>",
    "</summary>",
)
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_LATIN_RE = re.compile(r"[A-Za-z]")

#: Ratio bounds applied only to chapters long enough for them to be meaningful.
MIN_RATIO_CHAPTER_CHARS = 900
DEFAULT_MIN_RATIO = 0.02
DEFAULT_MAX_RATIO = 0.65


@dataclass
class QualityIssue:
    """One guard failure with its frozen-code mapping."""

    code: str
    message: str
    chapter_code: str
    hint: str = ""  # corrective instruction for the retry prompt


@dataclass
class QualityAssessment:
    ok: bool
    summary_text: str
    sections: SummarySections = field(default_factory=SummarySections)
    issues: list[QualityIssue] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def first_issue(self) -> Optional[QualityIssue]:
        return self.issues[0] if self.issues else None


def _chapter_code_for(issue_code: str) -> str:
    if issue_code == EMPTY_SUMMARY:
        return "EXTRACT_EMPTY"
    if issue_code in (SUMMARY_TOO_SHORT, SUMMARY_TOO_LONG):
        return "VALIDATION_LENGTH"
    return "VALIDATION_ERROR_MARKER"


def _issue(code: str, message: str, hint: str = "") -> QualityIssue:
    return QualityIssue(code=code, message=message, chapter_code=_chapter_code_for(code), hint=hint)


def _language_mismatch(text: str, language: str) -> bool:
    """Cheap script check — only for languages whose script we can tell apart."""
    expected = (language or "").strip().lower()
    if expected not in ("en", "zh", "zh-hant", "ja", "ko"):
        return False
    cjk = len(_CJK_RE.findall(text))
    latin = len(_LATIN_RE.findall(text))
    total = cjk + latin
    if total < 100:
        return False
    if expected in ("zh", "zh-hant", "ja", "ko"):
        return latin / total > 0.6
    return cjk / total > 0.2


def assess_summary(
    parsed: ParsedSummary,
    *,
    chapter_text: Optional[str],
    chapter_title: Optional[str],
    chapter_index: int,
    language: str = "en",
    enforce_length: bool = True,
    min_ratio: float = DEFAULT_MIN_RATIO,
    max_ratio: float = DEFAULT_MAX_RATIO,
    validator_enabled: bool = True,
    check_empty: bool = True,
    check_error_markers: bool = True,
    check_echo: bool = True,
    check_length: bool = True,
    check_continue_stub: bool = True,
    check_language: bool = True,
) -> QualityAssessment:
    """Run every cost-free guard over a parsed reply, in cheapest-first order."""
    text = (parsed.summary_text or "").strip()
    assessment = QualityAssessment(
        ok=False,
        summary_text=text,
        sections=parsed.sections,
        warnings=list(parsed.warnings),
    )
    if not validator_enabled:
        assessment.ok = True
        return assessment

    if check_empty and not text:
        assessment.issues.append(
            _issue(
                EMPTY_SUMMARY,
                "the reply contained no summary text",
                "Return a summary of this chapter between <summary> and </summary>.",
            )
        )
        return assessment

    # Refusals and site-error text FIRST: a 40-character refusal is a refusal,
    # not a "too short summary", and the corrective prompt must say so.
    if check_error_markers or check_echo:
        marker_check = validate_summary(
            text,
            chapter_text,
            enforce_length=False,
            enforce_echo=check_echo,
        )
        if not marker_check.ok:
            code = EMPTY_SUMMARY if marker_check.error_code == "EXTRACT_EMPTY" else ERROR_MARKER
            assessment.issues.append(
                _issue(
                    code,
                    marker_check.error_message or "the reply failed validation",
                    "Reply again with a clean summary of this chapter only — "
                    "no refusal, no copied chapter text.",
                )
            )
            return assessment

    # Frozen hard length bounds (80-2000 characters).
    if enforce_length and check_length:
        base = validate_summary(
            text,
            chapter_text,
            enforce_length=True,
            enforce_echo=False,  # echo was covered by marker_check above
        )
        if not base.ok:
            code = SUMMARY_TOO_SHORT if len(text) < MIN_SUMMARY_CHARS else SUMMARY_TOO_LONG
            assessment.issues.append(
                _issue(
                    code,
                    base.error_message or "the reply failed validation",
                    "Stay inside the required length and summarize only this chapter.",
                )
            )
            return assessment

    # "Continue" stubs and other non-answers.
    if check_continue_stub and _CONTINUE_STUB_RE.match(text):
        assessment.issues.append(
            _issue(
                CONTINUE_STUB,
                "the reply is a continuation stub, not a summary",
                "Write the whole summary now; do not answer with 'continue'.",
            )
        )
        return assessment

    # Wrong chapter: the reply OPENS with a different chapter heading. Mid-text
    # mentions ("the letter from chapter 3") are legitimate prose.
    opening = _OPENING_CHAPTER_RE.match(text)
    if opening is not None and int(opening.group(1)) != chapter_index:
        assessment.issues.append(
            _issue(
                WRONG_CHAPTER,
                f"the reply opens with chapter {int(opening.group(1))} but this is chapter {chapter_index}",
                f"This is chapter {chapter_index}. Summarize ONLY that chapter.",
            )
        )
        return assessment

    # Instruction summary: the model answered the prompt, not the story.
    lowered = text.casefold()
    marker_hits = sum(1 for marker in _INSTRUCTION_MARKERS if marker in lowered)
    if marker_hits >= 2 or "<summary>" in lowered:
        assessment.issues.append(
            _issue(
                INSTRUCTION_SUMMARY,
                "the reply summarizes the instructions instead of the chapter",
                "Summarize the story events inside <summary>; never restate these instructions.",
            )
        )
        return assessment

    # Length ratio vs the chapter (only for long chapters).
    chapter_chars = len(chapter_text or "")
    if enforce_length and check_length and chapter_chars >= MIN_RATIO_CHAPTER_CHARS:
        ratio = len(text) / chapter_chars
        if ratio < min_ratio:
            assessment.issues.append(
                _issue(
                    SUMMARY_TOO_SHORT,
                    f"the summary is only {ratio:.1%} of the chapter",
                    "The summary is too thin — cover the chapter's actual events "
                    "in more detail.",
                )
            )
            return assessment
        if ratio > max_ratio:
            assessment.issues.append(
                _issue(
                    SUMMARY_TOO_LONG,
                    f"the summary is {ratio:.1%} of the chapter (near-copy)",
                    "Summarize instead of retelling; cut copied passages and tighten it.",
                )
            )
            return assessment

    if check_language and _language_mismatch(text, language):
        assessment.issues.append(
            _issue(
                LANGUAGE_MISMATCH,
                f"the reply is not in the requested language ({language})",
                "Write the summary in the requested output language.",
            )
        )
        return assessment

    assessment.ok = True
    return assessment


def build_corrective_prompt(
    issue: QualityIssue,
    *,
    chapter_index: int,
) -> str:
    """Follow-up message sent in the SAME chat after a failed check.

    It restates only what is wrong and the required format; the chapter text is
    already above in the conversation, so the retry stays within one chapter
    and costs one extra chat turn.
    """
    hint = issue.hint or "Answer again with a clean summary of this chapter."
    return (
        "Your previous answer was rejected by the summary validator: "
        f"{issue.message}.\n\n"
        f"{hint}\n\n"
        f"You are summarizing chapter {chapter_index} only. "
        "Do not describe these instructions and do not add any other chapter.\n\n"
        f"{OUTPUT_CONTRACT}"
    )
