"""Boot-trace tests (Round 1 Task 3): stage recording + diagnostics endpoint."""

from __future__ import annotations

import boot_trace
from boot_trace import reset, snapshot, stage


def setup_function() -> None:
    reset()


def test_stage_records_monotonic_offsets() -> None:
    first = stage("interpreter_ready")
    second = stage("db_ready", detail="schema current")
    snap = snapshot()
    assert snap["stages"][0]["stage"] == "interpreter_ready"
    assert snap["stages"][1]["detail"] == "schema current"
    assert snap["stages"][1]["ms_since_start"] >= snap["stages"][0]["ms_since_start"]
    assert snap["total_ms"] == snap["stages"][-1]["ms_since_start"]
    assert first <= second


def test_snapshot_is_a_copy() -> None:
    stage("a")
    snap = snapshot()
    snap["stages"].clear()
    assert snapshot()["stages"]


def test_boot_trace_endpoint_serves_stages(auth_client, auth_headers) -> None:
    import main

    main._FIRST_HEALTH_SEEN[0] = False  # other tests may have called /api/health
    # Call the health endpoint once so the first_health_ok stage exists, then
    # the authenticated trace endpoint. (This test's own setup_function reset
    # wiped the import-time stages, so only post-reset stages are asserted.)
    health = auth_client.get("/api/health")
    assert health.status_code == 200
    response = auth_client.get("/api/system/boot-trace", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    names = [s["stage"] for s in body["stages"]]
    assert "first_health_ok" in names
    assert body["total_ms"] > 0


def test_first_auth_stage_recorded_once(auth_client, auth_headers) -> None:
    from routers import deps

    deps._FIRST_AUTH_SEEN[0] = False  # module state may be warm from earlier tests
    auth_client.get("/api/settings", headers=auth_headers)
    auth_client.get("/api/settings", headers=auth_headers)
    body = auth_client.get("/api/system/boot-trace", headers=auth_headers).json()
    firsts = [s for s in body["stages"] if s["stage"] == "first_auth_call"]
    assert len(firsts) == 1
