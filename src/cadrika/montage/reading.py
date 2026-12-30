"""What was said, for whoever decides what to cut: lines of words with their numbers.

A line is `first-last  time  text  (pause)`. The numbers are how a word is named afterwards: a
time drifts with the recogniser, a quotation may stand twice, a number of one transcript never
means another word.
"""

from pydantic import Field

from cadrika.core import time
from cadrika.core.captions import left_of
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Project, Recording
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Files, Module, Tool
from cadrika.core.words import Word, Words
from cadrika.montage.pauses import only_media, words_of

# A line ends at a full stop, before a silence of this many ticks, or when it is this long.
SILENCE, LONGEST = time.TICKS // 2, 30
STOPS = (".", "?", "!", "\u2026")
# Of what was cut, and lines on each side of it.
MARK, BESIDE = 200, 2


class Read(Arguments):
    first: int = Field(0, ge=0)
    """the number of the word to begin with, as `next` of the page before"""
    film: bool = False
    """only what is on the sheet now, with a mark where words were cut"""
    joins: bool = False
    """only the lines beside words that were cut, to see whether what is left still makes sense;
    a filler alone breaks no thought and is not such a place"""
    characters: int = Field(12_000, ge=200, le=40_000)
    """about how much text to give at once"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def spoken(project: Project, recording: Recording, files: Files) -> tuple[str, Words]:
    known = words_of(project, only_media(project, recording), files.path)
    if known is None:
        raise CadrikaError("no_words", "there is no transcript", hint="speech.transcribe")
    return known


def lines(words: list[Word], left: list[bool]) -> list[tuple[int, int, str]]:
    """Every word is in exactly one line: numbers of the first and the last, and the text."""
    found, first = [], 0
    for number, word in enumerate(words):
        after = words[number + 1] if number + 1 < len(words) else None
        pause = after.src_in - word.src_out if after else 0
        whole = word.text.endswith(STOPS) or number - first + 1 >= LONGEST
        if after and not whole and pause < SILENCE and left[number] == left[number + 1]:
            continue
        name = f"{first}-{number}"
        if left[first]:
            clock = time.format_clock(words[first].src_in)[:-2]
            text = " ".join(item.text for item in words[first : number + 1])
            silence = f"  ({pause / time.TICKS:.1f})" if pause >= SILENCE else ""
            found.append((first, number, f"{name}  {clock}  {text}{silence}"))
        else:
            # One mark for all that was cut here, however many lines it was.
            begun = found.pop()[0] if first and not left[first - 1] else first
            text = " ".join(item.text for item in words[begun : number + 1])
            text = text if len(text) <= MARK else f"{text[:MARK]}\u2026"
            found.append((begun, number, f"{begun}-{number}  cut: {text}"))
        first = number + 1
    return found


def _beside_marks(
    found: list[tuple[int, int, str]], left: list[bool], fillers: set[int]
) -> list[tuple[int, int, str]]:
    marks = [
        place
        for place, (first, last, _text) in enumerate(found)
        if not left[first] and not fillers.issuperset(range(first, last + 1))
    ]
    near = {place + step for place in marks for step in range(-BESIDE, BESIDE + 1)}
    return [line for place, line in enumerate(found) if place in near]


def read(project: Project, files: Files, arguments: Read) -> dict:
    recording = only(project.recordings, arguments.recording, "recording")
    transcript, known = spoken(project, recording, files)
    words = known.words
    left, fillers = [True] * len(words), set()
    if arguments.film or arguments.joins:
        sheet = only(project.sheets, arguments.sheet, "sheet")
        left, fillers = left_of(project, sheet, recording.id, transcript, words)
    whole = lines(words, left)
    page, size, following = [], 0, None
    for first, last, text in _beside_marks(whole, left, fillers) if arguments.joins else whole:
        if last < arguments.first:
            continue
        if page and size + len(text) > arguments.characters:
            following = first
            break
        page.append(text)
        size += len(text)
    return {
        "revision": project.revision,
        "transcript": transcript,
        "words": len(words),
        "lines": page,
        "next": following,
    }


MODULE = Module(
    "reading",
    (Tool("words.read", "What was said, with the numbers of the words", "files", Read, read),),
)
