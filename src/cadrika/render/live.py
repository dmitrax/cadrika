"""One frame of a short as it would be with another look, quickly enough to follow a hand.

The slow part does not depend on the look of the words: the picture without letters, once as it
is and once with all faces evened out in full. Both are kept. What is asked for between them is
mixed, and the letters are laid over by the same ffmpeg and the same file as in the film, so
there is no second way to draw that could differ from the first.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import numpy as np
from pydantic import Field

from cadrika.core import approvals, captions, time
from cadrika.core.errors import CadrikaError
from cadrika.core.looks import Look
from cadrika.core.model import Canvas, Project, Scene, Sheet, Short
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Files, Module, Source, Tool
from cadrika.core.words import load
from cadrika.ffmpeg.run import QUIET, SILENT
from cadrika.platform import paths, process
from cadrika.platform.files import replacing
from cadrika.platform.tools import checked_tools
from cadrika.render import cache, faces, layers, lettering, segments, sound
from cadrika.render.faces import Sources
from cadrika.render.layers import Layers
from cadrika.render.segments import FINAL, Segment
from cadrika.render.sheets import films, newest

VERSION = 1
# A single frame that takes longer has hung.
PATIENCE = 30.0
# Frames kept at once: a raw one is 3 MB, so this is about a gigabyte.
KEPT = 400


class Show(Arguments):
    pass


class Frame(Look):
    sheet: str
    """of the short"""
    at: int = Field(ge=0)
    """the number of the frame in the short, from nought"""
    retouch: list[int] = Field(default_factory=list, max_length=2)
    """how much the skin is evened out in each window, in percent; without it, as it is saved"""
    small: bool = False
    """half the size, for a hand that is still moving"""


class _Quiet:
    """Work that is over before anybody would ask how far it is."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def progress(self, done: int, total: int) -> None:
        pass

    def cancelled(self) -> bool:
        return False

    def started(self, pid: int) -> None:
        pass


# --- the picture without letters ----------------------------------------------------------------


def _run(arguments: list, target: Path, folder: Path | None = None) -> None:
    """Without the watch of `ffmpeg.run`: it looks ten times a second, and this is one frame."""
    done = process.run(
        [checked_tools().ffmpeg, *QUIET, "-y", *arguments, target], cwd=folder, seconds=PATIENCE
    )
    if done.code or not target.exists() or not target.stat().st_size:
        raise CadrikaError("ffmpeg_failed", f"ffmpeg gave no frame: {done.err[-2000:]}")


def _keep(name: str, make) -> Path:
    """A frame by all that it comes from."""
    file = paths.cache_dir() / "frames" / name
    if file.exists():
        os.utime(file)
        return file
    with replacing(file) as temporary:
        make(temporary)
    kept = sorted(file.parent.glob("[0-9a-f]*"), key=lambda path: path.stat().st_mtime)
    for old in kept[:-KEPT]:
        old.unlink(missing_ok=True)
    return file


def _with(scene: Scene, strength: int) -> Scene:
    windows = [window.model_copy(update={"retouch": strength}) for window in scene.windows]
    return scene.model_copy(update={"windows": windows})


def _bare(segment: Segment) -> Path:
    """The frame as it comes out of the graph of the film, before the letters."""
    graph = segments.graph(segment)
    parts = {
        "version": [VERSION, segments.VERSION],
        "source": segment.source.identity,
        "inputs": segments.inputs(segment, "VIDEO", segment.layers and _art(segment.layers)),
        "graph": graph,
        "ffmpeg": checked_tools().build,
    }

    def make(target: Path) -> None:
        with sound.workspace() as folder:
            (folder / "graph").write_text(graph, encoding="utf-8", newline="\n")
            art = segment.layers and segment.layers.art
            _run(
                [
                    *segments.inputs(segment, segment.source.video, art),
                    *("-/filter_complex", folder / "graph", "-map", "[v]"),
                    *("-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo"),
                ],
                target,
            )

    return _keep(f"{cache.key_of(parts)}.yuv", make)


