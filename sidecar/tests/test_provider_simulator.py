"""Provider simulator regression suite for all starter profiles."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from summarizer.anomalies import classify_anomaly_text, parse_cooldown_seconds

PROFILES_DIR = Path(__file__).resolve().parent.parent / "summarizer" / "profiles"
STARTER_PROFILES = ["chatgpt.json", "claude.json", "deepseek.json", "duck-ai.json", "gemini.json"]


@pytest.mark.parametrize("filename", STARTER_PROFILES)
def test_starter_profile_schema_and_anomaly_simulation(filename: str):
    data = json.loads((PROFILES_DIR / filename).read_text(encoding="utf-8"))
    selectors = data.get("selectors", {})
    assert selectors.get("composer") or selectors.get("input")
    assert selectors.get("response_container")

    ignore_patterns = data.get("quota_detect", {}).get("ignore_patterns", [])
    # Normal narrative text must not trigger an anomaly
    hit = classify_anomaly_text(
        "The hero walked through the quiet forest at dusk.",
        ignore_patterns=ignore_patterns,
    )
    assert hit is None

    # Real cooldown banner must trigger rate_limit with parsed seconds
    hit_rl = classify_anomaly_text(
        "You have reached your limit. Please try again in 15 minutes.",
        ignore_patterns=ignore_patterns,
        quota_banner_visible=True,
    )
    assert hit_rl is not None
    assert hit_rl.kind == "rate_limit"
    assert hit_rl.cooldown_seconds == 900.0


def test_cooldown_parsing_variants():
    assert parse_cooldown_seconds("Please try again in 15 minutes.") == 900.0
    assert parse_cooldown_seconds("Wait 2 hours before retrying.") == 7200.0
    assert parse_cooldown_seconds("Retry in 45 seconds.") == 45.0
