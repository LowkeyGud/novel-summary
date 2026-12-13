"""Batching state machine (B2) — literal transcription of
``contracts/batching-state-machine.md``, extended with two additive features:

**Rich capture** — after a validated response, the rendered HTML of the
answer is captured once (``provider.capture_response_html``), sanitized
(:mod:`rich_text`) and stored next to the plain text (``chapters.summary_html``)
so EPUB/PDF exports and the in-app reader replicate the AI site's formatting
exactly. A failed capture degrades to the plain-text-only save; it never
turns a successful chapter into a failure.

**Parallel tabs** (``summarizer.parallel_tabs`` > 1) — N chat tabs run side
by side, each with its own lane of chapters (dealt round-robin, so every lane
stays ascending and no chat serves more than ``BATCH_SIZE`` chapters before
being rotated). Results still commit to SQLite IMMEDIATELY per chapter, so
exports and the chapter table are always ordered by ``chapter_index`` no
matter which tab finished first. Per-tab anti-abuse: each tab keeps its own
send-interval clock (``guard.before_send(scope)``); the circuit breaker and
the answer cache stay shared. The chat-creation cooldown does not apply
between parallel tabs (the N chats ARE the run's opening move — they exist
concurrently, not as rapid-fire sequential churn).

Group lifecycle (sequential mode, per group of ≤ 10 chapters)::

    IDLE → CREATING_CHAT → CHAT_ACTIVE → ARCHIVING → COOLDOWN → ...
                                ↘ QUOTA_EXHAUSTED → (job) PAUSED

Chapter pipeline (within ``CHAT_ACTIVE``)::

    READY → SENT → STABLE → SAVED            (terminal success)
                 ↘ RETRY_ONCE → SENT         (one resend, same chat)
                              ↘ FAILED       (terminal failure)

Frozen invariants honoured here:

* Group size ≤ 10 hard limit; final group may be smaller.
* One chat per group — never reused across groups (per lane in parallel mode).
* Immediate persistence: a validated summary commits to SQLite before the
  next chapter starts.
* Failed chapters never block progress and still consume a group slot.
* Every terminal outcome is durable (chapter row + job_logs line).
* Send spacing across chat boundaries (guard gate before every send).
* Cooldowns only between chats, only when more chapters remain.
* Daily quota removed (unlimited use): ``check_daily_quota`` is a no-op, so
  the quota-pause plumbing below never triggers anymore.
* Sequential mode processes chapters in ascending ``chapter_index``.
* ``chapters.error_code`` only ever carries the frozen vocabulary
  (EXTRACT_EMPTY / EXTRACT_TIMEOUT / VALIDATION_LENGTH /
  VALIDATION_ERROR_MARKER); the stable guard-level code is preserved in the
  human-readable ``error_message`` ("stable_code: ...").

``summarize_range`` is the internal entry point the Phase 2 job runner
calls; ``collect_summarizable_chapters`` implements the frozen input
collection rules (in-range, ``summary_status ∈ {PENDING, FAILED}``,
``scrape_status = SCRAPED``, ascending index).
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from contracts.entities import Chapter, JobLogLevel, JobStatus, SummaryStatus

from logging_config import get_logger, log_context
from summarizer.config import (
    ProviderConfig,
    load_provider_config,
    parse_provider_config,
    resolve_provider_id,
)
from summarizer.errors import (
    FATAL_ERRORS,
    BrowserClosedError,
    CircuitOpenError,
    ErrorCode,
    QuotaExhaustedError,
    RateLimitCooldownError,
    RecoverableAnomalyError,
    SummarizerError,
    chapter_error_code,
)
from summarizer.extractor import RESPONSE_TIMEOUT_MS
from summarizer.guard import AntiAbuseGuard
from summarizer.glossary import update_glossary_from_summary
from summarizer.observability import (
    capture_failure_screenshot,
    provider_id_for_config,
    record_attempt_health,
    record_step,
)
from summarizer.chunking import needs_split
from summarizer.output_parser import extract_summary_html, parse_batch_summary, parse_summary
from summarizer.prompt_presets import normalize_preset_id, render_prompt
from summarizer.prompts import DEFAULT_TEMPLATE, build_prompt, template_names
from summarizer.quality import QualityIssue, assess_summary, build_corrective_prompt
from summarizer.quality_context import QualityOptions, load_quality_options
from summarizer.validator import validate_summary

#: Frozen group size — a hard limit, never exceeded.
BATCH_SIZE = 10

#: Stagger between parallel lanes' FIRST chat creation (lane k waits k×this
#: before opening its tab). Fifteen tabs navigating to the chat site in the
#: same millisecond looks like a bot stampede; a fraction of a second per
#: lane spreads the connections while costing a few seconds total. Send
#: spacing afterwards is the guard's per-tab interval job.
PARALLEL_OPEN_STAGGER_SECONDS = 0.35

#: How often a chapter-in-flight checks the user's pause/cancel intent. The
#: cooperative chapter-boundary checks stay, but a WAITING chapter (a
#: response can take minutes — with 15 tabs every lane is waiting at once)
#: must not hold the pause hostage for its whole timeout: the in-flight work
#: is cancelled within roughly this interval and the chapter stays PENDING
#: (resumable), so Pause responds in about a second instead of minutes.
STOP_POLL_SECONDS = 0.5

ProgressCallback = Callable[[dict], None]
logger = get_logger("sidecar.summarizer.batcher")


@dataclass
class ChapterOutcome:
    """Terminal result of one chapter through the pipeline."""

    chapter_id: int
    chapter_index: int
    status: str                      # "SAVED" | "FAILED"
    error_code: Optional[str] = None  # frozen chapter vocabulary when FAILED
    error_message: Optional[str] = None
    stable_code: Optional[str] = None  # guard-level code preserved for logs/UI
    summary_chars: int = 0
    summary_text: str = ""           # in-memory only (feeds the glossary)
    summary_html: str = ""           # sanitized rich HTML ("" = text-only)
    from_cache: bool = False
    attempts: int = 0
    worker: Optional[str] = None     # parallel lane tag ("worker2"), None = solo
    anomaly_seen: bool = False       # triggers chat hygiene rotation before next chapter
    duration_ms: Optional[int] = None


@dataclass
class ProviderPauseInfo:
    """One provider's run-level pause inside a multi-provider run."""

    provider_id: str
    code: Optional[str]          # stable guard-level code ("captcha_required", ...)
    reason: str
    exc: Any = None              # original exception (for _apply_pause reuse)


@dataclass
class ProviderGroupSpec:
    """One provider's slice of a multi-provider run (runner-supplied).

    ``lanes`` is this provider's share of the job's total tabs (see
    ``summarizer.lanes.split_lanes``); ``custom_directive`` is its
    resolved prompt template, or None to inherit the run directive.
    """

    provider_id: str
    config: ProviderConfig
    lanes: int
    custom_directive: Optional[str] = None
    preset_id: Optional[str] = None


@dataclass
class BatchRunResult:
    """Everything the Phase 2 runner needs after ``summarize_range``."""

    chapters_total: int = 0
    saved: int = 0
    failed: int = 0
    groups_total: int = 0
    groups_processed: int = 0
    outcomes: List[ChapterOutcome] = field(default_factory=list)
    quota_paused: bool = False
    circuit_paused: bool = False
    pause_reason: Optional[str] = None
    #: Stable error code behind a run-level pause (durable engine): lets the
    #: runner schedule an auto-resume for time-bound pauses (quota/rate
    #: limit) and pick the taxonomy row for the notification.
    pause_code: Optional[str] = None
    parallel_tabs: int = 1           # tabs actually used (1 = sequential)
    #: Multi-provider runs: per-provider pauses (provider_id -> info).
    #: A partial pause does not set ``paused`` — healthy providers drain
    #: the shared queue; ``paused`` is set only when every provider
    #: paused (all_providers_paused) or via the legacy single path.
    provider_pauses: Dict[str, ProviderPauseInfo] = field(default_factory=dict)
    all_providers_paused: bool = False

    @property
    def paused(self) -> bool:
        return self.quota_paused or self.circuit_paused

    @property
    def any_provider_paused(self) -> bool:
        return bool(self.provider_pauses)


# ---------------------------------------------------------------------------
# Input collection (frozen "Input collection" section)
# ---------------------------------------------------------------------------


def collect_summarizable_chapters(
    repo: Any,
    novel_id: int,
    start: int,
    end: int,
    *,
    force: bool = False,
    chapter_indices: Optional[Sequence[int]] = None,
) -> List[Chapter]:
    """Chapters eligible for summarization, ascending by index.

    ``summary_status ∈ {PENDING, FAILED}`` AND ``scrape_status = SCRAPED``.
    SUMMARIZED/SKIPPED are never resent by a normal job; FAILED chapters
    re-enter only via retry-failed (the runner collects them by calling
    this again).

    ``force`` (reader v4, single-chapter re-summarize) additionally admits
    SUMMARIZED chapters so an explicit refresh really re-sends the prompt.
    A forced chapter keeps its previous summary if the refresh fails — see
    the failure write in :func:`_process_chapter`.
    """
    allowed = {"PENDING", "FAILED", "SKIPPED"}
    if force:
        allowed.add("SUMMARIZED")
    target_set = set(chapter_indices) if chapter_indices is not None else None
    eligible: List[Chapter] = []
    for chapter in repo.get_chapters(novel_id, start=start, end=end):
        if target_set is not None and chapter.chapter_index not in target_set:
            continue
        if chapter.scrape_status.value != "SCRAPED":
            continue
        if chapter.summary_status.value not in allowed:
            continue
        eligible.append(chapter)
    return eligible


# ---------------------------------------------------------------------------
# Group splitting
# ---------------------------------------------------------------------------


def chunk_groups(chapters: Sequence[Chapter], size: int = BATCH_SIZE) -> List[List[Chapter]]:
    """Consecutive groups of exactly ``size``; the final group may be smaller."""
    return [list(chapters[i : i + size]) for i in range(0, len(chapters), size)]


def deal_lanes(
    chapters: Sequence[Chapter],
    lanes: int,
    size: int = BATCH_SIZE,
) -> List[List[List[Chapter]]]:
    """Deal chapters to ``lanes`` workers round-robin, grouped per lane.

    Chapter k goes to lane ``k % lanes`` (Python slices keep ascending order,
    so every lane works strictly ascending chapters) and each lane's share is
    chunked into groups of ≤ ``size`` — the per-chat group invariant holds on
    every tab. Round-robin at CHAPTER level (not group level) keeps ALL tabs
    busy even when the range barely exceeds one group: 12 chapters on 5 tabs
    deal as 3/3/2/2/2 instead of concentrating on 2 tabs.
    """
    lane_groups: List[List[List[Chapter]]] = []
    for lane in range(lanes):
        lane_chapters = list(chapters[lane::lanes])
        lane_groups.append(chunk_groups(lane_chapters, size))
    return lane_groups


