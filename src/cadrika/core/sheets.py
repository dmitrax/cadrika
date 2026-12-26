"""Edits of a sheet: pure functions over a project."""

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Canvas, Clip, Project, Recording, Sheet, new_id
from cadrika.core.tools import Arguments, Module, Tool


def only[T](entities: dict[str, T], wanted: str | None, kind: str) -> T:
    """The entity asked for, or the only one there is."""
    if wanted is not None:
        if wanted not in entities:
            raise CadrikaError("not_found", f"no {kind} {wanted}")
        return entities[wanted]
    if len(entities) != 1:
        raise CadrikaError("ambiguous", f"there are {len(entities)} of {kind}: name one")
    return next(iter(entities.values()))


def recording_length(project: Project, recording: Recording) -> int:
    return max(
        project.media[member.media_id].duration + member.offset for member in recording.members
    )


class Append(Arguments):
    src_in: str = "0"
    src_out: str | None = None
    recording: str | None = None
    sheet: str | None = None


def append(project: Project, arguments: Append) -> dict:
    recording = only(project.recordings, arguments.recording, "recording")
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    media = project.media[recording.members[0].media_id]
    if sheet.rate is None:
        sheet.rate = media.rate
        sheet.canvas = Canvas(width=media.video.width, height=media.video.height)
    frame = time.frame_ticks(sheet.rate)
    length = recording_length(project, recording)
    end = length if arguments.src_out is None else time.parse_clock(arguments.src_out)
    first = time.parse_clock(arguments.src_in) // frame
    last = min(end, length) // frame
    if last <= first:
        raise CadrikaError("empty_range", "the range holds no whole frame")
    clip = Clip(
        id=new_id("clip"),
        recording_id=recording.id,
        src_in=first * frame,
        out_frames=last - first,
    )
    project.clips[clip.id] = clip
    sheet.main.append(clip.id)
    return {"clip": clip.model_dump(mode="json")}


MODULE = Module(
    "sheet",
    (Tool("sheet.append", "Put a range of a recording at the end", "write", Append, append),),
)
