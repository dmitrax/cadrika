"""A clip becomes a segment: one filter graph, one ffmpeg, one file with PCM sound."""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from cadrika.core import time
from cadrika.core.model import Canvas, Clip
from cadrika.core.time import Rate
from cadrika.core.tools import Source
from cadrika.ffmpeg.run import ffmpeg, seconds


@dataclass(frozen=True)
class Segment:
    """Whole frames and samples only: `out_start` is where the clip begins on the sheet."""

    source: Source
    clip: Clip
    out_start: int
    rate: Rate
    canvas: Canvas

    @property
    def samples(self) -> int:
        end = self.out_start + self.clip.out_frames
        return time.frame_to_sample(end, self.rate) - time.frame_to_sample(
            self.out_start, self.rate
        )


def timescale(rate: Rate) -> int:
    """Ticks per second of the picture. One tick a frame would be too coarse for 30/1."""
    return rate[0] if rate[1] > 1 else rate[0] * 1000


def graph(segment: Segment) -> str:
    scale = timescale(segment.rate)
    step = scale * segment.rate[1] // segment.rate[0]
    width, height = segment.canvas.width, segment.canvas.height
    picture = (
        f"[0:v:0]trim=end_frame={segment.clip.out_frames},"
        f"settb=1/{scale},setpts=N*{step},"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:-1:-1,setsar=1,format=yuv420p[v]"
    )
    if segment.source.audio is None:
        head = "anullsrc=r=48000:cl=stereo,"
        first = 0
    else:
        head = "[1:a:0]aformat=channel_layouts=stereo,"
        first = _audio_entry(segment)[1]
    sound = (
        f"{head}atrim=start_sample={first}:end_sample={first + segment.samples},"
        f"asetpts=PTS-STARTPTS,apad=whole_len={segment.samples},aformat=sample_fmts=s16[a]"
    )
    return f"{picture};\n{sound}\n"


def _audio_entry(segment: Segment) -> tuple[int, int]:
    """A whole second to seek to, and the sample to start from after it."""
    return divmod(time.ticks_to_sample(segment.clip.src_in), time.SAMPLE_RATE)


def inputs(segment: Segment) -> list[str | Path]:
    # Half a frame early: the wanted frame is the first one after the point, whatever the
    # rounding of its stamp in the file.
    half = Fraction(time.frame_ticks(segment.rate), 2)
    start = (segment.clip.src_in - half) / time.TICKS
    arguments: list[str | Path] = ["-ss", seconds(start)] if start > 0 else []
    arguments += ["-i", segment.source.video]
    if segment.source.audio is not None:
        arguments += ["-ss", str(_audio_entry(segment)[0]), "-i", segment.source.audio]
    return arguments


def encoding(rate: Rate) -> list[str]:
    """The same for every segment of a sheet, or they do not join."""
    gop = 2 * time.half_up(Fraction(*rate))
    return [
        *("-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"),
        *("-g", str(gop), "-flags", "+cgop", "-threads", "2"),
        *("-fps_mode", "passthrough", "-video_track_timescale", str(timescale(rate))),
        *("-c:a", "pcm_s16le", "-ar", str(time.SAMPLE_RATE)),
    ]


def render(segment: Segment, target: Path) -> None:
    text = target.with_suffix(".graph")
    text.write_text(graph(segment), encoding="utf-8", newline="\n")
    ffmpeg(
        [
            *inputs(segment),
            *("-/filter_complex", text, "-map", "[v]", "-map", "[a]"),
            *encoding(segment.rate),
            target,
        ]
    )