# ---------------------------------------------------------------------------
# Pause plumbing (quota / circuit → job PAUSED + notification)
# ---------------------------------------------------------------------------


def _pause_job(
    repo: Any,
    job_id: Optional[int],
    message: str,
    level: str = "warn",
) -> None:
    """Append the notification log line and transition the job to PAUSED.

    PAUSED writes ONLY the status column (resume-point preservation,
    contracts/job-state-machine.md).
    """
    if job_id is None:
        return
    repo.append_job_log(job_id, JobLogLevel(level), message)
    repo.update_job_status(job_id, JobStatus.PAUSED)


def _apply_pause(
    result: BatchRunResult,
    exc: SummarizerError,
    *,
    guard: AntiAbuseGuard,
    repo: Any,
    job_id: Optional[int],
    on_progress: Optional[ProgressCallback],
) -> BatchRunResult:
    """Notification + job → PAUSED for any run-level stop (quota/circuit)."""
    if isinstance(exc, BrowserClosedError):
        message = f"browser closed — {exc.message}; resume to reopen and continue"
        level = "warn"
        result.circuit_paused = True
    else:
        message = guard.human_action_message(exc)
        level = "error"
        result.circuit_paused = True
    _pause_job(repo, job_id, message, level=level)
    result.pause_reason = message
    result.pause_code = getattr(exc, "code", None).value if getattr(exc, "code", None) else None
    _emit(on_progress, event="paused", reason=message, level=level, code=result.pause_code)
    return result


def _record_limit_evidence(repo: Any, job_id: Optional[int], exc: SummarizerError) -> None:
    """Best-effort timeline step for a confirmed limit hit (Round 1)."""
    if job_id is None:
        return
    details = getattr(exc, "details", None) or {}
    snippet = str(details.get("snippet") or "")[:200]
    matched = str(details.get("matched_selector") or "?")
    record_step(
        repo,
        job_id,
        "limit_banner",
        status="warn",
        detail=f"{exc.message} | region: {matched} | snippet: {snippet!r}",
        screenshot_path=getattr(exc, "artifact_path", None),
    )


# ---------------------------------------------------------------------------
# Rich capture
# ---------------------------------------------------------------------------


async def _capture_rich_html(provider: Any, page: Any) -> str:
    """Rendered HTML of the just-finished response, sanitized; "" on failure.

    The fragment is untrusted site content — it is whitelisted HERE (at
    capture) and re-sanitized defensively at export/serve time. Anything
    going wrong degrades to "" (plain-text-only save), never to an error.
    """
    capture = getattr(provider, "capture_response_html", None)
    if capture is None:
        return ""  # minimal provider / test fake without rich capture
    try:
        raw_html = await capture(page)
    except Exception:
        return ""
    if not isinstance(raw_html, str) or not raw_html.strip():
        return ""
    from rich_text import sanitize_rich_html  # local: keeps import graph flat

    return sanitize_rich_html(raw_html)


# ---------------------------------------------------------------------------
# Chapter pipeline
# ---------------------------------------------------------------------------


async def _process_chapter_ctx(chapter: Chapter, **kwargs: Any) -> ChapterOutcome:
    """Run ``_process_chapter`` with ``job_id`` and ``chapter_index`` bound."""
    with log_context(job_id=kwargs.get("job_id"), chapter_index=chapter.chapter_index):
        outcome = await _process_chapter(chapter, **kwargs)
        if outcome.status == "SAVED":
            logger.info("chapter summarized (chars=%s)", outcome.summary_chars)
        else:
            logger.warning(
                "chapter summarize failed: %s: %s",
                outcome.error_code,
                outcome.error_message,
            )
        return outcome


