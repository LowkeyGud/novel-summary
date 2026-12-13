"""Doctor v2 — diagnostics, mini end-to-end probe, and self-healing candidate finder.

When ``live_test=False`` (default for backwards-compatible callers), runs the
non-destructive readiness + selector probe + candidate discovery on failures.
When ``live_test=True`` (Doctor v2), also sends a mini prompt
(``"Reply with only the single word: OK"``), waits for completion, verifies
extraction, measures response time, and proposes replacement selectors via
:mod:`summarizer.candidate_finder` if any required selector failed.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from contracts.entities import DoctorStageResult, SelectorCandidate, SelectorCheckResult
from summarizer.browser import get_ai_profile_dir
from summarizer.candidate_finder import discover_selector_candidates
from summarizer.config import ProviderConfig, load_provider_config
from summarizer.health import GOTO_TIMEOUT_MS, REQUIRED_SELECTOR_KEYS, HealthStatus
from summarizer.observability import record_doctor_health
from summarizer.providers.generic_chat import GenericChatProvider
from summarizer.providers.readiness import (
    BLOCKED,
    CAPTCHA,
    LOGIN_REQUIRED,
    NOT_READY,
    READY,
)
from summarizer.providers.selector_checks import check_all_selectors

#: The page left open for a human step (sign-in / challenge). Module-level so
#: the NEXT doctor run (or an explicit release) can close it: at most one.
_HUMAN_STEP_PAGE: Optional[Any] = None

MINI_E2E_PROMPT = "Reply with only the single word: OK"
MINI_E2E_TIMEOUT_MS = 30_000


@dataclass
class DoctorReport:
    """Full doctor output (endpoint serializes to ``SummarizerDoctorReport``)."""

    url: str
    provider_name: str
    status: str  # HealthStatus.* values
    message: str = ""
    logged_in: Optional[bool] = None
    checks: List[SelectorCheckResult] = field(default_factory=list)
    screenshot_path: Optional[str] = None
    html_path: Optional[str] = None
    stages: List[DoctorStageResult] = field(default_factory=list)
    proposed_selectors: Dict[str, List[SelectorCandidate]] = field(default_factory=dict)
    response_ms: Optional[int] = None
    mini_reply: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "provider_name": self.provider_name,
            "status": self.status,
            "message": self.message,
            "logged_in": self.logged_in,
            "checks": [c.model_dump() for c in self.checks],
            "screenshot_path": self.screenshot_path,
            "html_path": self.html_path,
            "stages": [s.model_dump() for s in self.stages],
            "proposed_selectors": {
                k: [cand.model_dump() for cand in v]
                for k, v in self.proposed_selectors.items()
            },
            "response_ms": self.response_ms,
            "mini_reply": self.mini_reply,
        }


def _artifact_dir(artifacts_dir: Optional[Any], label: str) -> Any:
    """Resolve (and create) the artifacts directory for one doctor run."""
    if artifacts_dir is None:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        artifacts_dir = get_ai_profile_dir().parent / "artifacts" / f"{label}-{stamp}"
    return _ensure_path(artifacts_dir)


def _ensure_path(path: Any) -> Any:
    from pathlib import Path

    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


async def close_human_step_page() -> bool:
    """Close the tab the doctor left open for a human step (if any)."""
    global _HUMAN_STEP_PAGE
    page, _HUMAN_STEP_PAGE = _HUMAN_STEP_PAGE, None
    if page is None:
        return False
    try:
        await page.close()
    except Exception:
        pass
    return True


async def save_error_artifacts(page: Any, artifacts_dir: Any, label: str) -> Optional[tuple]:
    """Capture screenshot + HTML for an error report (best effort)."""
    try:
        base = _ensure_path(artifacts_dir)
        stamp = time.strftime("%H%M%S", time.gmtime())
        png_path: Optional[Any] = base / f"{label}-{stamp}.png"
        html_path: Optional[Any] = base / f"{label}-{stamp}.html"
        try:
            await page.screenshot(path=str(png_path), full_page=True)
        except Exception:
            png_path = None
        try:
            html_path.write_text(await page.content(), encoding="utf-8")
        except Exception:
            html_path = None
        if png_path is None and html_path is None:
            return None
        return (
            str(png_path) if png_path is not None else None,
            str(html_path) if html_path is not None else None,
        )
    except Exception:
        return None


def _finish(repo: Any, config: ProviderConfig, report: DoctorReport) -> DoctorReport:
    record_doctor_health(repo, config, status=report.status, message=report.message)
    return report


async def run_selector_doctor(
    config: Optional[ProviderConfig] = None,
    repo: Any = None,
    *,
    artifacts_dir: Optional[Any] = None,
    context_factory: Optional[Any] = None,
    capture_artifacts: bool = True,
    ready_timeout_ms: Optional[int] = None,
    preserve_human_step_page: bool = True,
    live_test: bool = False,
    mini_timeout_ms: int = MINI_E2E_TIMEOUT_MS,
) -> DoctorReport:
    """Open the chat site, diagnose stages, run optional mini E2E, and propose selectors."""
    config = config or load_provider_config(repo)
    provider = GenericChatProvider(config, ready_timeout_ms=ready_timeout_ms)
    page = None
    context = None
    preserve = False
    stages: List[DoctorStageResult] = []
    proposed: Dict[str, List[SelectorCandidate]] = {}
    artifact_base = _artifact_dir(artifacts_dir, "doctor")
    await close_human_step_page()

    try:
        t0 = time.monotonic()
        if context_factory is not None:
            context = await context_factory()
        else:
            from summarizer.browser import browser_manager

            profile_id = getattr(config, "profile_dir", None) or getattr(config, "id", None)
            session = await browser_manager.get_session(profile_id=profile_id)
            context = session.context
        page = await context.new_page()
        stages.append(
            DoctorStageResult(
                name="browser",
                status="pass",
                detail="Opened browser tab in dedicated automation profile",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        )

        t_nav = time.monotonic()
        try:
            await page.goto(config.url, timeout=GOTO_TIMEOUT_MS, wait_until="domcontentloaded")
            stages.append(
                DoctorStageResult(
                    name="navigate",
                    status="pass",
                    detail=f"Loaded {config.url}",
                    duration_ms=int((time.monotonic() - t_nav) * 1000),
                )
            )
        except Exception as exc:
            stages.append(
                DoctorStageResult(
                    name="navigate",
                    status="fail",
                    detail=f"Failed to load {config.url}: {exc}",
                    suggested_fix="Verify the Provider URL and your internet connection in a normal browser.",
                    duration_ms=int((time.monotonic() - t_nav) * 1000),
                )
            )
            report = DoctorReport(
                url=config.url,
                provider_name=config.name,
                status=HealthStatus.UNREACHABLE,
                message=f"page did not load within {GOTO_TIMEOUT_MS // 1000}s: {exc}",
                stages=stages,
            )
            await _capture(report, page, artifact_base, capture_artifacts)
            return _finish(repo, config, report)

        t_ready = time.monotonic()
        readiness = await provider.page_state(page)
        checks = await check_all_selectors(provider, page)

        if readiness.state in (LOGIN_REQUIRED, CAPTCHA, BLOCKED):
            preserve = True
            msg = _human_step_message(readiness.state, readiness)
            stages.append(
                DoctorStageResult(
                    name="readiness",
                    status="fail",
                    detail=msg,
                    suggested_fix="Complete the sign-in or challenge inside the open browser window, then re-run the doctor.",
                    duration_ms=int((time.monotonic() - t_ready) * 1000),
                )
            )
            report = DoctorReport(
                url=config.url,
                provider_name=config.name,
                status=HealthStatus.LOGIN_REQUIRED,
                message=msg,
                logged_in=False,
                checks=checks,
                stages=stages,
            )
            await _capture(report, page, artifact_base, capture_artifacts)
            return _finish(repo, config, report)

        if readiness.state == NOT_READY:
            seconds = max(1, readiness.elapsed_ms // 1000)
            detail_bits = []
            if readiness.ready_state:
                detail_bits.append(f"readyState {readiness.ready_state}")
            if readiness.detail.get("skeleton"):
                detail_bits.append("a loader/skeleton element is still present")
            if readiness.detail.get("reloaded"):
                detail_bits.append("reloaded once")
            suffix = f" ({'; '.join(detail_bits)})" if detail_bits else ""
            proposed = await discover_selector_candidates(page)
            stages.append(
                DoctorStageResult(
                    name="readiness",
                    status="fail",
                    detail=f"No editable composer matched after {seconds}s{suffix}.",
                    suggested_fix=(
                        "Accept the proposed 'input' selector below or inspect the saved HTML/screenshot."
                        if proposed.get("input")
                        else "Check the screenshot to confirm the page finished rendering, then update 'input' selector."
                    ),
                    duration_ms=int((time.monotonic() - t_ready) * 1000),
                )
            )
            report = DoctorReport(
                url=config.url,
                provider_name=config.name,
                status=HealthStatus.SELECTORS_STALE,
                message=(
                    f"the page never became interactive: no composer matched after "
                    f"{seconds}s{suffix}. Either the site is still "
                    "loading / unreachable from this profile, or the 'input' "
                    "selector no longer matches. This is not a sign-in "
                    "problem. Compare the saved screenshot with a normal "
                    "browser, then update the selectors in Settings if the "
                    "page rendered fine there."
                ),
                logged_in=None,
                checks=checks,
                stages=stages,
                proposed_selectors=proposed,
            )
            await _capture(report, page, artifact_base, capture_artifacts)
            return _finish(repo, config, report)

        stages.append(
            DoctorStageResult(
                name="readiness",
                status="pass",
                detail="Chat composer mounted and editable",
                duration_ms=int((time.monotonic() - t_ready) * 1000),
            )
        )

        signed_out = await provider.looks_signed_out(page)
        failed = [c.key for c in checks if c.key in REQUIRED_SELECTOR_KEYS and not c.ok]
        optional_missing = [
            c.key for c in checks if c.key not in REQUIRED_SELECTOR_KEYS and not c.ok
        ]

        if failed or optional_missing:
            proposed = await discover_selector_candidates(page)

        if failed and failed != ["response_container"]:
            stages.append(
                DoctorStageResult(
                    name="selectors",
                    status="fail",
                    detail=f"Missing required selector(s): {', '.join(failed)}",
                    suggested_fix="Click 'Accept proposed selectors' below or update Selectors JSON.",
                )
            )
        else:
            stages.append(
                DoctorStageResult(
                    name="selectors",
                    status="warn" if failed == ["response_container"] or optional_missing else "pass",
                    detail=(
                        "Input matched; response_container will be checked on a live reply"
                        if failed == ["response_container"]
                        else "Required selectors matched"
                    ),
                    suggested_fix=(
                        f"Optional selectors unmatched: {', '.join(optional_missing)}"
                        if optional_missing
                        else None
                    ),
                )
            )

        response_ms: Optional[int] = None
        mini_reply: Optional[str] = None
        if live_test and "input" not in failed:
            t_e2e = time.monotonic()
            try:
                await provider.send_message(page, MINI_E2E_PROMPT)
                reply = await provider.wait_for_response(page, timeout_ms=mini_timeout_ms)
                response_ms = int((time.monotonic() - t_e2e) * 1000)
                mini_reply = (reply or "").strip()[:300]
                checks = await check_all_selectors(provider, page)
                failed = [c.key for c in checks if c.key in REQUIRED_SELECTOR_KEYS and not c.ok]
                stages.append(
                    DoctorStageResult(
                        name="mini_e2e",
                        status="pass" if mini_reply else "fail",
                        detail=(
                            f"Received reply in {response_ms} ms ({mini_reply!r})"
                            if mini_reply
                            else "Reply was empty"
                        ),
                        suggested_fix=None if mini_reply else "Inspect response_container selector.",
                        duration_ms=response_ms,
                    )
                )
            except Exception as exc:
                response_ms = int((time.monotonic() - t_e2e) * 1000)
                # Discover candidates AFTER sending so newly-created broken reply nodes are visible!
                proposed = await discover_selector_candidates(page)
                checks = await check_all_selectors(provider, page)
                failed = [c.key for c in checks if c.key in REQUIRED_SELECTOR_KEYS and not c.ok]
                stages.append(
                    DoctorStageResult(
                        name="mini_e2e",
                        status="fail",
                        detail=f"Mini end-to-end test failed: {exc}",
                        suggested_fix=(
                            "Review proposed selectors below (especially response_container / send_button) and retry."
                        ),
                        duration_ms=response_ms,
                    )
                )
                status = HealthStatus.SELECTORS_STALE if "response_container" in failed or "input" in failed else HealthStatus.ERROR
                report = DoctorReport(
                    url=config.url,
                    provider_name=config.name,
                    status=status,
                    message=f"mini end-to-end test failed: {exc}",
                    logged_in=not signed_out,
                    checks=checks,
                    stages=stages,
                    proposed_selectors=proposed,
                    response_ms=response_ms,
                )
                await _capture(report, page, artifact_base, capture_artifacts)
                return _finish(repo, config, report)
        elif not live_test:
            stages.append(
                DoctorStageResult(
                    name="mini_e2e",
                    status="skipped",
                    detail="Live end-to-end probe skipped (non-destructive mode)",
                )
            )

        if failed:
            if failed == ["response_container"] and not live_test:
                status = HealthStatus.READY
                message = (
                    "input matched and the page is interactive; "
                    "response_container could not be verified because the page "
                    "shows no assistant reply yet (empty chat — the doctor never "
                    "sends a message). It is verified during the run after the "
                    "first reply arrives; if the run then reports selectors_stale, "
                    "update the selectors in Settings."
                )
            else:
                status = HealthStatus.SELECTORS_STALE
                message = (
                    f"{len(failed)} required selector key(s) match nothing: "
                    f"{', '.join(failed)}. Inspect the saved screenshot/HTML and "
                    "update the selectors in Settings."
                )
        else:
            message = "all required selector keys matched"
            if live_test and mini_reply:
                message += f" and mini end-to-end test passed in {response_ms} ms"
            status = HealthStatus.READY
        if optional_missing:
            message += (
                f" (optional keys with no match: {', '.join(optional_missing)} — "
                "normal when idle, but verify after a redesign)"
            )
        if signed_out:
            message += (
                " Guest mode: the site is not signed in — anonymous chat is being "
                "used, which is fine while it works. If replies start failing or "
                "hitting usage walls, sign in inside the browser window, then "
                "re-run the doctor."
            )
        report = DoctorReport(
            url=config.url,
            provider_name=config.name,
            status=status,
            message=message,
            logged_in=not signed_out,
            checks=checks,
            stages=stages,
            proposed_selectors=proposed,
            response_ms=response_ms,
            mini_reply=mini_reply,
        )
        await _capture(report, page, artifact_base, capture_artifacts)
        return _finish(repo, config, report)
    except Exception as exc:
        report = DoctorReport(
            url=config.url,
            provider_name=config.name,
            status=HealthStatus.ERROR,
            message=f"doctor run failed: {exc}",
            stages=stages,
        )
        return _finish(repo, config, report)
    finally:
        if page is not None:
            if preserve and preserve_human_step_page:
                global _HUMAN_STEP_PAGE
                _HUMAN_STEP_PAGE = page
            else:
                try:
                    await page.close()
                except Exception:
                    pass


def _human_step_message(state: str, readiness: Any) -> str:
    """Human-step verdict text (sign-in / challenge / block)."""
    if state == CAPTCHA:
        return (
            "site reachable but showing a verification challenge — solve it "
            "inside the doctor's browser window, then re-run the doctor"
        )
    if state == BLOCKED:
        return (
            "site reachable but blocking automation — clear the block inside "
            "the doctor's browser window, then re-run the doctor"
        )
    marker = (getattr(readiness, "detail", {}) or {}).get("marker")
    suffix = f" (matched: {marker!r})" if marker else ""
    return (
        "site reachable but logged out"
        f"{suffix} — sign in in the browser window this run left open, "
        "then re-run the doctor"
    )


async def _capture(report: DoctorReport, page: Any, artifact_base: Any, enabled: bool) -> None:
    if not enabled:
        return
    captured = await save_error_artifacts(page, artifact_base, "doctor")
    if captured:
        report.screenshot_path, report.html_path = captured


def run_selector_doctor_sync(
    config: Optional[ProviderConfig] = None,
    repo: Any = None,
    *,
    ready_timeout_ms: Optional[int] = None,
    live_test: bool = False,
) -> dict:
    """Blocking wrapper for API routes (worker thread → fresh event loop)."""
    return asyncio.run(
        run_selector_doctor(
            config=config,
            repo=repo,
            ready_timeout_ms=ready_timeout_ms,
            live_test=live_test,
        )
    ).to_dict()
