"""Edits of a sheet: pure functions over a project."""

import bisect
import itertools
from fractions import Fraction

from pydantic import Field

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Canvas, Clip, Cut, Project, Sheet, new_id, recording_length
from cadrika.core.tools import Arguments, Clock, Module, Tool


def _named(entities: dict) -> list[dict]:
    names = ((key, getattr(item, "name", None)) for key, item in entities.items())
    return [{"id": key, **({"name": name} if name else {})} for key, name in names]


def only[T](entities: dict[str, T], wanted: str | None, kind: str) -> T:
    """The entity asked for, or the only one there is."""
    if wanted is not None:
        if wanted not in entities:
            raise CadrikaError(
                "not_found",
                f"no {kind} {wanted}",
                hint="it is asked for by its id",
                details=_named(entities),
            )
        return entities[wanted]
    if len(entities) != 1:
        raise CadrikaError(
            "ambiguous",
            f"there are {len(entities)} of {kind}: name one",
            details=_named(entities),
        )
    return next(iter(entities.values()))


class Append(Arguments):
    src_in: Clock = "0"
    """where the piece begins in the recording: 62.5, 1:02.5 or 15000000t"""
    src_out: Clock | None = None
    """where it ends; without it, at the end of the recording"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def append(project: Project, arguments: Append) -> dict:
    recording = only(project.recordings, arguments.recording, "recording")
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    media = project.media[recording.members[0].media_id]
    if not sheet.main and not any(track.clips for track in sheet.tracks):
        sheet.rate = media.grid.rate
        sheet.canvas = Canvas(width=media.video.width, height=media.video.height)
    frame = time.frame_ticks(sheet.rate)
    length = recording_length(project, recording)
    end = length if arguments.src_out is None else time.parse_clock(arguments.src_out)
    first = time.half_up(Fraction(time.parse_clock(arguments.src_in), frame))
    last = min(time.half_up(Fraction(end, frame)), length // frame)
    if last <= first:
        raise CadrikaError("empty_range", "the range holds no whole frame of the recording")
    clip = Clip(
        id=new_id("clip"),
        recording_id=recording.id,
        src_in=first * frame,
        out_frames=last - first,
    )
    project.clips[clip.id] = clip
    sheet.main = [*sheet.main, clip.id]
    return {"clip": clip.model_dump(mode="json")}


def on_frames(rate: time.Rate, asked_in: int, asked_out: int, length: int) -> tuple[int, int]:
    """A range asked for in ticks as whole frames, inside its recording."""
    frame = time.frame_ticks(rate)
    src_in, src_out = (
        time.half_up(Fraction(edge, frame)) * frame for edge in (asked_in, asked_out)
    )
    return src_in, min(src_out, length)


def merged(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """In order, those that meet or overlap made one."""
    found: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if found and start <= found[-1][1]:
            found[-1] = (found[-1][0], max(found[-1][1], end))
        else:
            found.append((start, end))
    return found


def take_out(
    project: Project, sheet: Sheet, recording_id: str, ranges: list[tuple[int, int]]
) -> tuple[int, list[str]]:
    """Take ranges of a recording off the main track in one pass, however many there are.

    Answers with the number of frames taken and the clips they were taken from.
    """
    frame = time.frame_ticks(sheet.rate)
    ranges = merged(ranges)
    ends = [end for _start, end in ranges]
    main, removed, touched = [], 0, []
    for clip_id in sheet.main:
        clip = project.clips[clip_id]
        if clip.recording_id != recording_id:
            main.append(clip_id)
            continue
        kept, reached = [], 0
        src_end = clip.src_in + clip.out_frames * frame
        for number in range(bisect.bisect_right(ends, clip.src_in), len(ranges)):
            if ranges[number][0] >= src_end:
                break
            first, last = (
                max(0, min(clip.out_frames, time.half_up(Fraction(edge - clip.src_in, frame))))
                for edge in ranges[number]
            )
            if first > reached:
                kept.append((reached, first))
            reached = max(reached, last)
        if reached < clip.out_frames:
            kept.append((reached, clip.out_frames))
        left = sum(last - first for first, last in kept)
        if left == clip.out_frames:
            main.append(clip_id)
            continue
        removed += clip.out_frames - left
        touched.append(clip_id)
        if not kept:
            del project.clips[clip_id]
        origin, src_in = clip.origin_id or clip.id, clip.src_in
        # The first piece keeps the id. With no head the clip only begins later.
        for piece, (first, last) in enumerate(kept):
            if piece:
                clip = clip.model_copy(
                    deep=True, update={"id": new_id("clip"), "origin_id": origin}
                )
                project.clips[clip.id] = clip
            clip.src_in = src_in + first * frame
            clip.out_frames = last - first
            main.append(clip.id)
    sheet.main = main
    return removed, touched


def without(ranges: list[tuple[int, int]], taken: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """What is left of the ranges when the others are taken from them."""
    found, taken = [], merged(taken)
    for start, end in merged(ranges):
        for first, last in taken:
            if last <= start or end <= first:
                continue
            if start < first:
                found.append((start, first))
            start = max(start, last)
        if start < end:
            found.append((start, end))
    return found


def put_back(
    project: Project,
    sheet: Sheet,
    recording_id: str,
    ranges: list[tuple[int, int]],
    cut: list[tuple[int, int]],
) -> int:
    """Put ranges of a recording between what is left of it on the main track, but for what is
    `cut`. Answers with the number of frames that came back.

    Only for a recording that is on the track once and in order: otherwise nobody knows where
    the range belongs.
    """
    frame = time.frame_ticks(sheet.rate)
    whole = recording_length(project, project.recordings[recording_id]) // frame

    def frames(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
        counted = [[time.half_up(Fraction(edge, frame)) for edge in pair] for pair in pairs]
        return [(first, min(last, whole)) for first, last in counted]

    here = [
        clip for name in sheet.main if (clip := project.clips[name]).recording_id == recording_id
    ]
    kept = [(clip.src_in // frame, clip.src_in // frame + clip.out_frames) for clip in here]
    ordered = all(left[1] <= right[0] for left, right in itertools.pairwise(kept))
    if not ordered or any(clip.src_in % frame for clip in here):
        raise CadrikaError(
            "not_in_order",
            "the recording is on the sheet more than once or out of order",
            hint="sheet.append with the range, or sheet.undo",
        )
    back = without(frames(ranges), frames(cut) + kept)
    for first, last in back:
        _put(project, sheet, recording_id, first, last, frame)
    return sum(last - first for first, last in back)


def _put(
    project: Project, sheet: Sheet, recording_id: str, first: int, last: int, frame: int
) -> None:
    before = after = None
    for place, name in enumerate(sheet.main):
        clip = project.clips[name]
        if clip.recording_id == recording_id:
            if clip.src_in < first * frame:
                before = place
            elif after is None:
                after = place
    # A clip beside it lends everything but its place, and grows when nothing is between them.
    beside = [project.clips[sheet.main[place]] for place in (before, after) if place is not None]
    piece = Clip(
        id=new_id("clip"),
        recording_id=recording_id,
        src_in=first * frame,
        out_frames=last - first,
    )
    if beside:
        lent = beside[0].model_copy(deep=True)
        piece = piece.model_copy(
            update={
                **{"enabled": lent.enabled, "src_audio_shift": lent.src_audio_shift},
                **{"link_id": lent.link_id, "meta": lent.meta},
                "origin_id": lent.origin_id or lent.id,
            }
        )
    project.clips[piece.id] = piece
    at = before + 1 if before is not None else after if after is not None else len(sheet.main)
    main = list(sheet.main)
    main.insert(at, piece.id)
    for left, right in ((at - 1, at), (at, at + 1)):
        if left < 0 or right >= len(main):
            continue
        one, other = project.clips[main[left]], project.clips[main[right]]
        if _go_on(one, other, frame):
            one.out_frames += other.out_frames
            del project.clips[other.id]
            main[right] = one.id
    sheet.main = list(dict.fromkeys(main))


def _go_on(one: Clip, other: Clip, frame: int) -> bool:
    """Whether the other begins where this one ends and differs in nothing else."""
    return one.src_in + one.out_frames * frame == other.src_in and all(
        getattr(one, name) == getattr(other, name)
        for name in ("recording_id", "enabled", "link_id", "src_audio_shift", "meta")
    )


class CutOut(Arguments):
    src_in: Clock
    """where the cut begins in the recording: 62.5, 1:02.5 or 15000000t"""
    src_out: Clock
    """where it ends"""
    reason: str = Field(min_length=1)
    """why, for whoever looks at it later"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def cut(project: Project, arguments: CutOut) -> dict:
    """Take a range of a recording out of the sheet, wherever it is on the main track."""
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    recording = only(project.recordings, arguments.recording, "recording")
    asked_in = time.parse_clock(arguments.src_in)
    asked_out = time.parse_clock(arguments.src_out)
    if sheet.rate is None:
        raise CadrikaError("nothing_to_cut", "the sheet has no clips")
    src_in, src_out = on_frames(
        sheet.rate, asked_in, asked_out, recording_length(project, recording)
    )
    if src_out <= src_in:
        raise CadrikaError("empty_range", "the range holds no whole frame of the recording")
    removed, touched = take_out(project, sheet, recording.id, [(src_in, src_out)])
    if not removed:
        raise CadrikaError("nothing_to_cut", "nothing of this range is on the sheet")
    made = Cut(
        id=new_id("cut"),
        sheet_id=sheet.id,
        recording_id=recording.id,
        src_in=src_in,
        src_out=src_out,
        src_asked_in=asked_in,
        src_asked_out=asked_out,
        manual_edge=True,
        reason=arguments.reason,
    )
    project.cuts[made.id] = made
    return {"cut": made.model_dump(mode="json"), "removed_frames": removed, "clips": touched}


