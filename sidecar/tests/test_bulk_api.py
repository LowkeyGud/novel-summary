"""Tests for bulk chapter actions API (Phase 6)."""

from __future__ import annotations

from fastapi.testclient import TestClient

AUTH = {"Authorization": "Bearer test-token"}


def test_bulk_chapter_mark_read_and_unread(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/bulk1", title="Bulk Test Novel")
    for i in range(1, 6):
        repo.upsert_chapter(novel.id, i, f"https://example.com/ch{i}", f"Chapter {i}")

    # Mark 1, 3, 5 as read
    resp = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "mark_read", "chapter_indices": [1, 3, 5]},
        headers=AUTH,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["novel_id"] == novel.id
    assert data["action"] == "mark_read"
    assert data["affected_count"] == 3

    # Check database state
    ch1 = repo.get_chapter(novel.id, 1)
    ch2 = repo.get_chapter(novel.id, 2)
    ch3 = repo.get_chapter(novel.id, 3)
    assert ch1.is_read is True
    assert ch2.is_read is False
    assert ch3.is_read is True

    # Mark 3 as unread
    resp_un = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "mark_unread", "chapter_indices": [3]},
        headers=AUTH,
    )
    assert resp_un.status_code == 200
    assert resp_un.json()["affected_count"] == 1
    assert repo.get_chapter(novel.id, 3).is_read is False


def test_bulk_chapter_delete(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/bulk2", title="Bulk Delete Novel")
    for i in range(1, 5):
        repo.upsert_chapter(novel.id, i, f"https://example.com/ch{i}", f"Chapter {i}")

    resp = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "delete", "chapter_indices": [2, 4]},
        headers=AUTH,
    )
    assert resp.status_code == 200
    assert resp.json()["affected_count"] == 2

    assert repo.get_chapter(novel.id, 1) is not None
    assert repo.get_chapter(novel.id, 2) is None
    assert repo.get_chapter(novel.id, 3) is not None
    assert repo.get_chapter(novel.id, 4) is None


def test_bulk_chapter_rescrape_and_resummarize(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/bulk3", title="Bulk Job Novel")
    for i in range(1, 4):
        repo.upsert_chapter(novel.id, i, f"https://example.com/ch{i}", f"Chapter {i}")
        repo.update_chapter_summary(novel.id, i, f"Summary text {i}")

    # Rescrape chapters 1 and 2
    resp_sc = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "rescrape", "chapter_indices": [1, 2]},
        headers=AUTH,
    )
    assert resp_sc.status_code == 200
    data_sc = resp_sc.json()
    assert data_sc["action"] == "rescrape"
    assert data_sc["job_id"] is not None

    ch1 = repo.get_chapter(novel.id, 1)
    assert ch1.scrape_status == "PENDING"

    # Chapter 3 is already SUMMARIZED (seeded above): bulk resummarize must
    # skip it — no job, good status and text untouched (regression: this
    # used to flip it to PENDING before the job even started).
    resp_sum = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "resummarize", "chapter_indices": [3]},
        headers=AUTH,
    )
    assert resp_sum.status_code == 200
    data_sum = resp_sum.json()
    assert data_sum["action"] == "resummarize"
    assert data_sum["job_id"] is None
    assert data_sum["affected_count"] == 0
    assert data_sum["skipped_count"] == 1

    ch3 = repo.get_chapter(novel.id, 3)
    assert ch3.summary_status == "SUMMARIZED"
    assert ch3.summary_text == "Summary text 3"


