"""Words that fill a pause, when they stand alone.

A filler is cut only as an island: a short sound between two silences, in which nothing but
fillers was heard. Inside running speech the edges of a word are not known well enough, and a
join there is heard.
"""

import bisect
import itertools
from dataclasses import dataclass
from importlib import resources

from cadrika.core import cuts
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Project, WordRange
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, JobContext, Module, Tool
from cadrika.core.words import Words
from cadrika.montage import pauses
from cadrika.montage.pauses import WINDOW, WINDOW_MS, Voice
from cadrika.montage.placing import place

# In windows: the longest island, and the shortest silence on each side of it.
LONGEST, BESIDE = 1000 // WINDOW_MS, 200 // WINDOW_MS


def plain(text: str) -> str:
    """Letters alone, in one case, each run of one letter as one: `Mm-hmm.` is `mhm`."""
    letters = (letter for letter in text.casefold() if letter.isalnum())
    return "".join(letter for letter, _run in itertools.groupby(letters))


def known_fillers() -> frozenset[str]:
    text = resources.files("cadrika.montage").joinpath("fillers_ru.txt").read_text("utf-8")
    lines = (line.strip() for line in text.splitlines())
    return frozenset(plain(line) for line in lines if line and not line.startswith("#"))


@dataclass(frozen=True)
class Island:
    """A sound between the silences `before` and `after`, by their numbers, and its words."""

    before: int
    after: int
    first: int
    last: int


def islands(silent: list[tuple[int, int]], words: Words, fillers: frozenset[str]) -> list[Island]:
    given = [(word.raw_in + word.raw_out) // 2 for word in words.words]
    starts, ends = [[getattr(word, edge) for word in words.words] for edge in ("src_in", "src_out")]
    found = []
    for number, (left, right) in enumerate(itertools.pairwise(silent)):
        sides = min(left[1] - left[0], right[1] - right[0])
        if right[0] - left[1] >= LONGEST or sides < BESIDE:
            continue
        # Neither time of a word is sure, so whatever either of them puts here counts: a word
        # too many leaves the island alone, a word too few could cut speech.
        first = min(
            bisect.bisect_left(given, (left[0] + left[1]) // 2 * WINDOW),
            bisect.bisect_right(ends, left[1] * WINDOW + pauses.SLACK),
        )
        last = max(
            bisect.bisect_left(given, (right[0] + right[1]) // 2 * WINDOW),
            bisect.bisect_left(starts, right[0] * WINDOW - pauses.SLACK),
        )
        said = [plain(word.text) for word in words.words[first:last]]
        if said and all(word in fillers for word in said):
            found.append(Island(number, number + 1, first, last))
    return found


def wanted(
    silent: list[tuple[int, int]], found: list[Island], words: Words, transcript: str
) -> list[cuts.Found]:
    """Islands in a row go in one cut, with the silence between them."""
    pieces = []
    rows: list[list[Island]] = []
    for island in found:
        if rows and rows[-1][-1].after == island.before:
            rows[-1].append(island)
        else:
            rows.append([island])
    for row in rows:
        left, right = silent[row[0].before], silent[row[-1].after]
        # What a pause keeps, or half of a silence too short for it.
        start = left[0] + min(18, (left[1] - left[0]) // 2)
        end = right[1] - min(22, (right[1] - right[0]) // 2)
        said = " ".join(word.text for word in words.words[row[0].first : row[-1].last])
        span = WordRange(transcript_id=transcript, first=row[0].first, last=row[-1].last - 1)
        pieces.append(
            cuts.Found(start * WINDOW, end * WINDOW, f"filler: {said}", "word", words=span)
        )
    return pieces


class Find(Arguments):
    quieter_than: int | None = pauses.Find.model_fields["quieter_than"]
    """dB of full scale, as for the pauses"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def module(voice: Voice) -> Module:
    def find(context: JobContext, arguments: Find) -> dict:
        project = context.project()
        recording = only(project.recordings, arguments.recording, "recording")
        media = pauses.only_media(project, recording)
        known = pauses.words_of(project, media, context.folder)
        if known is None:
            raise CadrikaError(
                "no_words", "fillers are found among words", hint="run speech.transcribe first"
            )
        transcript, words = known
        levels = pauses.loudness(voice(media, context))
        measured = pauses.measured_levels(levels, arguments.quieter_than)
        silent = pauses.silences(levels, measured["quieter_than"])
        found = wanted(silent, islands(silent, words, known_fillers()), words, transcript)

        def edit(project: Project) -> dict:
            sheet = only(project.sheets, arguments.sheet, "sheet")
            placed = place(project, sheet, project.recordings[recording.id], found, "word")
            return {"levels": measured, "found": len(found), **placed}

        return context.commit(edit)

    return Module(
        "fillers",
        (
            Tool(
                *("cuts.find_fillers", "Propose to cut fillers that stand alone", "job"),
                *(Find, find),
                changes=True,
            ),
        ),
    )
