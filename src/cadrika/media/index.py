"""Where on this machine a file with a given sum is. A project never holds such a path."""

import hashlib
from pathlib import Path

from cadrika.platform.state import database

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    changed INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS files_by_sum ON files (sha256);
"""


def sum_of(path: Path) -> str:
    """The sum of a file, read again only when its size or time has changed."""
    stat = path.stat()
    with database("media", SCHEMA) as known:
        row = known.execute("SELECT * FROM files WHERE path = ?", (str(path),)).fetchone()
        if row and (row["size"], row["changed"]) == (stat.st_size, stat.st_mtime_ns):
            return row["sha256"]
    with open(path, "rb") as file:
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
    with database("media", SCHEMA) as known:
        known.execute(
            "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)",
            (str(path), sha256, stat.st_size, stat.st_mtime_ns),
        )
    return sha256


def find(sha256: str, extra: list[Path]) -> Path | None:
    """A file that has this sum now, not one that had it once."""
    with database("media", SCHEMA) as known:
        rows = known.execute("SELECT path FROM files WHERE sha256 = ?", (sha256,)).fetchall()
    for path in [*extra, *(Path(row["path"]) for row in rows)]:
        if path.is_file() and sum_of(path) == sha256:
            return path
    return None