def _art(over: Layers) -> str | None:
    return f"ART {over.scene.art.sha256}" if over.scene and over.scene.art else None


def _mixed(plain: Path, even: Path, over: Layers, canvas: Canvas, strengths: list[int]) -> bytes:
    """Between the two pictures, window by window. The strength is one factor of the mask in the
    graph, so a straight mixture is what the graph itself would give, to a step or two of 255."""
    wide, high = canvas.width, canvas.height
    one, other = (np.fromfile(path, np.uint8) for path in (plain, even))
    made, start = one.copy(), 0
    for across, down in ((wide, high), (wide // 2, high // 2), (wide // 2, high // 2)):
        size, scale = across * down, wide // across
        planes = [array[start : start + size].reshape(down, across) for array in (one, other, made)]
        for window, strength in zip(over.scene.windows, strengths, strict=True):
            x, y, w, h = (edge // scale for edge in layers.placed(window.place, over, canvas))
            here = np.s_[y : y + h, x : x + w]
            first, last = (plane[here].astype(np.int32) for plane in planes[:2])
            planes[2][here] = (first * (100 - strength) + last * strength + 50) // 100
        start += size
    return made.tobytes()


# --- the frame ----------------------------------------------------------------------------------


def _short(project: Project, name: str) -> tuple[Sheet, Short]:
    sheet = only(project.sheets, name, "sheet")
    if (short := approvals.short_of(project, sheet)) is None:
        raise CadrikaError("not_a_short", f"{sheet.id} is not a short", hint="shorts.add")
    return sheet, short


def _place(project: Project, sheet: Sheet, sources: Sources, folder: Path, at: int, faced: bool):
    """The frame as a segment of its own, with the time and the faces of the one it is in."""
    frame, start = time.frame_ticks(sheet.rate), 0
    pieces = []
    for clip, over in layers.arrange(project, sheet, folder):
        pieces.append((start, clip, over))
        start += clip.out_frames
    if at >= start:
        raise CadrikaError("bad_arguments", f"the short has {start} frames, the first one is 0")
    start, clip, over = next(piece for piece in reversed(pieces) if piece[0] <= at)
    media = project.media[project.recordings[clip.recording_id].members[0].media_id]
    source: Source = sources(media, folder, SILENT)
    if over and over.scene:
        found = ()
        if faced:
            seen = faces.look(project, sheet, sources, _Quiet(folder))
            end = clip.src_in + clip.out_frames * frame
            all_faces = [face for moment in seen for face in moment]
            found = faces.ovals(all_faces, _with(over.scene, 100), clip.src_in, end)
        over = replace(over, at=over.at + at - start, faces=found)
    one = clip.model_copy(update={"src_in": clip.src_in + (at - start) * frame, "out_frames": 1})
    size = media.video.width, media.video.height
    return Segment(source, one, at, sheet.rate, sheet.canvas, FINAL, over, size)


def _picture(
    project: Project, sheet: Sheet, sources: Sources, folder: Path, asked: Frame
) -> tuple[bytes, Source]:
    saved = [
        window.retouch
        for scene in project.scenes.values()
        if scene.sheet_id == sheet.id
        for window in scene.windows
    ]
    faced = any(asked.retouch or saved)
    segment = _place(project, sheet, sources, folder, asked.at, faced)
    over = segment.layers
    if over is None or over.scene is None:
        return _bare(segment).read_bytes(), segment.source
    strengths = [window.retouch for window in over.scene.windows]
    strengths = (asked.retouch + strengths[len(asked.retouch) :])[: len(strengths)]
    plain = replace(segment, layers=replace(over, scene=_with(over.scene, 0), faces=()))
    if not any(strengths) or not any(over.faces):
        return _bare(plain).read_bytes(), segment.source
    even = replace(segment, layers=replace(over, scene=_with(over.scene, 100)))
    with ThreadPoolExecutor(2) as pool:
        both = list(pool.map(_bare, (plain, even)))
    return _mixed(*both, over, sheet.canvas, strengths), segment.source


def module(sources: Sources) -> Module:
    def frame(project: Project, files: Files, asked: Frame) -> dict:
        sheet, short = _short(project, asked.sheet)
        if not all(0 <= strength <= 100 for strength in asked.retouch):
            raise CadrikaError("bad_arguments", "retouch: from 0 to 100")
        short.style = asked.on(short.style)
        # What does not fit is told before anything is drawn.
        page = lettering.page(project, sheet, files.path)
        picture, source = _picture(project, sheet, sources, files.path, asked)
        letters = page.segment(asked.at, 1, layers.matrix(source.video))
        marks = layers.colours(source.video)
        sums = [item[1] for item in letters.fonts]
        key = cache.key_of(
            {
                "version": VERSION,
                "picture": cache.sum_of(picture),
                "letters": [letters.text, sums],
                "marks": marks,
                "small": asked.small,
                "ffmpeg": checked_tools().build,
            }
        )

        def make(target: Path) -> None:
            with sound.workspace() as folder:
                letters.lay(folder)
                (folder / "picture").write_bytes(picture)
                size = f"{sheet.canvas.width}x{sheet.canvas.height}"
                # A picture has no marks of its own: every viewer takes it for the old matrix.
                half = "iw/2:ih/2:" if asked.small else ""
                seen = f"scale={half}out_color_matrix=bt601:out_range=pc,format=yuvj420p"
                _run(
                    [
                        *("-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", size, "-i", "picture"),
                        *("-vf", f"{marks}{lettering.FILTER},{seen}"),
                        *("-frames:v", "1", "-update", "1", "-q:v", "2"),
                    ],
                    target,
                    folder,
                )

        return {"revision": project.revision, "file": str(_keep(f"{key}.jpg", make))}

    return Module(
        "live",
        (
            Tool("shorts.show", "Every short with its look and its words", "files", Show, show),
            Tool("frame.show", "One frame of a short in any look", "files", Frame, frame),
        ),
    )


# --- what there is ------------------------------------------------------------------------------


def show(project: Project, files: Files, _asked: Show) -> dict:
    """What an editor needs to show the shorts and to know which draft is of what they are now."""
    told = []
    for short in project.shorts.values():
        sheet = project.sheets[short.sheet_id]
        words = load(files.path, project.transcripts[short.transcript_id]).words
        shown = {item.number: item for item in captions.timed(project, sheet, words)}
        ready = films(files.path, sheet, approvals.digest(project, sheet), "draft")
        last = ready[-1] if ready else newest(files.path, sheet, "draft")
        frames = sum(project.clips[name].out_frames for name in sheet.main)
        scene = next((s for s in project.scenes.values() if s.sheet_id == sheet.id), None)
        style = short.style
        told.append(
            {
                "sheet": sheet.id,
                "name": sheet.name,
                "hook": short.hook,
                "reason": short.reason,
                "frames": frames,
                "rate": sheet.rate,
                "seconds": round(float(Fraction(frames * sheet.rate[1], sheet.rate[0])), 1),
                "canvas": sheet.canvas.model_dump(),
                "approved": approvals.holds(project, sheet) is not None,
                "draft": str(last) if last else None,
                "draft_is_now": bool(ready),
                "look": {
                    **style.model_dump(include={"color", "accent", "shade", "top", "bottom"}),
                    "side": style.side,
                    "hook_size": style.hook.size,
                    "captions_size": style.captions.size,
                },
                "windows": [
                    {"retouch": window.retouch, "place": window.place.model_dump()}
                    for window in (scene.windows if scene else ())
                ],
                "screens": [
                    {
                        **screen.model_dump(),
                        "from": shown[number].first if number in shown else None,
                        "to": shown[number].last if number in shown else None,
                    }
                    for number, screen in enumerate(short.screens)
                ],
            }
        )
    return {"revision": project.revision, "project": project.name, "shorts": told}
