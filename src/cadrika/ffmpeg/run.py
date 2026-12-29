"""Running ffmpeg and ffprobe. An exit code of 0 is not a success yet: see `verify`."""

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal

from cadrika.core.errors import CadrikaError
from cadrika.core.tools import JobContext
from cadrika.platform import process
from cadrika.platform.tools import checked_tools

QUIET = ["-hide_banner", "-nostdin", "-nostats", "-loglevel", "warning"]
STALL_SECONDS = 60.0
POLL_SECONDS = 0.1

# ffmpeg reads what is left of a broken file and exits with 0. Only its words tell.
BROKEN_INPUT = re.compile(
    r"File ended prematurely|partial file|Truncat|truncated|moov atom not found"
    r"|Invalid data found when processing input|error while decoding|corrupt",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Monitor:
    """How the caller follows a run and stops it."""

    progress: Callable[[int], None] = lambda _value: None
    cancelled: Callable[[], bool] = lambda: False
    started: Callable[[int], None] = lambda _pid: None

    @classmethod
    def of(cls, context: JobContext) -> Monitor:
        """For work whose length is not known: it can be stopped, and that is all."""
        return cls(cancelled=context.cancelled, started=context.started)


SILENT = Monitor()


def seconds(value: Fraction) -> str:
    """The one way a time becomes an argument. With three digits ffmpeg loses a frame."""
    return f"{float(value):.6f}"


def ffmpeg(
    arguments: list[str | Path],
    *,
    counts: Literal["frame", "out_time_us"] = "frame",
    monitor: Monitor = SILENT,
    stall: float = STALL_SECONDS,
    folder: Path | None = None,
) -> None:
    """Run ffmpeg to its end, or kill it when `counts` stops growing.

    A hung encoder keeps a core busy and may go on printing progress, so neither the load nor
    the arrival of lines says anything: only the number does. `out_time_us` is for sound alone,
    where there are no frames. `folder` is where the program runs, for a filter that writes a
    file by its bare name.
    """
    reached = -1

    def read(line: str) -> None:
        nonlocal reached
        name, _, value = line.partition("=")
        if name == counts and value.strip().isdigit():
            reached = int(value)

    child = process.Child(
        [checked_tools().ffmpeg, *QUIET, "-progress", "pipe:1", "-y", *arguments], read, folder
    )
    monitor.started(child.pid)
    seen, since = -1, time.monotonic()
    try:
        while (code := child.wait(POLL_SECONDS)) is None:
            if monitor.cancelled():
                child.stop()
                raise CadrikaError("cancelled", "stopped on request")
            now = time.monotonic()
            if reached > seen:
                seen, since = reached, now
                monitor.progress(seen)
            elif now - since > stall:
                child.kill()
                raise CadrikaError(
                    "ffmpeg_hung", f"no progress for {stall:g} s at {counts} {max(seen, 0)}"
                )
    finally:
        # Whatever ended the loop, the child does not outlive it.
        child.kill()
    if code:
        raise CadrikaError("ffmpeg_failed", f"ffmpeg exited with {code}: {child.err[-4000:]}")
    if broken := BROKEN_INPUT.search(child.err):
        raise CadrikaError(
            "broken_input", f"ffmpeg read a damaged file ({broken[0]}): {child.err[-4000:]}"
        )


def _ffprobe(form: str, arguments: list[str | Path]) -> bytes:
    done = process.run([checked_tools().ffprobe, "-v", "error", "-of", form, *arguments])
    if done.code:
        raise CadrikaError("unreadable_media", f"ffprobe: {done.err.strip()[-2000:]}")
    return done.out


def ffprobe(arguments: list[str | Path]) -> dict:
    return json.loads(_ffprobe("json", arguments))


def ffprobe_lines(arguments: list[str | Path]) -> list[str]:
    """For hundreds of thousands of packets: one line each, fields after commas."""
    return _ffprobe("csv=p=0", arguments).decode().split()
