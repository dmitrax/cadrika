"""Synthetic video whose every frame carries its own number in its pixels.

The number is 16 vertical bars, one bit each, 8 pixels wide: it survives x264 and is read
back without any library. Comparing lists of numbers catches a lost, a repeated and a swapped
frame, which a count does not.
"""

import subprocess
from array import array
from fractions import Fraction
from pathlib import Path

from cadrika.platform.tools import find_tools

WIDTH, HEIGHT, BITS = 128, 32, 16
BARS = r"geq=lum='if(mod(floor(N/pow(2\,floor(X/8)))\,2)\,235\,16)':cb=128:cr=128"
FFMPEG = [find_tools().ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]


def run(command: list) -> bytes:
    done = subprocess.run([str(part) for part in command], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-2000:]
    return done.stdout


def numbered(
    path: Path,
    rate: str = "30",
    seconds: int = 6,
    *,
    drop: str = "",
    picture_at: float = 0,
    sound_at: float = 0,
    sound: str = "stereo",
    extra: tuple = (),
) -> Path:
    """Numbered frames beside white noise, with B-frames and a key frame every 60.

    `drop` is a condition on `n`: those frames are missing, and the one before them is held.
    """
    bars = f"{BARS},select='not({drop})'" if drop else BARS
    command = [
        *(*FFMPEG, "-itsoffset", str(picture_at)),
        *("-f", "lavfi", "-i", f"color=black:s={WIDTH}x{HEIGHT}:r={rate}:d={seconds}"),
    ]
    if sound:
        noise = f"anoisesrc=r=48000:d={seconds}:a=0.3:seed=7,aformat=channel_layouts={sound}"
        command += ["-itsoffset", str(sound_at), "-f", "lavfi", "-i", noise]
    run(
        [
            *(*command, "-vf", bars, "-fps_mode", "passthrough"),
            *("-c:v", "libx264", "-preset", "veryfast", "-crf", "12"),
            *("-g", "60", "-bf", "3", "-pix_fmt", "yuv420p", "-threads", "2"),
            *("-c:a", "aac", "-aac_coder", "fast", "-b:a", "128k", *extra, path),
        ]
    )
    return path


def numbers(path: Path) -> list[int]:
    raw = run(
        [
            *(*FFMPEG, "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough"),
            *("-f", "rawvideo", "-pix_fmt", "gray", "-"),
        ]
    )
    size = WIDTH * HEIGHT
    row = WIDTH * (HEIGHT // 2)
    return [
        sum(1 << bit for bit in range(BITS) if raw[start + row + bit * 8 + 4] > 125)
        for start in range(0, len(raw), size)
    ]


def samples(path: Path) -> array:
    """The left channel as 16-bit samples at 48 kHz.

    The channel is taken here and not by a filter: on ARM ffmpeg turns decoded sound into whole
    numbers by another rule than its filters do, and every other sample is one lower.
    """
    raw = run(
        [*FFMPEG, "-i", path, "-map", "0:a:0", "-ac", "2", "-ar", "48000", "-f", "s16le", "-"]
    )
    return array("h", raw)[::2]


def stamps(path: Path) -> list[Fraction]:
    """When the frames are shown, exactly as the file has it."""
    found = run(
        [
            *(find_tools().ffprobe, "-v", "error", "-select_streams", "v:0"),
            *("-show_entries", "stream=time_base:packet=pts", "-of", "default=nk=1:nw=1", path),
        ]
    ).split()
    base = Fraction(found[-1].decode())
    return sorted(int(stamp) * base for stamp in found[:-1])


def lag(expected: array, actual: array, at: int, reach: int = 480, window: int = 400) -> int:
    """By how many samples `actual` is late at this place, found by the best match."""

    def distance(shift: int) -> int:
        return sum(
            abs(expected[at + step] - actual[at + step + shift]) for step in range(0, window, 3)
        )

    return min(range(-reach, reach + 1), key=distance)
