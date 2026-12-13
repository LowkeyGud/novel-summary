"""Tests for structured JSON logging, correlation IDs, log rotation, and open-logs."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient

from logging_config import configure_logging, get_logger, log_context


def test_structured_json_stderr_with_correlation_ids_and_silent_stdout(
    temp_data_dir: Path, capsys
) -> None:
    stderr_buf = io.StringIO()
    log_file = configure_logging(temp_data_dir, level=logging.INFO, stderr_stream=stderr_buf)
    assert log_file == temp_data_dir / "logs" / "sidecar.log"

    logger = get_logger("sidecar.test")
    with log_context(job_id=42, chapter_index=7):
        logger.info("chapter processed")
    logger.warning("outside context")

    # Flush and close managed handlers before checking file contents on Windows.
    configure_logging(None)

    captured = capsys.readouterr()
    assert captured.out == ""

    stderr_lines = [json.loads(line) for line in stderr_buf.getvalue().strip().splitlines()]
    assert len(stderr_lines) == 2
    assert stderr_lines[0]["level"] == "INFO"
    assert stderr_lines[0]["logger"] == "sidecar.test"
    assert stderr_lines[0]["msg"] == "chapter processed"
    assert stderr_lines[0]["job_id"] == 42
    assert stderr_lines[0]["chapter_index"] == 7
    assert "ts" in stderr_lines[0]

    assert stderr_lines[1]["level"] == "WARNING"
    assert stderr_lines[1]["job_id"] is None
    assert stderr_lines[1]["chapter_index"] is None

    file_lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(file_lines) == 2
    assert file_lines[0]["job_id"] == 42
    assert file_lines[0]["chapter_index"] == 7


def test_rotating_log_file_rolls_over(temp_data_dir: Path) -> None:
    stderr_buf = io.StringIO()
    log_file = configure_logging(
        temp_data_dir,
        level=logging.INFO,
        max_bytes=250,
        backup_count=2,
        stderr_stream=stderr_buf,
    )
    assert log_file is not None
    logger = get_logger("sidecar.rotate")
    for idx in range(20):
        with log_context(job_id=1, chapter_index=idx):
            logger.info("rotating log payload entry number %s", idx)

    configure_logging(None)

    assert (temp_data_dir / "logs" / "sidecar.log").is_file()
    assert (temp_data_dir / "logs" / "sidecar.log.1").is_file()
    assert (temp_data_dir / "logs" / "sidecar.log.2").is_file()
    assert not (temp_data_dir / "logs" / "sidecar.log.3").exists()


def test_system_paths_includes_logs_dir_and_open_logs(
    auth_client: TestClient, db_path: Path, monkeypatch
) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(
        "routers.api._open_in_file_explorer", lambda path: opened.append(path)
    )

    paths_res = auth_client.get("/api/system/paths")
    assert paths_res.status_code == 200
    body = paths_res.json()
    expected_logs = db_path.parent / "logs"
    assert body["logs_dir"] == str(expected_logs)
    assert expected_logs.is_dir()

    open_res = auth_client.post("/api/system/open-logs")
    assert open_res.status_code == 200
    assert open_res.json()["ok"] is True
    assert opened == [expected_logs]
