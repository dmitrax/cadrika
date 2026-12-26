"""Small databases of this machine. Deleting one loses history and shortcuts, no decision."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

from cadrika.platform import paths

BUSY_SECONDS = 10


@contextmanager
def database(name: str, schema: str) -> Iterator[sqlite3.Connection]:
    """A connection of its own for every use: they do not travel between threads."""
    path = paths.state_dir() / f"{name}.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=BUSY_SECONDS, autocommit=True)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(schema)
        yield connection
