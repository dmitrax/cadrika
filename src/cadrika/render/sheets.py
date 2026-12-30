"""A sheet becomes a film: segments joined without encoding, and one sound over all of it.

A draft is quick and for anybody. A final is for the viewer: only of a sheet a person approved,
with the sound cleaned and levelled. A light copy is made of a final and of nothing else.
"""

import json
import os
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from pydantic import Field

from cadrika.core import approvals, time
from cadrika.core.checks import require_renderable
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Canvas, Media, Project, Sheet
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, JobContext, Module, Source, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg
from cadrika.ffmpeg.streams import inspect, require_equal, verify
from cadrika.platform.files import replacing, write_atomic
from cadrika.render import cache, faces, segments, sound
from cadrika.render.layers import arrange, matrix
from cadrika.render.lettering import page
from cadrika.render.segments import DRAFT, FINAL, Look, Segment

Sources = Callable[[Media, Path, Monitor], Source]

# Samples of one AAC packet; the encoder adds its delay in front and fills the last packet.
AAC_PACKET = 1024
# The coder is named: with its default ffmpeg 9.1 never finishes some mono sound.
AAC = ("-c:a", "aac", "-aac_coder", "fast", "-ar", str(time.SAMPLE_RATE))
LIGHT = ("-c:v", "libx264", "-preset", "slow", "-tune", "animation", "-crf", "30", "-g", "250")


def smaller(canvas: Canvas, height: int) -> Canvas:
    """The same shape with the shorter side no longer than this, never enlarged. Sides are even:
    the colours of a film are kept for two pixels at a time."""
    short = min(canvas.width, canvas.height)
    if short <= height:
        return canvas
    longer = 2 * time.half_up(Fraction(max(canvas.width, canvas.height) * height, 2 * short))
    if canvas.height > canvas.width:
        return Canvas(width=height, height=longer)
    return Canvas(width=longer, height=height)


def plan(
    project: Project,
    sheet: Sheet,
    sources: Sources,
    context: JobContext,
    look: Look = DRAFT,
    height: int | None = None,
) -> list[Segment]:
    require_renderable(project, sheet)
    found: dict[str, Source] = {}
    canvas = smaller(sheet.canvas, height) if height else sheet.canvas
    scenes = [item for item in project.scenes.values() if item.sheet_id == sheet.id]
    seen = []
    if any(window.retouch for scene in scenes for window in scene.windows):
        seen = [face for found in faces.look(project, sheet, sources, context) for face in found]
    planned, start = [], 0
    written = page(project, sheet, context.folder)
    for clip, over in arrange(project, sheet, context.folder):
        media_id = project.recordings[clip.recording_id].members[0].media_id
        if media_id not in found:
            found[media_id] = sources(project.media[media_id], context.folder, Monitor.of(context))
        video = project.media[media_id].video
        size = video.width, video.height
        source = found[media_id]
        if over and over.scene and any(window.retouch for window in over.scene.windows):
            end = clip.src_in + clip.out_frames * time.frame_ticks(sheet.rate)
            over = replace(over, faces=faces.ovals(seen, over.scene, clip.src_in, end))
        said = written.segment(start, clip.out_frames, matrix(source.video)) if written else None
        planned.append(Segment(source, clip, start, sheet.rate, canvas, look, over, size, said))
        start += clip.out_frames
    return planned


