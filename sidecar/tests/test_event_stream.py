"""SSE job events: diffing generator + the /api/events route."""

from __future__ import annotations

import asyncio

from contracts.entities import JobLogLevel, JobStatus, JobWorkUnitState, OutputMode
from jobs.event_stream import JobEventStream, format_sse


def _seed(repo, chapters: int = 2):
    novel = repo.create_novel("https://fake.test/events", title="Events")
    for index in range(1, chapters + 1):
        repo.upsert_chapter(novel.id, index, title=f"Chapter {index}")
    return repo.create_job(novel.id, 1, chapters, OutputMode.SUMMARY)


async def _next(gen, timeout: float = 2.0):
    return await asyncio.wait_for(gen.__anext__(), timeout=timeout)


async def test_stream_starts_with_a_snapshot(repo):
    job = _seed(repo)
    stream = JobEventStream(repo, poll_seconds=0.05, heartbeat_seconds=0.05)
    gen = stream.events()
    try:
        first = await _next(gen)
        assert first["event"] == "snapshot"
        assert [row["id"] for row in first["data"]["jobs"]] == [job.id]
    finally:
        await gen.aclose()


async def test_stream_emits_job_log_and_update_events(repo):
    job = _seed(repo)
    stream = JobEventStream(repo, poll_seconds=0.05, heartbeat_seconds=60)
    gen = stream.events()
    try:
        await _next(gen)  # snapshot
        repo.append_job_log(job.id, JobLogLevel.INFO, "hello from the runner")
        repo.update_job_status(job.id, JobStatus.SCRAPING, current_phase="SCRAPING")

        seen = []
        for _ in range(6):
            event = await _next(gen)
            seen.append(event["event"])
            if "job_log" in seen and "job_update" in seen:
                break
        assert "job_log" in seen
        assert "job_update" in seen
    finally:
        await gen.aclose()


async def test_stream_emits_chapter_updates(repo):
    job = _seed(repo)
    repo.sync_job_units(job.id)
    stream = JobEventStream(repo, poll_seconds=0.05, heartbeat_seconds=60)
    gen = stream.events()
    try:
        await _next(gen)  # snapshot (units unchanged so far)
        repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPING)

        for _ in range(6):
            event = await _next(gen)
            if event["event"] == "chapter_update":
                assert event["data"]["job_id"] == job.id
                assert event["data"]["chapter_index"] == 1
                assert event["data"]["state"] == "scraping"
                break
        else:  # pragma: no cover - only on a broken stream
            raise AssertionError("no chapter_update event")
    finally:
        await gen.aclose()


async def test_stream_heartbeats_when_idle(repo):
    _seed(repo)
    stream = JobEventStream(repo, poll_seconds=0.03, heartbeat_seconds=0.05)
    gen = stream.events()
    try:
        await _next(gen)
        for _ in range(5):
            if (await _next(gen))["event"] == "heartbeat":
                break
        else:  # pragma: no cover
            raise AssertionError("no heartbeat event")
    finally:
        await gen.aclose()


def test_format_sse_wire_shape():
    wire = format_sse({"event": "job_update", "data": {"job": {"id": 7}}})
    assert wire.startswith("event: job_update\n")
    assert wire.endswith("\n\n")
    assert 'data: {"job": {"id": 7}}' in wire


def test_events_endpoint_requires_the_token(client, auth_client):
    assert client.get("/api/events").status_code == 401

    # EventSource cannot set headers, so the exact token is also accepted as
    # a query parameter on this one route.
    with client.stream("GET", "/api/events", params={"token": "wrong"}) as res:
        assert res.status_code == 401

    with auth_client.stream("GET", "/api/events") as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        assert res.headers["cache-control"].startswith("no-cache")
        lines = res.iter_lines()
        assert next(lines) == "event: snapshot"
        assert next(lines).startswith("data: ")


def test_events_endpoint_query_token_streams(client, repo):
    from tests.conftest import TEST_TOKEN

    with client.stream("GET", "/api/events", params={"token": TEST_TOKEN}) as res:
        assert res.status_code == 200
        assert next(res.iter_lines()) == "event: snapshot"