class Times(Arguments):
    at: list[Clock] = Field(min_length=1)
    """times in the recording"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def in_film(
    project: Project, sheet: Sheet, recording_id: str, moments: list[int]
) -> list[tuple[int | None, bool]]:
    """Where moments of a recording are in the film, in ticks. A moment that was cut out is
    found at the next one that was not, and says so."""
    kept, start = [], 0
    for clip in (project.clips[name] for name in sheet.main):
        if clip.enabled:
            length = clip.out_frames * time.frame_ticks(sheet.rate)
            if clip.recording_id == recording_id:
                kept.append((clip.src_in, clip.src_in + length, start))
            start += length
    found = []
    for moment in moments:
        # The nearest that is left, and of two copies the first in the film.
        left = [
            (max(0, src_in - moment), out + max(0, moment - src_in))
            for src_in, end, out in kept
            if end > moment
        ]
        late, film = min(left, default=(0, None))
        found.append((film, film is None or late > 0))
    return found


def times(project: Project, arguments: Times) -> dict:
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    recording = only(project.recordings, arguments.recording, "recording")
    moments = [time.parse_clock(asked) for asked in arguments.at]
    found = in_film(project, sheet, recording.id, moments)
    return {
        "times": [
            {"at": asked, "film": None if film is None else time.format_clock(film), "cut": cut}
            for asked, (film, cut) in zip(arguments.at, found, strict=True)
        ]
    }


MODULE = Module(
    "sheet",
    (
        Tool(
            *("sheet.append", "Put a range of a recording at the end", "write", Append, append),
            changes=True,
        ),
        Tool(
            *("sheet.cut", "Take a range of a recording out of the sheet", "write", CutOut, cut),
            changes=True,
        ),
        Tool("sheet.times", "Where moments of a recording are in the film", "read", Times, times),
    ),
)
