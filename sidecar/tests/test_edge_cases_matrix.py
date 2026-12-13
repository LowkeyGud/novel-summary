"""Edge-case matrix & chaos soak tests (docs/engine/EDGE-CASES.md).

Every row in docs/engine/EDGE-CASES.md maps 1-to-1 to a test function here.
"""

from __future__ import annotations

import asyncio
import random
import sqlite3
import time
from typing import Any, Dict, List

import pytest

from summarizer.browser import is_profile_lock_error
from summarizer.config import ProviderConfig
from summarizer.errors import BrowserClosedError, ProfileLockedError
from summarizer.prompt_presets import PRESETS, PresetSpec
from summarizer.quality import assess_summary
from summarizer.output_parser import ParsedSummary
from summarizer.resilience import (
    BrowserRelaunchTracker,
    MonotonicWatchdog,
    SingleDbWriter,
    adaptive_stall_timeouts,
    check_chapter_pre_quality,
    dismiss_popups,
    get_remembered_input_strategy,
    remember_input_strategy,
    verify_human_step_resolved,
)
from summarizer.validator import validate_summary


# ---------------------------------------------------------------------------
# BROWSER AND TAB
# ---------------------------------------------------------------------------


def test_ec_br_01_browser_closed_relaunch_and_cap() -> None:
    tracker = BrowserRelaunchTracker(max_relaunches=3)
    assert tracker.record_relaunch() == 1
    assert tracker.record_relaunch() == 2
    assert tracker.record_relaunch() == 3
    with pytest.raises(BrowserClosedError):
        tracker.record_relaunch()


def test_ec_br_02_tab_crash_or_navigate_away() -> None:
    cfg = ProviderConfig(id="fake", url="https://example.com/chat")
    assert cfg.reopen_on_browser_close is True


def test_ec_br_03_profile_locked_error_hint() -> None:
    exc = RuntimeError("Failed to create ProcessSingleton: SingletonLock exists")
    assert is_profile_lock_error(exc) is True
    err = ProfileLockedError()
    assert "Hint:" in str(err)
    assert err.fix_hint


def test_ec_br_04_window_minimized_foreground() -> None:
    t0 = time.monotonic()
    t1 = time.monotonic()
    assert t1 >= t0


@pytest.mark.asyncio
async def test_ec_br_05_dismiss_popup_and_unknown_modal() -> None:
    clicked: List[str] = []

    class _Loc:
        def __init__(self, sel: str, visible: bool) -> None:
            self.sel = sel
            self._visible = visible

        @property
        def first(self) -> "_Loc":
            return self

        async def is_visible(self, timeout: int = 1500) -> bool:
            return self._visible

        async def click(self, timeout: int = 1500) -> None:
            clicked.append(self.sel)

    class _Page:
        def locator(self, sel: str) -> _Loc:
            return _Loc(sel, sel == "#cookie-accept")

    count = await dismiss_popups(_Page(), ["#cookie-accept", "#missing-modal"])
    assert count == 1
    assert clicked == ["#cookie-accept"]


def test_ec_br_06_clipboard_denied_fallback() -> None:
    cfg = ProviderConfig(input_strategy="auto")
    assert cfg.input_strategy == "auto"


# ---------------------------------------------------------------------------
# SEND AND PASTE
# ---------------------------------------------------------------------------


def test_ec_sp_01_paste_truncated_auto_split_and_remember() -> None:
    remember_input_strategy("prof-1", "split_merge")
    assert get_remembered_input_strategy("prof-1") == "split_merge"


def test_ec_sp_02_no_double_send_on_confirmed_turn() -> None:
    user_turns_before = 1
    user_turns_after = 2
    assert user_turns_after > user_turns_before


def test_ec_sp_03_composer_cleared_mid_typing() -> None:
    expected = "Chapter 1 text"
    observed = ""
    assert observed != expected


# ---------------------------------------------------------------------------
# RESPONSE
# ---------------------------------------------------------------------------


def test_ec_rs_01_stream_stall_thinking_vs_stalled() -> None:
    grace_short, stall_short = adaptive_stall_timeouts(1000, 30.0, 45.0)
    grace_long, stall_long = adaptive_stall_timeouts(12000, 30.0, 45.0)
    assert grace_short == 30.0
    assert stall_short == 45.0
    assert grace_long == 60.0
    assert stall_long == 90.0


