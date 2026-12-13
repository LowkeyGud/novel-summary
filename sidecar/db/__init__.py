"""SQLite access layer for the NovelSummary sidecar.

Public surface:
  * ``db.connection`` — schema discovery, connection factory, ``init_db``.
  * ``db.repository`` — ``Repository``, the only data-access object used by
    routers and Phase 1 runners.
"""

from db.connection import (
    SCHEMA_VERSION,
    backup_database,
    connect,
    get_schema_path,
    init_db,
    run_migrations,
)
from db.repository import Repository

__all__ = [
    "SCHEMA_VERSION",
    "Repository",
    "backup_database",
    "connect",
    "get_schema_path",
    "init_db",
    "run_migrations",
]
