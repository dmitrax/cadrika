"""Rendered segments, found by a hash of everything that shapes their bytes.

Not in the key: the id of a clip, its place on the sheet, any path. Only a checked segment
gets in, and one that changed on disk is rendered again.
"""

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cadrika.ffmpeg.streams import Contents
from cadrika.platform import paths
from cadrika.platform.files import replacing, write_atomic

LIMIT_BYTES = 50 * 10**9


@dataclass(frozen=True)
class Entry:
    file: Path
    signature: dict
    fresh: bool


def folder() -> Path:
    return paths.cache_dir() / "segments"


def key_of(parts: dict) -> str:
    text = json.dumps(parts, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _sha256(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _hit(file: Path) -> dict | None:
    try:
        note = json.loads(file.with_suffix(".json").read_bytes())
        whole = file.stat().st_size == note["size"] and _sha256(file) == note["sha256"]
    except OSError, ValueError, KeyError:
        return None
    return note["signature"] if whole else None


def fetch(key: str, make: Callable[[Path], Contents]) -> Entry:
    """The segment from the cache, or a new one. `make` writes and checks the file it is given.

    Two renders of one segment at once do the work twice and put the same bytes in place.
    """
    file = folder() / key[:2] / f"{key}.mov"
    if (signature := _hit(file)) is not None:
        os.utime(file)
        return Entry(file, signature, fresh=False)
    with replacing(file) as temporary:
        contents = make(temporary)
        note = {
            "size": temporary.stat().st_size,
            "sha256": _sha256(temporary),
            "signature": contents.signature,
        }
    write_atomic(file.with_suffix(".json"), json.dumps(note).encode())
    return Entry(file, contents.signature, fresh=True)


def trim(kept: set[Path], limit: int = LIMIT_BYTES) -> None:
    """Drop the segments used longest ago, never those of the render that has just ended."""
    files = [(path.stat(), path) for path in folder().glob("*/*.mov")]
    total = sum(stat.st_size for stat, _path in files)
    for stat, path in sorted(files, key=lambda item: item[0].st_mtime):
        if total <= limit:
            return
        if path not in kept:
            path.with_suffix(".json").unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            total -= stat.st_size
