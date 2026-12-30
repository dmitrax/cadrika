"""The words over a short, as a file for libass: a hook, captions, and a shade under them.

Each segment gets a file of its own with the time of the segment. Nothing in it moves, so a
frame looks the same whichever segment it is in, and a changed word renders again only the
segments where it is seen.
"""

import shutil
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from cadrika.core import captions, letters
from cadrika.core.approvals import short_of
from cadrika.core.captions import STARS, Shown
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Art, Canvas, Project, Sheet, Short
from cadrika.core.time import Rate
from cadrika.core.words import load
from cadrika.platform.download import sha256_of

NAME, FONTS = "letters.ass", "fonts"
FILTER = f",ass=filename={NAME}:fontsdir={FONTS}"
# The shade grows in steps this high, over this many pixels on each side of the captions.
STEP, RISE = 4, 130
HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes
{matrix}
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,\
Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,\
MarginR,MarginV,Encoding
Style: Shade,x,20,&H00000000,&H00000000,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
{hook}
{captions}

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


@dataclass(frozen=True)
class Lettering:
    """What one segment needs: the file for libass and the fonts it names."""

    text: str
    fonts: tuple[tuple[Path, str], ...]

    def lay(self, folder: Path) -> None:
        """Beside each other under bare names: a colon of a Windows drive ends an option."""
        (folder / FONTS).mkdir(parents=True)
        (folder / NAME).write_text(self.text, encoding="utf-8", newline="\n")
        for path, sha256 in self.fonts:
            shutil.copyfile(path, folder / FONTS / f"{sha256[:16]}.ttf")


def _colour(color: str) -> str:
    return f"&H{color[5:7]}{color[3:5]}{color[1:3]}&".upper()


def _style(name: str, face: letters.Face, size: int, color: str, place: str) -> str:
    bold, italic = (-1 if on else 0 for on in (face.bold, face.italic))
    first = _colour(color).replace("&H", "&H00").rstrip("&")
    return (
        f"Style: {name},{face.family},{size},{first},{first},&H00000000,&H00000000,"
        f"{bold},{italic},0,0,100,100,0,0,1,0,0,{place},1"
    )


def _drawn(text: str, color: str, accent: str) -> str:
    """Braces and backslashes are commands of the format and never a part of speech."""
    text = text.replace("\\", "/").replace("{", "(").replace("}", ")")
    here, there = _colour(accent), _colour(color)
    return STARS.sub(lambda found: f"{{\\c{here}}}{found[1]}{{\\c{there}}}", text)


def _clock(frame: int, rate: Rate) -> str:
    """Half a frame early: a frame is then on the right side of the edge, whatever is rounded."""
    hundredths = max(0, round(Fraction((2 * frame - 1) * rate[1] * 100, 2 * rate[0])))
    seconds, rest = divmod(hundredths, 100)
    return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}.{rest:02}"


def _shade(short: Short, canvas: Canvas, end: str) -> list[str]:
    """A soft band behind the captions, darkest at the letters and gone above and under them: the
    letters are read over anything, and the rest of the picture stays as it is."""
    style, lines = short.style, []
    low = canvas.height - style.bottom
    high = low - style.captions.size
    for y in range(max(0, high - RISE), min(canvas.height, low + RISE), STEP):
        away = max(high - y, y - low, 0) / RISE
        # Eased at both ends, so that no edge of the band is seen.
        share = (1 - away) ** 2 * (1 + 2 * away) * style.shade / 100
        if alpha := round(255 * share):
            box = f"m 0 0 l {canvas.width} 0 {canvas.width} {STEP} 0 {STEP}"
            lines.append(
                f"Dialogue: 0,0:00:00.00,{end},Shade,,0,0,0,,"
                f"{{\\pos(0,{y})\\alpha&H{255 - alpha:02X}&\\p1}}{box}{{\\p0}}"
            )
    return lines


@dataclass(frozen=True)
class Page:
    """Everything written on one short, before it is divided into segments."""

    short: Short
    canvas: Canvas
    rate: Rate
    shown: tuple[Shown, ...]
    faces: tuple[letters.Face, letters.Face]
    fonts: tuple[tuple[Path, str], ...]

    def segment(self, start: int, frames: int, matrix: str = "") -> Lettering:
        """`matrix` is how the colours of the picture are written, as `layers.matrix` tells it."""
        style, end = self.short.style, _clock(frames + 1, self.rate)
        hook, below = (
            _style("Hook", self.faces[0], style.hook.size, style.color, f"8,0,0,{style.top}"),
            _style(
                "Said", self.faces[1], style.captions.size, style.color, f"2,0,0,{style.bottom}"
            ),
        )
        size = {"width": self.canvas.width, "height": self.canvas.height}
        lines = _shade(self.short, self.canvas, end)
        over = r"\N".join(
            _drawn(captions.written(line, style.hook.upper), style.color, style.accent)
            for line in self.short.hook
        )
        lines.append(f"Dialogue: 1,0:00:00.00,{end},Hook,,0,0,0,,{over}")
        for item in self.shown:
            first, last = max(0, item.first - start), min(frames, item.last - start)
            if first < last:
                to = end if last == frames else _clock(last, self.rate)
                text = _drawn(item.text, style.color, style.accent)
                lines.append(f"Dialogue: 2,{_clock(first, self.rate)},{to},Said,,0,0,0,,{text}")
        # Without the line libass takes the old matrix, and there it is the right one.
        told = "YCbCr Matrix: TV.709\n" if matrix == "bt709" else ""
        text = HEAD.format(**size, matrix=told, hook=hook, captions=below) + "\n".join(lines) + "\n"
        return Lettering(text, self.fonts)


def _font(folder: Path, font: Art) -> tuple[Path, str]:
    path = folder / font.path
    if not path.is_file() or sha256_of(path) != font.sha256:
        raise CadrikaError("font_missing", f"{font.path} is missing or was changed")
    return path, font.sha256


def page(project: Project, sheet: Sheet, folder: Path) -> Page | None:
    """Of a sheet that is a short; other sheets have nothing written on them."""
    short = short_of(project, sheet)
    if short is None:
        return None
    words = load(folder, project.transcripts[short.transcript_id]).words
    fonts = [_font(folder, look.font) for look in (short.style.hook, short.style.captions)]
    faces = tuple(letters.read(path.read_bytes()) for path, _sum in fonts)
    if wrong := captions.problems(short, sheet.canvas, *faces):
        raise CadrikaError("does_not_fit", wrong[0]["problem"], details=wrong)
    return Page(
        short,
        sheet.canvas,
        sheet.rate,
        tuple(captions.timed(project, sheet, words)),
        faces,
        tuple(dict.fromkeys(fonts)),
    )