async def _process_chapter(
    chapter: Chapter,
    *,
    page: Any,
    provider: Any,
    guard: AntiAbuseGuard,
    repo: Any,
    novel_id: int,
    job_id: Optional[int],
    prompt_template: str,
    glossary: Sequence[Any],
    response_timeout_ms: int,
    on_progress: Optional[ProgressCallback],
    custom_directive: Optional[str] = None,
    guard_scope: Optional[str] = None,
    quality: Optional[QualityOptions] = None,
    novel_title: str = "",
) -> ChapterOutcome:
    """One chapter through READY → SENT → STABLE → SAVED / FAILED.

    The single in-chat retry (``RETRY_ONCE``) lives here; the prompt is
    resent once in the SAME chat and the chapter never moves to a second
    chat. ``guard_scope`` names the parallel lane (``None`` = the sequential
    global send gate).
    """
    idx = chapter.chapter_index
    chapter_text = chapter.cleaned_text or ""

    # Write-then-run: crash recovery can name the interrupted chapter.
    if job_id is not None:
        repo.update_job_status(job_id, JobStatus.SUMMARIZING, current_chapter_index=idx)
    _emit(on_progress, event="chapter_start", chapter_index=idx, worker=guard_scope)

    # A resolved DB template (per-provider/novel preset) travels on the
    # quality options so every rendering path sees it, not just this one.
    effective_directive = custom_directive or (
        quality.resolved_template if quality is not None else None
    )
    use_custom = (
        quality is None
        or quality.is_custom
        or prompt_template == "custom"
        or bool(effective_directive and effective_directive.strip())
    )
    if not use_custom:
        glossary_block = quality.glossary_block
        if quality.glossary_enabled:
            # Fresh per chapter: terms learned from the previous save must
            # reach the next prompt (and user-written terms stay first).
            from summarizer.glossary import build_glossary_prompt

            terms = list(repo.get_glossary(novel_id))
            terms.sort(key=lambda term: 0 if getattr(term, "user_defined", False) else 1)
            glossary_block = build_glossary_prompt(terms)
        rendered = render_prompt(
            quality.preset_id,
            chapter_title=chapter.title,
            chapter_index=idx,
            chapter_text=chapter_text,
            language=quality.language,
            summary_length=quality.summary_length,
            glossary_block=glossary_block,
            overrides=quality.preset_overrides,
        )
        prompt = rendered.prompt
        preset_id = quality.preset_id
    else:
        novel_title = ""
        if effective_directive and ("{{novel_title}}" in effective_directive or "{novel}" in effective_directive):
            try:
                novel_obj = repo.get_novel(novel_id)
                novel_title = novel_obj.title if novel_obj and novel_obj.title else ""
            except Exception:
                novel_title = ""
        prompt = build_prompt(
            prompt_template,
            chapter.title,
            chapter_text,
            glossary,
            custom_directive=effective_directive,
            novel_title=novel_title,
            chapter_index=idx,
            language=quality.language if quality else "en",
            length_target=quality.summary_length if quality else None,
        )
        preset_id = prompt_template

    # Answer cache: an identical prompt never reaches the site twice within
    # the cache window. Cache hits do not touch the circuit counters — no
    # site interaction happened.
    cached = guard.cache_get_entry(prompt, chapter_text)
    if cached is not None:
        repo.update_chapter_summary(
            novel_id, idx, cached.text, SummaryStatus.SUMMARIZED,
            summary_html=cached.html,
        )
        outcome = ChapterOutcome(
            chapter_id=chapter.id,
            chapter_index=idx,
            status="SAVED",
            summary_chars=len(cached.text),
            summary_text=cached.text,
            summary_html=cached.html,
            from_cache=True,
            attempts=0,
            worker=guard_scope,
        )
        _emit(
            on_progress,
            event="chapter_saved",
            chapter_index=idx,
            chars=len(cached.text),
            cached=True,
            worker=guard_scope,
        )
        return outcome

    attempts = 0
    attempt_error: Optional[SummarizerError] = None
    attempt_rule_code: Optional[str] = None
    attempt_rule_message: Optional[str] = None
    quality_retries_used = 0
    final_issue: Optional[QualityIssue] = None
    anomaly_seen = False
    provider_id = provider_id_for_config(getattr(provider, "config", None))
    t_chapter_start = time.monotonic()

    for attempt in (1, 2):  # RETRY_ONCE: at most one resend, same chat
        attempts = attempt
        try:
            await guard.before_send(scope=guard_scope)  # READY → SENT (min interval + jitter)
            record_step(
                repo,
                job_id,
                "send_prompt",
                status="info",
                detail=f"attempt {attempt} ({len(prompt)} chars)",
                chapter_index=idx,
                provider_id=provider_id,
            )
            await provider.send_message(page, prompt)
            raw = await provider.wait_for_response(page, timeout_ms=response_timeout_ms)
        except (CircuitOpenError, QuotaExhaustedError, BrowserClosedError):
            raise  # run-level pause/failover/recover — never absorbed as chapter failure
        except FATAL_ERRORS:
            raise  # human step required — abort the run, never retried
        except RateLimitCooldownError as exc:
            anomaly_seen = True
            attempt_error = exc
            wait_s = exc.cooldown_seconds
            record_step(
                repo,
                job_id,
                "rate_limit_wait",
                status="warn",
                detail=f"rate-limit cooldown: waiting {int(wait_s)}s",
                chapter_index=idx,
                provider_id=provider_id,
            )
            if job_id is not None:
                repo.append_job_log(
                    job_id,
                    JobLogLevel.WARN,
                    f"rate-limit banner on chapter {idx}: waiting {int(wait_s)}s before retry",
                    chapter_index=idx,
                )
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            continue
        except RecoverableAnomalyError as exc:
            anomaly_seen = True
            attempt_error = exc
            record_step(
                repo,
                job_id,
                "recover_anomaly",
                status="warn",
                detail=exc.message,
                chapter_index=idx,
                provider_id=provider_id,
            )
            if exc.can_regenerate and await _try_regenerate(provider, page):
                try:
                    raw = await provider.wait_for_response(page, timeout_ms=response_timeout_ms)
                except (CircuitOpenError, QuotaExhaustedError, BrowserClosedError):
                    raise
                except FATAL_ERRORS:
                    raise
                except SummarizerError as regen_exc:
                    attempt_error = regen_exc
                    if attempt == 1 and not await _try_recover(provider, page):
                        break
                    continue
            else:
                if attempt == 1 and not await _try_recover(provider, page):
                    break
                continue
        except SummarizerError as exc:
            anomaly_seen = True
            attempt_error = exc
            attempt_rule_code = None
            attempt_rule_message = None
            if attempt == 1 and not await _try_recover(provider, page):
                # The conversation cannot be retried into (hung stream, dead
                # composer). Fail the chapter now; the lane rotates its tab
                # for the next chapter instead of eating a second 3-minute
                # timeout on every remaining chapter.
                break
            continue  # RETRY_ONCE (or terminal when attempt == 2)

        # Strict output contract: parse tolerantly, then run the cost-free
        # quality guards. A failed check is corrected in the SAME chat up to
        # ``summarizer.quality_retries`` times before the chapter can fail.
        parsed = parse_summary(raw)
        assessment = _assess(
            parsed,
            chapter=chapter,
            chapter_text=chapter_text,
            prompt_template=prompt_template,
            quality=quality,
        )
        while (
            not assessment.ok
            and quality is not None
            and assessment.first_issue is not None
            and quality_retries_used < quality.quality_retries
        ):
            issue = assessment.first_issue
            corrective = build_corrective_prompt(issue, chapter_index=idx)
            quality_retries_used += 1
            attempts += 1  # a corrective send is an attempt too
            record_step(
                repo,
                job_id,
                "quality_retry",
                status="warn",
                detail=f"{issue.code}: {issue.message}",
                chapter_index=idx,
                provider_id=provider_id,
            )
            try:
                await guard.before_send(scope=guard_scope)
                await provider.send_message(page, corrective)
                raw = await provider.wait_for_response(
                    page, timeout_ms=response_timeout_ms
                )
            except (CircuitOpenError, QuotaExhaustedError, BrowserClosedError):
                raise  # run-level pause — never absorbed as a chapter failure
            except FATAL_ERRORS:
                raise  # human step required
            except SummarizerError as exc:
                attempt_error = exc
                break
            parsed = parse_summary(raw)
            assessment = _assess(
                parsed,
                chapter=chapter,
                chapter_text=chapter_text,
                prompt_template=prompt_template,
                quality=quality,
            )
        if assessment.ok:
            summary_text = assessment.summary_text
            # Rich capture FIRST, while this response is still the newest
            # thing in the chat (best-effort — "" degrades to text-only).
            rich_html = await _capture_rich_html(provider, page)
            if parsed.had_delimiters:
                # Keep only the <summary> section's formatting in exports.
                rich_html = extract_summary_html(rich_html)
            # STABLE → SAVED — persisted IMMEDIATELY, before any further
            # chapter starts (crash loses at most the one chapter in flight).
            repo.update_chapter_summary(
                novel_id,
                idx,
                summary_text,
                SummaryStatus.SUMMARIZED,
                summary_html=rich_html,
            )
            _record_version(
                repo,
                chapter=chapter,
                novel_id=novel_id,
                preset=preset_id,
                summary_text=summary_text,
                summary_html=rich_html,
                sections=assessment.sections,
                source="job",
            )
            guard.cache_put(prompt, chapter_text, summary_text, rich_html)
            guard.record_success()
            elapsed_ms = int((time.monotonic() - t_chapter_start) * 1000)
            record_step(
                repo,
                job_id,
                "chapter_saved",
                status="ok",
                detail=f"saved {len(summary_text)} chars",
                chapter_index=idx,
                provider_id=provider_id,
                duration_ms=elapsed_ms,
            )
            record_attempt_health(
                repo,
                getattr(provider, "config", None),
                ok=True,
                response_ms=elapsed_ms,
            )
            outcome = ChapterOutcome(
                chapter_id=chapter.id,
                chapter_index=idx,
                status="SAVED",
                summary_chars=len(summary_text),
                summary_text=summary_text,
                summary_html=rich_html,
                attempts=attempts,
                worker=guard_scope,
                anomaly_seen=anomaly_seen,
                duration_ms=elapsed_ms,
            )
            _emit(
                on_progress,
                event="chapter_saved",
                chapter_index=idx,
                chars=len(summary_text),
                cached=False,
                worker=guard_scope,
            )
            return outcome

        anomaly_seen = True
        attempt_error = None
        final_issue = assessment.first_issue
        attempt_rule_code = final_issue.chapter_code if final_issue else None
        attempt_rule_message = final_issue.message if final_issue else None
        if quality is not None:
            # The corrective retries above are the whole-chapter retry now;
            # resending the original prompt would just repeat them.
            break

    # RETRY_ONCE → FAILED (second failure is terminal for this chapter).
    stable_code, chapter_code, message = _classify_failure(
        attempt_error, attempt_rule_code, attempt_rule_message
    )
    if attempt_error is None and final_issue is not None:
        # Report the specific guard (wrong_chapter, continue_stub, …) while the
        # row keeps the frozen chapter code.
        stable_code = final_issue.code
        chapter_code = final_issue.chapter_code
        message = final_issue.message
    elapsed_ms = int((time.monotonic() - t_chapter_start) * 1000)
    screenshot_path = await capture_failure_screenshot(
        page, job_id=job_id, chapter_index=idx
    )
    trace_detail = ""
    if page is not None:
        try:
            from pathlib import Path
            from browser_compat import capture_browser_trace
            from summarizer.browser import get_data_dir

            out_dir = Path(screenshot_path).parent if screenshot_path else (get_data_dir() / "artifacts")
            trace = await capture_browser_trace(page, out_dir)
            if not screenshot_path and trace.get("screenshot_path"):
                screenshot_path = trace["screenshot_path"]
            trace_detail = (
                f" | trace: url={trace.get('url', '')} "
                f"vis={trace.get('visibilityState', 'unknown')} "
                f"mutations={len(trace.get('mutations') or [])} "
                f"console_errors={len(trace.get('console_errors') or [])} "
                f"network_failures={len(trace.get('network_failures') or [])}"
            )
        except Exception:
            trace_detail = ""
    record_step(
        repo,
        job_id,
        "chapter_failed",
        status="error",
        detail=f"{chapter_code}: {message}{trace_detail}",
        chapter_index=idx,
        provider_id=provider_id,
        duration_ms=elapsed_ms,
        screenshot_path=screenshot_path,
    )
    record_attempt_health(
        repo,
        getattr(provider, "config", None),
        ok=False,
        error=f"{stable_code}: {message}",
    )
    # A chapter that was already SUMMARIZED when the attempt started (a
    # Reader v4 forced refresh — normal jobs never collect these) must
    # NOT lose its good status to a failed retry: keep text/HTML and the
    # SUMMARIZED status, record the error for visibility. The outcome
    # below still counts as FAILED for job tallies. (The batched and
    # long-chapter paths make no terminal write on failure, which
    # preserves a SUMMARIZED chapter the same way.)
    previous_text = ""
    previous_html = ""
    failure_status = SummaryStatus.FAILED
    if chapter.summary_status == SummaryStatus.SUMMARIZED and chapter.summary_text:
        previous_text = chapter.summary_text
        previous_html = chapter.summary_html or ""
        failure_status = SummaryStatus.SUMMARIZED
    repo.update_chapter_summary(
        novel_id,
        idx,
        previous_text,
        failure_status,
        error_code=chapter_code,
        error_message=f"{stable_code}: {message}",
        summary_html=previous_html,
    )
    if job_id is not None:
        repo.append_job_log(
            job_id,
            JobLogLevel.WARN,
            f"chapter {idx} failed ({chapter_code}): {message}",
            chapter_index=idx,
        )
    underlying = attempt_error or SummarizerError(
        message, details={"rule_code": attempt_rule_code}
    )
    guard.record_failure(underlying)
    outcome = ChapterOutcome(
        chapter_id=chapter.id,
        chapter_index=idx,
        status="FAILED",
        error_code=chapter_code,
        error_message=message,
        stable_code=stable_code,
        attempts=attempts,
        worker=guard_scope,
        anomaly_seen=True,
        duration_ms=elapsed_ms,
    )
    _emit(
        on_progress,
        event="chapter_failed",
        chapter_index=idx,
        error_code=chapter_code,
        error_message=message,
        worker=guard_scope,
    )
    return outcome


def _assess(
    parsed: Any,
    *,
    chapter: Chapter,
    chapter_text: str,
    prompt_template: str,
    quality: Optional[QualityOptions],
) -> Any:
    """Run the Phase-4 guards with the run's language/length options."""
    enforce_length = prompt_template != "custom" and not (quality and quality.is_custom)
    kwargs: dict = {
        "chapter_text": chapter_text,
        "chapter_title": chapter.title,
        "chapter_index": chapter.chapter_index,
        "language": quality.language if quality else "en",
        "enforce_length": enforce_length,
    }
    if quality is not None:
        kwargs["min_ratio"] = quality.min_ratio
        kwargs["max_ratio"] = quality.max_ratio
        kwargs["validator_enabled"] = quality.validator_enabled
        kwargs["check_empty"] = quality.validator_check_empty
        kwargs["check_error_markers"] = quality.validator_check_error_markers
        kwargs["check_echo"] = quality.validator_check_echo
        kwargs["check_length"] = quality.validator_check_length
        kwargs["check_continue_stub"] = quality.validator_check_continue_stub
        kwargs["check_language"] = quality.validator_check_language
    return assess_summary(parsed, **kwargs)


def _record_version(
    repo: Any,
    *,
    chapter: Chapter,
    novel_id: int,
    preset: str,
    summary_text: str,
    summary_html: str,
    sections: Any,
    source: str,
) -> None:
    """Append the version-history row (best effort: never fail a saved chapter)."""
    add = getattr(repo, "add_summary_version", None)
    if add is None:
        return
    try:
        add(
            chapter.id,
            novel_id,
            chapter.chapter_index,
            preset,
            summary_text,
            summary_html=summary_html or None,
            sections=sections,
            source=source,
        )
    except Exception:  # version history must not lose the active summary
        logger.warning("could not store summary version", exc_info=True)


def _account_outcome(result: BatchRunResult, repo: Any, novel_id: int, outcome: ChapterOutcome) -> None:
    """Count one terminal outcome and feed the glossary (single source)."""
    result.outcomes.append(outcome)
    if outcome.status == "SAVED":
        result.saved += 1
        update_glossary_from_summary(repo, novel_id, outcome.chapter_index, outcome.summary_text)
    else:
        result.failed += 1


