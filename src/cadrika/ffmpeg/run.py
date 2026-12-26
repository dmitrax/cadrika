"""Running ffmpeg and ffprobe."""

import json
from fractions import Fraction
from pathlib import Path

from cadrika.core.errors import CadrikaError
from cadrika.platform import process
from cadrika.platform.tools import checked_tools

QUIET = ["-hide_banner", "-nostdin", "-loglevel", "warning"]


def seconds(value: Fraction) -> str:
    """The one way a time becomes an argument. With three digits ffmpeg loses a frame."""
    return f"{float(value):.6f}"


def ffmpeg(arguments: list[str | Path], *, cwd: Path | None = None) -> None:
    done = process.run([checked_tools().ffmpeg, *QUIET, "-y", *arguments], cwd=cwd)
    if done.code:
        raise CadrikaError("ffmpeg_failed", f"ffmpeg exited with {done.code}: {done.err[-4000:]}")


def ffprobe(arguments: list[str | Path]) -> dict:
    done = process.run([checked_tools().ffprobe, "-v", "error", "-of", "json", *arguments])
    if done.code:
        raise CadrikaError("unreadable_media", f"ffprobe: {done.err.strip()[-2000:]}")
    return json.loads(done.out)
