"""What a font file says about itself: its name, which letters it has and how wide they are.

Read here and not asked of the renderer: a line that does not fit, or a letter the font does
not have, is refused before anything is rendered.
"""

import functools
import struct
from dataclasses import dataclass

from cadrika.core.errors import CadrikaError


@dataclass(frozen=True)
class Face:
    family: str
    bold: bool
    italic: bool
    height: int
    """of a line, in units of the font: what a size in pixels is the size of"""
    widths: dict[int, int]
    """by the code of a letter"""

    def width(self, text: str, size: int) -> float:
        """In pixels. Pairs of letters may stand a little closer, never further apart."""
        return sum(self.widths.get(ord(letter), 0) for letter in text) * size / self.height

    def missing(self, text: str) -> str:
        return "".join(dict.fromkeys(item for item in text if ord(item) not in self.widths))


def _codes(data: bytes, at: int) -> dict[int, int]:
    """From the code of a letter to the number of its picture."""
    count = struct.unpack_from(">H", data, at + 2)[0]
    tables = {}
    for number in range(count):
        platform, kind, offset = struct.unpack_from(">HHL", data, at + 4 + 8 * number)
        if (platform, kind) in ((3, 10), (3, 1), (0, 3), (0, 4)):
            tables[struct.unpack_from(">H", data, at + offset)[0]] = at + offset
    if 12 in tables:
        start, found = tables[12], {}
        for number in range(struct.unpack_from(">L", data, start + 12)[0]):
            first, last, glyph = struct.unpack_from(">LLL", data, start + 16 + 12 * number)
            found.update((code, glyph + code - first) for code in range(first, last + 1))
        return found
    start = tables[4]
    size = struct.unpack_from(">H", data, start + 6)[0] // 2
    ends, starts, deltas, offsets = (
        struct.unpack_from(f">{size}H", data, start + 14 + 2 * size * part + (2 if part else 0))
        for part in range(4)
    )
    base, found = start + 16 + 6 * size, {}
    for number in range(size):
        for code in range(starts[number], min(ends[number], 0xFFFE) + 1):
            glyph = code
            if offsets[number]:
                place = base + 2 * number + offsets[number] + 2 * (code - starts[number])
                glyph = struct.unpack_from(">H", data, place)[0]
                if not glyph:
                    continue
            if glyph := (glyph + deltas[number]) & 0xFFFF:
                found[code] = glyph
    return found


def _names(data: bytes, at: int) -> dict[int, str]:
    count, strings = struct.unpack_from(">HH", data, at + 2)
    found = {}
    for number in range(count):
        platform, _kind, language, name, length, offset = struct.unpack_from(
            ">6H", data, at + 6 + 12 * number
        )
        if platform == 3 and language == 0x409:
            start = at + strings + offset
            found[name] = data[start : start + length].decode("utf-16-be")
    return found


@functools.lru_cache(maxsize=32)
def read(data: bytes) -> Face:
    try:
        count = struct.unpack_from(">H", data, 4)[0]
        tables = {}
        for number in range(count):
            tag, _sum, offset, _length = struct.unpack_from(">4s3L", data, 12 + 16 * number)
            tables[tag.decode("latin-1")] = offset
        if "fvar" in tables:
            raise CadrikaError(
                "variable_font",
                "the file holds many weights at once, and which one is drawn is not known",
                hint="take the file of one weight",
            )
        names = _names(data, tables["name"])
        ascent, descent = struct.unpack_from(">HH", data, tables["OS/2"] + 74)
        measured = struct.unpack_from(">H", data, tables["hhea"] + 34)[0]
        advances = [
            struct.unpack_from(">H", data, tables["hmtx"] + 4 * number)[0]
            for number in range(measured)
        ]
        widths = {
            code: advances[min(glyph, measured - 1)]
            for code, glyph in _codes(data, tables["cmap"]).items()
        }
        style = names.get(2, "")
        return Face(names[1], "Bold" in style, "Italic" in style, ascent + descent, widths)
    except (struct.error, KeyError, IndexError, UnicodeDecodeError) as error:
        raise CadrikaError("not_a_font", f"the file is not a TrueType font ({error!r})") from None
