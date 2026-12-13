"""Typed error taxonomy: table-driven coverage of every user-facing code."""

from __future__ import annotations

import pytest

from contracts.entities import JobLogLevel
from jobs import error_taxonomy
from jobs.error_taxonomy import (
    ERROR_TAXONOMY,
    catalog,
    code_from_message,
    describe,
    is_human_input,
    is_time_bound,
)
from summarizer.errors import CHAPTER_ERROR_CODES, ErrorCode


#: Codes the phase assignment names explicitly (extended, never renamed).
REQUIRED_CODES = (
    "browser_unavailable",
    "login_required",
    "selectors_stale",
    "quota_exceeded",
    "circuit_open",
)


def test_every_guard_error_code_has_a_taxonomy_row():
    missing = [code.value for code in ErrorCode if code.value not in ERROR_TAXONOMY]
    assert missing == [], f"error codes without a user-facing row: {missing}"


def test_every_frozen_chapter_code_has_a_taxonomy_row():
    missing = [code for code in CHAPTER_ERROR_CODES if code not in ERROR_TAXONOMY]
    assert missing == [], f"chapter codes without a user-facing row: {missing}"


def test_required_codes_present():
    assert [code for code in REQUIRED_CODES if code not in ERROR_TAXONOMY] == []


@pytest.mark.parametrize("code", sorted(ERROR_TAXONOMY))
def test_every_row_is_complete_and_actionable(code):
    spec = ERROR_TAXONOMY[code]
    assert spec.code == code
    assert spec.title.strip()
    assert len(spec.message.strip()) > 20  # a real sentence, not a label
    assert len(spec.suggested_fix.strip()) > 20  # exactly ONE suggested fix
    assert isinstance(spec.human_action_required, bool)
    assert spec.level in (JobLogLevel.INFO, JobLogLevel.WARN, JobLogLevel.ERROR)


def test_catalog_serializes_every_row():
    rows = catalog()
    assert len(rows) == len(ERROR_TAXONOMY)
    assert {row.code for row in rows} == set(ERROR_TAXONOMY)
    assert all(row.message and row.suggested_fix for row in rows)


def test_catalog_endpoint(auth_client):
    res = auth_client.get("/api/errors/catalog")
    assert res.status_code == 200
    rows = res.json()["errors"]
    assert {row["code"] for row in rows} == set(ERROR_TAXONOMY)
    login = next(row for row in rows if row["code"] == "login_required")
    assert login["human_action_required"] is True
    assert "Sign in" in login["suggested_fix"]


def test_unknown_codes_degrade_safely():
    assert describe("not_a_real_code").code == "unknown"
    assert describe(None).code == "unknown"
    assert describe("EXTRACT_TIMEOUT").code == "EXTRACT_TIMEOUT"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("login_required: the site shows a sign-in button", "login_required"),
        ("quota_exceeded — daily cap", "quota_exceeded"),
        ("EXTRACT_TIMEOUT: no stable response", "EXTRACT_TIMEOUT"),
        ("VALIDATION_LENGTH: too short", "VALIDATION_LENGTH"),
        ("some free-form failure", None),
        ("", None),
        (None, None),
    ],
)
def test_code_from_message(message, expected):
    assert code_from_message(message) == expected


def test_human_input_and_time_bound_classification():
    assert is_human_input("login_required") is True
    assert is_human_input("captcha_required") is True
    assert is_human_input("quota_exceeded") is False
    assert is_time_bound("quota_exceeded") is True
    assert is_time_bound("rate_limited") is True
    assert is_time_bound("login_required") is False

    # Every human-input code says so in its row, and its fix tells the user
    # what to do inside the browser window.
    for code in error_taxonomy.HUMAN_INPUT_CODES:
        spec = ERROR_TAXONOMY[code]
        assert spec.human_action_required is True
        assert any(
            word in spec.suggested_fix.lower()
            for word in ("browser", "resume", "settings")
        )
