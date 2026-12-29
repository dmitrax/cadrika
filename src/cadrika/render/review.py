"""Frames to look at before a film goes out: each side of every change of what is seen.

Something private is shown for a moment while a screen is being switched, and a sample of
frames misses it. So both sides of every change are here, as the viewer would see them.
"""

import html
import re
from fractions import Fraction
from pathlib import Path

import numpy as np
from pydantic import Field

from cadrika.core import approvals, time
from cadrika.core.model import Project, Scene, Sheet
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Clock, JobContext, Module, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg, seconds
from cadrika.platform.files import write_atomic
from cadrika.render import cache, segments, sound
from cadrika.render.segments import Segment
from cadrika.render.sheets import Sources, plan

STAMP = re.compile(r"pts_time:([0-9.]+)")
# The name under a tile of a call: its left lower corner, as parts of the tile.
NAME_WIDE, NAME_HIGH = Fraction(2, 5), Fraction(1, 14)
ALIKE = 0.7


class Frames(Arguments):
    src_in: Clock | None = None
    """also look for changes of the picture itself, from here in the recording"""
    src_out: Clock | None = None
    """to here; without both, only the edges of masks and scenes are shown"""
    changes_over: int = Field(4, ge=1, le=100)
    """how much of the picture must change, in percent"""
    sheet: str | None = None
    """may be left out when there is only one"""


def _edges(planned: list[Segment]) -> dict[int, str]:
    """Frames of the film on both sides of every mask and scene."""
    found: dict[int, str] = {}
    for number, segment in enumerate(planned):
        before = planned[number - 1] if number else None
        now, then = _over(segment), _over(before) if before else ()
        if now != then:
            if before:
                found[segment.out_start - 1] = "before"
            found[segment.out_start] = "after"
            for name in now:
                found[segment.out_start] = f"{name} begins" if name not in then else "after"
    return found


def _over(segment: Segment) -> tuple[str, ...]:
    if segment.layers is None:
        return ()
    scene = segment.layers.scene
    return (*(mask.id for mask in segment.layers.masks), *((scene.id,) if scene else ()))


def _changes(
    planned: list[Segment], first: int, last: int, over: int, monitor: Monitor
) -> dict[int, str]:
    """Where the picture of the source jumps, as frames of the film."""
    source, frame = planned[0].source, time.frame_ticks(planned[0].rate)
    half = Fraction(frame, 2)
    start = max(Fraction(0), (first - half) / time.TICKS)
    with sound.workspace() as folder:
        ffmpeg(
            [
                *("-ss", seconds(start), "-t", seconds(Fraction(last - first, time.TICKS))),
                *("-i", source.video, "-map", "0:V:0"),
                "-vf",
                f"setpts=PTS-STARTPTS,scale=480:-2,select='gt(scene\\,{over / 100:g})',"
                "metadata=print:file=changes",
                *("-f", "null", "-"),
            ],
            counts="out_time_us",
            monitor=monitor,
            folder=folder,
        )
        text = (folder / "changes").read_text(encoding="utf-8")
    found = {}
    for stamp in STAMP.findall(text):
        place = _in_film(planned, first + round(Fraction(stamp) * time.TICKS), frame)
        if place is not None:
            found |= {max(0, place - 1): "before", place: "the picture changes"}
    return found


def _in_film(planned: list[Segment], moment: int, frame: int) -> int | None:
    for segment in planned:
        inside = time.half_up(Fraction(moment - segment.clip.src_in, frame))
        if 0 <= inside < segment.clip.out_frames:
            return segment.out_start + inside
    return None


def _still(planned: list[Segment], number: int, target: Path, monitor: Monitor) -> Segment:
    segment = next(item for item in reversed(planned) if item.out_start <= number)
    entry = cache.fetch(segments.key(segment), lambda made: segments.render(segment, made, monitor))
    at = number - segment.out_start
    ffmpeg(
        [
            *("-i", entry.file, "-vf", f"select=eq(n\\,{at}),scale=1280:-2"),
            *("-frames:v", "1", "-update", "1", "-q:v", "3", target),
        ],
        monitor=monitor,
    )
    return segment


