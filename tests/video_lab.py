"""Synthetic video whose every frame carries its own number in its pixels.

The number is 16 vertical bars, one bit each, 8 pixels wide: it survives x264 and is read
back without any library. Comparing lists of numbers catches a lost, a repeated and a swapped
frame, which a count does not.
"""

import subprocess
from array import array
from pathlib import Path

from cadrika.platform.tools import find_tools

WIDTH, HEIGHT, BITS = 128, 32, 16
BARS = r"geq=lum='if(mod(floor(N/pow(2\,floor(X/8)))\,2)\,235\,16)':cb=128:cr=128"
FFMPEG = [find_tools().ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]


def run(command: list) -> bytes:
    done = subprocess.run([str(part) for part in command], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-2000:]
    return done.stdout


def numbered(path: Path, rate: str, seconds: int) -> Path:
    """Numbered frames beside white noise, with B-frames and a key frame every 60."""
    run(
        [
            *FFMPEG,
            *("-f", "lavfi", "-i", f"color=black:s={WIDTH}x{HEIGHT}:r={rate}:d={seconds}"),
            *("-f", "lavfi", "-i", f"anoisesrc=r=48000:d={seconds}:a=0.3:seed=7"),
            *("-vf", BARS, "-c:v", "libx264", "-preset", "veryfast", "-crf", "12"),
            *("-g", "60", "-bf", "3", "-pix_fmt", "yuv420p", "-threads", "2"),
            *("-c:a", "aac", "-aac_coder", "fast", "-b:a", "128k", path),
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
    """The sound as 16-bit stereo at 48 kHz, interleaved."""
    raw = run([*FFMPEG, "-i", path, "-map", "0:a:0", "-ac", "2", "-f", "s16le", "-"])
    return array("h", raw)
