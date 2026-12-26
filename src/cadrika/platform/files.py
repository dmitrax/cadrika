"""Files that are either whole or not there, and one writer at a time."""

import os
import secrets
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

BUSY_SECONDS = 5.0


def _patiently(action, *arguments) -> None:
    """On Windows a file somebody reads can be neither replaced nor removed, usually for a
    moment: a reader, an indexer, an antivirus. Elsewhere the first attempt decides."""
    deadline = time.monotonic() + (BUSY_SECONDS if sys.platform == "win32" else 0)
    pause = 0.005
    while True:
        try:
            action(*arguments)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(pause)
        # Short pauses to the end: a file that is read again and again is free for moments.
        pause = min(pause * 2, 0.02)


def replace(source: Path, target: Path) -> None:
    _patiently(os.replace, source, target)


@contextmanager
def replacing(target: Path) -> Iterator[Path]:
    """A path next to the target. It takes the target's place only when the block succeeds."""
    target.parent.mkdir(parents=True, exist_ok=True)
    # The suffix stays last: ffmpeg chooses the container by it.
    temporary = target.with_name(f".{target.stem}.{secrets.token_hex(4)}{target.suffix}")
    try:
        yield temporary
        replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _sync_folder(folder: Path) -> None:
    """The name of a file is written with its folder. Windows cannot be asked to do it."""
    if sys.platform == "win32":
        return
    handle = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def write_atomic(target: Path, data: bytes) -> None:
    with replacing(target) as temporary, open(temporary, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    _sync_folder(target.parent)


def append(target: Path, data: bytes) -> None:
    """On disk when this returns."""
    with open(target, "ab") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def cut_off(target: Path, size: int) -> None:
    with open(target, "r+b") as file:
        file.truncate(size)
        os.fsync(file.fileno())


@contextmanager
def locked(path: Path, seconds: float) -> Iterator[bool]:
    """Yields False when somebody else held the lock all that time.

    The system drops the lock when its holder dies, so a crash leaves nothing to clean.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + seconds
    with open(path, "a+b") as file:
        while not (taken := _try_lock(file)) and time.monotonic() < deadline:
            time.sleep(0.02)
        try:
            yield taken
        finally:
            if taken:
                _unlock(file)


def _try_lock(file) -> bool:
    try:
        if sys.platform == "win32":
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(file) -> None:
    if sys.platform == "win32":
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(file, fcntl.LOCK_UN)
