"""A sheet becomes a film: segments, joined without encoding, and one pass of AAC."""

import os
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from cadrika.core import time
from cadrika.core.checks import require_renderable
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Media, Project, Sheet
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, JobContext, Module, Source, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg
from cadrika.ffmpeg.streams import require_equal, verify
from cadrika.platform.files import replacing
from cadrika.render import cache, segments
from cadrika.render.segments import Segment

Sources = Callable[[Media, Path, Monitor], Source]

# Samples of one AAC packet; the encoder adds its delay in front and fills the last packet.
AAC_PACKET = 1024


class Start(Arguments):
    sheet: str | None = None


def plan(project: Project, sheet: Sheet, sources: Sources, context: JobContext) -> list[Segment]:
    require_renderable(project, sheet)
    found: dict[str, Source] = {}
    planned, start = [], 0
    for clip in (project.clips[key] for key in sheet.main):
        if not clip.enabled:
            continue
        media_id = project.recordings[clip.recording_id].members[0].media_id
        if media_id not in found:
            found[media_id] = sources(project.media[media_id], context.folder, Monitor.of(context))
        planned.append(Segment(found[media_id], clip, start, sheet.rate, sheet.canvas))
        start += clip.out_frames
    return planned


def workers() -> int:
    """Each ffmpeg has two threads, and half of the machine is left to its owner."""
    return max(1, min(4, (os.cpu_count() or 2) // 4))


def render_all(planned: list[Segment], context: JobContext) -> list[cache.Entry]:
    """Every segment, a few at a time. The first failure stops the others."""
    total = sum(segment.clip.out_frames for segment in planned)
    reached = [0] * len(planned)
    failed = threading.Event()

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
    planned: list[Segment], entries: list[cache.Entry], target: Path, monitor: Monitor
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
                *("-f", "concat", "-i", Path(listing.name)),
                *("-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy"),
                # The joins are placed to a microsecond, which can move a stamp by a sample. No
                # sample is lost, so the stamps are counted anew.
                *("-af", "asetpts=N/SR/TB"),
                # The coder is named: with its default ffmpeg 9.1 never finishes some mono sound.
                *("-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ac", "2"),
                *("-video_track_timescale", str(time.timescale(rate)), target),
            ],
            monitor=monitor,
        )
    finally:
        Path(listing.name).unlink()
    frames = sum(segment.clip.out_frames for segment in planned)
    samples = sum(segment.samples for segment in planned)
    verify(target, frames, samples, slack=2 * AAC_PACKET)


def module(sources: Sources) -> Module:
    def start(context: JobContext, arguments: Start) -> dict:
        project = context.project()
        sheet = only(project.sheets, arguments.sheet, "sheet")
        planned = plan(project, sheet, sources, context)
        entries = render_all(planned, context)
        target = context.folder / "renders" / f"{sheet.id}-r{project.revision}-draft.mp4"
        with replacing(target) as temporary:
            join(planned, entries, temporary, Monitor.of(context))
        cache.trim({entry.file for entry in entries})
        return {
            "file": str(target),
            "frames": sum(segment.clip.out_frames for segment in planned),
            "segments": {
                "rendered": sum(entry.fresh for entry in entries),
                "reused": sum(not entry.fresh for entry in entries),
            },
            "draft": True,
        }

    return Module(
        "render", (Tool("render.start", "Render a draft of a sheet", "job", Start, start),)
    )