def _message_units(group: Sequence[Chapter], quality: QualityOptions) -> list[list[Chapter]]:
    """Split a chat group into messages: batched short chapters or one each."""
    from summarizer.chunking import pack_short_chapters

    return pack_short_chapters(
        group,
        enabled=quality.batching_enabled,
        max_chapters=quality.batch_max_chapters,
        max_chars=quality.batch_max_chars,
    )


def _failed_outcome(
    chapter: Chapter,
    *,
    code: str,
    chapter_code: str,
    message: str,
    attempts: int = 1,
    worker: Optional[str] = None,
) -> ChapterOutcome:
    return ChapterOutcome(
        chapter_id=chapter.id,
        chapter_index=chapter.chapter_index,
        status="FAILED",
        error_code=chapter_code,
        error_message=f"{code}: {message}",
        stable_code=code,
        attempts=attempts,
        worker=worker,
        anomaly_seen=True,
    )


async def _send_and_wait(
    page: Any,
    provider: Any,
    guard: AntiAbuseGuard,
    prompt: str,
    *,
    scope: Optional[str],
    timeout_ms: int,
) -> str:
    """One guarded send + response. Pause/fatal errors propagate upward."""
    await guard.before_send(scope=scope)
    await provider.send_message(page, prompt)
    return await provider.wait_for_response(page, timeout_ms=timeout_ms)


async def _process_batch(
    chapters: Sequence[Chapter],
    *,
    page: Any,
    provider: Any,
    guard: AntiAbuseGuard,
    repo: Any,
    novel_id: int,
    job_id: Optional[int],
    quality: QualityOptions,
    response_timeout_ms: int,
    on_progress: Optional[ProgressCallback],
    guard_scope: Optional[str] = None,
) -> list[ChapterOutcome]:
    """Opt-in batching: several SHORT chapters in one message, parsed apart.

    Batch mode has no per-chapter corrective retry (the message is shared); a
    missing or invalid chapter is failed and the others are still saved.
    """
    from summarizer.chunking import build_batch_prompt
    from summarizer.prompt_presets import language_name

    outcomes: list[ChapterOutcome] = []
    prompt = build_batch_prompt(
        [(c.chapter_index, c.title, c.cleaned_text or "") for c in chapters],
        language_name=language_name(quality.language),
        directive=quality.resolved_template,
    )
    try:
        raw = await _send_and_wait(
            page, provider, guard, prompt, scope=guard_scope, timeout_ms=response_timeout_ms
        )
    except (CircuitOpenError, QuotaExhaustedError, BrowserClosedError, *FATAL_ERRORS):
        raise
    except SummarizerError as exc:
        for chapter in chapters:
            outcomes.append(
                _failed_outcome(
                    chapter,
                    code=exc.code.value,
                    chapter_code=chapter_error_code(exc.code),
                    message=exc.message,
                    worker=guard_scope,
                )
            )
        return outcomes

    parsed_batch = parse_batch_summary(raw)
    for chapter in chapters:
        parsed = parsed_batch.get(chapter.chapter_index)
        if parsed is None:
            outcome = _failed_outcome(
                chapter,
                code="missing_in_batch",
                chapter_code="EXTRACT_EMPTY",
                message=f"chapter {chapter.chapter_index} was missing from the batched reply",
                worker=guard_scope,
            )
            outcomes.append(outcome)
            _emit(on_progress, event="chapter_failed", chapter_index=chapter.chapter_index,
                  error_code=outcome.error_code, error_message=outcome.error_message,
                  worker=guard_scope)
            continue
        assessment = _assess(
            parsed,
            chapter=chapter,
            chapter_text=chapter.cleaned_text or "",
            prompt_template=quality.preset_id,
            quality=quality,
        )
        if not assessment.ok:
            issue = assessment.first_issue
            outcome = _failed_outcome(
                chapter,
                code=issue.code if issue else "empty_summary",
                chapter_code=issue.chapter_code if issue else "EXTRACT_EMPTY",
                message=issue.message if issue else "empty summary",
                worker=guard_scope,
            )
            outcomes.append(outcome)
            _emit(on_progress, event="chapter_failed", chapter_index=chapter.chapter_index,
                  error_code=outcome.error_code, error_message=outcome.error_message,
                  worker=guard_scope)
            continue
        repo.update_chapter_summary(
            novel_id,
            chapter.chapter_index,
            assessment.summary_text,
            SummaryStatus.SUMMARIZED,
            summary_html="",
        )
        _record_version(
            repo,
            chapter=chapter,
            novel_id=novel_id,
            preset=quality.resolved_preset_id or quality.preset_id,
            summary_text=assessment.summary_text,
            summary_html="",
            sections=assessment.sections,
            source="job",
        )
        outcomes.append(
            ChapterOutcome(
                chapter_id=chapter.id,
                chapter_index=chapter.chapter_index,
                status="SAVED",
                summary_chars=len(assessment.summary_text),
                summary_text=assessment.summary_text,
                worker=guard_scope,
            )
        )
        _emit(on_progress, event="chapter_saved", chapter_index=chapter.chapter_index,
              chars=len(assessment.summary_text), cached=False, worker=guard_scope)
    guard.record_success()
    return outcomes


async def _process_long_chapter(
    chapter: Chapter,
    *,
    page: Any,
    provider: Any,
    guard: AntiAbuseGuard,
    repo: Any,
    novel_id: int,
    job_id: Optional[int],
    quality: QualityOptions,
    response_timeout_ms: int,
    on_progress: Optional[ProgressCallback],
    guard_scope: Optional[str] = None,
) -> ChapterOutcome:
    """Split a LONG chapter into parts, summarize each, then one merge pass.

    Only this chapter's parts enter the merge prompt — no cross-chapter
    context, exactly like the single-chapter path.
    """
    from summarizer.chunking import build_merge_prompt, split_chapter_parts
    from summarizer.prompt_presets import OUTPUT_CONTRACT, language_name, render_prompt

    idx = chapter.chapter_index
    parts = split_chapter_parts(chapter.cleaned_text or "", quality.part_chars)
    if job_id is not None:
        repo.update_job_status(job_id, JobStatus.SUMMARIZING, current_chapter_index=idx)
    _emit(on_progress, event="chapter_start", chapter_index=idx, worker=guard_scope)
    part_summaries: list[str] = []
    try:
        directive = quality.resolved_template
        for part_index, part in enumerate(parts, start=1):
            part_title = f"{chapter.title or 'Chapter ' + str(idx)} (part {part_index}/{len(parts)})"
            if directive:
                # Resolved custom template: same verbatim rendering as the
                # single-chapter custom path, per part.
                part_prompt = build_prompt(
                    "custom",
                    part_title,
                    part,
                    custom_directive=directive,
                    chapter_index=idx,
                    language=quality.language,
                    length_target=quality.summary_length,
                )
            else:
                rendered = render_prompt(
                    quality.preset_id,
                    chapter_title=part_title,
                    chapter_index=idx,
                    chapter_text=part,
                    language=quality.language,
                    summary_length=quality.summary_length,
                    glossary_block=quality.glossary_block,
                    overrides=quality.preset_overrides,
                    enforce_contract=False,
                )
                part_prompt = rendered.prompt
            raw = await _send_and_wait(
                page, provider, guard, part_prompt, scope=guard_scope,
                timeout_ms=response_timeout_ms,
            )
            part_summaries.append(parse_summary(raw).summary_text)
        merge_prompt = build_merge_prompt(
            idx,
            chapter.title,
            part_summaries,
            language_name=language_name(quality.language),
            output_contract=OUTPUT_CONTRACT,
        )
        if directive:
            # Keep the merge instructions intact; carry the style directive
            # into the merge pass so the final summary matches it too.
            merge_prompt = f"{directive.strip()}\n\n{merge_prompt}"
        raw = await _send_and_wait(
            page, provider, guard, merge_prompt, scope=guard_scope,
            timeout_ms=response_timeout_ms,
        )
    except (CircuitOpenError, QuotaExhaustedError, BrowserClosedError, *FATAL_ERRORS):
        raise
    except SummarizerError as exc:
        return _failed_outcome(
            chapter, code=exc.code.value, chapter_code=chapter_error_code(exc.code),
            message=exc.message, worker=guard_scope,
        )

    parsed = parse_summary(raw)
    assessment = _assess(
        parsed, chapter=chapter, chapter_text=chapter.cleaned_text or "",
        prompt_template=quality.preset_id, quality=quality,
    )
    if not assessment.ok:
        issue = assessment.first_issue
        return _failed_outcome(
            chapter,
            code=issue.code if issue else "empty_summary",
            chapter_code=issue.chapter_code if issue else "EXTRACT_EMPTY",
            message=issue.message if issue else "empty merged summary",
            worker=guard_scope,
        )
    repo.update_chapter_summary(
        novel_id, idx, assessment.summary_text, SummaryStatus.SUMMARIZED, summary_html=""
    )
    _record_version(
        repo, chapter=chapter, novel_id=novel_id, preset=quality.preset_id,
        summary_text=assessment.summary_text, summary_html="",
        sections=assessment.sections, source="merge",
    )
    guard.record_success()
    _emit(on_progress, event="chapter_saved", chapter_index=idx,
          chars=len(assessment.summary_text), cached=False, worker=guard_scope)
    return ChapterOutcome(
        chapter_id=chapter.id, chapter_index=idx, status="SAVED",
        summary_chars=len(assessment.summary_text), summary_text=assessment.summary_text,
        worker=guard_scope,
    )


def _classify_failure(
    attempt_error: Optional[SummarizerError],
    rule_code: Optional[str],
    rule_message: Optional[str],
) -> tuple:
    """Fold the last attempt's failure into (stable_code, chapter_code, message).

    The stable (guard-level) code leads the message so the UI can still
    distinguish ``selectors_stale`` from a plain timeout, while the row's
    ``error_code`` stays inside the frozen vocabulary.
    """
    if attempt_error is not None:
        stable = attempt_error.code.value
        return stable, chapter_error_code(attempt_error.code), attempt_error.message
    if rule_code == "VALIDATION_LENGTH":
        return ErrorCode.VALIDATION_FAILED.value, rule_code, rule_message or ""
    if rule_code == "VALIDATION_ERROR_MARKER":
        return ErrorCode.VALIDATION_FAILED.value, rule_code, rule_message or ""
    # rule_code == EXTRACT_EMPTY (validator's non-empty rule)
    return ErrorCode.EMPTY_RESPONSE.value, "EXTRACT_EMPTY", rule_message or ""


def _emit(on_progress: Optional[ProgressCallback], **payload: Any) -> None:
    if on_progress is None:
        return
    try:
        on_progress(payload)
    except Exception:
        pass  # progress reporting must never break the run


