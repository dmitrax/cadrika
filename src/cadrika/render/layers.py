"""What lies over a picture: masks first, then the windows of a scene.

A mask stands on the time of a recording. It is cut together with it and never moved, and its
edges go outwards to whole frames and even pixels: half a letter is still a letter.
"""

import functools
import itertools
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Box, Canvas, Clip, Mask, Project, Scene, Sheet
from cadrika.core.time import Rate
from cadrika.ffmpeg.run import ffprobe
from cadrika.platform.download import sha256_of

# A blurred mask is first made of squares this large, a part of the height of the picture:
# what is averaged away cannot be sharpened back.
SQUARES = 30
COLOURS = ("color_range", "color_space", "color_primaries", "color_transfer")


Oval = tuple[int, int, int, int]
"""Left, top, right and bottom of what a face stays in for the whole segment."""


@dataclass(frozen=True)
class Layers:
    """One segment under the same masks and in the same scene from its first frame to its last.

    `at` and `length` are frames of the whole run of the scene: a fade goes on over a cut.
    """

    masks: tuple[Mask, ...]
    scene: Scene | None = None
    at: int = 0
    length: int = 0
    art: Path | None = None
    canvas: Canvas | None = None
    faces: tuple[tuple[Oval, ...], ...] = ()
    """of each window, where the skin is to be evened out, in pixels of the recording"""

    @property
    def fade(self) -> int:
        return min(self.scene.fade_frames, self.length // 2) if self.scene else 0


@dataclass(frozen=True)
class Part:
    """A piece of a clip: frames `first` to `last` of it."""

    clip: Clip
    masks: tuple[Mask, ...]
    scene: Scene | None


def _frames(clip: Clip, frame: int, src_in: int, src_out: int, outwards: bool) -> tuple[int, int]:
    """A range of the recording as frames of a clip, held inside it."""
    first, last = Fraction(src_in - clip.src_in, frame), Fraction(src_out - clip.src_in, frame)
    if outwards:
        edges = first.numerator // first.denominator, -(-last.numerator // last.denominator)
    else:
        edges = time.half_up(first), time.half_up(last)
    return tuple(max(0, min(clip.out_frames, edge)) for edge in edges)


def _divide(project: Project, sheet: Sheet, clip: Clip) -> list[Part]:
    """A clip in pieces, each under the same layers all through."""
    frame = time.frame_ticks(sheet.rate)
    found = [
        (item, _frames(clip, frame, item.src_in, item.src_out, outwards=isinstance(item, Mask)))
        for item in (*project.masks.values(), *project.scenes.values())
        if item.recording_id == clip.recording_id
        and getattr(item, "sheet_id", sheet.id) == sheet.id
    ]
    found = [(item, edges) for item, edges in found if edges[0] < edges[1]]
    edges = sorted({0, clip.out_frames, *(edge for _item, both in found for edge in both)})
    parts = []
    for first, last in itertools.pairwise(edges):
        here = [item for item, both in found if both[0] <= first and last <= both[1]]
        parts.append(
            Part(
                _piece(clip, first, last, frame),
                tuple(sorted((i for i in here if isinstance(i, Mask)), key=lambda i: i.id)),
                next((item for item in here if isinstance(item, Scene)), None),
            )
        )
    return parts


def _piece(clip: Clip, first: int, last: int, frame: int) -> Clip:
    return clip.model_copy(
        update={"src_in": clip.src_in + first * frame, "out_frames": last - first}
    )


def arrange(project: Project, sheet: Sheet, folder: Path) -> list[tuple[Clip, Layers | None]]:
    """The clips of a sheet, divided where a layer or a fade begins or ends."""
    parts = [
        part
        for clip in (project.clips[name] for name in sheet.main)
        if clip.enabled
        for part in _divide(project, sheet, clip)
    ]
    found: list[tuple[Clip, Layers | None]] = []
    number = 0
    while number < len(parts):
        run = [parts[number]]
        while (
            run[0].scene
            and number + len(run) < len(parts)
            and parts[number + len(run)].scene is run[0].scene
        ):
            run.append(parts[number + len(run)])
        number += len(run)
        found += _run(run, sheet, folder)
    return found


def _run(run: list[Part], sheet: Sheet, folder: Path) -> list[tuple[Clip, Layers | None]]:
    scene = run[0].scene
    if scene is None:
        return [(part.clip, Layers(part.masks) if part.masks else None) for part in run]
    frame = time.frame_ticks(sheet.rate)
    length = sum(part.clip.out_frames for part in run)
    fade = min(scene.fade_frames, length // 2)
    art = _art(scene, folder)
    found, at = [], 0
    for part in run:
        size = part.clip.out_frames
        edges = {0, size, *(edge - at for edge in (fade, length - fade) if 0 < edge - at < size)}
        for first, last in zip(sorted(edges), sorted(edges)[1:], strict=False):
            layers = Layers(part.masks, scene, at + first, length, art, sheet.canvas)
            found.append((_piece(part.clip, first, last, frame), layers))
        at += size
    return found


def _art(scene: Scene, folder: Path) -> Path | None:
    if scene.art is None:
        return None
    path = folder / scene.art.path
    if not path.is_file() or sha256_of(path) != scene.art.sha256:
        raise CadrikaError(
            "art_missing", f"{scene.art.path} is missing or was changed", hint="scene.add again"
        )
    return path


@functools.cache
def colours(video: Path) -> str:
    """How the colours of a file are written, as a filter. A layer brings marks of its own, and a
    segment with other marks than its neighbours does not join them."""
    stream = ffprobe(
        ["-select_streams", "V:0", "-show_entries", f"stream={','.join(COLOURS)}", video]
    )["streams"][0]
    names = ("range", "colorspace", "color_primaries", "color_trc")
    marks = zip(names, (stream.get(name, "unknown") for name in COLOURS), strict=True)
    return "setparams=" + ":".join(f"{name}={value}" for name, value in marks)


def matrix(video: Path) -> str:
    """Which numbers a colour becomes in this file."""
    return colours(video).partition(":colorspace=")[2].partition(":")[0]


# --- the graph ----------------------------------------------------------------------------------


def _even(box: Box, width: int, height: int) -> tuple[int, int, int, int]:
    """Outwards to even pixels: a colour belongs to two of them each way."""
    left, top = box.x - box.x % 2, box.y - box.y % 2
    right = min(width, box.x + box.width + (box.x + box.width) % 2)
    bottom = min(height, box.y + box.height + (box.y + box.height) % 2)
    return left, top, right - left, bottom - top


def _flat(color: str, width: int, height: int, alpha: str = "1") -> str:
    """One frame of a colour. `overlay` holds the last frame for as long as the film goes on."""
    return (
        f"color=c=0x{color[1:]}@{alpha}:s={width}x{height}:r=1:d=1,format=yuva420p,trim=end_frame=1"
    )


def _masked(layers: Layers, size: tuple[int, int]) -> list[str]:
    lines, last = [], "p0"
    for number, mask in enumerate(layers.masks, 1):
        x, y, width, height = _even(mask.box, *size)
        if mask.kind == "cover":
            lines.append(f"{_flat(mask.color, width, height)}[m{number}]")
        else:
            square = max(16, size[1] // SQUARES)
            small = f"{-(-width // square)}:{-(-height // square)}"
            lines += [
                f"[{last}]split[q{number}][r{number}]",
                f"[r{number}]crop={width}:{height}:{x}:{y},scale={small}:flags=area,"
                f"scale={width}:{height}:flags=bicubic[m{number}]",
            ]
            last = f"q{number}"
        lines.append(f"[{last}][m{number}]overlay={x}:{y}[p{number}]")
        last = f"p{number}"
    return lines


def placed(place: Box, layers: Layers, canvas: Canvas) -> tuple[int, int, int, int]:
    """From the canvas of the sheet to that of this film, on even pixels."""
    across = Fraction(canvas.width, layers.canvas.width)
    down = Fraction(canvas.height, layers.canvas.height)

    def near(value: Fraction) -> int:
        return 2 * time.half_up(value / 2)

    x, y = near(place.x * across), near(place.y * down)
    right, bottom = near((place.x + place.width) * across), near((place.y + place.height) * down)
    return x, y, max(2, right - x), max(2, bottom - y)


def _rounded(width: int, height: int, radius: int) -> str:
    """A white window with soft round corners, as one frame of grey."""
    far = "hypot(max(0\\,abs(X-{w}/2+0.5)-{w}/2+{r})\\,max(0\\,abs(Y-{h}/2+0.5)-{h}/2+{r}))"
    corner = far.format(w=width, h=height, r=radius)
    return (
        f"color=c=black:s={width}x{height}:r=1:d=1,format=gray,trim=end_frame=1,"
        f"geq=lum='255*clip({radius}+0.5-{corner}\\,0\\,1)',loop=-1:1:0"
    )


def _retouched(
    number: int, ovals: tuple[Oval, ...], source: Box, size: tuple[int, int], strength: int
) -> list[str]:
    """Skin made even: what is of the colour of skin, inside the ovals, and not at an edge.
    Eyes, glasses, brows and hair have edges and stay sharp."""
    wide, high = size
    across, down = Fraction(wide, source.width), Fraction(high, source.height)
    shapes = []
    for left, top, right, bottom in ovals:
        x, y = float((left + right) / 2 - source.x) * across, (top + bottom) / 2 - source.y
        radii = float((right - left) * across / 2), float((bottom - top) * down / 2)
        shapes.append(
            f"clip((1.1-pow((X-{float(x):.0f})/{radii[0]:.0f}\\,2)"
            f"-pow((Y-{float(y * down):.0f})/{radii[1]:.0f}\\,2))*5\\,0\\,1)"
        )
    inside = functools.reduce(lambda one, other: f"max({one}\\,{other})", shapes)
    a, k = f"[e{number}", f"k{number}"
    share = f"{strength / 100:g}"
    return [
        f"{a}]format=yuv444p,split=4{a}a]{a}b]{a}c]{a}d]",
        f"{a}b]bilateral=sigmaS=10:sigmaR=0.1:planes=7{a}s]",
        # How red and how little blue: skin of any lightness is on one side of both.
        f"{a}c]extractplanes=u+v[{k}u][{k}v]",
        f"[{k}u]lutyuv=y='255*clip((150-val)/10\\,0\\,1)'[{k}1]",
        f"[{k}v]lutyuv=y='255*clip((val-134)/8\\,0\\,1)'[{k}2]",
        f"{a}d]extractplanes=y,sobel,gblur=sigma=2,"
        f"lutyuv=y='255*(1-clip((val-22)/30\\,0\\,1))'[{k}3]",
        f"color=c=black:s={wide}x{high}:r=1:d=1,format=gray,trim=end_frame=1,"
        f"geq=lum='255*{share}*{inside}'[{k}4]",
        f"[{k}1][{k}2]blend=all_mode=multiply[{k}5]",
        f"[{k}5][{k}3]blend=all_mode=multiply[{k}6]",
        f"[{k}6][{k}4]blend=all_mode=multiply,gblur=sigma=4,split=3[{k}7][{k}8][{k}9]",
        f"[{k}7][{k}8][{k}9]mergeplanes=0x001020:yuv444p[{k}m]",
        f"{a}a]{a}s][{k}m]maskedmerge[r{number}]",
    ]


def _scene(layers: Layers, canvas: Canvas, rate: Rate, fit: str, source: str) -> list[str]:
    scene, width, height = layers.scene, canvas.width, canvas.height
    fading = layers.at < layers.fade or layers.at >= layers.length - layers.fade
    ways = ["back", *(f"w{number}" for number in range(len(scene.windows)))]
    ways += ["plain"] if fading and layers.fade else []
    lines = [f"[{source}]split={len(ways)}" + "".join(f"[{way}]" for way in ways)]

    part = scene.behind
    crop = f"crop={part.width}:{part.height}:{part.x}:{part.y}," if part else ""
    if scene.background == "blurred":
        # Of the shape of the film, or an upright one is blurred into stripes.
        small = "scale=90:160,boxblur=5:2" if height > width else "scale=160:90,boxblur=6:2"
        back = f"{crop}{small},scale={width}:{height}:flags=bicubic,setsar=1"
    else:
        back = f"{crop}{fit}"
    alpha = "1" if scene.background == "color" else f"{scene.dim / 100:g}"
    lines += [
        f"[back]{back}[b0]",
        f"{_flat(scene.color, width, height, alpha)}[veil]",
        "[b0][veil]overlay=0:0[s0]",
    ]
    for number, window in enumerate(scene.windows):
        box = window.source
        x, y, wide, high = placed(window.place, layers, canvas)
        shown = (
            f"[w{number}]crop={box.width}:{box.height}:{box.x}:{box.y},"
            f"scale={wide}:{high}:flags=lanczos,setsar=1"
        )
        ovals = layers.faces[number] if layers.faces else ()
        if window.retouch and ovals:
            lines.append(f"{shown}[e{number}]")
            lines += _retouched(number, ovals, box, (wide, high), window.retouch)
            shown = f"[r{number}]null"
        radius = time.half_up(Fraction(window.radius * canvas.height, layers.canvas.height))
        if radius:
            lines += [
                f"{shown},format=yuva420p[c{number}]",
                f"{_rounded(wide, high, min(radius, wide // 2, high // 2))}[a{number}]",
                f"[c{number}][a{number}]alphamerge[d{number}]",
            ]
        else:
            lines.append(f"{shown}[d{number}]")
        lines.append(f"[s{number}][d{number}]overlay={x}:{y}[s{number + 1}]")
    done = f"s{len(scene.windows)}"
    if layers.art:
        lines += [
            f"[1:v]scale={width}:{height}:flags=lanczos,setsar=1[art]",
            f"[{done}][art]overlay=0:0[t]",
        ]
        done = "t"
    if "plain" in ways:
        # Frame by frame: how much of the scene is there already, or still. Frames are told by
        # their time: the filter has a count of its own, and it begins at one.
        step = layers.fade + 1
        now = f"(T*{rate[0]}/{rate[1]}+{layers.at})"
        share = f"min(1\\,min(({now}+1)/{step}\\,({layers.length}-{now})/{step}))"
        lines += [
            f"[plain]{fit},format=yuv420p[u]",
            f"[{done}]format=yuv420p[v0]",
            f"[u][v0]blend=all_expr='A+(B-A)*{share}'[x]",
        ]
        done = "x"
    lines.append(f"[{done}]null[done]")
    return lines


def lines(
    layers: Layers,
    start: str,
    fit: str,
    end: str,
    size: tuple[int, int],
    canvas: Canvas,
    rate: Rate,
) -> list[str]:
    """The whole graph: `start` numbers the frames, `fit` puts a picture on the canvas and `end`
    leaves it as every other segment is."""
    found = [f"[0:V:0]{start},scale=iw*sar:ih,setsar=1,format=yuv420p[p0]", *_masked(layers, size)]
    source = f"p{len(layers.masks)}"
    if layers.scene is None:
        return [*found, f"[{source}]{fit},{end}[v]"]
    return [*found, *_scene(layers, canvas, rate, fit, source), f"[done]{end}[v]"]
