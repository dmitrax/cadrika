"""Frames to look at before a film goes out: each side of every change of what is seen.

Something private is shown for a moment while a screen is being switched, and a sample of
frames misses it. So both sides of every change are here, as the viewer would see them.
"""

import html
import re
import shutil
from fractions import Fraction
from pathlib import Path

import numpy as np
from pydantic import Field

from cadrika.core import approvals, time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Project, Scene, Sheet
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Clock, JobContext, Module, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg, seconds
from cadrika.platform.files import write_atomic
from cadrika.render import cache, segments, sound
from cadrika.render.segments import Segment
from cadrika.render.sheets import Sources, plan

STAMP = re.compile(r"pts_time:([0-9.]+)\s+lavfi\.scene_score=([0-9.]+)")
# The name under a tile of a call lies over the picture, so nobody can cover it: its first
# letters, in the left lower corner, as parts of the tile. More of the corner would be the wall
# behind a person, and a raised hand would look like a move.
NAME_WIDE, NAME_HIGH = Fraction(1, 16), Fraction(1, 22)
# Steps of grey: what still counts as the same, and the least between letters and their ground.
STILL, OUTLINE = 20, 60
# Frames on one overview, and how wide it is: a wider picture is made smaller on the way.
ACROSS, DOWN, WIDEST = 3, 4, 1568
# Nobody looks through more changes than this, and a camera held in a hand gives thousands.
MANY = 150
# The part of the time a name is there, and the part of it that must be left to know it.
MOSTLY, HALF = 0.6, 0.5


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
    seen = STAMP.findall(text)
    if len(seen) > MANY:
        # The number asked for shows a few more than those with a higher score.
        enough = int(sorted((float(score) for _at, score in seen), reverse=True)[MANY] * 100) + 1
        raise CadrikaError(
            "too_many_changes",
            f"the picture changes {len(seen)} times by more than {over}%",
            hint=f"name a shorter range, or changes_over {enough}",
            details=[{"changes": len(seen), "changes_over": enough}],
        )
    found = {}
    for stamp, _score in seen:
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
    # One pass over all of the scene, however many cuts there are in it.
    first = runs[0].clip.src_in
    length = max(run.clip.src_in + _ticks(run) for run in runs) - first
    with sound.workspace() as folder:
        ffmpeg(
            [
                *("-ss", seconds(Fraction(first, time.TICKS))),
                *("-t", seconds(Fraction(length, time.TICKS)), "-i", runs[0].source.video),
                *("-map", "0:V:0", "-vf"),
                f"fps=2:start_time=0,crop={wide}:{high}:{box.x}:{box.y + box.height - high},"
                "format=gray",
                *("-f", "rawvideo", folder / "names"),
            ],
            counts="out_time_us",
            monitor=monitor,
        )
        seen = np.fromfile(folder / "names", dtype=np.uint8).reshape(-1, high * wide)
    when = [first + step * time.TICKS // 2 for step in range(len(seen))]
    shown = [
        step
        for step, moment in enumerate(when)
        if any(0 <= moment - run.clip.src_in < _ticks(run) for run in runs)
    ]
    gone = left_alone(seen[shown]) if shown else None
    return None if gone is None else time.format_clock(when[shown[gone]])


def _ticks(run: Segment) -> int:
    return run.clip.out_frames * time.frame_ticks(run.rate)


def left_alone(seen: np.ndarray) -> int | None:
    """The first of the pictures of a corner in which its name is no longer there.

    People move beside a name and behind it, so only what stands still most of the time is
    compared. Where nothing with an outline stands still there is no name to follow.
    """
    usual = np.median(seen, axis=0)
    near = np.abs(seen - usual) < STILL
    name = near.mean(axis=0) > MOSTLY
    if name.mean() < 0.02 or np.ptp(usual[name]) < OUTLINE:
        return None
    lost = near[:, name].mean(axis=1) < HALF
    # One picture may be spoiled by a flash. Two in a row, or the last one, are not.
    for at in np.flatnonzero(lost):
        if at + 1 == len(lost) or lost[at + 1]:
            return int(at)
    return None


def _overview(folder: Path, rows: list[dict], monitor: Monitor) -> list[dict]:
    """The same frames a dozen at a time, for those who open pictures one by one."""
    each, target = ACROSS * DOWN, folder / "overview"
    target.mkdir(exist_ok=True)
    for old in target.glob("*.jpg"):
        old.unlink()
    if not rows:
        return []
    with sound.workspace() as work:
        listing = work / "frames.ffconcat"
        # Our own names: digits and a dot, nothing to quote. The folder may be called anything.
        for row in rows:
            shutil.copy(folder / row["file"], work)
        lines = [f"file {row['file']}\nduration 1" for row in rows]
        listing.write_text("\n".join(["ffconcat version 1.0", *lines]) + "\n", encoding="utf-8")
        ffmpeg(
            [
                *("-f", "concat", "-i", listing, "-fps_mode", "passthrough", "-vf"),
                f"scale={WIDEST // ACROSS // 2 * 2}:-2,tile={ACROSS}x{DOWN}",
                *("-start_number", "1", "-q:v", "3", target / "%03d.jpg"),
            ],
            monitor=monitor,
        )
    return [
        {
            "file": str(target / f"{number:03}.jpg"),
            "shows": [
                f"{row['film']} ({row['src']}) {row['what']}" for row in rows[start : start + each]
            ],
        }
        for number, start in enumerate(range(0, len(rows), each), 1)
    ]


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
            "overview": _overview(folder, rows, monitor),
            "seen": code,
            "moved": moved(planned, project, sheet, monitor),
        }

    return Module(
        "review",
        (Tool("review.frames", "Both sides of every change, to look at", "job", Frames, frames),),
    )
