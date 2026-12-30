"""Whether anything written lies on a face, and whether a window cuts one.

Faces are looked for in the recording and not in the film: under the letters one would not be
found, and there it is too late. Then they are put where the windows put them.
"""

import functools
import json
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

from cadrika.core import captions, time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Box, Canvas, Media, Project, Scene, Sheet
from cadrika.core.sheets import in_film, only
from cadrika.core.tools import Arguments, JobContext, Module, Source, Tool
from cadrika.ffmpeg.run import Monitor, ffmpeg, seconds
from cadrika.platform import models, paths
from cadrika.platform.files import write_atomic
from cadrika.platform.tools import checked_tools
from cadrika.render import cache, lettering, sound

Sources = Callable[[Media, Path, Monitor], Source]
Rect = tuple[float, float, float, float]

# The model looks at squares of this size; a face is looked for this many times a second.
SIDE, OFTEN = 640, 3
SURE, SAME = 0.7, 0.3
# Raised when the same picture begins to give other faces.
VERSION = 1
# Of the height of a face: a touch this deep is not seen as one. A window may take this much of
# its area: the box of a face is a little larger than the face.
TOUCH, CUT = 0.05, 0.08


@dataclass(frozen=True)
class Face:
    """Left, top, right and bottom in pixels of the recording, at a moment of it."""

    src_at: int
    box: Rect


def decode(outputs: dict[str, np.ndarray]) -> list[tuple[float, Rect]]:
    """The answer of the model as boxes on its square, the surest first, each face once."""
    found = []
    for step in (8, 16, 32):
        size = SIDE // step
        cls, obj = (outputs[f"{name}_{step}"].reshape(-1) for name in ("cls", "obj"))
        score = np.sqrt(np.clip(cls, 0, 1) * np.clip(obj, 0, 1))
        boxes = outputs[f"bbox_{step}"].reshape(-1, 4)
        for place in np.flatnonzero(score > SURE):
            row, column = divmod(int(place), size)
            across, down, wide, high = (float(value) for value in boxes[place])
            x, y = (column + across) * step, (row + down) * step
            width, height = np.exp(wide) * step, np.exp(high) * step
            box = (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
            found.append((float(score[place]), box))
    kept: list[tuple[float, Rect]] = []
    for sure, box in sorted(found, reverse=True):
        if all(_shared(box, other) < SAME * _area(box) for _sure, other in kept):
            kept.append((sure, box))
    return kept


def _area(box: Rect) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _both(one: Rect, other: Rect) -> Rect:
    return (*(max(one[n], other[n]) for n in (0, 1)), *(min(one[n], other[n]) for n in (2, 3)))


def _shared(one: Rect, other: Rect) -> float:
    return _area(_both(one, other))


def _finder(model: Path) -> Callable[[np.ndarray], list[Rect]]:
    # Heavy to import, and no other command needs it here.
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 4)
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.log_severity_level = 3
    session = onnxruntime.InferenceSession(model, options, providers=["CPUExecutionProvider"])
    names = [item.name for item in session.get_outputs()]
    given = session.get_inputs()[0].name

    def find(picture: np.ndarray) -> list[Rect]:
        data = picture.transpose(2, 0, 1)[None].astype(np.float32)
        answers = session.run(names, {given: data})
        return [box for _sure, box in decode(dict(zip(names, answers, strict=True)))]

    return find


