"""Media: what a file is, and the files a render reads instead of it."""

import hashlib
import json
from fractions import Fraction
from pathlib import Path

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import (
    AudioStream,
    Grid,
    Media,
    MediaFile,
    Member,
    Project,
    Recording,
    VideoStream,
    new_id,
)
from cadrika.core.tools import Arguments, JobContext, Module, Source, Tool
from cadrika.ffmpeg.run import ffmpeg, ffprobe
from cadrika.platform import paths
from cadrika.platform.files import replacing, write_atomic


def sha256_of(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def probe(path: Path) -> Media:
    found = ffprobe(["-show_format", "-show_streams", path])
    streams = {stream["codec_type"]: stream for stream in reversed(found["streams"])}
    if "video" not in streams:
        raise CadrikaError("no_picture", f"{path.name} has no picture")
    video, audio = streams["video"], streams.get("audio")
    duration = int(Fraction(found["format"]["duration"]) * time.TICKS)
    declared = Fraction(video["avg_frame_rate"])
    return Media(
        id=new_id("media"),
        files=[MediaFile(sha256=sha256_of(path), size=path.stat().st_size, name=path.name)],
        src_duration=duration,
        grid=Grid(rate=time.nearest_rate(declared), chosen="declared", conform=False),
        video=VideoStream(
            codec=video["codec_name"],
            width=video["width"],
            height=video["height"],
            rate=declared.as_integer_ratio(),
            src_duration=duration,
        ),
        audio=audio
        and AudioStream(
            codec=audio["codec_name"],
            sample_rate=int(audio["sample_rate"]),
            channels=audio["channels"],
            src_duration=duration,
        ),
    )


def _place(media: Media) -> Path:
    return paths.cache_dir() / "media" / media.files[0].sha256


def prepare(media: Media, original: Path) -> None:
    folder = _place(media)
    if media.audio:
        # Cut by sample number later: entering compressed sound in the middle is not exact.
        with replacing(folder / "audio.wav") as wav:
            ffmpeg(
                ["-i", original, "-map", "0:a:0", "-ar", str(time.SAMPLE_RATE), wav],
                counts="out_time_us",
            )
    write_atomic(folder / "place.json", json.dumps({"path": str(original)}).encode())


def source(media: Media) -> Source:
    """What `render` reads. Handed to it by `cadrika.app`."""
    folder = _place(media)
    try:
        original = Path(json.loads((folder / "place.json").read_bytes())["path"])
    except FileNotFoundError:
        raise CadrikaError(
            "media_missing", f"{media.files[0].name} is not known on this machine"
        ) from None
    return Source(media, original, folder / "audio.wav" if media.audio else None)


class Add(Arguments):
    path: str


def add(context: JobContext, arguments: Add) -> dict:
    path = Path(arguments.path).resolve()
    if not path.is_file():
        raise CadrikaError("no_file", f"no file {arguments.path}")
    media = probe(path)
    prepare(media, path)
    recording = Recording(id=new_id("rec"), name=path.stem, members=[Member(media_id=media.id)])

    def edit(project: Project) -> dict:
        project.media[media.id] = media
        project.recordings[recording.id] = recording
        return {
            "media": media.model_dump(mode="json"),
            "recording": recording.model_dump(mode="json"),
        }

    return context.commit(edit)


MODULE = Module("media", (Tool("media.add", "Bring a file into the project", "job", Add, add),))
