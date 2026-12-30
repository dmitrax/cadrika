"""What is written under the speech of a short, and when.

A screen is a few words that make sense together. Where they divide is proposed here by marks,
pauses and width; whoever understands the words may divide them otherwise. A screen names words
by number, so a cut moves it with what is said.
"""

import re
from dataclasses import dataclass
from fractions import Fraction

from cadrika.core import letters, time
from cadrika.core.approvals import short_of
from cadrika.core.cuts import on_sheet
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Canvas, Project, Screen, Sheet, Short, Style
from cadrika.core.sheets import in_film, without
from cadrika.core.words import Word, bare

# A screen stays until the next one, but not longer than this after its last word.
AFTER = 8 * time.TICKS // 10
# Less than this is a flash and not a line to read.
LEAST = 55 * time.TICKS // 100
# A line may come this much before its first word and still belong to it.
EARLY = 20 * time.TICKS // 100
# Silence that divides, a word that holds on to the next one, and the marks.
PAUSE, SMALL = 35 * time.TICKS // 100, 3
FULL, HALF = (".", "?", "!", "\u2026"), (",", ";", ":", "-", "\u2013", "\u2014")
STARS = re.compile(r"\*([^*]+)\*")


def left_of(
    project: Project, sheet: Sheet, recording_id: str, transcript: str, words: list[Word]
) -> tuple[list[bool], set[int]]:
    """Whether each word is on the sheet, and the numbers of those cut as fillers only.

    The time of a word may be off by more than its length, so it is the last thing asked: a cut
    pause took no word at all, and a cut made by words took exactly those.
    """
    known, unknown, meant, fillers = [], [], set(), set()
    for cut in project.cuts.values():
        if (cut.sheet_id, cut.recording_id, cut.kind, cut.state) != (
            *(sheet.id, recording_id, "cut_all", "applied"),
        ):
            continue
        span = (cut.src_in, cut.src_out)
        if cut.words and cut.words.transcript_id == transcript:
            numbers = range(cut.words.first, cut.words.last + 1)
            (fillers if cut.edge == "word" else meant).update(numbers)
            known.append(span)
        else:
            (known if cut.edge == "pause" else unknown).append(span)
    kept = without(on_sheet(project, sheet).get(recording_id, []) + known, unknown)
    found, at = [], 0
    for number, word in enumerate(words):
        middle = (word.src_in + word.src_out) // 2
        while at < len(kept) and kept[at][1] <= middle:
            at += 1
        there = at < len(kept) and kept[at][0] <= middle
        found.append(there and number not in meant and number not in fillers)
    return found, fillers - meant


# --- dividing -----------------------------------------------------------------------------------


def plain(text: str) -> str:
    """Without the stars."""
    return STARS.sub(r"\1", text)


def _cost(words: list[Word], chosen: list[int], follows: int | None) -> float:
    """How badly these words read as one screen."""
    cost = 2.0
    for number in chosen[:-1]:
        cost += 12 if words[number].text.endswith(FULL) else 0
        cost += 2 if words[number].text.endswith(HALF) else 0
    last = words[chosen[-1]]
    if len(chosen) == 1 and last.src_out - last.src_in < time.TICKS // 2:
        cost += 3
    if follows is None or last.text.endswith(FULL):
        return cost
    if last.text.endswith(HALF) or words[follows].src_in - last.src_out >= PAUSE:
        return cost + 1
    # A small word belongs to what comes after it.
    cost += 14 if len(bare(last.text)) <= SMALL else 4
    return cost - (2 if len(bare(words[follows].text)) <= SMALL else 0)


def divide(
    words: list[Word], left: list[int], face: letters.Face, style: Style, place: float
) -> list[Screen]:
    """Screens of the words whose numbers are given: each word in exactly one, none too wide
    but a word that is too wide alone."""
    best: list[tuple[float, int]] = [(0.0, 0)]
    for end in range(1, len(left) + 1):
        found = []
        for start in range(end - 1, -1, -1):
            chosen = left[start:end]
            text = " ".join(words[number].text for number in chosen)
            text = text.upper() if style.captions.upper else text
            if start < end - 1 and face.width(text, style.captions.size) > place:
                break
            follows = left[end] if end < len(left) else None
            found.append((best[start][0] + _cost(words, chosen, follows), start))
        best.append(min(found))
    screens, end = [], len(left)
    while end:
        start = best[end][1]
        chosen = left[start:end]
        text = " ".join(words[number].text for number in chosen)
        screens.append(Screen(first=chosen[0], last=chosen[-1], text=text))
        end = start
    return screens[::-1]


