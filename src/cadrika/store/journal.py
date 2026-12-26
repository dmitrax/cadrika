"""The journal: one line for every edit, on disk before the project file changes.

The line is the moment an edit becomes true. The project file follows it and can be brought up
to date from it, so a crash between the two loses nothing. A line this program does not
understand is kept as it is and stops undoing: the project already holds what it did.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from cadrika.core import changes
from cadrika.platform import files

FORMAT = 1
KINDS = {"edit", "undo", "redo"}
FIELDS = {
    *("seq", "kind", "revisions", "at", "author", "channel", "batch", "key", "request", "tool"),
    *("intent", "change", "undoable", "undoes", "sha256", "answer"),
}


def encode(line: dict) -> bytes:
    return (json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def _understood(line: object) -> bool:
    return isinstance(line, dict) and set(line) == FIELDS and line["kind"] in KINDS


def _header(first: bytes) -> dict:
    """Empty when the file does not begin as a journal: then nothing in it can be relied on."""
    try:
        header = json.loads(first)
    except ValueError:
        return {}
    right = isinstance(header, dict) and header.get("journal") == FORMAT
    return header if right else {}


@dataclass
class Journal:
    """Lines read so far. `None` stands for a line that is not understood."""

    path: Path
    header: dict = field(default_factory=dict)
    entries: list[dict | None] = field(default_factory=list)
    size: int = 0
    torn: bytes = b""

    def read(self) -> None:
        """Only what was added since the last time, unless the file is another one now."""
        with open(self.path, "rb") as file:
            first = file.readline()
            if not self.header or encode(self.header) != first or file.seek(0, 2) < self.size:
                self.header, self.entries, self.size = _header(first), [], len(first)
            file.seek(self.size)
            data = file.read()
        whole, _, self.torn = data.rpartition(b"\n")
        for text in whole.split(b"\n") if whole else []:
            try:
                line = json.loads(text)
            except ValueError:
                line = None
            self.entries.append(line if _understood(line) else None)
        self.size += len(data) - len(self.torn)

    def drop_torn(self) -> None:
        """The end of a line that was being written when the program died. Nobody was told that
        this edit was made. It is kept aside all the same."""
        if self.torn:
            files.append(self.path.with_suffix(".torn"), self.torn + b"\n")
            files.cut_off(self.path, self.size)
            self.torn = b""

    def append(self, entry: dict) -> None:
        data = encode(entry)
        files.append(self.path, data)
        self.entries.append(entry)
        self.size += len(data)

    @property
    def last(self) -> dict | None:
        """The newest line, or the header, which knows the project the journal began with."""
        return self.entries[-1] if self.entries else self.header

    def with_key(self, key: str) -> dict | None:
        return next((entry for entry in self.entries if entry and entry["key"] == key), None)


def settle(raw: dict, sha256: str, journal: Journal, normal: Callable[[dict], dict]) -> dict | None:
    """The project as the journal has it: the same, one line further, or None when the file was
    changed by something else. `normal` fills in what the file left out."""
    last = journal.last
    if not last:
        return None
    if last["sha256"] == sha256:
        return raw
    if not journal.entries:
        return None
    previous = journal.entries[-2] if len(journal.entries) > 1 else journal.header
    if not previous or previous["sha256"] != sha256:
        return None
    return changes.apply(normal(raw), last["change"]) | {"revision": last["revisions"][1]}


@dataclass
class History:
    """What can be undone and redone: each unit is the lines of one edit or of one batch."""

    done: list[list[dict]] = field(default_factory=list)
    undone: list[list[dict]] = field(default_factory=list)
    stopped: bool = False


def history(journal: Journal) -> History:
    found = History()
    for entry in journal.entries:
        if entry is None:
            found = History(stopped=True)
        elif not entry["undoable"]:
            continue
        elif entry["kind"] == "edit":
            batch = entry["batch"]
            if batch and found.done and found.done[-1][0]["batch"] == batch and not found.undone:
                found.done[-1].append(entry)
            else:
                found.done.append([entry])
            found.undone = []
        else:
            source, target = (
                (found.done, found.undone)
                if entry["kind"] == "undo"
                else (found.undone, found.done)
            )
            for unit in source:
                if [line["seq"] for line in unit] == entry["undoes"]:
                    source.remove(unit)
                    target.append(unit)
                    break
            else:
                found = History(stopped=True)
    return found
