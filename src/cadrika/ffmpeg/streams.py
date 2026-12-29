"""What a file really holds, whatever the exit code of the program that wrote it."""

from dataclasses import dataclass
from pathlib import Path

from cadrika.core.errors import CadrikaError
from cadrika.ffmpeg.run import ffprobe

# Everything that must be equal for two segments to join without encoding. ffmpeg joins
# unequal ones without a word, and the container then describes the first one only.
# The frame rate is not here: a segment of one frame has none to measure.
VIDEO = (
    *("codec_name", "profile", "level", "width", "height", "sample_aspect_ratio", "pix_fmt"),
    *("color_range", "color_space", "color_transfer", "color_primaries", "field_order"),
    *("has_b_frames", "time_base", "extradata_hash"),
)
AUDIO = ("codec_name", "sample_fmt", "sample_rate", "channels", "channel_layout", "time_base")


@dataclass(frozen=True)
class Contents:
    frames: int
    samples: int
    signature: dict


def inspect(path: Path, sound: bool = True) -> Contents:
    """The first picture and the first sound: packets counted, not read from the header."""
    wanted = {*VIDEO, *AUDIO, "codec_type", "nb_read_packets", "start_pts", "duration_ts"}
    streams = ffprobe(
        [
            *("-count_packets", "-show_data_hash", "sha256"),
            *("-show_entries", f"stream={','.join(sorted(wanted))}", path),
        ]
    ).get("streams", [])
    order = [stream["codec_type"] for stream in streams]
    if order != ["video", "audio"][: 1 + sound]:
        wanted = "one picture and one sound" if sound else "one picture alone"
        raise CadrikaError("bad_segment", f"{path.name} holds {order or 'nothing'}, not {wanted}")
    if any(stream.get("start_pts") != 0 for stream in streams):
        raise CadrikaError("bad_segment", f"{path.name} does not start at zero")
    signature = {f"video.{name}": streams[0].get(name) for name in VIDEO}
    if sound:
        signature |= {f"audio.{name}": streams[1].get(name) for name in AUDIO}
    return Contents(
        frames=int(streams[0]["nb_read_packets"]),
        samples=int(streams[1]["duration_ts"]) if sound else 0,
        signature=signature,
    )


def count(path: Path) -> int:
    """Frames of the first picture, counted."""
    found = ffprobe(
        [
            *("-select_streams", "v:0", "-count_packets"),
            *("-show_entries", "stream=nb_read_packets", path),
        ]
    )
    return int(found["streams"][0]["nb_read_packets"])


def verify(path: Path, frames: int, samples: int | None, slack: int = 0) -> Contents:
    """`slack` samples too many are the tail of the last AAC packet, never of PCM. With no
    `samples` there must be no sound at all."""
    found = inspect(path, sound=samples is not None)
    if found.frames != frames:
        raise CadrikaError("bad_segment", f"{path.name}: {found.frames} frames, not {frames}")
    if samples is not None and not samples <= found.samples <= samples + slack:
        raise CadrikaError("bad_segment", f"{path.name}: {found.samples} samples, not {samples}")
    return found


def require_equal(first: dict, other: dict, name: str) -> None:
    different = [field for field in first if first[field] != other.get(field)]
    if different:
        raise CadrikaError(
            "segments_differ", f"{name} does not join the first one: {', '.join(different)}"
        )
