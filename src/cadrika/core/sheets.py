"""Edits of a sheet: pure functions over a project."""

from fractions import Fraction

from pydantic import Field

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Canvas, Clip, Cut, Project, Sheet, new_id, recording_length
from cadrika.core.tools import Arguments, Clock, Module, Tool


def only[T](entities: dict[str, T], wanted: str | None, kind: str) -> T:
    """The entity asked for, or the only one there is."""
    if wanted is not None:
        if wanted not in entities:
            raise CadrikaError("not_found", f"no {kind} {wanted}")
        return entities[wanted]
    if len(entities) != 1:
        raise CadrikaError(
            "ambiguous",
            f"there are {len(entities)} of {kind}: name one",
            details=[{"id": key} for key in entities],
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
    frame = time.frame_ticks(sheet.rate)
    src_in = time.half_up(Fraction(asked_in, frame)) * frame
    src_out = time.half_up(Fraction(asked_out, frame)) * frame
    src_out = min(src_out, recording_length(project, recording))
    if src_out <= src_in:
        raise CadrikaError("empty_range", "the range holds no whole frame of the recording")
    main, removed, touched = [], 0, []
    for clip_id in sheet.main:
        clip = project.clips[clip_id]
        first, last = (
            max(0, min(clip.out_frames, time.half_up(Fraction(edge - clip.src_in, frame))))
            for edge in (src_in, src_out)
        )
        if clip.recording_id != recording.id or first >= last:
            main.append(clip_id)
            continue
        removed += last - first
        touched.append(clip_id)
        rest = clip.out_frames - last
        if first:
            main.append(clip_id)
        if rest:
            # The head keeps the id. With no head the clip only begins later.
            tail = clip.model_copy(
                deep=True, update={"src_in": clip.src_in + last * frame, "out_frames": rest}
            )
            if first:
                tail.id, tail.origin_id = new_id("clip"), clip.origin_id or clip.id
            project.clips[tail.id] = tail
            main.append(tail.id)
        if first:
            clip.out_frames = first
        elif not rest:
            del project.clips[clip_id]
    if not removed:
        raise CadrikaError("nothing_to_cut", "nothing of this range is on the sheet")
    sheet.main = main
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
    ),
)
