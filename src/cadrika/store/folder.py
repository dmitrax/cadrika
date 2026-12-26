"""The project folder: `project.json`, its journal, and one writer at a time."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from cadrika.core import changes
from cadrika.core.checks import require_right
from cadrika.core.errors import CadrikaError
from cadrika.core.migrations import STEPS, upgrade, version_of
from cadrika.core.model import Project
from cadrika.platform import files, paths
from cadrika.store import journal
from cadrika.store.journal import Journal

LOCK_SECONDS = 10.0


@dataclass(frozen=True)
class Call:
    """Who asks for an edit and how. The channel is set by the adapter, never by the caller."""

    tool: str
    intent: dict = field(default_factory=dict)
    author: dict = field(default_factory=lambda: {"kind": "human", "name": "owner"})
    channel: str = "local"
    batch: str | None = None
    key: str | None = None
    expected_revision: int | None = None
    dry_run: bool = False

    @property
    def request(self) -> str:
        """The same request again, or another one under the same key."""
        text = json.dumps([self.tool, self.intent], sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()


def _raw(project: Project) -> dict:
    return project.model_dump(mode="json")


def _encode(raw: dict) -> bytes:
    """One text for one project: the hash of it and a diff by eye depend on this."""
    text = json.dumps(raw, ensure_ascii=False, indent=1, sort_keys=True)
    return (text + "\n").encode()


def dump(project: Project) -> bytes:
    return _encode(_raw(project))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode(data: bytes) -> dict:
    try:
        raw = json.loads(data)
    except ValueError as error:
        raise CadrikaError("not_a_project", f"the file is not JSON: {error}") from None
    version_of(raw, len(STEPS) + 1)
    return raw


def _validate(raw: dict) -> Project:
    try:
        return Project.model_validate(raw)
    except ValidationError as error:
        details = [
            {"where": ".".join(map(str, item["loc"])), "message": item["msg"]}
            for item in error.errors()
        ]
        raise CadrikaError("wrong_project", "the file breaks the schema", details=details) from None


def _is_old(raw: dict) -> bool:
    return raw["schema_version"] <= len(STEPS)


def _normal(raw: dict) -> dict:
    """With everything the file left out filled in. A file of an older version was written by a
    program, whole, and the models of this version do not fit it."""
    return raw if _is_old(raw) else _raw(_validate(raw))


def parse(data: bytes) -> Project:
    return _validate(upgrade(_decode(data)))


class ProjectFolder:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.file = path / "project.json"
        self.journal = Journal(path / "journal.jsonl")
        self.notices: list[dict] = []

    # --- reading ---------------------------------------------------------------------------

    def _bytes(self) -> bytes:
        try:
            return self.file.read_bytes()
        except FileNotFoundError:
            raise CadrikaError(
                "no_project", f"{self.path} is not a project", hint="run project.create"
            ) from None

    def load(self) -> Project:
        """The project as it is, without the lock and without writing anything.

        The file is read before the journal, so the journal is never the older of the two.
        """
        for _attempt in range(5):
            data = self._bytes()
            raw = _decode(data)
            if not self.journal.path.exists():
                break
            self.journal.read()
            settled = journal.settle(raw, _sha256(data), self.journal, _normal)
            if settled is not None:
                return _validate(upgrade(settled))
        return _validate(upgrade(raw))

    # --- writing ---------------------------------------------------------------------------

    def _lock(self):
        """On this machine, beside no project: a lock file must not travel with the folder."""
        name = _sha256(str(self.path.resolve()).encode())[:32]
        return files.locked(paths.state_dir() / "locks" / name, LOCK_SECONDS)

    @staticmethod
    def _require(taken: bool) -> None:
        if not taken:
            raise CadrikaError(
                "project_busy", "somebody else is writing to the project", retryable=True
            )

    def create(self, project: Project) -> None:
        require_right(project)
        with self._lock() as taken:
            self._require(taken)
            if self.file.exists():
                raise CadrikaError("project_exists", f"{self.file} is already a project")
            data = dump(project)
            files.write_atomic(self.file, data)
            self._start_journal(project.revision, _sha256(data), "created")

    def _start_journal(self, revision: int, sha256: str, reason: str) -> None:
        header = {
            "journal": journal.FORMAT,
            "revisions": [revision, revision],
            "at": _now(),
            "sha256": sha256,
            "reason": reason,
        }
        files.write_atomic(self.journal.path, journal.encode(header))
        self.journal = Journal(self.journal.path)
        self.journal.read()

    def _closed(self) -> list[tuple[int, Path]]:
        found = []
        for path in self.path.glob("journal-*.jsonl"):
            number = path.stem.removeprefix("journal-")
            if number.isdigit():
                found.append((int(number), path))
        return sorted(found)

    def _open(self) -> Project:
        """Bring the file and the journal together. Only under the lock."""
        self.notices = []
        data = self._bytes()
        raw = _decode(data)
        if not self.journal.path.exists():
            reason = "upgraded" if _is_old(raw) else "found without a journal"
            return self._begin_again(data, raw, reason)
        self.journal.read()
        self.journal.drop_torn()
        settled = journal.settle(raw, _sha256(data), self.journal, _normal)
        if settled is not None and settled is not raw:
            follows = _encode(settled)
            if _sha256(follows) == self.journal.last["sha256"]:
                files.write_atomic(self.file, follows)
                data, raw = follows, settled
            else:
                settled = None
        if settled is not None:
            return self._begin_again(data, raw, "upgraded") if _is_old(raw) else _validate(raw)
        self.notices.append(
            {
                "code": "changed_outside",
                "where": self.file.name,
                "message": "the project and its journal do not agree: "
                "edits made before this cannot be undone",
            }
        )
        return self._begin_again(data, raw, "changed outside")

    def _begin_again(self, data: bytes, raw: dict, reason: str) -> Project:
        """Close the journal, keep it, and start another from the project as it is now."""
        project = _validate(upgrade(raw))
        if _is_old(raw):
            self._keep_old(data, raw["schema_version"])
        if self.journal.path.exists():
            lines = [self.journal.header, *self.journal.entries]
            last = max((line["revisions"][1] for line in lines if line), default=project.revision)
            files.replace(self.journal.path, self._free_name(last))
        closed = [number for number, _path in self._closed()]
        if closed or reason == "upgraded":
            # A number that was in use is never given to another state of the project.
            project.revision = max([project.revision, *closed]) + 1
            data = dump(project)
            files.write_atomic(self.file, data)
        self._start_journal(project.revision, _sha256(data), reason)
        return project

    def _free_name(self, revision: int) -> Path:
        while (path := self.path / f"journal-{revision:06}.jsonl").exists():
            revision += 1
        return path

    def _keep_old(self, data: bytes, version: int) -> None:
        """The file as it was, byte for byte, before an upgrade is written over it."""
        number, name = 1, f"project.pre-v{version}.json"
        while (path := self.path / name).exists() and path.read_bytes() != data:
            number += 1
            name = f"project.pre-v{version}-{number}.json"
        files.write_atomic(path, data)
        if path.read_bytes() != data:
            raise CadrikaError("no_copy", f"{path.name} could not be written")

    def commit(self, edit: Callable[[Project], dict], call: Call) -> dict:
        """Make one edit. `edit` changes the project it is given and returns its answer."""
        return self._write("edit", call, lambda project: (edit(project), project, None))

    def _write(self, kind: str, call: Call, make: Callable) -> dict:
        with self._lock() as taken:
            self._require(taken)
            project = self._open()
            # Before the revision: a repeated request comes with the old one.
            if call.key and (known := self.journal.with_key(call.key)):
                if known["request"] != call.request:
                    raise CadrikaError("key_reused", f"{call.key} was used for another request")
                return {**known["answer"], "repeated": True}
            if call.expected_revision not in (None, project.revision):
                raise CadrikaError(
                    "revision_changed",
                    f"the project is at revision {project.revision}, not {call.expected_revision}",
                    hint="read the project again",
                    retryable=True,
                )
            before = _raw(project)
            answer, project, undoes = make(project)
            report = require_right(project)
            change = changes.difference(before, _raw(project))
            answer = {
                "touched": changes.touched(change),
                "warnings": self.notices + report.warnings,
                **answer,
            }
            if call.dry_run:
                return {"revision": before["revision"], "changed": False, "dry_run": True, **answer}
            if changes.is_empty(change):
                return {"revision": before["revision"], "changed": False, **answer}
            project.revision = before["revision"] + 1
            answer = {"revision": project.revision, "changed": True, **answer}
            data = dump(project)
            last = next((entry["seq"] for entry in reversed(self.journal.entries) if entry), 0)
            self.journal.append(
                {
                    "seq": last + 1,
                    "kind": kind,
                    "revisions": [before["revision"], project.revision],
                    "at": _now(),
                    "author": call.author,
                    "channel": call.channel,
                    "batch": call.batch,
                    "key": call.key,
                    "request": call.request,
                    "tool": call.tool,
                    "intent": call.intent,
                    "change": change,
                    "undoable": changes.undoable(change),
                    "undoes": undoes,
                    "sha256": _sha256(data),
                    "answer": answer,
                }
            )
            try:
                files.write_atomic(self.file, data)
            except OSError as error:
                late = {
                    "code": "file_is_behind",
                    "where": self.file.name,
                    "message": f"the edit is in the journal, the file follows later: {error}",
                }
                answer = {**answer, "warnings": [*answer["warnings"], late]}
            return answer

    def undo(self, call: Call, batch: str | None = None) -> dict:
        """Take back the last edit or batch, or a named batch from under later edits."""

        def make(project: Project) -> tuple[dict, Project, list[int]]:
            found = journal.history(self.journal)
            units = [unit for unit in found.done if batch in (None, unit[0]["batch"])]
            if not units:
                message = "an entry of the journal is not understood" if found.stopped else ""
                raise CadrikaError("nothing_to_undo", message or "there is nothing to undo")
            unit = units[-1]
            raw = _raw(project)
            for entry in reversed(unit):
                raw = changes.apply(raw, changes.reverse(entry["change"]))
            return _told("undone", unit), _validate(raw), [entry["seq"] for entry in unit]

        return self._write("undo", call, make)

    def redo(self, call: Call) -> dict:
        def make(project: Project) -> tuple[dict, Project, list[int]]:
            found = journal.history(self.journal)
            if not found.undone:
                raise CadrikaError("nothing_to_redo", "there is nothing to redo")
            unit = found.undone[-1]
            raw = _raw(project)
            for entry in unit:
                raw = changes.apply(raw, entry["change"])
            return _told("redone", unit), _validate(raw), [entry["seq"] for entry in unit]

        return self._write("redo", call, make)


def _told(word: str, unit: list[dict]) -> dict:
    """In short: a batch may be hundreds of edits."""
    return {
        word: {
            "edits": len(unit),
            "batch": unit[0]["batch"],
            "tools": sorted({entry["tool"] for entry in unit}),
            "made_revisions": [unit[0]["revisions"][1], unit[-1]["revisions"][1]],
        }
    }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")
