"""A sheet becomes a film: segments, joined without encoding, and one pass of AAC."""

import tempfile
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from cadrika.core.errors import CadrikaError
from cadrika.core.model import Media, Project, Sheet
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, JobContext, Module, Source, Tool
from cadrika.ffmpeg.run import ffmpeg
from cadrika.platform.files import replacing
from cadrika.render import segments
from cadrika.render.segments import Segment

Sources = Callable[[Media], Source]


class Start(Arguments):
    sheet: str | None = None


def plan(project: Project, sheet: Sheet, sources: Sources) -> list[Segment]:
    if sheet.rate is None or sheet.canvas is None:
        raise CadrikaError("empty_sheet", "the sheet has no clips")
    found: dict[str, Source] = {}
    planned, start = [], 0
    for clip in (project.clips[key] for key in sheet.main):
        if not clip.enabled:
            continue
        media_id = project.recordings[clip.recording_id].members[0].media_id
        source = found.get(media_id) or sources(project.media[media_id])
        found[media_id] = source
        planned.append(Segment(source, clip, start, sheet.rate, sheet.canvas))
        start += clip.out_frames
    return planned


def join(planned: list[Segment], files: list[Path], target: Path) -> None:
    rate = planned[0].rate
    lines = ["ffconcat version 1.0"]
    for segment, file in zip(planned, files, strict=True):
        length = Fraction(segment.clip.out_frames * rate[1], rate[0])
        lines += [f"file {file.name}", f"duration {float(length):.9f}"]
    listing = files[0].with_name("list.ffconcat")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    ffmpeg(
        [
            *("-f", "concat", "-i", listing, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy"),
            # The coder is named: with its default ffmpeg 9.1 never finishes some mono sound.
            *("-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ac", "2"),
            *("-video_track_timescale", str(segments.timescale(rate))),
            *("-movflags", "+faststart", target),
        ]
    )


def module(sources: Sources) -> Module:
    def start(context: JobContext, arguments: Start) -> dict:
        project = context.project()
        sheet = only(project.sheets, arguments.sheet, "sheet")
        planned = plan(project, sheet, sources)
        target = context.folder / "renders" / f"{sheet.id}-r{project.revision}-draft.mp4"
        with tempfile.TemporaryDirectory(prefix="cadrika-") as folder:
            files = []
            for number, segment in enumerate(planned):
                context.progress(number, len(planned))
                files.append(Path(folder) / f"{number:05}.mov")
                segments.render(segment, files[-1])
            with replacing(target) as temporary:
                join(planned, files, temporary)
        frames = sum(segment.clip.out_frames for segment in planned)
        return {"file": str(target), "frames": frames, "draft": True}

    return Module(
        "render", (Tool("render.start", "Render a draft of a sheet", "job", Start, start),)
    )
