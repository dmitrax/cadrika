"""Long pauses, found by loudness alone.

A window of 10 ms is silent when its RMS is under the threshold. The order matters: holes
inside speech are closed, then clicks inside silence are dropped, and only then the margins
are put. With the margins first, one click in the middle of a pause would keep all of it.

Everything after the loudness is counted in whole windows: times stay whole ticks.
"""

import itertools
import wave
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from pydantic import Field

from cadrika.core import cuts, time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Media, Project, Recording, Sheet, recording_length
from cadrika.core.sheets import merged, on_frames, only
from cadrika.core.tools import Arguments, JobContext, Module, Tool

WINDOW_MS = 10
WINDOW = time.TICKS * WINDOW_MS // 1000
# A hole in speech shorter than this is speech; a sound shorter than this is a click.
HOLE, CLICK = 80 // WINDOW_MS, 50 // WINDOW_MS
# What stays before the first word and after the last one.
BEFORE_ALL, AFTER_ALL = 300 // WINDOW_MS, 1500 // WINDOW_MS

QUIETER_THAN = -45
# On the five calls this threshold was measured with, speech is 23-30 dB over it and the floor
# 23-33 dB under it. Closer than this it cannot be trusted to tell one from the other.
SPEECH_OVER, FLOOR_UNDER = 15, 10

# The sound of a media for listening machines: one channel at 16 kHz, as a WAV file.
Voice = Callable[[Media, JobContext], Path]


