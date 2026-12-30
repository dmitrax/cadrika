"""Rendered segments, found by a hash of everything that shapes their bytes.

Not in the key: the id of a clip, its place on the sheet, any path. Only a checked segment
gets in, and one that changed on disk is rendered again.
"""

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cadrika.core.errors import CadrikaError
from cadrika.core.tools import Arguments, Module, Tool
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


def sum_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


# Everything here is made again when it is needed: sound and pictures of the originals,
# rendered segments, where the faces are, single frames, and what a render that died has
# left behind.
KINDS = ("media", "segments", "faces", "frames", "work")


def _weigh(kind: str) -> dict:
    files = [path for path in (paths.cache_dir() / kind).rglob("*") if path.is_file()]
    return {"files": len(files), "bytes": sum(path.stat().st_size for path in files)}


class Show(Arguments):
    pass


class Clear(Arguments):
    what: Literal["all", "media", "segments", "faces", "frames", "work"] = "all"
    yes: bool = False
    """really do it; without it the answer only tells what would go"""


def module(running: Callable[[], list[str]]) -> Module:
    def show(_arguments: Show) -> dict:
        return {"folder": str(paths.cache_dir()), **{kind: _weigh(kind) for kind in KINDS}}

    def clear(arguments: Clear) -> dict:
        kinds = KINDS if arguments.what == "all" else (arguments.what,)
        going = {kind: _weigh(kind) for kind in kinds}
        if arguments.yes:
            if jobs := running():
                raise CadrikaError(
                    "busy", "a job may be using the cache", retryable=True, details=[{"jobs": jobs}]
                )
            for kind in kinds:
                shutil.rmtree(paths.cache_dir() / kind, ignore_errors=True)
        return {"cleared": arguments.yes, **going}

    return Module(
        "cache",
        (
            Tool("cache.show", "What this machine keeps to render faster", "system", Show, show),
            Tool("cache.clear", "Empty it: all of it is made again", "system", Clear, clear),
        ),
    )