# --- on the film --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Shown:
    """A screen on the film: from its first frame to the one after its last."""

    number: int
    first: int
    last: int
    text: str


def written(text: str, upper: bool) -> str:
    """As it is drawn. Capitals need no commas and full stops: the screens divide instead."""
    if not upper:
        return text
    return re.sub(r"[.,;](?=\*?(\s|$))", "", text).upper()


def unhurried(spans: list[tuple[int, int]], least: int, early: int) -> list[tuple[int, int]]:
    """Give a screen that would only flash the time of its neighbours, as much as they do not
    need: first by coming before it is heard, no more than `early`, then by staying longer."""
    made = [list(span) for span in spans]
    for number, here in enumerate(made):
        need = least - (here[1] - here[0])
        if need > 0 and number:
            before = made[number - 1]
            free = here[0] - before[1] + max(0, before[1] - before[0] - least)
            here[0] -= min(need, free, early)
            before[1] = min(before[1], here[0])
            need = least - (here[1] - here[0])
        if need > 0 and number + 1 < len(made):
            after = made[number + 1]
            free = after[0] - here[1] + max(0, after[1] - after[0] - least)
            here[1] += min(need, free)
            after[0] = max(after[0], here[1])
    return [(first, last) for first, last in made]


def timed(project: Project, sheet: Sheet, words: list[Word]) -> list[Shown]:
    """The screens of a short in frames. Refused when the words on the sheet are not the words
    of the screens any more."""
    short = short_of(project, sheet)
    recording_id = project.clips[sheet.main[0]].recording_id
    left, _fillers = left_of(project, sheet, recording_id, short.transcript_id, words)
    named = [n for screen in short.screens for n in range(screen.first, screen.last + 1)]
    wrong = sorted({n for n, there in enumerate(left) if there} - set(named))
    gone = [screen for screen in short.screens if not any(left[screen.first : screen.last + 1])]
    if wrong or gone:
        raise CadrikaError(
            "other_words",
            "the captions are not of the words that are on the sheet now",
            hint="shorts.write with new screens, or with an empty list to divide them again",
            details=[
                *({"word": n, "text": words[n].text, "problem": "not written"} for n in wrong),
                *({"screen": item.text, "problem": "its words were cut"} for item in gone),
            ],
        )
    frame = time.frame_ticks(sheet.rate)
    whole = sum(project.clips[name].out_frames for name in sheet.main)

    def at(moment: int) -> int:
        [(film, _cut)] = in_film(project, sheet, recording_id, [moment])
        return whole if film is None else min(whole, time.half_up(Fraction(film, frame)))

    starts = [at(words[item.first].src_in) for item in short.screens]
    found: list[Shown] = []
    for number, screen in enumerate(short.screens):
        end = starts[number + 1] if number + 1 < len(starts) else whole
        end = min(end, at(words[screen.last].src_out) + AFTER // frame)
        if plain(screen.text).strip() and end > starts[number]:
            text = written(screen.text, short.style.captions.upper)
            found.append(Shown(number, starts[number], end, text))
    spans = unhurried([(item.first, item.last) for item in found], LEAST // frame, EARLY // frame)
    return [
        Shown(item.number, first, last, item.text)
        for item, (first, last) in zip(found, spans, strict=True)
    ]


def unfinished(short: Short) -> bool:
    """Whether what is written last goes on: a thought ends with a mark. It says nothing of the
    sense, only a person or an agent that reads what comes next can."""
    said = [plain(item.text).strip() for item in short.screens if plain(item.text).strip()]
    return not said or not said[-1].rstrip("\"'\u00bb)").endswith(FULL)


def room(canvas: Canvas, style: Style) -> int:
    return canvas.width - 2 * style.side


def problems(
    short: Short, canvas: Canvas, hook: letters.Face, captions: letters.Face
) -> list[dict]:
    """What cannot be written as it is asked: too wide for the place, or no such letter."""
    found, style = [], short.style
    lines = [
        *(("hook", line, style.hook, hook) for line in short.hook),
        *(("screen", item.text, style.captions, captions) for item in short.screens),
    ]
    for kind, text, look, face in lines:
        text = plain(written(text, look.upper))
        if lost := face.missing(text):
            found.append({kind: text, "problem": f"the font has no {lost}"})
        wide = round(face.width(text, look.size))
        if wide > room(canvas, style):
            found.append(
                {kind: text, "problem": f"{wide} pixels wide, the place is {room(canvas, style)}"}
            )
    return found