def test_bulk_resummarize_mixed_selection_skips_only_summarized(client: TestClient, repo):
    from contracts.entities import SummaryStatus

    novel = repo.create_novel("https://example.com/novel/bulk-mixed", title="Mixed")
    repo.upsert_chapter(novel.id, 1, f"https://example.com/ch1", "Chapter 1")
    repo.update_chapter_summary(novel.id, 1, "Good summary 1", summary_html="<p>Good 1</p>")
    repo.upsert_chapter(novel.id, 2, f"https://example.com/ch2", "Chapter 2")
    repo.upsert_chapter(novel.id, 3, f"https://example.com/ch3", "Chapter 3")
    repo.update_chapter_summary(novel.id, 3, "", SummaryStatus.FAILED, error_code="EXTRACT_EMPTY")

    resp = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "resummarize", "chapter_indices": [1, 2, 3, 99]},
        headers=AUTH,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["affected_count"] == 2
    assert data["skipped_count"] == 2  # summarized #1 + unknown #99
    assert data["job_id"] is not None

    job = repo.get_job(data["job_id"])
    assert job.config_snapshot.chapter_indices == [2, 3]

    ch1 = repo.get_chapter(novel.id, 1)
    assert ch1.summary_status == "SUMMARIZED"
    assert ch1.summary_text == "Good summary 1"
    assert ch1.summary_html == "<p>Good 1</p>"
    # Eligible chapters keep their statuses until the runner writes results:
    # FAILED #3 is NOT demoted to PENDING at enqueue time any more.
    assert repo.get_chapter(novel.id, 3).summary_status == "FAILED"


def test_bulk_validation_and_not_found(client: TestClient, repo):
    # Unknown novel
    resp = client.post(
        "/api/novels/99999/chapters/bulk",
        json={"action": "mark_read", "chapter_indices": [1]},
        headers=AUTH,
    )
    assert resp.status_code == 404

    # Empty indices
    novel = repo.create_novel("https://example.com/novel/bulk4", title="Empty Indices")
    resp_empty = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "mark_read", "chapter_indices": []},
        headers=AUTH,
    )
    assert resp_empty.status_code == 422


def test_mark_chapters_range_and_previous(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/range1", title="Range Test Novel")
    for i in range(1, 8):
        repo.upsert_chapter(novel.id, i, f"https://example.com/ch{i}", f"Chapter {i}")

    # Mark range 3..5 as read (and reversed 5..3 should also work)
    resp = client.post(
        f"/api/novels/{novel.id}/chapters/mark-range",
        json={"from_index": 5, "to_index": 3, "read": True},
        headers=AUTH,
    )
    assert resp.status_code == 200
    assert resp.json()["affected_count"] == 3
    for i in range(1, 8):
        assert repo.get_chapter(novel.id, i).is_read is (3 <= i <= 5)

    # Mark previous <= 4 as unread
    resp_prev = client.post(
        f"/api/novels/{novel.id}/chapters/mark-previous",
        json={"index": 4, "read": False},
        headers=AUTH,
    )
    assert resp_prev.status_code == 200
    assert resp_prev.json()["affected_count"] == 4
    assert repo.get_chapter(novel.id, 3).is_read is False
    assert repo.get_chapter(novel.id, 4).is_read is False
    assert repo.get_chapter(novel.id, 5).is_read is True

    # 404 for missing novel
    assert (
        client.post(
            "/api/novels/999999/chapters/mark-range",
            json={"from_index": 1, "to_index": 2, "read": True},
            headers=AUTH,
        ).status_code
        == 404
    )


def test_bulk_non_contiguous_sets_chapter_indices_and_filters_units(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/bulk-noncontig", title="Non-Contig")
    for i in range(1, 6):
        repo.upsert_chapter(novel.id, i, f"https://example.com/ch{i}", f"Chapter {i}")

    resp = client.post(
        f"/api/novels/{novel.id}/chapters/bulk",
        json={"action": "resummarize", "chapter_indices": [1, 4]},
        headers=AUTH,
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    job = repo.get_job(job_id)
    assert job is not None
    assert job.config_snapshot is not None
    assert job.config_snapshot.chapter_indices == [1, 4]

    repo.sync_job_units(job_id)
    units = repo.list_job_units(job_id)
    assert [u.chapter_index for u in units] == [1, 4]