def workers() -> int:
    """Each ffmpeg has two threads, and half of the machine is left to its owner."""
    return max(1, min(4, (os.cpu_count() or 2) // 4))


def render_all(
    planned: list[Segment], context: JobContext, failed: threading.Event
) -> list[cache.Entry]:
    """Every segment, a few at a time. The first failure stops the others, and so does `failed`
    when it is set from outside."""
    total = sum(segment.clip.out_frames for segment in planned)
    reached = [0] * len(planned)

    def one(number: int, segment: Segment) -> cache.Entry:
        def progress(frames: int) -> None:
            reached[number] = frames
            context.progress(sum(reached), total)

        monitor = Monitor(progress, lambda: failed.is_set() or context.cancelled(), context.started)
        try:
            if monitor.cancelled():
                raise CadrikaError("cancelled", "stopped on request")
            entry = cache.fetch(
                segments.key(segment), lambda target: segments.render(segment, target, monitor)
            )
        except BaseException:
            failed.set()
            raise
        progress(segment.clip.out_frames)
        return entry

    with ThreadPoolExecutor(workers()) as pool:
        try:
            futures = [pool.submit(one, number, segment) for number, segment in enumerate(planned)]
            errors = [error for future in futures if (error := future.exception())]
        except BaseException:
            # The program is asked to end: the pool waits for its threads, so they end first.
            failed.set()
            raise
    if errors:
        # The one that failed explains more than those it stopped.
        raise next(
            (error for error in errors if getattr(error, "code", "") != "cancelled"), errors[0]
        )
    return [future.result() for future in futures]


def join(
    planned: list[Segment],
    entries: list[cache.Entry],
    track: Path,
    target: Path,
    monitor: Monitor,
) -> None:
    rate = planned[0].rate
    lines = ["ffconcat version 1.0"]
    for segment, entry in zip(planned, entries, strict=True):
        require_equal(entries[0].signature, entry.signature, segment.clip.id)
        length = Fraction(segment.clip.out_frames * rate[1], rate[0])
        # Names from the cache folder: letters, digits and a slash, nothing to quote.
        name = entry.file.relative_to(cache.folder()).as_posix()
        # Without the exact length the joins drift by a tick at rates like 30000/1001.
        lines += [f"file {name}", f"duration {float(length):.9f}"]
    with tempfile.NamedTemporaryFile(
        "w", suffix=".ffconcat", dir=cache.folder(), encoding="utf-8", newline="\n", delete=False
    ) as listing:
        listing.write("\n".join(lines) + "\n")
    try:
        ffmpeg(
            [
                *("-f", "concat", "-i", Path(listing.name), "-i", track),
                *("-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"),
                *(*AAC, "-b:a", "192k", "-movflags", "+faststart"),
                *("-video_track_timescale", str(time.timescale(rate)), target),
            ],
            monitor=monitor,
        )
    finally:
        Path(listing.name).unlink()
    verify(target, *_length(planned), slack=2 * AAC_PACKET)


def _length(planned: list[Segment]) -> tuple[int, int]:
    return (
        sum(segment.clip.out_frames for segment in planned),
        sum(segment.samples for segment in planned),
    )


def _film(
    planned: list[Segment],
    context: JobContext,
    target: Path,
    track: Callable[[Path, Path, Monitor], dict],
) -> tuple[list[cache.Entry], dict]:
    """The picture and the sound at the same time: both are long, and neither needs the other."""
    stopped = threading.Event()
    quiet = Monitor(
        cancelled=lambda: stopped.is_set() or context.cancelled(), started=context.started
    )

    def make_track(folder: Path) -> dict:
        try:
            sound.assemble(sound.pieces(planned), folder / "raw.wav")
            return track(folder / "raw.wav", folder / "track.wav", quiet)
        except BaseException:
            stopped.set()
            raise

    with sound.workspace() as folder, ThreadPoolExecutor(1) as beside:
        making = beside.submit(make_track, folder)
        try:
            entries = render_all(planned, context, stopped)
        except BaseException as error:
            stopped.set()
            # A picture stopped because of the sound: the sound knows why.
            beneath = making.exception()
            if beneath and getattr(error, "code", "") == "cancelled":
                raise beneath from None
            raise
        told = making.result()
        with replacing(target) as temporary:
            join(planned, entries, folder / "track.wav", temporary, Monitor.of(context))
            told |= _checked(temporary, told, context)
    cache.trim({entry.file for entry in entries})
    return entries, told


def _checked(film: Path, told: dict, context: JobContext) -> dict:
    return sound.require_level(film, Monitor.of(context)) if told else {}


def _as_it_is(raw: Path, track: Path, _monitor: Monitor) -> dict:
    raw.rename(track)
    return {}


class Start(Arguments):
    sheet: str | None = None
    """may be left out when there is only one"""


class Final(Arguments):
    sheet: str | None = None
    """may be left out when there is only one"""
    height: int = Field(1080, ge=2, multiple_of=2)
    """of the film, when the sheet is higher; it is never enlarged. Of an upright one, the width"""


def _told(planned: list[Segment], entries: list[cache.Entry], target: Path) -> dict:
    return {
        "file": str(target),
        "frames": sum(segment.clip.out_frames for segment in planned),
        "segments": {
            "rendered": sum(entry.fresh for entry in entries),
            "reused": sum(not entry.fresh for entry in entries),
        },
    }


def _note(film: Path, wanted: str, told: dict) -> None:
    """Of which sheet a film is. Written after it, so a film without a note is not finished."""
    note = {"sheet": wanted, "size": film.stat().st_size, "sound": told}
    write_atomic(film.with_suffix(".json"), json.dumps(note).encode())


def films(folder: Path, sheet: Sheet, wanted: str, kind: str) -> list[Path]:
    """The drafts or finals of the sheet as it is now, by the notes beside them, the newest
    last."""
    found = []
    for note in (folder / "renders").glob(f"{sheet.id}-*-{kind}.json"):
        told = json.loads(note.read_bytes())
        film = note.with_suffix(".mp4")
        if told["sheet"] == wanted and film.exists() and film.stat().st_size == told["size"]:
            found.append((note.stat().st_mtime_ns, film))
    return [film for _when, film in sorted(found)]


def newest(folder: Path, sheet: Sheet, kind: str) -> Path | None:
    """The last film of the sheet, whatever the sheet was then."""
    found = [
        (note.stat().st_mtime_ns, note.with_suffix(".mp4"))
        for note in (folder / "renders").glob(f"{sheet.id}-*-{kind}.json")
    ]
    return next((film for _when, film in sorted(found, reverse=True) if film.exists()), None)


def module(sources: Sources) -> Module:
    def start(context: JobContext, arguments: Start) -> dict:
        project = context.project()
        sheet = only(project.sheets, arguments.sheet, "sheet")
        planned = plan(project, sheet, sources, context)
        target = context.folder / "renders" / f"{sheet.id}-r{project.revision}-draft.mp4"
        entries, _none = _film(planned, context, target, _as_it_is)
        full = approvals.digest(project, sheet)
        _note(target, full, {})
        seen = full[: approvals.SHORT]
        return _told(planned, entries, target) | {"draft": True, "seen": seen}

    def final(context: JobContext, arguments: Final) -> dict:
        project = context.project()
        sheet = only(project.sheets, arguments.sheet, "sheet")
        approved = approvals.require(project, sheet)
        planned = plan(project, sheet, sources, context, FINAL, arguments.height)
        target = context.folder / "renders" / f"{sheet.id}-r{project.revision}-final.mp4"
        samples = _length(planned)[1]
        entries, told = _film(
            planned,
            context,
            target,
            lambda raw, track, monitor: sound.master(raw, track, samples, monitor),
        )
        _note(target, approved, told)
        return _told(planned, entries, target) | {"sound": told}

    def light(context: JobContext, arguments: Start) -> dict:
        project = context.project()
        sheet = only(project.sheets, arguments.sheet, "sheet")
        finals = films(context.folder, sheet, approvals.require(project, sheet), "final")
        if not finals:
            raise CadrikaError(
                "no_final", "there is no final of the sheet as it is now", hint="render.final"
            )
        film = finals[-1]
        held = inspect(film)
        wide, high = held.signature["video.width"], held.signature["video.height"]
        upright = high > wide
        scale = "scale=1080:-2" if upright else "scale=-2:1080"
        target = film.with_name(film.name.replace("-final.", "-light."))
        monitor = replace(
            Monitor.of(context), progress=lambda frames: context.progress(frames, held.frames)
        )
        with replacing(target) as temporary:
            ffmpeg(
                [
                    *("-i", film, "-map", "0:v:0", "-map", "0:a:0"),
                    *(*LIGHT, "-flags", "+cgop", "-pix_fmt", "yuv420p"),
                    *(["-vf", f"{scale}:flags=lanczos"] if min(wide, high) > 1080 else []),
                    *("-threads", str(max(1, (os.cpu_count() or 2) // 2))),
                    *("-fps_mode", "passthrough"),
                    *("-video_track_timescale", str(time.timescale(sheet.rate))),
                    # Half of each side. `-ac 1` adds them up instead: 3 dB louder, and clipped.
                    *("-af", "pan=mono|c0=0.5*c0+0.5*c1", *AAC, "-b:a", "64k"),
                    *("-movflags", "+faststart", temporary),
                ],
                monitor=monitor,
            )
            verify(temporary, held.frames, held.samples - 2 * AAC_PACKET, slack=4 * AAC_PACKET)
            told = sound.require_level(temporary, Monitor.of(context))
        return {
            "file": str(target),
            "frames": held.frames,
            "size": target.stat().st_size,
            "sound": told,
        }

    return Module(
        "render",
        (
            Tool("render.start", "Render a draft of a sheet", "job", Start, start),
            Tool("render.final", "Render an approved sheet for the viewer", "job", Final, final),
            Tool("render.light", "A light copy of the final, for phones", "job", Start, light),
        ),
    )
