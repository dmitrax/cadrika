"""What a person said yes to, and whether it is still that.

The answer is about what a viewer gets: the pieces of the recordings in their order, the rate
and the canvas. Ids, reasons and the revision are not in it, so an edit taken back leaves the
approval as it was, and any other edit ends it.
"""

import hashlib
import json

from cadrika.core.chapters import of_sheet
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Approval, Author, Project, Sheet, Short, new_id

SHORT = 12


def digest(project: Project, sheet: Sheet) -> str:
    """The methods `v3` and, when there are words on the film, `v4` of `Approval`: another way to
    count gets another name. What was said by `v1` and `v2`, before there were scenes or
    chapters, is about another film."""
    shown = []
    for clip in (project.clips[name] for name in sheet.main):
        if clip.enabled:
            files = [
                [project.media[member.media_id].files[0].sha256, member.src_offset]
                for member in project.recordings[clip.recording_id].members
            ]
            shown.append([files, clip.src_in, clip.out_frames, clip.src_audio_shift])
    used = {project.clips[name].recording_id for name in sheet.main if project.clips[name].enabled}
    layers = [
        item.model_dump(mode="json", exclude={"id", "reason", "sheet_id"})
        for item in (*project.masks.values(), *project.scenes.values())
        if item.recording_id in used and getattr(item, "sheet_id", sheet.id) == sheet.id
    ]
    for window in (window for item in layers for window in item.get("windows", ())):
        # Not there is what it was before there was any: an old yes still holds.
        if not window["retouch"]:
            del window["retouch"]
    layers.sort(key=lambda item: json.dumps(item, sort_keys=True))
    canvas = [sheet.canvas.width, sheet.canvas.height] if sheet.canvas else None
    titles = [[item.recording_id, item.src_at, item.title] for item in of_sheet(project, sheet)]
    parts = [sheet.rate, canvas, shown, layers, titles]
    if short := short_of(project, sheet):
        parts += [
            short.model_dump(mode="json", exclude={"id", "sheet_id", "transcript_id", "reason"}),
            project.transcripts[short.transcript_id].sha256,
        ]
    text = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def short_of(project: Project, sheet: Sheet) -> Short | None:
    return next((item for item in project.shorts.values() if item.sheet_id == sheet.id), None)


def _method(project: Project, sheet: Sheet) -> str:
    return "v4" if short_of(project, sheet) else "v3"


def holds(project: Project, sheet: Sheet) -> Approval | None:
    """The last word about this sheet, when it was a yes to what the sheet is now."""
    said = [item for item in project.approvals.values() if item.subject_id == sheet.id]
    last = max(said, key=lambda item: (item.at, item.revision), default=None)
    if last is None or (last.decision, last.method) != ("approved", _method(project, sheet)):
        return None
    return last if last.sha256 == digest(project, sheet) else None


def require(project: Project, sheet: Sheet) -> str:
    if holds(project, sheet) is None:
        raise CadrikaError(
            "not_approved",
            "a person has not approved the sheet as it is now",
            hint="look at a draft, then sheet.approve with its code",
        )
    return digest(project, sheet)


def approve(project: Project, sheet: Sheet, seen: str, by: Author, channel: str, at: str) -> dict:
    if by.kind != "human":
        raise CadrikaError("not_a_person", "agents propose, a person approves")
    full = digest(project, sheet)
    if seen != full[:SHORT]:
        raise CadrikaError(
            "not_seen",
            "this is not the code of the sheet as it is now",
            hint="render a draft, look at it and take the code from its answer",
        )
    made = Approval(
        id=new_id("yes"),
        subject_id=sheet.id,
        decision="approved",
        method=_method(project, sheet),
        sha256=full,
        by=by,
        channel=channel,
        at=at,
        revision=project.revision,
    )
    project.approvals[made.id] = made
    return {"approved": made.model_dump(mode="json")}
