"""Seed the dev:web data dir with demo content for the theme matrix.

Runs BEFORE the sidecar starts (init_db is idempotent, the sidecar then
opens the existing DB). Creates the built-in sample novel plus a DONE and a
FAILED job and one export row so the Queue/Novel views render populated UI.

Uses only the sidecar's own repository layer — no direct SQL, no network.

Usage:
    python tests/seed-dev-db.py   (env: NOVEL_SUMMARY_DATA_DIR required)

Idempotent: a data dir already containing the sample novel is left as-is.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# `contracts` lives at the repo root; `db`/`routers` live under sidecar/
# (sidecar/main.py gets the same effect from its script directory).
for p in (REPO, REPO / "sidecar"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from contracts.entities import ContentMode, ExportFormat, JobStatus, OutputMode
from db.connection import init_db
from db.repository import Repository
from routers.api import create_sample_novel

SAMPLE_SOURCE_URL = "https://example.com/demo/ledger"


def main() -> int:
    data_dir = Path(os.environ["NOVEL_SUMMARY_DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "novel-summary.db"
    init_db(db_path)
    repo = Repository(db_path)

    sample = create_sample_novel(repo)
    novel_id = sample.novel_id
    print(f"[seed] sample novel #{novel_id}: {sample.message}")

    if any(job.novel_id == novel_id for job in repo.list_jobs()):
        print("[seed] jobs already present, nothing to do")
        return 0

    done = repo.create_job(novel_id, 1, 8, OutputMode.SUMMARY)
    repo.update_job_status(done.id, JobStatus.DONE)
    failed = repo.create_job(novel_id, 5, 8, OutputMode.SUMMARY)
    repo.update_job_status(
        failed.id,
        JobStatus.FAILED,
        current_chapter_index=6,
        current_phase="SCRAPING",
        error_message="EXTRACT_TIMEOUT after 20s (demo seed row)",
    )
    repo.create_export(
        done.id,
        ExportFormat.EPUB,
        ContentMode.SUMMARY,
        str(data_dir / "exports" / "demo-ledger.epub"),
    )
    print(f"[seed] created jobs #{done.id} (DONE), #{failed.id} (FAILED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