async def _page_is_usable(provider: Any, page: Any) -> bool:
    """Ask the provider whether this tab can take another prompt.

    A failing probe must never churn chats (it returns True); the concrete
    ``is_page_usable`` implementations already swallow Playwright errors.
    """
    check = getattr(provider, "is_page_usable", None)
    if check is None:
        return True
    try:
        return bool(await check(page))
    except Exception:
        return True


async def _try_recover(provider: Any, page: Any) -> bool:
    """Best-effort recovery before the one in-chat retry."""
    recover = getattr(provider, "recover_chat", None)
    if recover is None:
        return True
    try:
        return bool(await recover(page))
    except Exception:
        return True


async def _try_regenerate(provider: Any, page: Any) -> bool:
    """Best-effort Regenerate click after a transient network/stream error."""
    regen = getattr(provider, "try_regenerate", None)
    if regen is None:
        return False
    try:
        return bool(await regen(page))
    except Exception:
        return False


async def _race_with_stop(
    coro_factory: Callable[[], Any],
    should_stop: Optional[Callable[[], bool]],
) -> tuple[Any, bool]:
    """Await ``coro_factory()`` but bail out on the user's stop intent.

    Polls ``should_stop`` every ``STOP_POLL_SECONDS`` while the coroutine
    runs; on a stop intent the in-flight work is CANCELLED and
    ``(None, True)`` returns. Cancellation is safe here by construction:
    ``_process_chapter`` touches SQLite only in synchronous calls (which
    cannot be interrupted mid-write), so a cancelled chapter leaves its row
    untouched (PENDING — resumable); a coroutine that finishes despite the
    cancel request still yields its result ``(value, False)``. A REAL error
    that races the stop intent (circuit breaker, CAPTCHA, ...) propagates —
    the machine's run-level handlers must see it.
    """
    if should_stop is None:
        return await coro_factory(), False
    if should_stop():
        return None, True
    task = asyncio.ensure_future(coro_factory())
    while True:
        done, _ = await asyncio.wait({task}, timeout=STOP_POLL_SECONDS)
        if done:
            return task.result(), False
        if should_stop():
            task.cancel()
            try:
                result = await task
            except asyncio.CancelledError:
                return None, True
            return result, False


# ---------------------------------------------------------------------------
# Main loop — sequential (the frozen one-tab machine)
# ---------------------------------------------------------------------------


async def summarize_chapters(
    chapters: Sequence[Chapter],
    *,
    repo: Any,
    novel_id: int,
    job_id: Optional[int] = None,
    config: Optional[ProviderConfig] = None,
    provider: Any = None,
    guard: Optional[AntiAbuseGuard] = None,
    context: Any = None,
    prompt_template: str = DEFAULT_TEMPLATE,
    custom_directive: Optional[str] = None,
    on_progress: Optional[ProgressCallback] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    batch_size: int = BATCH_SIZE,
    response_timeout_ms: int = RESPONSE_TIMEOUT_MS,
    parallel_tabs: int = 1,
    language: Optional[str] = None,
    length_target: Optional[str] = None,
    provider_groups: Optional[Sequence[ProviderGroupSpec]] = None,
    provider_factory: Optional[Callable[[ProviderConfig], Any]] = None,
    guard_factory: Optional[Callable[[ProviderConfig], AntiAbuseGuard]] = None,
) -> BatchRunResult:
    """Run the batching state machine over the given chapters.

    Caller supplies chapters already collected via
    :func:`collect_summarizable_chapters` (or any chapter list). The guard,
    provider and prompt template are injectable — tests drive the whole
    machine with mocks and zero real waiting.

    ``parallel_tabs`` > 1 (and more than one chapter) switches to
    :func:`_summarize_parallel`: N chat tabs run side by side, each owning
    its own lane of groups; the sequential path below is untouched.

    ``provider_groups`` (multi-provider mode) instead runs
    :func:`_summarize_parallel_multi` whenever the groups' total lanes
    exceed 1: one provider+guard per group, fixed lanes per provider,
    chapter groups claimed dynamically from a shared queue. With a
    single effective lane it falls through to the sequential path on
    the first group, exactly like a legacy one-provider run.

    ``should_stop`` (Phase 2 runner hook, contracts/job-state-machine.md
    "Pause / resume semantics"): user pause/cancel must take effect AFTER
    the in-flight chapter completed and BEFORE the next one starts. It is
    checked at the top of each group iteration (before any guard gate and
    before a chat is created) and at the top of each chapter iteration
    inside ``CHAT_ACTIVE`` (before ``_process_chapter``). When it returns
    True the machine stops cleanly — both loops break, the existing
    ``finally`` closes the chat, ``result.paused`` is NOT set (the RUNNER
    owns writing PAUSED/CANCELLED after observing the stop) and no extra
    job_log line is appended for the stop itself.
    """
    if prompt_template not in template_names() and not (
        custom_directive and custom_directive.strip()
    ):
        # A DB prompt preset (per-provider/novel mapping) may arrive as the
        # template name — resolve its text and treat it as the directive.
        from summarizer.prompt_resolver import lookup_preset

        row = lookup_preset(getattr(repo, "db_path", ""), prompt_template)
        if row is not None and (row.get("template") or "").strip():
            custom_directive = row["template"]
        else:
            # Phase 4: a named preset may arrive instead of a legacy template.
            try:
                normalize_preset_id(prompt_template)
            except ValueError as exc:
                raise ValueError(
                    f"unknown prompt template {prompt_template!r}; valid: "
                    f"{template_names()} or a named preset"
                ) from exc

    specs = list(provider_groups) if provider_groups else None
    if specs:
        config = config or specs[0].config
        if custom_directive is None:
            # Sequential fallback + run-level directive = primary group's.
            custom_directive = specs[0].custom_directive
        # provider/guard are built per group in the multi path; the
        # single-provider stand-ins are built lazily below only if the
        # sequential/legacy path actually needs them.
    else:
        config = config or load_provider_config(repo)
        provider = provider if provider is not None else _default_provider(config)
        guard = guard or AntiAbuseGuard(config, repo)
    effective_batch_size = min(batch_size, max(1, int(getattr(config, "new_chat_every_n", BATCH_SIZE))))
    provider_id = provider_id_for_config(config)

    # Per-novel Phase-4 quality options, resolved once per run so edits in
    # Settings take effect on the NEXT run, not halfway through this one.
    # The prompt preset itself comes from the job snapshot's directive
    # (Settings → Providers mapping), never from per-novel/per-job columns.
    quality = load_quality_options(repo, novel_id)
    if custom_directive and custom_directive.strip():
        # Explicit directive (job snapshot / provider mapping) wins on every
        # rendering path, including batched and split long chapters.
        quality.resolved_template = custom_directive
        if quality.resolved_preset_id is None:
            candidate = prompt_template if prompt_template not in template_names() else None
            if candidate and candidate != "custom":
                quality.resolved_preset_id = candidate
    if language:
        quality.language = language
    if length_target:
        quality.summary_length = length_target

    result = BatchRunResult(chapters_total=len(chapters), parallel_tabs=parallel_tabs)
    if context is None and chapters:
        try:
            from summarizer.browser import browser_manager

            await browser_manager.cleanup_stale_tabs(
                [getattr(s.config, "profile_dir", None) or s.provider_id for s in specs]
                if specs
                else None
            )
        except Exception:
            pass
    if specs and chapters and sum(int(s.lanes) for s in specs) > 1:
        return await _summarize_parallel_multi(
            list(chapters),
            result=result,
            provider_groups=specs,
            provider_factory=provider_factory,
            guard_factory=guard_factory,
            repo=repo,
            novel_id=novel_id,
            job_id=job_id,
            context=context,
            prompt_template=prompt_template,
            custom_directive=custom_directive,
            on_progress=on_progress,
            should_stop=should_stop,
            batch_size=effective_batch_size,
            response_timeout_ms=response_timeout_ms,
            quality=quality,
        )
    if specs:
        # Sequential / legacy-parallel fallback on the primary group.
        if provider is None:
            provider = provider_factory(config) if provider_factory else _default_provider(config)
        if guard is None:
            guard = guard_factory(config) if guard_factory else AntiAbuseGuard(config, repo)
    if parallel_tabs > 1 and chapters:
        return await _summarize_parallel(
            list(chapters),
            result=result,
            provider=provider,
            guard=guard,
            repo=repo,
            novel_id=novel_id,
            job_id=job_id,
            context=context,
            prompt_template=prompt_template,
            custom_directive=custom_directive,
            on_progress=on_progress,
            should_stop=should_stop,
            batch_size=effective_batch_size,
            response_timeout_ms=response_timeout_ms,
            parallel_tabs=parallel_tabs,
            quality=quality,
        )

    groups = chunk_groups(list(chapters), effective_batch_size)
    result.groups_total = len(groups)
    if not groups:
        return result

    browser_recoveries = 0
    try:
        stopped = False
        for group_index, group in enumerate(groups):
            if should_stop is not None and should_stop():
                stopped = True
                break
            guard.check_circuit()
            guard.check_daily_quota()  # no-op: the daily quota was removed
            await guard.before_chat_create()

            page, stop_seen = await _race_with_stop(
                lambda: provider.create_new_chat(context), should_stop
            )
            if stop_seen:
                stopped = True
                break
            guard.on_chat_created()  # counts toward cooldown_calls + usage stats
            result.groups_processed += 1
            first_idx, last_idx = group[0].chapter_index, group[-1].chapter_index
            record_step(
                repo,
                job_id,
                "open_chat",
                status="ok",
                detail=f"chapters {first_idx}-{last_idx} (group {group_index + 1}/{len(groups)})",
                chapter_index=first_idx,
                provider_id=provider_id,
            )
            if job_id is not None:
                repo.append_job_log(
                    job_id,
                    JobLogLevel.INFO,
                    f"chat opened for chapters {first_idx}-{last_idx} "
                    f"(group {group_index + 1}/{len(groups)})",
                )
            _emit(
                on_progress,
                event="group_start",
                group_index=group_index,
                groups_total=len(groups),
                chapter_indexes=[c.chapter_index for c in group],
            )

            force_rotate = False
            try:
                for unit in _message_units(group, quality):
                    if should_stop is not None and should_stop():
                        stopped = True
                        break
                    if len(unit) > 1:
                        batch_outcomes = await _process_batch(
                            unit,
                            page=page,
                            provider=provider,
                            guard=guard,
                            repo=repo,
                            novel_id=novel_id,
                            job_id=job_id,
                            quality=quality,
                            response_timeout_ms=response_timeout_ms,
                            on_progress=on_progress,
                        )
                        for batch_outcome in batch_outcomes:
                            _account_outcome(result, repo, novel_id, batch_outcome)
                        continue
                    chapter = unit[0]
                    if quality.split_long_chapters and needs_split(
                        chapter.cleaned_text or "", quality.long_chapter_chars
                    ):
                        long_outcome = await _process_long_chapter(
                            chapter,
                            page=page,
                            provider=provider,
                            guard=guard,
                            repo=repo,
                            novel_id=novel_id,
                            job_id=job_id,
                            quality=quality,
                            response_timeout_ms=response_timeout_ms,
                            on_progress=on_progress,
                        )
                        _account_outcome(result, repo, novel_id, long_outcome)
                        continue
                    if force_rotate or not await _page_is_usable(provider, page):
                        force_rotate = False
                        await provider.close_chat(page)
                        guard.check_circuit()
                        guard.check_daily_quota()
                        await guard.before_chat_create()
                        page, stop_seen = await _race_with_stop(
                            lambda: provider.create_new_chat(context), should_stop
                        )
                        if stop_seen:
                            stopped = True
                            break
                        guard.on_chat_created()
                        record_step(
                            repo,
                            job_id,
                            "rotate_chat",
                            status="info",
                            detail=f"fresh chat before chapter {chapter.chapter_index}",
                            chapter_index=chapter.chapter_index,
                            provider_id=provider_id,
                        )
                        if job_id is not None:
                            repo.append_job_log(
                                job_id,
                                JobLogLevel.INFO,
                                f"chat tab was unusable — opened a fresh chat "
                                f"for chapter {chapter.chapter_index}",
                            )
                    # Fresh glossary per chapter — updated after every save
                    # so later prompts reflect the latest established terms.
                    glossary = repo.get_glossary(novel_id)
                    while True:
                        try:
                            outcome, stop_seen = await _race_with_stop(
                                lambda: _process_chapter_ctx(
                                    chapter,
                                    page=page,
                                    provider=provider,
                                    guard=guard,
                                    repo=repo,
                                    novel_id=novel_id,
                                    job_id=job_id,
                                    prompt_template=prompt_template,
                                    glossary=glossary,
                                    response_timeout_ms=response_timeout_ms,
                                    on_progress=on_progress,
                                    custom_directive=custom_directive,
                                    quality=quality,
                                ),
                                should_stop,
                            )
                            break
                        except BrowserClosedError:
                            record_step(
                                repo,
                                job_id,
                                "browser_closed",
                                status="warn",
                                detail="browser window closed by user",
                                chapter_index=chapter.chapter_index,
                                provider_id=provider_id,
                            )
                            if (
                                getattr(config, "reopen_on_browser_close", True)
                                and context is None
                                and browser_recoveries < 1
                            ):
                                browser_recoveries += 1
                                from summarizer.browser import browser_manager

                                await browser_manager.close()
                                page = await provider.create_new_chat(None)
                                record_step(
                                    repo,
                                    job_id,
                                    "browser_reopened",
                                    status="info",
                                    detail="reopened browser window and fresh chat",
                                    chapter_index=chapter.chapter_index,
                                    provider_id=provider_id,
                                )
                                if job_id is not None:
                                    repo.append_job_log(
                                        job_id,
                                        JobLogLevel.WARN,
                                        f"browser window closed at chapter {chapter.chapter_index} — reopened",
                                        chapter_index=chapter.chapter_index,
                                    )
                                continue
                            raise
                    if stop_seen:
                        stopped = True
                        break
                    if outcome.anomaly_seen:
                        force_rotate = True
                    _account_outcome(result, repo, novel_id, outcome)
            finally:
                # ARCHIVING — one chat serves exactly one group; always closed.
                await provider.close_chat(page)

            if stopped:
                break

            if job_id is not None:
                repo.append_job_log(
                    job_id,
                    JobLogLevel.INFO,
                    f"chat closed after {len(group)} chapters "
                    f"(saved {sum(1 for o in result.outcomes if o.status == 'SAVED')}, "
                    f"failed {sum(1 for o in result.outcomes if o.status == 'FAILED')} so far)",
                )
            _emit(on_progress, event="group_end", group_index=group_index)
    except (QuotaExhaustedError, CircuitOpenError, BrowserClosedError) as exc:
        return _apply_pause(
            result, exc, guard=guard, repo=repo, job_id=job_id, on_progress=on_progress
        )
    except FATAL_ERRORS as exc:
        guard.record_failure(exc)
        return _apply_pause(
            result, exc, guard=guard, repo=repo, job_id=job_id, on_progress=on_progress
        )

    return result