def moved(planned: list[Segment], project: Project, sheet: Sheet, monitor: Monitor) -> list[dict]:
    """Scenes in which a window no longer shows the tile it began with, by the name under it."""
    found = []
    for scene in project.scenes.values():
        runs = [s for s in planned if s.layers and s.layers.scene and s.layers.scene.id == scene.id]
        if scene.sheet_id == sheet.id and runs:
            found += [
                {"scene": scene.id, "window": number, "src": place}
                for number in range(len(scene.windows))
                if (place := _leaves(runs, scene, number, monitor))
            ]
    return found


def _leaves(runs: list[Segment], scene: Scene, number: int, monitor: Monitor) -> str | None:
    box = scene.windows[number].source
    wide = max(8, time.half_up(box.width * NAME_WIDE)) // 2 * 2
    high = max(8, time.half_up(box.height * NAME_HIGH)) // 2 * 2
    first = None
    for run in runs:
        start = Fraction(run.clip.src_in, time.TICKS)
        length = Fraction(run.clip.out_frames * run.rate[1], run.rate[0])
        with sound.workspace() as folder:
            ffmpeg(
                [
                    *("-ss", seconds(start), "-t", seconds(length), "-i", run.source.video),
                    *("-map", "0:V:0", "-vf"),
                    f"fps=2:start_time=0,crop={wide}:{high}:{box.x}:{box.y + box.height - high},"
                    "format=gray",
                    *("-f", "rawvideo", folder / "names"),
                ],
                counts="out_time_us",
                monitor=monitor,
            )
            data = np.fromfile(folder / "names", dtype=np.uint8)
        for step, name in enumerate(data.reshape(-1, high * wide).astype(np.float32)):
            first = name if first is None else first
            if _alike(first, name) < ALIKE:
                return time.format_clock(run.clip.src_in + step * time.TICKS // 2)
    return None


def _alike(one: np.ndarray, other: np.ndarray) -> float:
    a, b = one - one.mean(), other - other.mean()
    size = float(np.sqrt((a @ a) * (b @ b)))
    return float(a @ b) / size if size else float(np.array_equal(one, other))


def _page(rows: list[dict]) -> str:
    shown = "\n".join(
        f'<figure><img src="{html.escape(row["file"])}" loading="lazy"><figcaption>'
        f"{html.escape(row['film'])} · {html.escape(row['src'])} in the recording · "
        f"{html.escape(row['what'])}</figcaption></figure>"
        for row in rows
    )
    style = (
        "body{font:15px system-ui;margin:24px;background:#fff;color:#222}"
        "main{display:grid;grid-template-columns:repeat(auto-fill,minmax(520px,1fr));gap:16px}"
        "figure{margin:0}img{width:100%}"
        "@media(prefers-color-scheme:dark){body{background:#181818;color:#ddd}}"
    )
    return (
        f'<!doctype html><meta charset="utf-8"><title>Frames</title><style>{style}</style>'
        f"<main>\n{shown}\n</main>\n"
    )


def module(sources: Sources) -> Module:
    def frames(context: JobContext, arguments: Frames) -> dict:
        project = context.project()
        sheet = only(project.sheets, arguments.sheet, "sheet")
        monitor = Monitor.of(context)
        planned = plan(project, sheet, sources, context)
        wanted = _edges(planned)
        if arguments.src_in or arguments.src_out:
            end = max(item.clip.src_in for item in planned) + 60 * time.TICKS
            first = time.parse_clock(arguments.src_in or "0")
            last = time.parse_clock(arguments.src_out) if arguments.src_out else end
            wanted = _changes(planned, first, last, arguments.changes_over, monitor) | wanted
        code = approvals.digest(project, sheet)[: approvals.SHORT]
        folder = context.folder / "review" / f"r{project.revision}-{code}"
        folder.mkdir(parents=True, exist_ok=True)
        frame, rows = time.frame_ticks(sheet.rate), []
        for done, number in enumerate(sorted(wanted), 1):
            name = f"{number:07}.jpg"
            segment = _still(planned, number, folder / name, monitor)
            src = segment.clip.src_in + (number - segment.out_start) * frame
            rows.append(
                {
                    "file": name,
                    "film": time.format_clock(number * frame),
                    "src": time.format_clock(src),
                    "what": wanted[number],
                }
            )
            context.progress(done, len(wanted))
        write_atomic(folder / "index.html", _page(rows).encode())
        return {
            "page": str(folder / "index.html"),
            "frames": len(rows),
            "seen": code,
            "moved": moved(planned, project, sheet, monitor),
        }

    return Module(
        "review",
        (Tool("review.frames", "Both sides of every change, to look at", "job", Frames, frames),),
    )
