"""A clip becomes a segment: one filter graph, one ffmpeg, one file with the picture alone."""

import functools
import shutil
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Canvas, Clip
from cadrika.core.time import Rate
from cadrika.core.tools import Source
from cadrika.ffmpeg.run import SILENT, Monitor, ffmpeg, seconds
from cadrika.ffmpeg.streams import Contents, verify
from cadrika.platform.tools import Tools, checked_tools
from cadrika.render import cache, layers
from cadrika.render.layers import Layers
from cadrika.render.lettering import FILTER, Lettering

# Raised when the same arguments begin to mean another picture or sound.
VERSION = 2


@dataclass(frozen=True)
class Look:
    """How a picture is scaled and encoded: quickly for a look, or well for the viewer."""

    preset: str
    crf: int
    scaler: str


DRAFT = Look("veryfast", 20, "bicubic")
FINAL = Look("medium", 21, "lanczos")


@dataclass(frozen=True)
class Segment:
    """Whole frames and samples only: `out_start` is where the clip begins on the sheet."""

    source: Source
    clip: Clip
    out_start: int
    rate: Rate
    canvas: Canvas
    look: Look = DRAFT
    layers: Layers | None = None
    size: tuple[int, int] = (0, 0)
    lettering: Lettering | None = None

    @property
    def samples(self) -> int:
        end = self.out_start + self.clip.out_frames
        return time.frame_to_sample(end, self.rate) - time.frame_to_sample(
            self.out_start, self.rate
        )


def graph(segment: Segment) -> str:
    made = _graph(segment)
    if segment.lettering is None:
        return made
    # Over everything else, on frames that are numbered from the beginning of the segment.
    return f"{made.removesuffix('[v]\n')}{FILTER}[v]\n"


def _graph(segment: Segment) -> str:
    scale = time.timescale(segment.rate)
    step = scale * segment.rate[1] // segment.rate[0]
    width, height = segment.canvas.width, segment.canvas.height
    start = f"trim=end_frame={segment.clip.out_frames},settb=1/{scale},setpts=N*{step}"
    fit = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags={segment.look.scaler},"
        f"pad={width}:{height}:-1:-1,setsar=1"
    )
    if segment.layers is None:
        # Square pixels first, or a stretched picture stays stretched.
        return f"[0:V:0]{start},scale=iw*sar:ih,{fit},format=yuv420p[v]\n"
    # The layers count time in their own way: the frames are numbered again.
    end = (
        f"format=yuv420p,trim=end_frame={segment.clip.out_frames},settb=1/{scale},"
        f"setpts=N*{step},{layers.colours(segment.source.video)}"
    )
    made = layers.lines(segment.layers, start, fit, end, segment.size, segment.canvas, segment.rate)
    return ";\n".join(made) + "\n"


def inputs(segment: Segment, video: str | Path, art: str | Path | None) -> list[str | Path]:
    # Half a frame early: the wanted frame is the first one after the point, whatever the
    # rounding of its stamp in the file.
    half = Fraction(time.frame_ticks(segment.rate), 2)
    start = (segment.clip.src_in - half) / time.TICKS
    over = ["-i", art] if art else []
    return [*(["-ss", seconds(start)] if start > 0 else []), "-i", video, *over]


def encoding(rate: Rate, look: Look) -> list[str]:
    """The same for every segment of a sheet, or they do not join."""
    gop = 2 * time.half_up(Fraction(*rate))
    return [
        *("-c:v", "libx264", "-preset", look.preset, "-crf", str(look.crf)),
        *("-pix_fmt", "yuv420p", "-g", str(gop), "-flags", "+cgop", "-threads", "2"),
        *("-fps_mode", "passthrough", "-video_track_timescale", str(time.timescale(rate))),
    ]


@functools.cache
def fingerprint(_tools: Tools, rate: Rate, look: Look) -> str:
    """What the encoder makes of a few known frames.

    `ffmpeg -version` does not name the version of x264, which is a package of its own on
    Debian: after an upgrade the same arguments give other bytes.
    """
    with tempfile.TemporaryDirectory(prefix="cadrika-") as folder:
        target = Path(folder) / "hash"
        picture = f"testsrc2=s=128x64:r={rate[0]}/{rate[1]}"
        ffmpeg(
            [
                *("-f", "lavfi", "-i", picture, "-frames:v", "10", *encoding(rate, look)),
                *("-f", "hash", "-hash", "sha256", target),
            ]
        )
        return target.read_text(encoding="utf-8").strip()


def key(segment: Segment) -> str:
    tools = checked_tools()
    scene = segment.layers.scene if segment.layers else None
    art = f"ART {scene.art.sha256}" if scene and scene.art else None
    # Only where there are any: what was rendered before keeps its key.
    written = segment.lettering
    more = {"letters": [written.text, [item[1] for item in written.fonts]]} if written else {}
    return cache.key_of(
        {
            **more,
            "version": VERSION,
            "source": segment.source.identity,
            "inputs": inputs(segment, "VIDEO", art),
            "graph": graph(segment),
            "encoding": encoding(segment.rate, segment.look),
            "frames": segment.clip.out_frames,
            "ffmpeg": tools.build,
            "encoder": fingerprint(tools, segment.rate, segment.look),
        }
    )


def render(segment: Segment, target: Path, monitor: Monitor = SILENT) -> Contents:
    # Always a file, on every system: a command line has a limit on its length.
    text = target.with_suffix(".graph")
    text.write_text(graph(segment), encoding="utf-8", newline="\n")
    beside = target.with_suffix(".letters") if segment.lettering else None
    try:
        if beside:
            segment.lettering.lay(beside)
        ffmpeg(
            [
                # Not in the key: they change the load of the machine and not one byte.
                *("-filter_complex_threads", "2", "-threads", "2"),
                *inputs(segment, segment.source.video, segment.layers and segment.layers.art),
                *("-/filter_complex", text, "-map", "[v]"),
                *encoding(segment.rate, segment.look),
                target,
            ],
            monitor=monitor,
            folder=beside,
        )
        return verify(target, segment.clip.out_frames, None)
    except CadrikaError as error:
        error.details.append({"clip": segment.clip.id, "graph": graph(segment)})
        raise
    finally:
        text.unlink()
        if beside:
            shutil.rmtree(beside, ignore_errors=True)