def loudness(path: Path) -> np.ndarray:
    """RMS of every window in dB of full scale. Digital silence is -180."""
    found = []
    with wave.open(str(path), "rb") as sound:
        assert (sound.getnchannels(), sound.getsampwidth()) == (1, 2)
        size = sound.getframerate() * WINDOW_MS // 1000
        while data := sound.readframes(size * 60_000):
            samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
            whole = samples[: len(samples) // size * size].reshape(-1, size)
            found.append(np.sqrt(np.mean(whole**2, axis=1)))
    if not found:
        return np.zeros(0)
    return 20 * np.log10(np.concatenate(found) + 1e-9)


def _runs(mask: np.ndarray) -> list[tuple[int, int, bool]]:
    if not len(mask):
        return []
    edges = [0, *(np.flatnonzero(np.diff(mask)) + 1).tolist(), len(mask)]
    return [(start, end, bool(mask[start])) for start, end in itertools.pairwise(edges)]


def silences(levels: np.ndarray, quieter_than: float) -> list[tuple[int, int]]:
    """Silent stretches as windows, half-open."""
    sound = levels > quieter_than
    for start, end, loud in _runs(sound):
        if not loud and end - start < HOLE:
            sound[start:end] = True
    for start, end, loud in _runs(sound):
        if loud and end - start < CLICK:
            sound[start:end] = False
    return [(start, end) for start, end, loud in _runs(sound) if not loud]


@dataclass(frozen=True)
class Rule:
    """In windows."""

    longer_than: int
    keep_after: int
    keep_before: int


def wanted(silent: list[tuple[int, int]], length: int, rule: Rule) -> list[cuts.Found]:
    """What to take out of each silence. The ends of a recording have margins of their own."""
    found = []
    for start, end in silent:
        if start == 0 and end == length:
            return []
        if start == 0:
            piece, reason = (0, end - BEFORE_ALL), "silence before the first word"
        elif end == length:
            piece, reason = (start + AFTER_ALL, length), "silence after the last word"
        elif end - start > rule.longer_than:
            piece, reason = (start + rule.keep_after, end - rule.keep_before), "pause"
        else:
            continue
        if piece[0] < piece[1]:
            found.append(cuts.Found(piece[0] * WINDOW, piece[1] * WINDOW, reason, "pause"))
    return found


class Find(Arguments):
    quieter_than: int | None = Field(None, ge=-90, le=-10)
    """dB of full scale; -45 when left out, and then only for a recording it fits"""
    longer_than: int = Field(600, ge=100)
    """ms: a shorter pause stays as it is"""
    keep_after: int = Field(180, ge=0)
    """ms of silence left after speech"""
    keep_before: int = Field(220, ge=0)
    """ms of silence left before speech"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def _media(project: Project, recording: Recording) -> Media:
    media = project.media[recording.members[0].media_id]
    if len(recording.members) > 1 or recording.members[0].src_offset:
        raise CadrikaError("one_file", "pauses are found in a recording of one file so far")
    if media.audio is None:
        raise CadrikaError("no_sound", f"{media.files[0].name} has no sound")
    return media


def _measured(levels: np.ndarray, asked: int | None) -> dict:
    if not len(levels):
        raise CadrikaError("no_sound", "the sound is shorter than one window")
    floor, speech = (round(float(np.percentile(levels, share)), 1) for share in (10, 95))
    chosen = QUIETER_THAN if asked is None else asked
    told = {"floor": floor, "speech": speech, "quieter_than": chosen}
    if asked is None and (speech < chosen + SPEECH_OVER or floor > chosen - FLOOR_UNDER):
        raise CadrikaError(
            "unusual_levels",
            f"speech is at {speech} dB and the floor at {floor}: {chosen} dB may take quiet words "
            "for silence, or find no pauses",
            hint="listen to the recording and name quieter_than",
            details=[told],
        )
    return told


def module(voice: Voice) -> Module:
    def find(context: JobContext, arguments: Find) -> dict:
        if arguments.keep_after + arguments.keep_before >= arguments.longer_than:
            raise CadrikaError("bad_arguments", "what is kept is not shorter than the pause")
        project = context.project()
        recording = only(project.recordings, arguments.recording, "recording")
        only(project.sheets, arguments.sheet, "sheet")
        levels = loudness(voice(_media(project, recording), context))
        measured = _measured(levels, arguments.quieter_than)
        rule = Rule(
            *(
                value // WINDOW_MS
                for value in (arguments.longer_than, arguments.keep_after, arguments.keep_before)
            )
        )
        silent = silences(levels, measured["quieter_than"])
        found = wanted(silent, len(levels), rule)

        def edit(project: Project) -> dict:
            sheet = only(project.sheets, arguments.sheet, "sheet")
            return {
                "levels": measured,
                "silent_share": round(sum(end - start for start, end in silent) / len(levels), 3),
                "found": len(found),
                **_put(project, sheet, project.recordings[recording.id], found),
            }

        return context.commit(edit)

    return Module(
        "pauses",
        (Tool("cuts.find_pauses", "Propose to shorten long pauses", "job", Find, find, True),),
    )


def _put(project: Project, sheet: Sheet, recording: Recording, found: list[cuts.Found]) -> dict:
    """The pauses of the last search take the place of those of the one before."""
    if sheet.rate is None:
        raise CadrikaError("nothing_to_cut", "the sheet has no clips")
    here = [
        cut
        for cut in project.cuts.values()
        if (cut.sheet_id, cut.recording_id, cut.kind) == (sheet.id, recording.id, "cut_all")
    ]
    for cut in here:
        if cut.edge == "pause" and cut.state == "proposed":
            del project.cuts[cut.id]
    rest = [cut for cut in here if cut.id in project.cuts]
    # A pause turned down stays turned down when another search puts its edges elsewhere.
    turned_down = [(cut.src_in, cut.src_out) for cut in rest if cut.state == "rejected"]
    kept_safe = [
        (keep.src_in, keep.src_out)
        for keep in project.protected.values()
        if keep.recording_id == recording.id
    ]
    gone = merged(
        [(cut.src_in, cut.src_out) for cut in rest if cut.state in ("proposed", "applied")]
    )
    length = recording_length(project, recording)
    shown = cuts.on_sheet(project, sheet).get(recording.id, [])
    left_out: Counter = Counter()
    chosen = []
    for piece in found:
        if _meets(piece, turned_down):
            left_out["rejected_before"] += 1
        elif _meets(piece, kept_safe):
            left_out["protected"] += 1
        elif _inside(on_frames(sheet.rate, piece.src_in, piece.src_out, length), gone):
            left_out["inside_other_cuts"] += 1
        elif not _meets(piece, shown):
            left_out["not_on_the_sheet"] += 1
        else:
            chosen.append(piece)
    return cuts.put_forward(project, sheet, recording, chosen) | {"left_out": dict(left_out)}


def _meets(piece: cuts.Found, ranges: list[tuple[int, int]]) -> bool:
    return any(start < piece.src_out and piece.src_in < end for start, end in ranges)


def _inside(edges: tuple[int, int], ranges: list[tuple[int, int]]) -> bool:
    return any(start <= edges[0] and edges[1] <= end for start, end in ranges)
