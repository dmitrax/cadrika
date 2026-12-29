"""Bringing files into a project, and the files a render reads instead of them.

The original is never changed. What is made from it lies in the cache of the machine and is
made again when it is missing: after a move to another machine, or when the cache was emptied.
"""

from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Media, MediaFile, Member, Project, Recording, new_id
from cadrika.core.tools import Arguments, JobContext, Module, Source, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg
from cadrika.ffmpeg.streams import count
from cadrika.media import index
from cadrika.media.probe import Probed, probe
from cadrika.platform import paths
from cadrika.platform.files import replacing

# Raised when the same file begins to give other derived files.
VERSION = 1

VOICE_RATE = 16_000


def _folder(sha256: str) -> Path:
    return paths.cache_dir() / "media" / f"{sha256}-v{VERSION}"


def _sound(original: Path, sha256: str, channels: int, monitor: Monitor) -> Path:
    """The whole sound at 48 kHz, its first sample at time zero of the file.

    A render cuts it by the number of a sample: entering compressed sound in the middle gives
    other samples for a while. Silence fills a late start and holes; without the lowered limit
    ffmpeg closes a hole of up to 0.1 s without a word, and the rest moves.
    """
    target = _folder(sha256) / "audio.wav"
    if not target.exists():
        fill = f"aresample={time.SAMPLE_RATE}:async=1:min_hard_comp=0.001:first_pts=0"
        with replacing(target) as temporary:
            # Every render works with two channels, and more than two are mixed down once, here.
            mixed = ["-ac", "2"] if channels > 2 else []
            ffmpeg(
                [
                    *("-i", original, "-map", "0:a:0", "-af", fill, *mixed),
                    *("-c:a", "pcm_s16le", "-rf64", "auto", temporary),
                ],
                counts="out_time_us",
                monitor=monitor,
            )
    return target


def _picture(original: Path, sha256: str, rate: time.Rate, monitor: Monitor) -> Path:
    """The picture on a constant grid from time zero, holes and a late start held.

    Only the `fps` filter makes a grid. The encoder's own way is late by several frames, and
    a seek into a held frame gives the next one, so a render must never see such a file.
    """
    target = _folder(sha256) / f"video-{rate[0]}-{rate[1]}.mov"
    if not target.exists():
        with replacing(target) as temporary:
            ffmpeg(
                [
                    *("-i", original, "-map", "0:V:0", "-an"),
                    *("-vf", f"fps={rate[0]}/{rate[1]}:start_time=0,format=yuv420p"),
                    *("-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast"),
                    *("-crf", "12", "-g", "60"),
                    *("-video_track_timescale", str(time.timescale(rate))),
                    temporary,
                ],
                monitor=monitor,
            )
    return target


def source(media: Media, folder: Path, monitor: Monitor) -> Source:
    """What `render` reads. Handed to it by `cadrika.app`."""
    file = media.files[0]
    inside = [folder / file.path] if file.path else []
    original = index.find(file.sha256, inside)
    if original is None:
        raise CadrikaError(
            "media_missing",
            f"{file.name} is not found on this machine, or it has changed",
            hint="media.locate with the file or its folder",
            details=[{"media": media.id, "name": file.name, "sha256": file.sha256}],
        )
    rate, conform = media.grid.rate, media.grid.conform
    return Source(
        identity=f"{file.sha256} v{VERSION} {f'on {rate[0]}/{rate[1]}' if conform else 'as it is'}",
        video=_picture(original, file.sha256, rate, monitor) if conform else original,
        audio=_sound(original, file.sha256, media.audio.channels, monitor) if media.audio else None,
    )


def voice(media: Media, context: JobContext) -> Path:
    """The sound for those that listen to speech: one channel at 16 kHz, on the same clock."""
    monitor = Monitor.of(context)
    file = media.files[0]
    target = _folder(file.sha256) / "voice.wav"
    if not target.exists():
        sound = source(media, context.folder, monitor).audio
        with replacing(target) as temporary:
            ffmpeg(
                [
                    *("-i", sound, "-ac", "1", "-ar", str(VOICE_RATE)),
                    *("-c:a", "pcm_s16le", "-rf64", "never", temporary),
                ],
                counts="out_time_us",
                monitor=monitor,
            )
    return target


