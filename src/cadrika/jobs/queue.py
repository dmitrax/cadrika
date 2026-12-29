"""The queue of long work: one table on this machine, any number of workers.

A worker holds a job on a lease and renews it while it lives. When it dies the lease runs out
and the next worker takes the job over, after stopping what the dead one left running.
Nothing here is a decision: without the file only the history of jobs is lost.
"""

import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass

from cadrika.core.errors import CadrikaError
from cadrika.platform import process
from cadrika.platform.state import database

LEASE_SECONDS = 30.0
ATTEMPTS = 3
KEPT_SECONDS = 30 * 24 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    folder TEXT NOT NULL,
    request TEXT NOT NULL,
    key TEXT,
    state TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    worker TEXT,
    lease_until REAL,
    cancel INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    answer TEXT,
    error TEXT,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    UNIQUE (folder, key)
);
CREATE TABLE IF NOT EXISTS children (
    job TEXT NOT NULL,
    pid INTEGER NOT NULL,
    born TEXT NOT NULL
);
"""
FINISHED = ("done", "failed", "cancelled")


@dataclass(frozen=True)
class Job:
    id: str
    tool: str
    folder: str
    request: dict
    state: str
    attempts: int
    worker: str | None
    cancel: bool
    done: int
    total: int
    answer: dict | None
    error: dict | None

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "tool": self.tool,
            "state": self.state,
            "attempts": self.attempts,
            "progress": {"done": self.done, "total": self.total},
            "answer": self.answer,
            "error": self.error,
        }


def _job(row: sqlite3.Row) -> Job:
    return Job(
        **{name: row[name] for name in ("id", "tool", "folder", "state", "attempts", "worker")},
        request=json.loads(row["request"]),
        cancel=bool(row["cancel"]),
        done=row["done"],
        total=row["total"],
        answer=json.loads(row["answer"]) if row["answer"] else None,
        error=json.loads(row["error"]) if row["error"] else None,
    )


@contextmanager
def _writing():
    """A transaction that holds the only right to write from its first line."""
    with database("jobs", SCHEMA) as table:
        table.execute("BEGIN IMMEDIATE")
        try:
            yield table
        except BaseException:
            table.execute("ROLLBACK")
            raise
        table.execute("COMMIT")


def start(tool: str, folder: str, request: dict, key: str | None) -> Job:
    """Put a job in the queue. The same key gives the same job."""
    text, now = json.dumps(request, sort_keys=True), time.time()
    with _writing() as table:
        old = now - KEPT_SECONDS
        table.execute(f"DELETE FROM jobs WHERE state IN {FINISHED} AND updated < ?", (old,))
        if key is not None:
            known = table.execute(
                "SELECT * FROM jobs WHERE folder = ? AND key = ?", (folder, key)
            ).fetchone()
            if known:
                if (known["tool"], known["request"]) != (tool, text):
                    raise CadrikaError("key_reused", f"{key} was used for another request")
                return _job(known)
        name = f"job_{secrets.token_hex(6)}"
        table.execute(
            "INSERT INTO jobs (id, tool, folder, request, key, created, updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, tool, folder, text, key, now, now),
        )
        return _job(table.execute("SELECT * FROM jobs WHERE id = ?", (name,)).fetchone())


def get(name: str) -> Job:
    with database("jobs", SCHEMA) as table:
        row = table.execute("SELECT * FROM jobs WHERE id = ?", (name,)).fetchone()
    if row is None:
        raise CadrikaError("not_found", f"no job {name} on this machine")
    return _job(row)


def running() -> list[str]:
    """The jobs a living worker has now."""
    with database("jobs", SCHEMA) as table:
        rows = table.execute(
            "SELECT id FROM jobs WHERE state = 'running' AND lease_until >= ?", (time.time(),)
        ).fetchall()
    return [row["id"] for row in rows]


def _stop_children(table: sqlite3.Connection, name: str) -> None:
    """Only programs this very job has started, known by number and time of birth: a number
    alone may belong to somebody else by now."""
    for row in table.execute("SELECT * FROM children WHERE job = ?", (name,)).fetchall():
        process.stop_orphan(row["pid"], row["born"])
    table.execute("DELETE FROM children WHERE job = ?", (name,))


def claim(worker: str, only: str | None = None) -> Job | None:
    """The oldest job that waits, or one whose worker is gone."""
    now = time.time()
    with _writing() as table:
        while True:
            row = table.execute(
                "SELECT * FROM jobs WHERE (state = 'queued' "
                "OR (state = 'running' AND lease_until < ?)) AND (? IS NULL OR id = ?) "
                "ORDER BY created, rowid LIMIT 1",
                (now, only, only),
            ).fetchone()
            if row is None:
                return None
            _stop_children(table, row["id"])
            if row["cancel"]:
                _finish(table, row["id"], "cancelled")
            elif row["attempts"] >= ATTEMPTS:
                error = CadrikaError("gave_up", f"the worker died {ATTEMPTS} times on this job")
                _finish(table, row["id"], "failed", error=error.as_dict())
            else:
                table.execute(
                    "UPDATE jobs SET state = 'running', worker = ?, lease_until = ?, "
                    "attempts = attempts + 1, updated = ? WHERE id = ?",
                    (worker, now + LEASE_SECONDS, now, row["id"]),
                )
                query = "SELECT * FROM jobs WHERE id = ?"
                return _job(table.execute(query, (row["id"],)).fetchone())


def renew(name: str, worker: str, done: int, total: int) -> bool:
    """Tell that the worker is alive. False: stop, on request or because the job was taken."""
    now = time.time()
    with database("jobs", SCHEMA) as table:
        row = table.execute(
            "UPDATE jobs SET lease_until = ?, done = ?, total = ?, updated = ? "
            "WHERE id = ? AND worker = ? AND state = 'running' RETURNING cancel",
            (now + LEASE_SECONDS, done, total, now, name, worker),
        ).fetchone()
    return row is not None and not row["cancel"]


def add_child(name: str, pid: int) -> None:
    born = process.born(pid)
    if born is not None:
        with database("jobs", SCHEMA) as table:
            table.execute("INSERT INTO children VALUES (?, ?, ?)", (name, pid, born))


def _finish(
    table: sqlite3.Connection,
    name: str,
    state: str,
    *,
    answer: dict | None = None,
    error: dict | None = None,
) -> None:
    table.execute(
        "UPDATE jobs SET state = ?, answer = ?, error = ?, lease_until = NULL, updated = ? "
        "WHERE id = ?",
        (state, answer and json.dumps(answer), error and json.dumps(error), time.time(), name),
    )


def finish(
    name: str, worker: str, state: str, answer: dict | None = None, error: dict | None = None
) -> None:
    """The last word of a worker, unless the job is no longer its own."""
    with _writing() as table:
        row = table.execute("SELECT worker, state FROM jobs WHERE id = ?", (name,)).fetchone()
        if row and (row["worker"], row["state"]) == (worker, "running"):
            table.execute("DELETE FROM children WHERE job = ?", (name,))
            _finish(table, name, state, answer=answer, error=error)


def give_back(name: str, worker: str) -> None:
    """The worker stops, the job does not: somebody else will do it."""
    with _writing() as table:
        table.execute("DELETE FROM children WHERE job = ?", (name,))
        table.execute(
            "UPDATE jobs SET state = 'queued', worker = NULL, attempts = attempts - 1, "
            "lease_until = NULL WHERE id = ? AND worker = ? AND state = 'running'",
            (name, worker),
        )


def cancel(name: str) -> Job:
    """A waiting job ends at once, a running one when its worker hears of it."""
    with _writing() as table:
        row = table.execute("SELECT * FROM jobs WHERE id = ?", (name,)).fetchone()
        if row and row["state"] == "queued":
            _finish(table, name, "cancelled")
        elif row and row["state"] == "running":
            table.execute("UPDATE jobs SET cancel = 1 WHERE id = ?", (name,))
            if row["lease_until"] < time.time():
                _stop_children(table, name)
                _finish(table, name, "cancelled")
    return get(name)