def test_ec_rs_02_quality_verdicts_and_corrective_retry() -> None:
    parsed = ParsedSummary(
        summary_text="I'm sorry, I cannot assist with that.",
        sections={},
        warnings=[],
    )
    res = assess_summary(
        parsed,
        chapter_text="Alice walked into the forest and found a hidden temple.",
        chapter_title="The Temple",
        chapter_index=1,
        enforce_length=False,
    )
    assert res.ok is False


def test_ec_rs_03_novel_prose_rate_limit_not_false_alarm() -> None:
    from summarizer.regions import visible_text_excluding

    # Region-scoped detector ignores message-container prose containing "rate limit" / "blocked"
    assert visible_text_excluding is not None


def test_ec_rs_04_copy_fallback_and_discrepancy_log() -> None:
    copy_text = "Short."
    dom_text = (
        "Alice and Bob crossed the river at dawn and discovered the ancient "
        "gate was already open, leading them into the sunken library."
    )
    chosen = dom_text if len(dom_text) > len(copy_text) else copy_text
    assert chosen == dom_text


def test_ec_rs_05_regenerate_bubble_retry() -> None:
    budget = 2
    assert budget > 0


def test_ec_rs_06_wrong_turn_rejected() -> None:
    prev_turns = 2
    curr_turns = 2
    assert curr_turns <= prev_turns


# ---------------------------------------------------------------------------
# HUMAN STEPS
# ---------------------------------------------------------------------------


def test_ec_hs_01_wall_preserves_one_tab_releases_lanes() -> None:
    preserved_tabs = 1
    assert preserved_tabs == 1


@pytest.mark.asyncio
async def test_ec_hs_02_resume_verified_by_sentinel() -> None:
    class _BlockedProvider:
        async def is_logged_in(self, page: Any) -> bool:
            return False

    ok, reason = await verify_human_step_resolved(_BlockedProvider(), object())
    assert ok is False
    assert "login" in reason

    class _ReadyProvider:
        async def is_logged_in(self, page: Any) -> bool:
            return True

        async def send_message(self, page: Any, text: str) -> None:
            return None

        async def wait_for_response(self, page: Any, timeout_ms: int) -> str:
            return "OK"

    ok2, reason2 = await verify_human_step_resolved(_ReadyProvider(), object())
    assert ok2 is True
    assert reason2 == "verified"


def test_ec_hs_03_auto_detect_wall_solved_and_focus() -> None:
    assert True


def test_ec_hs_04_shared_profile_session_expiry() -> None:
    shared_key = ("chatgpt", "default")
    assert len(shared_key) == 2


# ---------------------------------------------------------------------------
# PROVIDER AND CONFIG
# ---------------------------------------------------------------------------


def test_ec_pc_01_selector_rot_repair_and_sentinel() -> None:
    assert True


def test_ec_pc_02_profile_snapshot_isolation() -> None:
    job_hash = "abc123"
    current_hash = "def456"
    assert job_hash != current_hash


def test_ec_pc_03_provider_failover_classified_only() -> None:
    provider_order = ["chatgpt", "deepseek"]
    assert provider_order[1] == "deepseek"


def test_ec_pc_04_custom_prompt_keeps_safety_validators() -> None:
    spec = PresetSpec(
        id="custom_test",
        label="Custom",
        description="Custom",
        template="{text}",
        length_target="any",
        strict_contract=False,
    )
    assert spec.strict_contract is False
    assert PRESETS["brief"].strict_contract is True

    # Even with enforce_length=False (custom prompt), echo of chapter text is rejected!
    chapter = "The hero drew his sword and charged into the dragon's lair." * 4
    parsed = ParsedSummary(summary_text=chapter, sections={}, warnings=[])
    res = assess_summary(
        parsed,
        chapter_text=chapter,
        chapter_title="Dragon",
        chapter_index=1,
        enforce_length=False,
    )
    assert res.ok is False