def look(
    project: Project, sheet: Sheet, sources: Sources, context: JobContext
) -> Iterator[list[Face]]:
    """The faces of every moment looked at, clip by clip. A clip is looked through once."""

    @functools.cache
    def finder() -> Callable[[np.ndarray], list[Rect]]:
        return _finder(models.find_faces())

    monitor, frame = Monitor.of(context), time.frame_ticks(sheet.rate)
    for number, clip in enumerate(project.clips[name] for name in sheet.main):
        media = project.media[project.recordings[clip.recording_id].members[0].media_id]
        source = sources(media, context.folder, monitor)
        size, length = (media.video.width, media.video.height), clip.out_frames * frame
        kept = _kept(source, clip.src_in, length, size)
        found = _read(kept)
        if found is None:
            pictures = _pictures(source.video, clip.src_in, length, size, monitor)
            found = [[list(box) for box in finder()(picture)] for picture in pictures]
            write_atomic(kept, json.dumps(found).encode())
        for place, boxes in enumerate(found):
            at = min(clip.src_in + place * time.TICKS // OFTEN, clip.src_in + length - frame)
            yield [Face(at, tuple(edge * max(size) / SIDE for edge in box)) for box in boxes]
        context.progress(number + 1, len(sheet.main))


def _kept(source: Source, src_in: int, length: int, size: tuple[int, int]) -> Path:
    """Where the faces of a piece of a recording are kept: named by all that they come from."""
    key = cache.key_of(
        {
            "version": VERSION,
            "model": models.FACES[0].sha256,
            "ffmpeg": checked_tools().build,
            "source": source.identity,
            "piece": [src_in, length, *size],
            "looked": [SIDE, OFTEN, SURE, SAME],
        }
    )
    return paths.cache_dir() / "faces" / f"{key}.json"


def _read(kept: Path) -> list | None:
    try:
        return json.loads(kept.read_bytes())
    except OSError, ValueError:
        return None


def _pictures(
    video: Path, src_in: int, length: int, size: tuple[int, int], monitor: Monitor
) -> np.ndarray:
    wide, high = (round(edge * SIDE / max(size)) for edge in size)
    with sound.workspace() as folder:
        ffmpeg(
            [
                *("-ss", seconds(Fraction(src_in, time.TICKS)), "-i", video),
                *("-t", seconds(Fraction(length, time.TICKS)), "-map", "0:V:0"),
                "-vf",
                f"fps={OFTEN}:round=up:start_time=0,scale={wide}:{high},"
                f"pad={SIDE}:{SIDE}:0:0,format=bgr24",
                *("-f", "rawvideo", folder / "pictures"),
            ],
            monitor=monitor,
        )
        return np.fromfile(folder / "pictures", dtype=np.uint8).reshape(-1, SIDE, SIDE, 3)


def ovals(found: list[Face], scene: Scene, src_in: int, src_out: int) -> tuple:
    """For each window, where its faces stay from one moment of the recording to another. A face
    that is not seen for a moment is where it was: retouching that blinks is seen at once."""
    result = []
    for window in scene.windows:
        source = _rect(window.source)
        for near in (time.TICKS // OFTEN, 3 * time.TICKS):
            here = [
                face.box
                for face in found
                if src_in - near <= face.src_at < src_out + near
                and source[0] <= (face.box[0] + face.box[2]) / 2 < source[2]
                and source[1] <= (face.box[1] + face.box[3]) / 2 < source[3]
            ]
            if here:
                break
        joined: list[Rect] = []
        for box in here if window.retouch else ():
            # What touches is one face that moved.
            touching = [other for other in joined if _shared(box, other) > 0]
            joined = [other for other in joined if other not in touching]
            both = [box, *touching]
            joined.append(
                (
                    *(min(b[n] for b in both) for n in (0, 1)),
                    *(max(b[n] for b in both) for n in (2, 3)),
                )
            )
        result.append(tuple(sorted(_wider(box) for box in joined)))
    return tuple(result)


def _wider(box: Rect) -> tuple[int, int, int, int]:
    """With the forehead and the ears, on a coarse grid: machines differ in the last digit."""
    wide, high = box[2] - box[0], box[3] - box[1]
    edges = box[0] - 0.14 * wide, box[1] - 0.16 * high, box[2] + 0.14 * wide, box[3] + 0.08 * high
    return tuple(8 * round(edge / 8) for edge in edges)


# --- where they are on the film -----------------------------------------------------------------


def _windows(scene: Scene | None, picture: tuple[int, int], canvas: Canvas) -> list[tuple]:
    """What is cut from the picture and where it stands: of a scene, or the whole picture."""
    if scene is None:
        scale = min(canvas.width / picture[0], canvas.height / picture[1])
        wide, high = picture[0] * scale, picture[1] * scale
        left, top = (canvas.width - wide) / 2, (canvas.height - high) / 2
        return [((0, 0, *picture), (left, top, left + wide, top + high))]
    return [(_rect(window.source), _rect(window.place)) for window in scene.windows]


def _rect(box: Box) -> Rect:
    return box.x, box.y, box.x + box.width, box.y + box.height


def _moved(box: Rect, source: Rect, place: Rect) -> Rect:
    across = (place[2] - place[0]) / (source[2] - source[0])
    down = (place[3] - place[1]) / (source[3] - source[1])
    return (
        *(place[0] + (box[0] - source[0]) * across, place[1] + (box[1] - source[1]) * down),
        *(place[0] + (box[2] - source[0]) * across, place[1] + (box[3] - source[1]) * down),
    )


def _written(page: lettering.Page, frame: int) -> list[tuple[str, Rect]]:
    """The places of the letters at a frame. A line is higher than the letters in it."""
    style, canvas, found = page.short.style, page.canvas, []

    def line(kind: str, text: str, top: float, look, face) -> None:
        text = captions.plain(captions.written(text, look.upper))
        half = face.width(text, look.size) / 2
        middle, edges = canvas.width / 2, (top + 0.15 * look.size, top + 0.85 * look.size)
        found.append((kind, (middle - half, edges[0], middle + half, edges[1])))

    for number, text in enumerate(page.short.hook):
        line("hook", text, style.top + number * style.hook.size, style.hook, page.faces[0])
    for item in page.shown:
        if item.first <= frame < item.last:
            top = canvas.height - style.bottom - style.captions.size
            line("captions", item.text, top, style.captions, page.faces[1])
    return found


def check(project: Project, sheet: Sheet, sources: Sources, context: JobContext) -> list[dict]:
    """Every place where letters lie on a face or a window cuts one, with its time in the film."""
    page = lettering.page(project, sheet, context.folder)
    if page is None:
        raise CadrikaError("not_a_short", f"{sheet.id} is not a short", hint="shorts.add")
    recording_id = project.clips[sheet.main[0]].recording_id
    media = project.media[project.recordings[recording_id].members[0].media_id]
    picture = media.video.width, media.video.height
    scenes = [item for item in project.scenes.values() if item.sheet_id == sheet.id]
    worst: dict[tuple[str, int], dict] = {}
    for found in look(project, sheet, sources, context):
        for face in found:
            [(film, _cut)] = in_film(project, sheet, recording_id, [face.src_at])
            frame = (film or 0) // time.frame_ticks(sheet.rate)
            scene = next((i for i in scenes if i.src_in <= face.src_at < i.src_out), None)
            for problem, deep in _problems(face, scene, picture, page, frame):
                key = problem, int((film or 0) // time.TICKS)
                if deep > worst.get(key, {"pixels": 0})["pixels"]:
                    worst[key] = {
                        **{"film": time.format_clock(film or 0), "problem": problem},
                        "pixels": round(deep),
                    }
    return sorted(worst.values(), key=lambda item: item["film"])


def _problems(
    face: Face, scene: Scene | None, picture: tuple[int, int], page: lettering.Page, frame: int
) -> Iterator[tuple[str, float]]:
    whole = _area(face.box)
    for source, place in _windows(scene, picture, page.canvas):
        inside = _shared(face.box, source)
        # A face with its middle elsewhere belongs to another window.
        middle = (face.box[0] + face.box[2]) / 2, (face.box[1] + face.box[3]) / 2
        if not (source[0] <= middle[0] < source[2] and source[1] <= middle[1] < source[3]):
            continue
        seen = _both(_moved(face.box, source, place), place)
        height = seen[3] - seen[1]
        real = _both(face.box, (0, 0, *picture))
        if inside < (1 - CUT) * min(whole, _area(real)):
            scale = (place[3] - place[1]) / (source[3] - source[1])
            lost = max(source[n] - real[n] if n < 2 else real[n] - source[n] for n in range(4))
            yield "a window cuts a face", lost * scale
        for kind, letters in _written(page, frame):
            touch = _both(seen, letters)
            if touch[2] > touch[0] and touch[3] - touch[1] > TOUCH * height:
                yield f"{kind} on a face", touch[3] - touch[1]


class Install(Arguments):
    source: str | None = None
    """a folder with the file, when there is no network"""


class Look(Arguments):
    sheet: str | None = None
    """of the short; may be left out when there is only one sheet"""


def install(arguments: Install) -> dict:
    source = Path(arguments.source) if arguments.source else None
    return {"model": str(models.install_faces(source))}


def module(sources: Sources) -> Module:
    def faces(context: JobContext, arguments: Look) -> dict:
        project = context.project()
        sheet = only(project.sheets, arguments.sheet, "sheet")
        found = check(project, sheet, sources, context)
        return {"revision": project.revision, "sheet": sheet.id, "found": found}

    return Module(
        "faces",
        (
            Tool("faces.install", "Install the model that finds faces", "system", Install, install),
            Tool(
                *("review.faces", "Whether letters lie on a face or a window cuts one", "job"),
                *(Look, faces),
            ),
        ),
    )