# ---------------------------------------------------------------------------
# Main loop — parallel (N chat tabs side by side)
# ---------------------------------------------------------------------------


async def _open_lane_chat(
    *,
    provider: Any,
    guard: AntiAbuseGuard,
    context: Any,
    result: BatchRunResult,
) -> Any:
    """Open one fresh chat tab for a parallel lane (no chat-creation cooldown).

    The parallel tabs are the run's opening move — they exist CONCURRENTLY,
    not as rapid-fire sequential churn, so ``before_chat_create`` (the
    sequential cooldown gate) is deliberately bypassed; the per-tab send
    interval and the shared circuit breaker remain the anti-abuse gates.
    """
    guard.check_circuit()
    guard.check_daily_quota()  # no-op: the daily quota was removed
    page = await provider.create_new_chat(context)
    guard.on_chat_created()
    result.groups_processed += 1
    return page


async def _run_lane(
    lane_index: int,
    lane_groups: List[List[Chapter]],
    *,
    lanes_total: int,
    provider: Any,
    guard: AntiAbuseGuard,
    repo: Any,
    novel_id: int,
    job_id: Optional[int],
    context: Any,
    prompt_template: str,
    custom_directive: Optional[str],
    on_progress: Optional[ProgressCallback],
    should_stop: Optional[Callable[[], bool]],
    batch_size: int,
    response_timeout_ms: int,
    result: BatchRunResult,
    quality: Optional[QualityOptions] = None,
    worker_name: Optional[str] = None,
    claim_group: Optional[Callable[[], Optional[List[Chapter]]]] = None,
    provider_paused: Optional[Callable[[], bool]] = None,
) -> str:
    """One worker: its own chat tab, its own lane of chapter groups.

    With ``claim_group`` the lane pulls groups dynamically from a shared
    queue (multi-provider mode) instead of walking a pre-dealt
    ``lane_groups`` list; ``provider_paused`` then lets it exit cleanly
    as ``"provider_paused"`` when its provider hits a wall.

    Returns ``"stopped"`` when the user's pause/cancel intent was observed
    (clean stop — the runner owns the status write), ``"done"`` otherwise,
    ``"provider_paused"`` when its provider paused mid-run. Run-level
    errors (circuit open, CAPTCHA, login wall) PROPAGATE — the parallel
    orchestrator cancels the sibling lanes of the same provider.
    """
    worker = worker_name or f"worker{lane_index + 1}"
    page: Any = None
    processed_in_chat = 0
    opened_chats = 0
    groups_iter = iter(lane_groups)
    try:
        while True:
            if provider_paused is not None and provider_paused():
                return "provider_paused"
            if claim_group is not None:
                claimed = claim_group()
                if claimed is None:
                    break
                group = claimed
            else:
                try:
                    group = next(groups_iter)
                except StopIteration:
                    break
            # User pause/cancel intent: same cooperative boundary as the
            # sequential machine — checked BEFORE any chat is created.
            if should_stop is not None and should_stop():
                return "stopped"
            # One chat per group of ≤ batch_size chapters (never reused
            # across groups): open a fresh tab chat when needed.
            if page is None or processed_in_chat >= batch_size:
                if opened_chats == 0 and lane_index > 0:
                    # Stagger the lanes' first tab open (see
                    # PARALLEL_OPEN_STAGGER_SECONDS).
                    await asyncio.sleep(lane_index * PARALLEL_OPEN_STAGGER_SECONDS)
                if page is not None:
                    await provider.close_chat(page)
                    if job_id is not None:
                        repo.append_job_log(
                            job_id,
                            JobLogLevel.INFO,
                            f"{worker}: chat closed after {processed_in_chat} chapters",
                        )
                page, stop_seen = await _race_with_stop(
                    lambda: _open_lane_chat(
                        provider=provider, guard=guard, context=context, result=result
                    ),
                    should_stop,
                )
                if stop_seen:
                    return "stopped"
                opened_chats += 1
                processed_in_chat = 0
                first_idx, last_idx = group[0].chapter_index, group[-1].chapter_index
                if job_id is not None:
                    repo.append_job_log(
                        job_id,
                        JobLogLevel.INFO,
                        f"{worker}: chat opened for chapters {first_idx}-{last_idx} "
                        f"(lane {lane_index + 1}/{lanes_total}, chat {opened_chats})",
                    )
                _emit(
                    on_progress,
                    event="group_start",
                    group_index=lane_index,
                    groups_total=lanes_total,
                    chapter_indexes=[c.chapter_index for c in group],
                    worker=worker,
                )
            for chapter in group:
                # Same cooperative boundary as sequential: stop AFTER the
                # in-flight chapter completed, BEFORE the next one starts.
                # While a chapter is IN FLIGHT the intent is enforced by
                # _race_with_stop (cancels the wait within ~STOP_POLL_SECONDS
                # — the chapter row stays PENDING, resumable).
                if should_stop is not None and should_stop():
                    return "stopped"
                # A timed-out chapter can leave this lane's tab locked (hung
                # stream) or dead. Rotate to a fresh chat instead of serving
                # the rest of the lane from a poisoned tab.
                if page is not None and not await _page_is_usable(provider, page):
                    await provider.close_chat(page)
                    page, stop_seen = await _race_with_stop(
                        lambda: _open_lane_chat(
                            provider=provider, guard=guard, context=context, result=result
                        ),
                        should_stop,
                    )
                    if stop_seen:
                        return "stopped"
                    opened_chats += 1
                    processed_in_chat = 0
                    if job_id is not None:
                        repo.append_job_log(
                            job_id,
                            JobLogLevel.INFO,
                            f"{worker}: chat tab was unusable — opened a fresh "
                            f"chat for chapter {chapter.chapter_index}",
                        )
                # Fresh glossary per chapter — updated after every save so
                # later prompts reflect the latest established terms. Other
                # lanes may have saved newer terms since this lane read; a
                # slightly stale glossary only weakens consistency hints.
                glossary = repo.get_glossary(novel_id)
                outcome, stop_seen = await _race_with_stop(
                    lambda: _process_chapter_ctx(
                        chapter,
                        page=page,
                        provider=provider,
                        guard=guard,
                        repo=repo,
                        novel_id=novel_id,
                        job_id=job_id,
                        prompt_template=prompt_template,
                        glossary=glossary,
                        response_timeout_ms=response_timeout_ms,
                        on_progress=on_progress,
                        custom_directive=custom_directive,
                        guard_scope=worker,
                        quality=quality,
                    ),
                    should_stop,
                )
                if stop_seen:
                    return "stopped"
                result.outcomes.append(outcome)
                processed_in_chat += 1
                if outcome.status == "SAVED":
                    result.saved += 1
                    update_glossary_from_summary(
                        repo, novel_id, chapter.chapter_index, outcome.summary_text
                    )
                else:
                    result.failed += 1
        if job_id is not None and opened_chats:
            repo.append_job_log(
                job_id,
                JobLogLevel.INFO,
                f"{worker}: lane finished ({sum(1 for o in result.outcomes if o.worker == worker and o.status == 'SAVED')} saved)",
            )
        return "done"
    finally:
        # ARCHIVING — the lane's chat is always closed, on every exit path.
        if page is not None:
            await provider.close_chat(page)