def _absolute(text: str) -> str:
    """Made whole where it is asked: a worker has a folder of its own."""
    return str(Path(text).expanduser().absolute())


Place = Annotated[str, AfterValidator(_absolute)]


class Add(Arguments):
    path: Place


def add(context: JobContext, arguments: Add) -> dict:
    path = Path(arguments.path).resolve()
    if not path.is_file():
        raise CadrikaError("no_file", f"no file {arguments.path}")
    monitor = Monitor.of(context)
    sha256 = index.sum_of(path)
    if known := _already_there(context.project(), sha256):
        return known
    probed = probe(path)
    if probed.audio:
        _sound(path, sha256, probed.audio.channels, monitor)
    media = _describe(path, sha256, probed, context.folder)
    if probed.grid.conform:
        made = _picture(path, sha256, probed.grid.rate, monitor)
        media.src_duration = count(made) * time.frame_ticks(probed.grid.rate)
    recording = Recording(id=new_id("rec"), name=path.stem, members=[Member(media_id=media.id)])

    def edit(project: Project) -> dict:
        project.media[media.id] = media
        project.recordings[recording.id] = recording
        return _answer(media, recording)

    return context.commit(edit)


def _describe(path: Path, sha256: str, probed: Probed, folder: Path) -> Media:
    inside = path.is_relative_to(folder.resolve())
    file = MediaFile(
        sha256=sha256,
        size=path.stat().st_size,
        name=path.name,
        path=path.relative_to(folder.resolve()).as_posix() if inside else None,
    )
    return Media(id=new_id("media"), files=[file], **vars(probed))


def _already_there(project: Project, sha256: str) -> dict | None:
    for recording in project.recordings.values():
        media = project.media[recording.members[0].media_id]
        if len(recording.members) == 1 and media.files[0].sha256 == sha256:
            return {"revision": project.revision, "changed": False, **_answer(media, recording)}
    return None


def _answer(media: Media, recording: Recording) -> dict:
    rate = media.grid.rate
    answer = {
        "media": media.model_dump(mode="json"),
        "recording": recording.model_dump(mode="json"),
        "length": time.format_clock(media.src_duration),
    }
    if media.grid.conform:
        shown = f"{rate[0] / rate[1]:.2f}".rstrip("0").rstrip(".")
        answer["grid"] = (
            f"the frames do not come at a constant rate: put on {shown} a second, please check"
            if media.grid.chosen == "nearest"
            else f"the picture begins later than the sound: held from the start at {shown} a second"
        )
    return answer


class Locate(Arguments):
    path: Place
    """a file, or a folder to look through"""


def locate(project: Project, arguments: Locate) -> dict:
    """Look for the files of a project by their sums, whatever their names are now."""
    place = Path(arguments.path).resolve()
    if not place.exists():
        raise CadrikaError("no_file", f"nothing at {arguments.path}")
    wanted = {media.files[0].sha256: media for media in project.media.values()}
    sizes = {media.files[0].size for media in wanted.values()}
    found = {}
    for path in [place] if place.is_file() else sorted(place.rglob("*")):
        if path.is_file() and path.stat().st_size in sizes:
            media = wanted.get(index.sum_of(path))
            if media:
                found[media.id] = str(path)
    missing = [
        {"media": media.id, "name": media.files[0].name}
        for media in wanted.values()
        if media.id not in found and index.find(media.files[0].sha256, []) is None
    ]
    return {"found": found, "missing": missing}


MODULE = Module(
    "media",
    (
        Tool("media.add", "Bring a file into the project", "job", Add, add, changes=True),
        Tool(
            "media.locate", "Find the files of the project on this machine", "read", Locate, locate
        ),
    ),
)
