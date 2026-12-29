"""Cuts by what was said. Whoever asks names the words; the edges are found here, in the sound.

The words are quoted and looked for among the numbers given, so nobody has to count: a
quotation that is not there, or is there twice, is refused and not guessed at.
"""

import bisect

from pydantic import Field

from cadrika.core import cuts, time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Project, WordRange, recording_length
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, JobContext, Module, Tool
from cadrika.core.words import Word
from cadrika.montage import pauses
from cadrika.montage.fillers import BESIDE
from cadrika.montage.pauses import WINDOW, Voice

# What stays of a silence beside a cut, in windows: the same as of a long pause.
AFTER, BEFORE = 18, 22


class Said(Arguments):
    first: int = Field(ge=0)
    """the number of a word, from words.read: look from here"""
    last: int = Field(ge=0)
    """to here, this word too; the numbers of a whole line will do"""
    text: str = Field(min_length=1)
    """the words to cut, as they are in the transcript, all of them"""
    reason: str = Field(min_length=1)
    """why, for whoever looks at it later"""


class Propose(Arguments):
    transcript: str
    """from the answer of words.read: numbers of another one mean other words"""
    words: list[Said] = Field(min_length=1)
    """a list of {first, last, text, reason}"""
    quieter_than: int | None = pauses.Find.model_fields["quieter_than"]
    """dB of full scale, as for the pauses"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def bare(text: str) -> str:
    """Letters and digits in one case: marks and dashes are often quoted otherwise."""
    return "".join(letter for letter in text.casefold() if letter.isalnum())


def find(words: list[Word], asked: Said) -> tuple[int, int] | str:
    """Numbers of the first and the last word of the quotation, or what is wrong with it."""
    if not asked.first <= asked.last < len(words):
        return f"the words are numbered from 0 to {len(words) - 1}, the first one first"
    quoted = [name for part in asked.text.split() if (name := bare(part))]
    if not quoted:
        return "there are no words in the text"
    # A mark that stands alone is a word of the transcript and not of the quotation.
    there = [
        (number, name)
        for number in range(asked.first, asked.last + 1)
        if (name := bare(words[number].text))
    ]
    size = len(quoted)
    found = [
        at
        for at in range(len(there) - size + 1)
        if [name for _number, name in there[at : at + size]] == quoted
    ]
    if len(found) == 1:
        return there[found[0]][0], there[found[0] + size - 1][0]
    if found:
        return f"the text is there {len(found)} times: narrow first and last"
    said = " ".join(word.text for word in words[asked.first : asked.last + 1])
    return f"the text is not there, but: {said[:300]}"


def edge(silent: list[tuple[int, int]], left: Word, right: Word) -> tuple[int, int, bool]:
    """Between two words: where a cut may begin, where it may end, and whether there is
    silence enough for nobody to hear it."""
    middle = [(word.src_in + word.src_out) // 2 // WINDOW for word in (left, right)]
    number = bisect.bisect_right(silent, middle[0], key=lambda piece: piece[1])
    inside = []
    while number < len(silent) and silent[number][0] < middle[1]:
        inside.append(silent[number])
        number += 1
    if not inside:
        # Neighbours without silence meet at the quietest place between them.
        return left.src_out, right.src_in, False
    start, end = max(inside, key=lambda piece: piece[1] - piece[0])
    half = (end - start) // 2
    begin, finish = start + min(AFTER, half), end - min(BEFORE, half)
    return begin * WINDOW, finish * WINDOW, end - start >= BESIDE


def placed(
    words: list[Word], first: int, last: int, silent: list[tuple[int, int]], length: int
) -> tuple[int, int, str]:
    """The edges of a cut and what is doubtful about them."""
    start, end, doubts = 0, length, []
    if first:
        start, _, clean = edge(silent, words[first - 1], words[first])
        if not clean:
            doubts.append(f"no silence before {words[first].text!r}")
    if last + 1 < len(words):
        _, end, clean = edge(silent, words[last], words[last + 1])
        if not clean:
            doubts.append(f"no silence after {words[last].text!r}")
    return start, end, "; ".join(doubts)


def module(voice: Voice) -> Module:
    def propose(context: JobContext, arguments: Propose) -> dict:
        project = context.project()
        recording = only(project.recordings, arguments.recording, "recording")
        only(project.sheets, arguments.sheet, "sheet")
        media = pauses.only_media(project, recording)
        known = pauses.words_of(project, media, context.folder)
        if known is None:
            raise CadrikaError("no_words", "there is no transcript", hint="speech.transcribe")
        transcript, words = known[0], known[1].words
        if transcript != arguments.transcript:
            raise CadrikaError(
                "other_words",
                f"the transcript is {transcript} now, the numbers are of {arguments.transcript}",
                hint="words.read again",
            )
        named = [find(words, asked) for asked in arguments.words]
        if wrong := [
            {"argument": f"words.{number}", "problem": item}
            for number, item in enumerate(named)
            if isinstance(item, str)
        ]:
            raise CadrikaError("not_the_words", wrong[0]["problem"], details=wrong)
        levels = pauses.loudness(voice(media, context))
        measured = pauses.measured_levels(levels, arguments.quieter_than)
        silent = pauses.silences(levels, measured["quieter_than"])
        length = recording_length(project, recording)
        found, told = [], []
        for (first, last), asked in zip(named, arguments.words, strict=True):
            start, end, doubt = placed(words, first, last, silent, length)
            span = WordRange(transcript_id=transcript, first=first, last=last)
            # Not `word`: a new search for fillers takes away what the last one had found.
            found.append(cuts.Found(start, end, asked.reason, "manual", span, doubt))
            told.append(
                {
                    "src": f"{time.format_clock(start)} - {time.format_clock(end)}",
                    "words": f"{first}-{last}",
                    "said": " ".join(word.text for word in words[first : last + 1]),
                    **({"doubt": doubt} if doubt else {}),
                }
            )

        def edit(project: Project) -> dict:
            sheet = only(project.sheets, arguments.sheet, "sheet")
            answer = cuts.put_forward(project, sheet, project.recordings[recording.id], found)
            return {**answer, "doubtful": sum(bool(item.doubt) for item in found), "cuts": told}

        return context.commit(edit)

    return Module(
        "phrases",
        (
            Tool(
                *("cuts.propose_words", "Propose to cut what was said, by the words", "job"),
                *(Propose, propose),
                changes=True,
            ),
        ),
    )
