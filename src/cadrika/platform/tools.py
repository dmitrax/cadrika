"""Which ffmpeg the engine runs."""

import shutil
from dataclasses import dataclass
from pathlib import Path

from cadrika.core.errors import CadrikaError


@dataclass(frozen=True)
class Tools:
    ffmpeg: Path
    ffprobe: Path


def find_tools() -> Tools:
    found = [shutil.which(name) for name in ("ffmpeg", "ffprobe")]
    if None in found:
        raise CadrikaError("ffmpeg_missing", "ffmpeg or ffprobe is not installed")
    return Tools(*(Path(path) for path in found))