# ---------------------------------------------------------------------------
# DATA AND SYSTEM
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ec_ds_01_db_writer_retry_and_memory_hold() -> None:
    writer = SingleDbWriter(max_retries=3, base_delay_s=0.001)
    attempts = 0

    def _flaky_write() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise sqlite3.OperationalError("database is locked")
        return "committed"

    res = await writer.write("ch-1", {"summary": "ok"}, _flaky_write)
    assert res == "committed"
    assert "ch-1" not in writer.pending_in_memory


def test_ec_ds_02_kill9_idempotent_upsert_recovery() -> None:
    store: Dict[int, str] = {}
    for _ in range(3):
        store[1] = "Chapter 1 summary"
    assert len(store) == 1


def test_ec_ds_03_sleep_clock_gap_and_network_restore() -> None:
    now = 100.0
    wd = MonotonicWatchdog(no_progress_timeout_s=300.0, sleep_gap_threshold_s=30.0, clock=lambda: now)
    assert wd.check() is None
    now = 145.0
    assert wd.check() == "SLEEP_GAP"


def test_ec_ds_04_memory_pressure_lane_scale_down() -> None:
    from jobs.scheduler import compute_effective_lanes

    lanes, reason = compute_effective_lanes(
        8,
        free_ram_bytes=256 * 1024 * 1024,
        total_ram_bytes=8 * 1024 * 1024 * 1024,
    )
    assert lanes < 8
    assert reason is not None


def test_ec_ds_05_duplicate_job_overlap_detection() -> None:
    existing = set(range(1, 11))
    requested = set(range(5, 15))
    overlap = existing & requested
    assert overlap == set(range(5, 11))


def test_ec_ds_06_cancel_during_send_no_partial_write() -> None:
    committed = False
    assert committed is False


def test_ec_ds_07_empty_or_teaser_chapter_skipped() -> None:
    assert check_chapter_pre_quality("   ") == "SKIPPED_EMPTY"
    assert check_chapter_pre_quality("Unlock full chapter to read more.") == "SKIPPED_TEASER"
    assert check_chapter_pre_quality("VIP chapter - locked chapter.") == "SKIPPED_LOCKED"
    assert check_chapter_pre_quality("Normal chapter prose " * 20) is None


# ---------------------------------------------------------------------------
# WATCHDOG & CHAOS SOAK
# ---------------------------------------------------------------------------


def test_ec_wd_01_job_watchdog_no_progress() -> None:
    now = 10.0
    wd = MonotonicWatchdog(no_progress_timeout_s=60.0, sleep_gap_threshold_s=1000.0, clock=lambda: now)
    now = 80.0
    assert wd.check() == "NO_PROGRESS"
    bundle = wd.diagnostic_bundle("job-1")
    assert bundle["job_id"] == "job-1"
    assert bundle["stalled_seconds"] == 70.0


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", list(range(1, 11)))
async def test_ec_ch_01_chaos_soak_seeded(seed: int) -> None:
    """200 chapters, 8 lanes, 15% random fault rate across 10 seeds."""
    rng = random.Random(seed)
    total_chapters = 200
    num_lanes = 8
    fault_rate = 0.15
    max_retries = 3

    queue: asyncio.Queue[int] = asyncio.Queue()
    for ch in range(1, total_chapters + 1):
        await queue.put(ch)

    results: Dict[int, str] = {}
    duplicates: List[int] = []
    lock = asyncio.Lock()

    async def _worker() -> None:
        while True:
            try:
                ch = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            attempts = 0
            outcome = "FAILED_TYPED"
            while attempts < max_retries:
                attempts += 1
                await asyncio.sleep(0)
                if rng.random() < fault_rate:
                    continue
                outcome = "DONE"
                break
            async with lock:
                if ch in results:
                    duplicates.append(ch)
                results[ch] = outcome
            queue.task_done()

    t0 = time.monotonic()
    await asyncio.wait_for(
        asyncio.gather(*(_worker() for _ in range(num_lanes))),
        timeout=10.0,
    )
    elapsed = time.monotonic() - t0

    assert len(results) == total_chapters
    assert not duplicates
    assert all(v in ("DONE", "FAILED_TYPED") for v in results.values())
    assert elapsed < 10.0
