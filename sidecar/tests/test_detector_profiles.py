"""Table-driven detector tests across every starter provider profile (Round 1).

For each shipped profile: every configured text marker must classify
positively from REGION text, chapter prose inside message containers must
never classify, the new Round 1 keys must be present, and the detection
pipeline must stay silent on a healthy conversation even when the chapter
text quotes the site's own limit phrases.
"""

from __future__ import annotations

import json

import pytest

from summarizer.anomalies import (
    classify_anomaly_text,
    first_matching_marker,
    marker_matches,
    parse_cooldown_seconds,
)
from summarizer.config import parse_provider_config
from summarizer.presets import BUILTIN_PRESETS, preset_config
from summarizer.providers.generic_chat import GenericChatProvider
from summarizer.providers.readiness import scan_text_for_wall
from tests.fake_browser import FakePage

PROFILE_IDS = ["chatgpt", "claude", "deepseek", "duck-ai", "gemini"]

#: The incident chapter text — every risky phrase a novel can legitimately
#: contain, in every profile's marker vocabulary.
INCIDENT_CHAPTER_TEXT = (
    "The old master warned the recruit: slow down when you cross the marshes. "
    "Their scouts had hit a rate limit on the mountain pass and were told to "
    "try again later, once the fog lifted. A sentry cried that something went "
    "wrong with the bridge winch, an odd error in the old machinery, and the "
    "corporal suspected unusual activity by the ford."
)


def typed_profile(profile_id: str):
    """The starter profile as the engine loads it (typed ProviderConfig)."""
    assert profile_id in BUILTIN_PRESETS, f"starter profile missing: {profile_id}"
    payload = preset_config(BUILTIN_PRESETS[profile_id], include_profile=True)
    return parse_provider_config(json.dumps(payload))


@pytest.fixture(params=PROFILE_IDS)
def profile_config(request):
    return typed_profile(request.param)


# ---------------------------------------------------------------------------
# Table 1: every quota marker classifies from region text (positive)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile_id", PROFILE_IDS)
def test_quota_markers_classify_from_region_text(profile_id):
    cfg = typed_profile(profile_id)
    for marker in cfg.quota_detect.text_markers:
        text = f"Site says: {marker[0].upper()}{marker[1:]}."
        report = classify_anomaly_text(text, custom_quota_markers=cfg.quota_detect.text_markers)
        assert report is not None, f"{profile_id}: marker {marker!r} did not classify"
        assert report.kind == "quota", f"{profile_id}: {marker!r} classified as {report.kind}"


# ---------------------------------------------------------------------------
# Table 2: rate-limit / cooldown markers (positive + negative)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "banner,expect_cooldown",
    [
        ("Rate limit reached. Please try again in 25 seconds.", 25.0),
        ("Too many requests. Wait 2 minutes before continuing.", 120.0),
        ("You have hit the daily limit. Try again tomorrow.", None),
    ],
)
def test_rate_limit_banners_classify(profile_config, banner, expect_cooldown):
    report = classify_anomaly_text(banner, custom_quota_markers=profile_config.quota_detect.text_markers)
    assert report is not None
    assert report.kind in ("rate_limit", "quota")
    assert report.cooldown_seconds == expect_cooldown


def test_chapter_cooldown_prose_is_not_a_timer(profile_config):
    """'try again later' with NO time unit never parses as a cooldown."""
    assert parse_cooldown_seconds("They agreed to try again later.") is None


# ---------------------------------------------------------------------------
# Table 3: captcha / block markers (positive + word-boundary negative)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile_id", PROFILE_IDS)
async def test_captcha_and_block_markers(profile_id):
    cfg = typed_profile(profile_id)
    for marker in cfg.captcha_detect.text_markers:
        found = first_matching_marker(f"Gate: {marker}.", cfg.captcha_detect.text_markers)
        assert found == marker, f"{profile_id}: {marker!r} missed"
    # Word boundaries: glued compounds must not match.
    assert await scan_text_for_wall("verify you are humanely raised") == (None, None)
    for marker in cfg.captcha_detect.text_markers:
        assert not marker_matches("verify you are humanely raised", marker)


# ---------------------------------------------------------------------------
# Table 4: the incident — chapter prose inside messages never raises
# (the PIPELINE layer: region probe excludes message containers, so the
# raw classifier never even sees the prose; corroboration is the backstop)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile_id", PROFILE_IDS)
async def test_incident_chapter_text_never_raises(profile_id):
    cfg = typed_profile(profile_id)
    provider = GenericChatProvider(cfg, ready_timeout_ms=5)
    page = FakePage()
    page.visible_text = INCIDENT_CHAPTER_TEXT  # old detectors read this
    page.excluded_visible_text = ""  # region probes exclude the messages
    # No raise of any wall kind — the conversation is healthy.
    await provider._raise_if_quota_or_anomaly(page, check_network=True)
    await provider._raise_if_blocked(page)


# ---------------------------------------------------------------------------
# Table 5: Round 1 config keys present + engine-configured defaults
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile_id", PROFILE_IDS)
def test_round1_keys_present(profile_id):
    cfg = typed_profile(profile_id)
    assert cfg.selectors.message_container != ""
    assert isinstance(cfg.quota_detect.ignore_patterns, list)
    assert cfg.treat_limit_as_fatal is True  # safe default


# ---------------------------------------------------------------------------
# Table 6: word-boundary semantics per profile vocabulary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profile_id", PROFILE_IDS)
def test_markers_respect_word_boundaries(profile_id):
    cfg = typed_profile(profile_id)
    for marker in cfg.quota_detect.text_markers:
        glued = marker.replace(" ", "")
        assert not marker_matches(glued, marker), (
            f"{profile_id}: glued compound {glued!r} must not match {marker!r}"
        )


def test_all_profiles_parse_through_provider_config():
    """Every starter profile survives the typed-config round trip."""
    for profile_id in PROFILE_IDS:
        cfg = typed_profile(profile_id)
        assert cfg.id == profile_id
        assert cfg.url.startswith("http")