async def _summarize_parallel_multi(
    chapters: List[Chapter],
    *,
    result: BatchRunResult,
    provider_groups: Sequence[ProviderGroupSpec],
    provider_factory: Optional[Callable[[ProviderConfig], Any]],
    guard_factory: Optional[Callable[[ProviderConfig], AntiAbuseGuard]],
    repo: Any,
    novel_id: int,
    job_id: Optional[int],
    context: Any,
    prompt_template: str,
    custom_directive: Optional[str],
    on_progress: Optional[ProgressCallback],
    should_stop: Optional[Callable[[], bool]],
    batch_size: int,
    response_timeout_ms: int,
    quality: Optional[QualityOptions] = None,
) -> BatchRunResult:
    """Multi-provider parallel run: fixed lanes per provider, shared queue.

    Each provider group owns one provider instance + one guard (its own
    circuit/cooldown/timing) and ``spec.lanes`` tabs. Lanes claim chapter
    groups dynamically from one shared queue (claim = synchronous index
    bump, atomic under asyncio), so a fast provider is never idle while
    chapters remain. A fatal/quota/circuit failure pauses ONLY that
    provider's lanes: siblings of the same provider are cancelled, the
    pause is recorded on the result, and healthy providers keep
    claiming groups. The job-level pause (_apply_pause) fires only when
    EVERY provider paused — the runner's hard rule still applies then.
    Unexpected lane crashes cancel everything and propagate (same as
    the legacy single-provider path).
    """
    specs = [g for g in provider_groups if int(g.lanes) >= 1]
    if not specs:
        specs = list(provider_groups[:1])
    # Claim unit = one chapter: _run_lane still rotates chats every
    # ``batch_size`` chapters processed, so the one-chat-per-group
    # invariant holds, while every lane gets work even when the range
    # is smaller than one legacy group (the deal_lanes property).
    shared_groups = [[chapter] for chapter in chapters]
    result.groups_total = len(chunk_groups(chapters, batch_size))

    runtime: List[tuple] = []
    for spec in specs:
        prov = provider_factory(spec.config) if provider_factory else _default_provider(spec.config)
        grd = guard_factory(spec.config) if guard_factory else AntiAbuseGuard(spec.config, repo)
        runtime.append((spec, prov, grd))
    total_lanes = sum(int(spec.lanes) for spec, _p, _g in runtime)
    result.parallel_tabs = total_lanes

    if job_id is not None:
        alloc = ", ".join(f"{spec.provider_id}={int(spec.lanes)}" for spec, _p, _g in runtime)
        repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            f"multi-provider summarization: {total_lanes} chat tabs ({alloc}), "
            f"{result.chapters_total} chapters in {result.groups_total} groups",
        )
    _emit(
        on_progress,
        event="parallel_start",
        workers=total_lanes,
        chapters_total=result.chapters_total,
        groups_total=result.groups_total,
        providers=[spec.provider_id for spec, _p, _g in runtime],
    )

    paused_providers: set = set()
    claim_state = {"next": 0}
    # Last unit claimed by each lane task. If a lane dies (fatal or
    # sibling-cancel) with that unit unprocessed, the wrapper requeues
    # it so a healthy provider can drain it instead of losing the
    # chapter to PENDING limbo. Safe because a claim is immediately
    # followed by processing with no await in between that could
    # leave the dict pointing at an already-saved chapter.
    claimed_by_task: Dict[Any, List[Chapter]] = {}

    def _claim(provider_id: str) -> Optional[List[Chapter]]:
        if provider_id in paused_providers:
            return None
        index = claim_state["next"]
        if index >= len(shared_groups):
            return None
        claim_state["next"] = index + 1
        unit = shared_groups[index]
        task = asyncio.current_task()
        if task is not None:
            claimed_by_task[task] = unit
        return unit

    def _requeue_current() -> None:
        task = asyncio.current_task()
        unit = claimed_by_task.pop(task, None) if task is not None else None
        if unit:
            shared_groups.append(unit)

    tasks_by_provider: Dict[str, List[asyncio.Task]] = {}
    all_tasks: List[asyncio.Task] = []

    async def _lane_wrapper(spec, prov, grd, lane_in_group, global_index):
        try:
            return await _run_lane(
                global_index,
                [],
                lanes_total=total_lanes,
                provider=prov,
                guard=grd,
                repo=repo,
                novel_id=novel_id,
                job_id=job_id,
                context=context,
                prompt_template=prompt_template,
                custom_directive=spec.custom_directive
                if spec.custom_directive is not None
                else custom_directive,
                on_progress=on_progress,
                should_stop=should_stop,
                batch_size=batch_size,
                response_timeout_ms=response_timeout_ms,
                result=result,
                quality=quality,
                worker_name=f"{spec.provider_id}:worker{lane_in_group + 1}",
                claim_group=lambda: _claim(spec.provider_id),
                provider_paused=lambda: spec.provider_id in paused_providers,
            )
        except asyncio.CancelledError:
            _requeue_current()
            raise
        except (QuotaExhaustedError, CircuitOpenError, BrowserClosedError, *FATAL_ERRORS) as exc:
            _requeue_current()
            if isinstance(exc, FATAL_ERRORS):
                grd.record_failure(exc)
            paused_providers.add(spec.provider_id)
            code = getattr(exc, "code", None)
            result.provider_pauses[spec.provider_id] = ProviderPauseInfo(
                provider_id=spec.provider_id,
                code=code.value if code is not None else None,
                reason=getattr(exc, "message", None) or str(exc),
                exc=exc,
            )
            for task in tasks_by_provider.get(spec.provider_id, []):
                if not task.done():
                    task.cancel()
            return "provider_paused"
        except BaseException:
            for task in all_tasks:
                if not task.done():
                    task.cancel()
            raise

    global_index = 0
    for spec, prov, grd in runtime:
        group_tasks: List[asyncio.Task] = []
        for lane_in_group in range(int(spec.lanes)):
            task = asyncio.ensure_future(
                _lane_wrapper(spec, prov, grd, lane_in_group, global_index)
            )
            global_index += 1
            group_tasks.append(task)
            all_tasks.append(task)
        tasks_by_provider[spec.provider_id] = group_tasks

    gathered = await asyncio.gather(*all_tasks, return_exceptions=True)
    for item in gathered:
        if isinstance(item, BaseException) and not isinstance(item, asyncio.CancelledError):
            raise item
    lane_results = [item for item in gathered if isinstance(item, str)]

    if should_stop is not None and should_stop() and "stopped" in lane_results:
        # User pause/cancel wins: the runner owns the status write.
        return result

    if result.provider_pauses:
        for pid, info in result.provider_pauses.items():
            if job_id is not None:
                repo.append_job_log(
                    job_id,
                    JobLogLevel.WARN,
                    f"provider '{pid}' paused ({info.code}): {info.reason} "
                    "— its lanes stopped; other providers continue",
                )
        if len(result.provider_pauses) >= len(runtime):
            result.all_providers_paused = True
            first_pid = next(iter(result.provider_pauses))
            info = result.provider_pauses[first_pid]
            first_guard = next(g for s, _p, g in runtime if s.provider_id == first_pid)
            return _apply_pause(
                result, info.exc, guard=first_guard, repo=repo, job_id=job_id,
                on_progress=on_progress,
            )

    if job_id is not None:
        saved = sum(1 for o in result.outcomes if o.status == "SAVED")
        failed = sum(1 for o in result.outcomes if o.status == "FAILED")
        repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            f"multi-provider summarization finished: saved {saved}, failed {failed}",
        )
    return result


