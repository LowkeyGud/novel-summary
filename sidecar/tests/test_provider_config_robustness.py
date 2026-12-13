"""Regression tests for provider-config loading robustness.

The Settings UI persists ``timing.daily_quota: 0`` ("quota removed =
unlimited"); a ``ge=1`` bound on the model made every UI-saved provider row
unparsable — failing every job at SUMMARIZING and 500-ing
``GET /api/summarizer/limits`` ("Failed to fetch" in the panel). These tests
pin both halves of the fix:

1. ``daily_quota=0`` parses fine;
2. ANY invalid row degrades to the defaults instead of raising (a broken
   settings row can never block a run, per the module contract).
"""

from __future__ import annotations

import json

import pytest

from summarizer.config import parse_provider_config


@pytest.fixture()
def provider_row() -> dict:
    """A complete, valid provider row (the frozen defaults)."""
    return json.loads(
        json.dumps(json.loads(open("contracts/summarizer-config.json", encoding="utf-8").read()))
    )


def test_daily_quota_zero_is_accepted_as_unlimited(provider_row):
    """Exactly what SettingsView.persist writes: daily_quota 0 = unlimited."""
    provider_row["timing"]["daily_quota"] = 0
    config = parse_provider_config(json.dumps(provider_row))
    assert config.timing.daily_quota == 0
    # The guard's quota gate is a no-op regardless — the value is inert.


def test_daily_quota_negative_still_degrades_to_defaults(provider_row):
    provider_row["timing"]["daily_quota"] = -5
    config = parse_provider_config(json.dumps(provider_row))
    assert config.timing.daily_quota >= 0  # defaults, not a crash


def test_invalid_value_type_degrades_to_defaults(provider_row):
    provider_row["timing"]["min_interval_seconds"] = "many"
    config = parse_provider_config(json.dumps(provider_row))
    assert config.timing.min_interval_seconds == 20  # the default


def test_unknown_selector_key_still_rejected(provider_row):
    """Unknown selector keys remain a validation error at the PUT boundary —
    here they are simply dropped by the deep-merge into the known model."""
    provider_row["selectors"]["not_a_key"] = "x"
    config = parse_provider_config(json.dumps(provider_row))
    assert not hasattr(config.selectors, "not_a_key")


def test_corrupt_json_degrades_to_defaults():
    config = parse_provider_config("{not json at all")
    assert config.timing.daily_quota == 40  # frozen default


def test_frozen_default_row_still_loads(provider_row):
    config = parse_provider_config(json.dumps(provider_row))
    assert config.timing.daily_quota == 40
    assert config.timing.min_interval_seconds == 20


def test_limits_endpoint_works_with_ui_saved_row(repo, client):
    """The 'AI usage & rate limits' panel must not 500 when the user's row
    carries daily_quota=0 (the panel showed 'Failed to fetch')."""
    row = json.loads(open("contracts/summarizer-config.json", encoding="utf-8").read())
    row["timing"]["daily_quota"] = 0
    repo.set_setting("summarizer.provider", json.dumps(row))

    response = client.get("/api/summarizer/limits", headers={"Authorization": "Bearer test-token"})
    assert response.status_code == 200
    body = response.json()
    assert body["daily_quota"] == 0
    assert body["guard_active"] is True
