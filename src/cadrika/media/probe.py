"""What a file is: read from the stamps of all its packets, not from what its header says.

Time zero is the start of the container, as `-ss` counts it.
"""

import itertools
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from statistics import median

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import AudioStream, Grid, VideoStream
from cadrika.core.time import Rate
from cadrika.ffmpeg.run import ffprobe, ffprobe_lines

# Containers like Matroska round a stamp to a millisecond.
JITTER = Fraction(1, 1000)


@dataclass(frozen=True)
class Probed:
    video: VideoStream
    audio: AudioStream | None
    grid: Grid
    src_duration: int


def probe(path: Path) -> Probed:
    found = ffprobe(["-show_format", "-show_streams", path])
    if "mpegts" in found["format"]["format_name"].split(","):
        raise CadrikaError(
            "repack_first",
            f"{path.name} is MPEG-TS, where a seek misses by whole groups of frames",
            hint="ffmpeg -i in.ts -c copy out.mkv, then add out.mkv",
        )
    streams = found.get("streams", [])
    # A cover picture is a stream of video too, of one frame.
    pictures = [
        stream
        for stream in streams
        if stream["codec_type"] == "video" and not stream["disposition"]["attached_pic"]
    ]
    sounds = [stream for stream in streams if stream["codec_type"] == "audio"]
    if not pictures:
        raise CadrikaError("no_picture", f"{path.name} has no moving picture")
    picture = pictures[0]
    zero = Fraction(found["format"].get("start_time") or 0)
    stamps = _stamps(path, picture, zero)
    if len(stamps) < 2:
        raise CadrikaError("no_picture", f"{path.name} has less than two frames")
    grid = _grid(stamps, _rate(picture.get("avg_frame_rate")), Fraction(picture["time_base"]))
    step = Fraction(grid.rate[1], grid.rate[0])
    ticks = [time.ticks_up(stamp) for stamp in stamps]
    end = stamps[-1] + step
    width, height = _shown_size(picture)
    return Probed(
        video=VideoStream(
            codec=picture["codec_name"],
            width=width,
            height=height,
            rate=_rate(picture.get("avg_frame_rate")),
            src_start=max(0, ticks[0]),
            src_duration=time.ticks_up(end - stamps[0]),
            src_longest_gap=max(b - a for a, b in itertools.pairwise(ticks)),
        ),
        audio=_sound(sounds[0], zero, found["format"]) if sounds else None,
        grid=grid,
        src_duration=time.half_up(end / step) * time.frame_ticks(grid.rate),
    )


def _rate(text: str | None) -> Rate | None:
    numerator, _, denominator = (text or "0/0").partition("/")
    if not int(numerator) or not int(denominator or 1):
        return None
    return Fraction(int(numerator), int(denominator or 1)).as_integer_ratio()


def _stamps(path: Path, picture: dict, zero: Fraction) -> list[Fraction]:
    """When each frame is shown, in that order. Nothing is decoded."""
    lines = ffprobe_lines(
        [
            *("-select_streams", str(picture["index"])),
            *("-show_entries", "packet=pts,flags", path),
        ]
    )
    base = Fraction(picture["time_base"])
    stamps = []
    for line in lines:
        fields = line.split(",")
        if "D" in fields[1]:
            continue  # Outside the edit list: decoded, never shown.
        if not fields[0].lstrip("-").isdigit():
            raise CadrikaError(
                "no_stamps",
                f"{path.name} has frames without a time",
                hint="repack it: ffmpeg -fflags +genpts -i in -c copy out.mkv",
            )
        stamps.append(int(fields[0]) * base - zero)
    return sorted(stamps)


def _grid(stamps: list[Fraction], declared: Rate | None, base: Fraction) -> Grid:
    """The rate every frame fits, or the nearest one to put the file on."""
    allowed = max(JITTER, base)
    fits = [
        rate
        for rate in time.RATES
        if all(
            abs(stamp - stamps[0] - Fraction(number * rate[1], rate[0])) <= allowed
            for number, stamp in enumerate(stamps)
        )
    ]
    if fits:
        # A clip of a second fits both 30 and 30000/1001: then the header decides.
        wanted = Fraction(*declared) if declared else Fraction(*fits[-1])
        rate = min(fits, key=lambda rate: abs(Fraction(*rate) - wanted))
        return Grid(rate=rate, chosen="declared", conform=stamps[0] > allowed)
    step = median(b - a for a, b in itertools.pairwise(stamps))
    rate = time.nearest_rate(1 / step if step else Fraction(*(declared or (30, 1))))
    return Grid(rate=rate, chosen="nearest", conform=True)


def _shown_size(picture: dict) -> tuple[int, int]:
    """As a player shows it: with its pixels square and the turn of the camera applied."""
    width, height = picture["width"], picture["height"]
    numerator, _, denominator = picture.get("sample_aspect_ratio", "1:1").partition(":")
    if int(numerator) and int(denominator):
        width = time.half_up(Fraction(width * int(numerator), int(denominator)))
    turns = [side.get("rotation", 0) for side in picture.get("side_data_list", [])]
    if any(turn % 180 for turn in turns):
        width, height = height, width
    # yuv420p has one colour for two pixels each way.
    return max(2, width - width % 2), max(2, height - height % 2)


def _sound(sound: dict, zero: Fraction, container: dict) -> AudioStream:
    start = Fraction(sound.get("start_time") or 0) - zero
    length = Fraction(sound.get("duration") or container.get("duration") or 0)
    return AudioStream(
        codec=sound["codec_name"],
        sample_rate=int(sound["sample_rate"]),
        channels=sound["channels"],
        src_start=max(0, time.ticks_up(start)),
        src_duration=time.ticks_up(length),
    )