async def _summarize_parallel(
    chapters: List[Chapter],
    *,
    result: BatchRunResult,
    provider: Any,
    guard: AntiAbuseGuard,
    repo: Any,
    novel_id: int,
    job_id: Optional[int],
    context: Any,
    prompt_template: str,
    custom_directive: Optional[str],
    on_progress: Optional[ProgressCallback],
    should_stop: Optional[Callable[[], bool]],
    batch_size: int,
    response_timeout_ms: int,
    parallel_tabs: int,
    quality: Optional[QualityOptions] = None,
) -> BatchRunResult:
    """N chat tabs summarizing side by side; results persist immediately.

    Chapters are dealt round-robin (see :func:`deal_lanes`) so every tab
    works ascending chapters and none hogs the head of the range. A tab that
    finishes early simply closes its chat — faster lanes never wait on
    slower ones, and every terminal outcome is already in SQLite in
    ``chapter_index`` order for exports/reading regardless of completion
    order.
    """
    lanes = max(1, min(parallel_tabs, len(chapters)))
    lane_groups = deal_lanes(chapters, lanes, batch_size)
    result.groups_total = sum(len(groups) for groups in lane_groups)

    if job_id is not None:
        repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            f"parallel summarization: {lanes} chat tabs, "
            f"{result.chapters_total} chapters in {result.groups_total} groups",
        )
    _emit(
        on_progress,
        event="parallel_start",
        workers=lanes,
        chapters_total=result.chapters_total,
        groups_total=result.groups_total,
    )

    tasks = [
        asyncio.ensure_future(
            _run_lane(
                lane_index,
                lane_groups[lane_index],
                lanes_total=lanes,
                provider=provider,
                guard=guard,
                repo=repo,
                novel_id=novel_id,
                job_id=job_id,
                context=context,
                prompt_template=prompt_template,
                custom_directive=custom_directive,
                on_progress=on_progress,
                should_stop=should_stop,
                batch_size=batch_size,
                response_timeout_ms=response_timeout_ms,
                result=result,
                quality=quality,
            )
        )
        for lane_index in range(lanes)
    ]

    stopped_lanes = 0
    try:
        lane_results = await asyncio.gather(*tasks)
        stopped_lanes = sum(1 for outcome in lane_results if outcome == "stopped")
    except (QuotaExhaustedError, CircuitOpenError, BrowserClosedError) as exc:
        # Quota/circuit/browser-close mid-flight: cancel sibling lanes and pause.
        await _cancel_lanes(tasks)
        return _apply_pause(
            result, exc, guard=guard, repo=repo, job_id=job_id, on_progress=on_progress
        )
    except FATAL_ERRORS as exc:
        # Login wall / CAPTCHA / block on any tab: trip the breaker, stop
        # every tab, pause with the human-step notification.
        guard.record_failure(exc)
        await _cancel_lanes(tasks)
        return _apply_pause(
            result, exc, guard=guard, repo=repo, job_id=job_id, on_progress=on_progress
        )
    except BaseException:
        # Unexpected lane crash: stop the siblings, then let the runner's
        # top-level handler mark the job FAILED (same as sequential).
        await _cancel_lanes(tasks)
        raise

    if stopped_lanes and should_stop is not None and should_stop():
        # A lane observed the user's stop intent: clean stop — the runner
        # owns writing PAUSED/CANCELLED, the batcher adds nothing.
        return result

    if job_id is not None:
        saved = sum(1 for o in result.outcomes if o.status == "SAVED")
        failed = sum(1 for o in result.outcomes if o.status == "FAILED")
        repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            f"parallel summarization finished: saved {saved}, failed {failed}",
        )
    return result


async def _cancel_lanes(tasks: List[asyncio.Task]) -> None:
    """Cancel every unfinished lane and wait for their cleanup."""
    for task in tasks:
        if not task.done():
            task.cancel()
    pending = [task for task in tasks if not task.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def _default_provider(config: ProviderConfig) -> Any:
    from summarizer.providers.generic_chat import GenericChatProvider

    return GenericChatProvider(config)


# ---------------------------------------------------------------------------
# Runner entry point
# ---------------------------------------------------------------------------


def _load_failover_configs(repo: Any, primary_config: ProviderConfig) -> List[ProviderConfig]:
    """Load ordered failover ProviderConfigs when ``summarizer.failover_enabled`` is true."""
    if repo is None:
        return [primary_config]
    try:
        enabled_row = repo.get_setting("summarizer.failover_enabled")
        enabled = bool(json.loads(enabled_row.value)) if enabled_row is not None else False
    except Exception:
        enabled = False
    if not enabled:
        return [primary_config]
    try:
        order_row = repo.get_setting("summarizer.failover_order")
        order = json.loads(order_row.value) if order_row is not None else []
    except Exception:
        order = []
    if not isinstance(order, list) or not order:
        return [primary_config]

    from summarizer.presets import find_preset, parse_user_presets, preset_config

    providers_row = repo.get_setting("summarizer.providers")
    user_presets = parse_user_presets(providers_row.value if providers_row is not None else None)
    resolved: List[ProviderConfig] = []
    seen_ids: set[str] = set()
    for pid in order:
        if not isinstance(pid, str) or pid in seen_ids:
            continue
        preset = find_preset(pid, user_presets)
        if preset is None:
            continue
        seen_ids.add(pid)
        cfg = parse_provider_config(json.dumps(preset_config(preset, include_profile=True)))
        resolved.append(cfg)
    if not resolved:
        return [primary_config]
    return resolved


async def summarize_range(
    repo: Any,
    novel_id: int,
    job_id: Optional[int],
    start: int,
    end: int,
    *,
    prompt_template: str = DEFAULT_TEMPLATE,
    custom_directive: Optional[str] = None,
    config: Optional[ProviderConfig] = None,
    provider: Any = None,
    guard: Optional[AntiAbuseGuard] = None,
    context: Any = None,
    on_progress: Optional[ProgressCallback] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    response_timeout_ms: int = RESPONSE_TIMEOUT_MS,
    parallel_tabs: Optional[int] = None,
    force: bool = False,
    failover_providers: Optional[Sequence[ProviderConfig]] = None,
    chapter_indices: Optional[Sequence[int]] = None,
    language: Optional[str] = None,
    length_target: Optional[str] = None,
    provider_groups: Optional[Sequence[ProviderGroupSpec]] = None,
    provider_factory: Optional[Callable[[ProviderConfig], Any]] = None,
    guard_factory: Optional[Callable[[ProviderConfig], AntiAbuseGuard]] = None,
) -> BatchRunResult:
    """Collect eligible chapters for the range and run the state machine.

    Supports optional multi-provider failover: when ``failover_providers``
    (or ``summarizer.failover_enabled`` + ``summarizer.failover_order``) has
    multiple providers and the active provider pauses with quota exhaustion,
    the run seamlessly continues remaining chapters on the next provider
    (with its own isolated browser profile directory).

    ``provider_groups`` (concurrent multi-provider mode) takes
    precedence over both ``config`` and the failover chain: groups run
    side by side with fixed lanes each (see
    :func:`_summarize_parallel_multi`).
    """
    chapters = collect_summarizable_chapters(
        repo, novel_id, start, end, force=force, chapter_indices=chapter_indices
    )
    if parallel_tabs is None:
        parallel_tabs = 1

    if job_id is not None:
        # Round 1: name the browser in the job log so the cause of any
        # browser-side failure is visible without reproducing it.
        try:
            from browser_registry import resolve_browser

            repo.append_job_log(
                job_id,
                JobLogLevel.INFO,
                f"AI automation browser: {resolve_browser('ai_automation').label}",
            )
        except Exception:
            pass  # diagnostics only — never block a run on the log line

    if provider_groups:
        from dataclasses import replace as _dc_replace

        from routers.presets import resolve_provider_prompt

        effective_specs: List[ProviderGroupSpec] = []
        for spec in provider_groups:
            directive = spec.custom_directive
            if directive is None and custom_directive is None:
                directive = resolve_provider_prompt(
                    getattr(repo, "db_path", ""), spec.provider_id
                )
            effective_specs.append(_dc_replace(spec, custom_directive=directive))
        total_group_lanes = sum(int(s.lanes) for s in effective_specs)
        return await summarize_chapters(
            chapters,
            repo=repo,
            novel_id=novel_id,
            job_id=job_id,
            prompt_template=prompt_template,
            custom_directive=custom_directive,
            context=context,
            on_progress=on_progress,
            should_stop=should_stop,
            response_timeout_ms=response_timeout_ms,
            parallel_tabs=max(parallel_tabs, total_group_lanes),
            language=language,
            length_target=length_target,
            provider_groups=effective_specs,
            provider_factory=provider_factory,
            guard_factory=guard_factory,
        )

    if failover_providers is not None:
        chain = list(failover_providers)
    elif config is None and provider is None:
        primary = load_provider_config(repo)
        chain = _load_failover_configs(repo, primary)
    else:
        chain = [config or load_provider_config(repo)]

    if len(chain) <= 1:
        cfg = chain[0] if chain else config
        from routers.presets import resolve_provider_prompt
        effective_directive = custom_directive or resolve_provider_prompt(
            getattr(repo, "db_path", ""), resolve_provider_id(repo, cfg)
        )
        return await summarize_chapters(
            chapters,
            repo=repo,
            novel_id=novel_id,
            job_id=job_id,
            config=cfg,
            provider=provider,
            guard=guard,
            context=context,
            prompt_template=prompt_template,
            custom_directive=effective_directive,
            on_progress=on_progress,
            should_stop=should_stop,
            response_timeout_ms=response_timeout_ms,
            parallel_tabs=parallel_tabs,
            language=language,
            length_target=length_target,
        )

    combined = BatchRunResult(chapters_total=len(chapters), parallel_tabs=parallel_tabs)
    for idx, cfg in enumerate(chain):
        remaining = collect_summarizable_chapters(
            repo, novel_id, start, end, force=force, chapter_indices=chapter_indices
        )
        if not remaining:
            break
        if idx > 0 and job_id is not None:
            # Clear paused status set by the previous provider before trying fallback.
            repo.update_job_status(job_id, JobStatus.SUMMARIZING)
        from routers.presets import resolve_provider_prompt
        provider_directive = resolve_provider_prompt(
            getattr(repo, "db_path", ""), resolve_provider_id(repo, cfg)
        )
        effective_directive = (provider_directive if idx > 0 and provider_directive else None) or custom_directive or provider_directive
        run_res = await summarize_chapters(
            remaining,
            repo=repo,
            novel_id=novel_id,
            job_id=job_id,
            config=cfg,
            provider=None,
            guard=None,
            context=context,
            prompt_template=prompt_template,
            custom_directive=effective_directive,
            on_progress=on_progress,
            should_stop=should_stop,
            response_timeout_ms=response_timeout_ms,
            parallel_tabs=parallel_tabs,
            language=language,
            length_target=length_target,
        )
        combined.saved += run_res.saved
        combined.failed += run_res.failed
        combined.groups_total += run_res.groups_total
        combined.groups_processed += run_res.groups_processed
        combined.outcomes.extend(run_res.outcomes)

        has_next = idx + 1 < len(chain)
        if run_res.quota_paused and has_next:
            next_cfg = chain[idx + 1]
            msg = f"provider '{cfg.name}' hit quota — failing over to '{next_cfg.name}'"
            record_step(
                repo,
                job_id,
                "failover_provider",
                status="warn",
                detail=msg,
                provider_id=provider_id_for_config(next_cfg),
            )
            if job_id is not None:
                repo.append_job_log(job_id, JobLogLevel.WARN, msg)
            _emit(on_progress, event="provider_failover", from_provider=cfg.name, to_provider=next_cfg.name)
            continue
        combined.quota_paused = run_res.quota_paused
        combined.circuit_paused = run_res.circuit_paused
        combined.pause_reason = run_res.pause_reason
        combined.pause_code = run_res.pause_code
        break

    return combined
